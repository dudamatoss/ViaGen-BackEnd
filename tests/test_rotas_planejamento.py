"""HTTP do planejamento da própria conta. Os serviços são substituídos e o banco não abre."""

import uuid
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock

import jwt
import psycopg
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.erros import MENSAGEM_NAO_AUTENTICADO, MENSAGEM_NAO_ENCONTRADO, RecursoNaoEncontrado
from app.esquemas.destino import DestinoSaida
from app.esquemas.dia_roteiro import DiaRoteiroSaida
from app.esquemas.parada import ParadaSaida
from app.esquemas.proposta import PropostaSaida
from app.esquemas.usuario import UsuarioSaida
from app.esquemas.viagem import CadastroDeViagem, ViagemSaida
from app.main import criar_aplicacao
from app.rotas.planejamento import (
    obter_servico_de_destino,
    obter_servico_de_dia,
    obter_servico_de_parada,
    obter_servico_de_proposta,
    obter_servico_de_viagem,
)
from app.servicos.destino import DestinoServico
from app.servicos.dia_roteiro import DiaRoteiroServico
from app.servicos.parada import ParadaServico
from app.servicos.proposta import PropostaServico
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.servicos.viagem import ViagemServico
from app.tokens import criar_token_de_acesso

_CONTA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_OUTRA = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_VIAGEM = uuid.UUID("11111111-2222-3333-4444-555555555555")
_DESTINO = uuid.UUID("22222222-3333-4444-5555-666666666666")
_PROPOSTA = uuid.UUID("33333333-4444-5555-6666-777777777777")
_DIA = uuid.UUID("44444444-5555-6666-7777-888888888888")
_PARADA = uuid.UUID("55555555-6666-7777-8888-999999999999")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)
_DIA_INICIO = date(2026, 12, 1)
_SEGREDO = "d" * 32


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
        viagen_jwt_segredo=_SEGREDO,
        viagen_jwt_minutos=30,
    )


def _usuario(identificador: uuid.UUID = _CONTA) -> UsuarioSaida:
    return UsuarioSaida(
        id=identificador,
        nome_completo="Pessoa de exemplo",
        email="pessoa@exemplo.com",
        telefone=None,
        pais_onde_mora=None,
        caminho_da_foto=None,
        data_aceite_termos=_INSTANTE,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )


def _viagem(identificador: uuid.UUID = _CONTA) -> ViagemSaida:
    return ViagemSaida(
        id=_VIAGEM,
        id_do_usuario=identificador,
        local_de_partida="São Paulo",
        id_lugar_partida=None,
        quantidade_de_dias=4,
        quantidade_de_viajantes=2,
        data_de_inicio=_DIA_INICIO,
        faixa_de_orcamento="ate_3000",
        orcamento_por_pessoa=None,
        moeda="BRL",
        atracoes="museus",
        observacoes="sem escada",
        link_da_imagem_de_capa=None,
        resumo_do_roteiro=None,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )


def _destino() -> DestinoSaida:
    return DestinoSaida(
        id=_DESTINO,
        id_da_viagem=_VIAGEM,
        ordem_do_destino=1,
        nome_destino="Paris",
        id_lugar=None,
    )


def _proposta() -> PropostaSaida:
    return PropostaSaida(
        id=_PROPOSTA,
        id_da_viagem=_VIAGEM,
        numero_da_proposta=1,
        status_exibicao="rascunho",
        atual=False,
        data_inicio=_DIA_INICIO,
        quantidade_de_dias=4,
        data_criacao=_INSTANTE,
    )


def _dia() -> DiaRoteiroSaida:
    return DiaRoteiroSaida(
        id=_DIA,
        id_proposta=_PROPOSTA,
        numero_do_dia=1,
        data_dia=_DIA_INICIO,
        titulo_do_dia="Chegada",
    )


def _parada() -> ParadaSaida:
    return ParadaSaida(
        id=_PARADA,
        id_do_dia=_DIA,
        ordem_no_dia=1,
        id_lugar=None,
        nome_da_parada="Museu",
        cidade="Paris",
        pais="França",
        hora_de_inicio=None,
        hora_de_fim=None,
        horario_visita="ainda_nao_verificado",
        comentario=None,
    )


def _devolver(servico: AsyncMock):
    def fornecer() -> AsyncMock:
        return servico

    return fornecer


def _cliente(monkeypatch, **servicos: AsyncMock) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste do endpoint não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    dependencias = {
        "usuarios": obter_servico_de_usuario,
        "viagens": obter_servico_de_viagem,
        "destinos": obter_servico_de_destino,
        "propostas": obter_servico_de_proposta,
        "dias": obter_servico_de_dia,
        "paradas": obter_servico_de_parada,
    }
    for nome, servico in servicos.items():
        aplicacao.dependency_overrides[dependencias[nome]] = _devolver(servico)
    return TestClient(aplicacao)


def _usuarios() -> AsyncMock:
    servico = AsyncMock(spec=UsuarioServico)

    async def conta_do_token(identificador: uuid.UUID) -> UsuarioSaida:
        return _usuario(identificador)

    servico.buscar_autenticado.side_effect = conta_do_token
    return servico


def _token(identificador: uuid.UUID = _CONTA) -> str:
    return criar_token_de_acesso(identificador, _configuracao())


def _cabecalho(identificador: uuid.UUID = _CONTA) -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(identificador)}"}


def _recusa() -> dict[str, str]:
    return {"codigo": "nao_autenticado", "mensagem": MENSAGEM_NAO_AUTENTICADO}


def _ausente() -> dict[str, str]:
    return {"codigo": "nao_encontrado", "mensagem": MENSAGEM_NAO_ENCONTRADO}


def _corpo_da_viagem() -> dict[str, object]:
    return {
        "local_de_partida": "São Paulo",
        "quantidade_de_dias": 4,
        "quantidade_de_viajantes": 2,
        "data_de_inicio": (date.today() + timedelta(days=30)).isoformat(),
        "faixa_de_orcamento": "ate_3000",
    }


def _corpo_da_parada() -> dict[str, object]:
    return {
        "ordem_no_dia": 1,
        "nome_da_parada": "Museu",
        "cidade": "Paris",
        "pais": "França",
    }


def _pedidos_protegidos() -> list[tuple[str, str, dict[str, object] | None]]:
    base = f"/viagens/{_VIAGEM}"
    proposta = f"{base}/propostas/{_PROPOSTA}"
    dia = f"{proposta}/dias/{_DIA}"
    parada = f"{dia}/paradas/{_PARADA}"
    return [
        ("POST", f"/usuarios/{_CONTA}/viagens", _corpo_da_viagem()),
        ("GET", f"/usuarios/{_CONTA}/viagens", None),
        ("GET", base, None),
        ("PATCH", base, {"local_de_partida": "São Paulo"}),
        ("DELETE", base, None),
        ("POST", f"{base}/destinos", {"nome_destino": "Paris"}),
        ("GET", f"{base}/destinos", None),
        ("PUT", f"{base}/destinos/ordem", {"ids": [str(_DESTINO)]}),
        ("GET", f"{base}/destinos/{_DESTINO}", None),
        ("PATCH", f"{base}/destinos/{_DESTINO}", {"nome_destino": "Paris"}),
        ("DELETE", f"{base}/destinos/{_DESTINO}", None),
        ("POST", f"{base}/propostas", {"data_inicio": "2026-12-01", "quantidade_de_dias": 4}),
        ("GET", f"{base}/propostas", None),
        ("GET", f"{base}/propostas/atual", None),
        ("GET", proposta, None),
        ("GET", f"{proposta}/detalhe", None),
        ("PATCH", proposta, {"quantidade_de_dias": 4}),
        ("PUT", f"{proposta}/atual", None),
        ("DELETE", proposta, None),
        ("POST", f"{proposta}/dias", {"numero_do_dia": 1, "data_dia": "2026-12-01"}),
        ("GET", f"{proposta}/dias", None),
        ("GET", dia, None),
        ("PATCH", dia, {"titulo_do_dia": "Chegada"}),
        ("DELETE", dia, None),
        ("POST", f"{dia}/paradas", _corpo_da_parada()),
        ("GET", f"{dia}/paradas", None),
        ("GET", parada, None),
        ("PATCH", parada, {"nome_da_parada": "Museu"}),
        ("DELETE", parada, None),
    ]


def test_token_valido_opera_o_planejamento_da_propria_conta(monkeypatch):
    usuarios = _usuarios()
    viagens = AsyncMock(spec=ViagemServico)
    destinos = AsyncMock(spec=DestinoServico)
    propostas = AsyncMock(spec=PropostaServico)
    dias = AsyncMock(spec=DiaRoteiroServico)
    paradas = AsyncMock(spec=ParadaServico)
    viagens.listar.return_value = [_viagem()]
    viagens.cadastrar.return_value = _viagem()
    viagens.buscar.return_value = _viagem()
    destinos.cadastrar.return_value = _destino()
    propostas.buscar.return_value = _proposta()
    propostas.definir_atual.return_value = _proposta()
    dias.buscar.return_value = _dia()
    paradas.atualizar.return_value = _parada()

    with _cliente(
        monkeypatch,
        usuarios=usuarios,
        viagens=viagens,
        destinos=destinos,
        propostas=propostas,
        dias=dias,
        paradas=paradas,
    ) as cliente:
        lista = cliente.get(f"/usuarios/{_CONTA}/viagens", headers=_cabecalho())
        criada = cliente.post(
            f"/usuarios/{_CONTA}/viagens",
            headers=_cabecalho(),
            json=_corpo_da_viagem(),
        )
        consulta = cliente.get(f"/viagens/{_VIAGEM}", headers=_cabecalho())
        destino = cliente.post(
            f"/viagens/{_VIAGEM}/destinos",
            headers=_cabecalho(),
            json={"nome_destino": "Paris"},
        )
        proposta = cliente.get(
            f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}",
            headers=_cabecalho(),
        )
        atual = cliente.put(
            f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}/atual",
            headers=_cabecalho(),
        )
        dia = cliente.get(
            f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}/dias/{_DIA}",
            headers=_cabecalho(),
        )
        parada = cliente.patch(
            f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}/dias/{_DIA}/paradas/{_PARADA}",
            headers=_cabecalho(),
            json={"nome_da_parada": "Museu"},
        )
        saude = cliente.get("/health")

    assert lista.status_code == 200
    assert lista.json()[0]["id_do_usuario"] == str(_CONTA)
    assert criada.status_code == 201
    assert consulta.status_code == 200
    assert destino.status_code == 201
    assert proposta.status_code == 200
    assert atual.status_code == 200
    assert atual.json()["atual"] is False
    assert dia.status_code == 200
    assert parada.status_code == 200
    assert saude.status_code == 200
    for resposta in (lista, criada, consulta, destino, proposta, atual, dia, parada):
        assert "senha_protegida" not in resposta.text
        assert _SEGREDO not in resposta.text
    assert viagens.listar.await_args.args[:2] == (_CONTA, _CONTA)
    assert viagens.cadastrar.await_args.args[:2] == (_CONTA, _CONTA)
    assert isinstance(viagens.cadastrar.await_args.args[2], CadastroDeViagem)
    assert viagens.buscar.await_args.args == (_CONTA, _VIAGEM)
    assert destinos.cadastrar.await_args.args[:2] == (_CONTA, _VIAGEM)
    assert propostas.buscar.await_args.args == (_CONTA, _VIAGEM, _PROPOSTA)
    assert propostas.definir_atual.await_args.args == (_CONTA, _VIAGEM, _PROPOSTA)
    assert dias.buscar.await_args.args == (_CONTA, _VIAGEM, _PROPOSTA, _DIA)
    assert paradas.atualizar.await_args.args[:5] == (_CONTA, _VIAGEM, _PROPOSTA, _DIA, _PARADA)


def test_outra_conta_nao_alcanca_viagem_destino_proposta_dia_nem_parada(monkeypatch):
    usuarios = _usuarios()
    viagens = AsyncMock(spec=ViagemServico)
    destinos = AsyncMock(spec=DestinoServico)
    propostas = AsyncMock(spec=PropostaServico)
    dias = AsyncMock(spec=DiaRoteiroServico)
    paradas = AsyncMock(spec=ParadaServico)
    for servico, metodo in (
        (viagens, "listar"),
        (viagens, "buscar"),
        (viagens, "atualizar"),
        (viagens, "excluir"),
        (destinos, "cadastrar"),
        (propostas, "buscar"),
        (propostas, "atualizar"),
        (dias, "buscar"),
        (paradas, "atualizar"),
        (paradas, "excluir"),
    ):
        getattr(servico, metodo).side_effect = RecursoNaoEncontrado()

    with _cliente(
        monkeypatch,
        usuarios=usuarios,
        viagens=viagens,
        destinos=destinos,
        propostas=propostas,
        dias=dias,
        paradas=paradas,
    ) as cliente:
        lista = cliente.get(f"/usuarios/{_OUTRA}/viagens", headers=_cabecalho())
        consulta = cliente.get(f"/viagens/{_VIAGEM}", headers=_cabecalho(_OUTRA))
        perfil = cliente.patch(
            f"/viagens/{_VIAGEM}",
            headers=_cabecalho(_OUTRA),
            json={"local_de_partida": "Curitiba"},
        )
        exclusao = cliente.delete(f"/viagens/{_VIAGEM}", headers=_cabecalho(_OUTRA))
        destino = cliente.post(
            f"/viagens/{_VIAGEM}/destinos",
            headers=_cabecalho(_OUTRA),
            json={"nome_destino": "Lisboa"},
        )
        proposta = cliente.get(
            f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}",
            headers=_cabecalho(_OUTRA),
        )
        versao = cliente.patch(
            f"/viagens/{_OUTRA}/propostas/{_PROPOSTA}",
            headers=_cabecalho(),
            json={"status_exibicao": "aprovado"},
        )
        dia = cliente.get(
            f"/viagens/{_VIAGEM}/propostas/{_OUTRA}/dias/{_DIA}",
            headers=_cabecalho(),
        )
        parada = cliente.patch(
            f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}/dias/{_OUTRA}/paradas/{_PARADA}",
            headers=_cabecalho(),
            json={"nome_da_parada": "Outra"},
        )
        apagar = cliente.delete(
            f"/viagens/{_OUTRA}/propostas/{_PROPOSTA}/dias/{_DIA}/paradas/{_PARADA}",
            headers=_cabecalho(),
        )

    for resposta in (lista, consulta, perfil, exclusao, destino, proposta, versao, dia, parada, apagar):
        assert resposta.status_code == 404
        assert resposta.json() == _ausente()
        assert "senha_protegida" not in resposta.text
    assert viagens.listar.await_args.args[:2] == (_CONTA, _OUTRA)
    assert viagens.buscar.await_args.args == (_OUTRA, _VIAGEM)
    assert viagens.atualizar.await_args.args[:2] == (_OUTRA, _VIAGEM)
    assert viagens.excluir.await_args.args == (_OUTRA, _VIAGEM)
    assert destinos.cadastrar.await_args.args[:2] == (_OUTRA, _VIAGEM)
    assert propostas.buscar.await_args.args == (_OUTRA, _VIAGEM, _PROPOSTA)
    assert propostas.atualizar.await_args.args[:3] == (_CONTA, _OUTRA, _PROPOSTA)
    assert dias.buscar.await_args.args == (_CONTA, _VIAGEM, _OUTRA, _DIA)
    assert paradas.atualizar.await_args.args[:5] == (_CONTA, _VIAGEM, _PROPOSTA, _OUTRA, _PARADA)
    assert paradas.excluir.await_args.args == (_CONTA, _OUTRA, _PROPOSTA, _DIA, _PARADA)


def test_pedido_sem_token_valido_responde_401_sem_abrir_o_planejamento(monkeypatch):
    usuarios = _usuarios()
    viagens = AsyncMock(spec=ViagemServico)
    agora = datetime.now(timezone.utc)
    expirado = criar_token_de_acesso(_CONTA, _configuracao(), agora=agora - timedelta(minutes=31))
    invalido = jwt.encode(
        {"sub": "conta", "iat": agora, "exp": agora + timedelta(minutes=30)},
        _SEGREDO,
        algorithm="HS256",
    )

    with _cliente(monkeypatch, usuarios=usuarios, viagens=viagens) as cliente:
        for metodo, caminho, corpo in _pedidos_protegidos():
            ausente = cliente.request(metodo, caminho, json=corpo)
            ruim = cliente.request(
                metodo,
                caminho,
                json=corpo,
                headers={"Authorization": f"Bearer {invalido}"},
            )
            vencido = cliente.request(
                metodo,
                caminho,
                json=corpo,
                headers={"Authorization": f"Bearer {expirado}"},
            )
            for resposta in (ausente, ruim, vencido):
                assert resposta.status_code == 401, f"{metodo} {caminho}"
                assert resposta.json() == _recusa()
                assert resposta.headers["www-authenticate"] == "Bearer"
                assert _SEGREDO not in resposta.text

    usuarios.buscar_autenticado.assert_not_called()
    viagens.cadastrar.assert_not_called()
    viagens.listar.assert_not_called()


def test_corpo_nao_escolhe_o_dono_nem_o_elo_da_cadeia(monkeypatch):
    usuarios = _usuarios()
    viagens = AsyncMock(spec=ViagemServico)
    destinos = AsyncMock(spec=DestinoServico)
    propostas = AsyncMock(spec=PropostaServico)
    dias = AsyncMock(spec=DiaRoteiroServico)
    paradas = AsyncMock(spec=ParadaServico)

    with _cliente(
        monkeypatch,
        usuarios=usuarios,
        viagens=viagens,
        destinos=destinos,
        propostas=propostas,
        dias=dias,
        paradas=paradas,
    ) as cliente:
        dono = cliente.post(
            f"/usuarios/{_CONTA}/viagens",
            headers=_cabecalho(),
            json={**_corpo_da_viagem(), "id_do_usuario": str(_OUTRA)},
        )
        viagem = cliente.post(
            f"/viagens/{_VIAGEM}/destinos",
            headers=_cabecalho(),
            json={"nome_destino": "Paris", "id_da_viagem": str(_OUTRA)},
        )
        marca = cliente.patch(
            f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}",
            headers=_cabecalho(),
            json={"atual": True, "numero_da_proposta": 9},
        )
        proposta = cliente.post(
            f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}/dias",
            headers=_cabecalho(),
            json={"numero_do_dia": 1, "data_dia": "2026-12-01", "id_proposta": str(_OUTRA)},
        )
        dia = cliente.post(
            f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}/dias/{_DIA}/paradas",
            headers=_cabecalho(),
            json={**_corpo_da_parada(), "id_do_dia": str(_OUTRA)},
        )

    for resposta in (dono, viagem, marca, proposta, dia):
        assert resposta.status_code == 422
        assert resposta.json()["codigo"] == "dados_invalidos"
        assert str(_OUTRA) not in resposta.text
    viagens.cadastrar.assert_not_called()
    destinos.cadastrar.assert_not_called()
    propostas.atualizar.assert_not_called()
    dias.cadastrar.assert_not_called()
    paradas.cadastrar.assert_not_called()
