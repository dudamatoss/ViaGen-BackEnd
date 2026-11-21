"""Tarefa 11 / B2: disponibilidade das ações de deslocamento (sem rede, sem banco, sem Google)."""

import asyncio
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.erros import AcaoIndisponivel, CoordenadasAusentes
from app.esquemas.deslocamento import PedidoDoDia
from app.main import criar_aplicacao
from app.mapas.deslocamento import Ponto
from app.mapas.matriz import Matriz
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.persistencia import registrar_modelos
from app.rotas.planejamento import obter_servico_de_deslocamento, obter_servico_de_otimizacao
from app.servicos.deslocamento import DeslocamentoServico
from app.servicos.disponibilidade_de_deslocamento import (
    avaliar_dia,
    esquecer_falhas,
    registrar_falha_de_identificacao,
)
from app.servicos.otimizacao import OtimizacaoServico
from app.servicos.usuario import obter_servico_de_usuario
from app.tokens import criar_token_de_acesso
from tests.test_deslocamento import _usuarios

registrar_modelos()

_DIA = uuid.uuid4()
_VIAGEM = uuid.uuid4()
_PROPOSTA = uuid.uuid4()
_CONTA = uuid.UUID("11111111-2222-3333-4444-555555555555")
_INSTANTE = datetime(2026, 11, 6, 22, 0, tzinfo=timezone.utc)


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
        viagen_jwt_segredo="d" * 32,
        google_maps_api_key="cole-aqui-a-chave-privada",
    )


@pytest.fixture(autouse=True)
def _sem_falhas():
    esquecer_falhas()
    yield
    esquecer_falhas()


def _lugar(identificador, lat="38.7", lng="-9.1") -> Lugar:
    return Lugar(
        id=identificador,
        id_google=f"g-{identificador.hex[:8]}",
        nome_do_lugar="L",
        tipo_busca="busca_de_texto_no_google",
        latitude=None if lat is None else Decimal(lat),
        longitude=None if lng is None else Decimal(lng),
        data_consulta=_INSTANTE,
    )


def _parada(ordem, tipo="atracao", lugar=None, nome=None, inicio=None, fim=None) -> Parada:
    return Parada(
        id=uuid.uuid4(),
        id_do_dia=_DIA,
        ordem_no_dia=ordem,
        id_lugar=lugar,
        nome_da_parada=nome or f"Parada {ordem}",
        cidade="Lisboa",
        pais="Portugal",
        tipo_da_parada=tipo,
        hora_de_inicio=inicio,
        hora_de_fim=fim,
    )


def _com_lugar(ordem, tipo="atracao", **kw):
    lugar = uuid.uuid4()
    return _parada(ordem, tipo, lugar, **kw), _lugar(lugar, str(38 + ordem / 100), str(-9 - ordem / 100))


def _avaliar(paradas, lugares=()):
    return avaliar_dia(_DIA, 1, paradas, {lugar.id: lugar for lugar in lugares})


def test_tudo_localizado_libera_as_duas_acoes_sem_parcial():
    (a, la), (b, lb), (c, lc) = _com_lugar(1), _com_lugar(2), _com_lugar(3)
    d = _avaliar([a, b, c], [la, lb, lc]).disponibilidade
    assert d.pode_calcular and d.pode_propor and not d.parcial
    assert d.trechos_possiveis == 2 and d.segmentos_otimizaveis == 1
    assert d.motivo is None and d.paradas_sem_localizacao == [] and d.paradas_a_identificar == []


def test_chegada_livre_e_deslocamento_nao_bloqueiam_e_nao_sao_pontos():
    (a, la), (b, lb) = _com_lugar(1), _com_lugar(2)
    chegada = _parada(3, "chegada", nome="Chegada")
    livre = _parada(4, "livre", nome="Tempo livre")
    d = _avaliar([a, b, chegada, livre], [la, lb]).disponibilidade
    assert d.pode_calcular and d.pode_propor
    assert d.paradas_sem_localizacao == [] and d.paradas_a_identificar == []
    assert not d.parcial


def test_chegada_com_lugar_herdado_e_transparente_e_nao_vira_ponto():
    (a, la), (b, lb) = _com_lugar(1), _com_lugar(3)
    herdada, lh = _com_lugar(2, "chegada", nome="Chegada")
    d = _avaliar([a, herdada, b], [la, lh, lb]).disponibilidade
    # M06: a chegada não quebra o trecho: mede-se de a para b, ignorando-a
    assert d.pode_calcular is True and d.trechos_possiveis == 1
    assert d.pode_propor is True and d.segmentos_otimizaveis == 1
    assert d.motivo is None


def test_dia_do_achado_m06_tem_botoes_ou_motivo():
    # chegada / atração / livre / atração / deslocamento / atração (atrações com lugar)
    c = _parada(1, "chegada", nome="Chegada")
    a, la = _com_lugar(2)
    livre = _parada(3, "livre", nome="Livre")
    b, lb = _com_lugar(4)
    desloc = _parada(5, "deslocamento", nome="Deslocamento")
    e, le = _com_lugar(6)
    d = _avaliar([c, a, livre, b, desloc, e], [la, lb, le]).disponibilidade
    assert d.pode_calcular and d.pode_propor and d.trechos_possiveis == 2 and d.segmentos_otimizaveis == 1


def test_acao_indisponivel_sempre_traz_motivo_legivel():
    casos = [
        [_parada(1, "chegada", nome="Chegada"), _parada(2, "livre", nome="Livre")],
        [_parada(1)],
        [_parada(1, "chegada", nome="Chegada"), _com_lugar(2)[0], _parada(3, "livre", nome="Livre")],
    ]
    for paradas in casos:
        d = _avaliar(paradas).disponibilidade
        assert not (d.pode_calcular and d.pode_propor)
        assert d.motivo, (d.codigo_calcular, d.codigo_propor)


def test_parada_a_identificar_conta_como_localizavel_e_avisa():
    (a, la) = _com_lugar(1)
    sem_lugar = _parada(2, nome="Museu X")
    d = _avaliar([a, sem_lugar], [la]).disponibilidade
    assert d.pode_calcular and d.pode_propor and d.parcial
    assert [p.nome for p in d.paradas_a_identificar] == ["Museu X"]
    assert d.paradas_sem_localizacao == []
    assert "Museu X" in d.motivo and "localizar" in d.motivo


def test_identificacao_que_ja_falhou_bloqueia_e_lista_o_que_falta():
    (a, la) = _com_lugar(1)
    falhou = _parada(2, nome="Museu X")
    registrar_falha_de_identificacao([falhou.id])
    d = _avaliar([a, falhou], [la]).disponibilidade
    assert d.pode_calcular is False and d.pode_propor is False
    assert d.codigo_calcular == "sem_trecho_localizavel"
    assert [p.nome for p in d.paradas_sem_localizacao] == ["Museu X"]
    assert "Falta confirmar o local de: Museu X" in d.motivo


def test_lugar_sem_coordenada_nao_conta_como_localizado():
    lugar = uuid.uuid4()
    a = _parada(1, lugar=lugar)
    b, lb = _com_lugar(2)
    registrar_falha_de_identificacao([a.id])
    d = _avaliar([a, b], [_lugar(lugar, None, None), lb]).disponibilidade
    assert d.pode_calcular is False


def test_parada_antiga_sem_tipo_funciona_como_hoje():
    # sem tipo e nome de lugar: exige local (a identificar); atividade genérica por nome: não exige
    com_nome = _parada(1, tipo=None, nome="Torre de Belém")
    generica = _parada(2, tipo=None, nome="Almoço")
    outra, lo = _com_lugar(3, tipo=None)
    d = _avaliar([com_nome, generica, outra], [lo]).disponibilidade
    assert [p.nome for p in d.paradas_a_identificar] == ["Torre de Belém"]
    assert d.paradas_sem_localizacao == []


def test_limites_e_horarios():
    d = _avaliar([_parada(1)]).disponibilidade
    assert d.codigo_calcular == "dia_com_menos_de_duas_paradas" and d.codigo_propor == "dia_com_menos_de_duas_paradas"
    (a, la), (b, lb) = _com_lugar(1, inicio=time(9), fim=time(11)), _com_lugar(2, inicio=time(10), fim=time(12))
    d = _avaliar([a, b], [la, lb]).disponibilidade
    assert d.pode_calcular is True
    assert d.codigo_propor == "horarios_se_cruzam"
    muitas = [_com_lugar(i) for i in range(1, 29)]
    d = _avaliar([p for p, _ in muitas], [l for _, l in muitas]).disponibilidade
    assert d.codigo_calcular == "mais_paradas_que_o_limite"


def test_parada_sem_local_que_ja_falhou_divide_o_dia_em_segmentos():
    (a, la), (b, lb), (c, lc), (e, le) = _com_lugar(1), _com_lugar(2), _com_lugar(4), _com_lugar(5)
    falhou = _parada(3, nome="Museu X")
    registrar_falha_de_identificacao([falhou.id])
    d = _avaliar([a, b, falhou, c, e], [la, lb, lc, le]).disponibilidade
    assert d.segmentos_otimizaveis == 2 and d.trechos_possiveis == 2 and d.parcial


# ---- serviços e POSTs: nenhuma chamada ao Google quando a ação é impossível ----


def _servico(classe):
    servico = classe(AsyncMock())
    for nome in ("_viagens", "_propostas", "_dias", "_paradas", "_lugares", "_destinos", "_pontos_destino", "_preferencias", "_trajetos"):
        setattr(servico, nome, AsyncMock())
    servico._viagens.pertence_ao_usuario.return_value = True
    servico._propostas.pertence_a_viagem.return_value = True

    class _Dia:
        id = _DIA
        numero_do_dia = 2
        data_dia = date(2026, 11, 6)

    servico._dias.buscar_da_proposta.return_value = _Dia()
    servico._lugares.buscar_por_ids.return_value = []
    servico._destinos.listar.return_value = []
    servico._pontos_destino.listar_dos_destinos.return_value = []
    servico._preferencias.buscar_por_usuario.return_value = None
    return servico


async def _proibido(*_a, **_k):
    raise AssertionError("não deve chamar o Google")


def test_post_calcular_recusa_antes_do_google_quando_ja_falhou(monkeypatch):
    servico = _servico(DeslocamentoServico)
    (a, la) = _com_lugar(1)
    falhou = _parada(2, nome="Museu X")
    registrar_falha_de_identificacao([falhou.id])
    servico._paradas.listar.return_value = [a, falhou]
    servico._lugares.buscar_por_ids.return_value = [la]
    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", _proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", _proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", _proibido)
    with pytest.raises(AcaoIndisponivel) as erro:
        asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao()))
    assert isinstance(erro.value, CoordenadasAusentes)
    assert erro.value.motivo == "sem_trecho_localizavel"
    assert erro.value.paradas_sem_localizacao[0]["nome"] == "Museu X"


def test_post_calcular_identifica_no_clique_e_registra_a_falha(monkeypatch):
    servico = _servico(DeslocamentoServico)
    (a, la) = _com_lugar(1)
    nova = _parada(2, nome="Museu X")
    servico._paradas.listar.return_value = [a, nova]
    servico._lugares.buscar_por_ids.return_value = [la]
    buscas = []

    async def sem_resultado(*_a, **_k):
        buscas.append(1)
        return []

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", _proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", sem_resultado)
    with pytest.raises(AcaoIndisponivel):
        asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao()))
    assert buscas  # a identificação do clique foi tentada (D9)
    # depois da falha, o GET passa a bloquear
    d = asyncio.run(servico.disponibilidade_do_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA))
    assert d.pode_calcular is False and [p.nome for p in d.paradas_sem_localizacao] == ["Museu X"]


def test_get_nao_chama_o_google_e_conta_a_identificar(monkeypatch):
    servico = _servico(DeslocamentoServico)
    (a, la) = _com_lugar(1)
    servico._paradas.listar.return_value = [a, _parada(2, nome="Museu X"), _parada(3, "chegada", nome="Chegada")]
    servico._lugares.buscar_por_ids.return_value = [la]
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", _proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", _proibido)
    d = asyncio.run(servico.disponibilidade_do_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA))
    assert d.numero_do_dia == 2 and d.pode_calcular and d.parcial
    assert len(d.paradas_a_identificar) == 1


def test_get_exige_posse():
    servico = _servico(DeslocamentoServico)
    servico._viagens.pertence_ao_usuario.return_value = False
    from app.erros import RecursoNaoEncontrado

    with pytest.raises(RecursoNaoEncontrado):
        asyncio.run(servico.disponibilidade_do_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA))
    with pytest.raises(RecursoNaoEncontrado):
        asyncio.run(servico.disponibilidade_da_proposta(_CONTA, _VIAGEM, _PROPOSTA))
    servico._paradas.listar.assert_not_called()


def test_disponibilidade_da_proposta_um_item_por_dia():
    servico = _servico(DeslocamentoServico)

    class _D:
        def __init__(self, numero):
            self.id = uuid.uuid4()
            self.numero_do_dia = numero

    servico._dias.listar.return_value = [_D(1), _D(2)]
    servico._paradas.listar.return_value = []
    resposta = asyncio.run(servico.disponibilidade_da_proposta(_CONTA, _VIAGEM, _PROPOSTA))
    assert [d.numero_do_dia for d in resposta.dias] == [1, 2]
    assert all(not d.pode_calcular for d in resposta.dias)


def _matriz(n, minutos):
    matriz = Matriz(n)
    for i in range(n):
        for j in range(n):
            if i != j:
                matriz.preencher(i, j, minutos(i, j) * 100, minutos(i, j) * 60)
    return matriz


def test_otimizacao_nao_exige_coordenada_de_chegada_e_ancora_mantem_posicao(monkeypatch):
    servico = _servico(OtimizacaoServico)
    chegada = _parada(1, "chegada", nome="Chegada")
    a, la = _com_lugar(2)
    b, lb = _com_lugar(3)
    c, lc = _com_lugar(4)
    paradas = [chegada, a, b, c]
    servico._paradas.listar.return_value = paradas
    servico._lugares.buscar_por_ids.return_value = [la, lb, lc]
    chamadas = []

    async def matriz(_cfg, pontos, _transporte):
        chamadas.append(len(pontos))
        # a→c é mais perto que a→b: sugere a, c, b
        distancias = {(0, 1): 50, (1, 0): 50, (0, 2): 5, (2, 0): 5, (1, 2): 5, (2, 1): 5}
        return _matriz(3, lambda i, j: distancias.get((i, j), 10))

    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", matriz)
    resposta = asyncio.run(servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao()))
    assert chamadas == [3]  # só as 3 paradas com local entram na matriz
    assert resposta.ordem_sugerida[0].id == chegada.id  # âncora fica no lugar
    # B3/M4: só a chegada ficou fixa; como no GET, isso NÃO torna a resposta parcial nem fala em "só entre as paradas com local"
    assert resposta.parcial is False
    assert [p.id for p in resposta.paradas_fixas] == [chegada.id]
    assert "ficam na posição atual" not in resposta.justificativa


def test_otimizacao_dia_todo_localizado_nao_e_parcial(monkeypatch):
    servico = _servico(OtimizacaoServico)
    pares = [_com_lugar(i) for i in range(1, 4)]
    servico._paradas.listar.return_value = [p for p, _ in pares]
    servico._lugares.buscar_por_ids.return_value = [l for _, l in pares]

    async def matriz(_cfg, pontos, _t):
        return _matriz(len(pontos), lambda i, j: 10)

    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", matriz)
    resposta = asyncio.run(servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao()))
    assert resposta.parcial is False and resposta.paradas_fixas == []


def test_otimizacao_recusa_antes_do_google_quando_ja_falhou(monkeypatch):
    servico = _servico(OtimizacaoServico)
    a, la = _com_lugar(1)
    falhou = _parada(2, nome="Museu X")
    registrar_falha_de_identificacao([falhou.id])
    servico._paradas.listar.return_value = [a, falhou]
    servico._lugares.buscar_por_ids.return_value = [la]
    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", _proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", _proibido)
    with pytest.raises(AcaoIndisponivel) as erro:
        asyncio.run(servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao()))
    assert erro.value.motivo == "sem_segmento_localizavel"


def test_endpoints_get_e_422_acao_indisponivel(monkeypatch):
    async def conexao_proibida(**_p):
        raise AssertionError("sem banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    servico = AsyncMock()
    from app.esquemas.deslocamento import DisponibilidadeDaProposta, DisponibilidadeDoDia

    dia = DisponibilidadeDoDia(id_do_dia=_DIA, numero_do_dia=1, pode_calcular=True, pode_propor=False, codigo_propor="sem_segmento_localizavel")
    servico.disponibilidade_do_dia.return_value = dia
    servico.disponibilidade_da_proposta.return_value = DisponibilidadeDaProposta(dias=[dia])
    servico.calcular_dia.side_effect = AcaoIndisponivel(
        "Para calcular, falta confirmar o local de: Museu X.",
        "sem_trecho_localizavel",
        [{"id": str(uuid.uuid4()), "nome": "Museu X", "ordem_no_dia": 2, "motivo": "sem_local_confirmado"}],
    )
    aplicacao.dependency_overrides[obter_servico_de_deslocamento] = lambda: servico
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: _usuarios()
    base = f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}"
    with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
        assert cliente.get(f"{base}/acoes-de-deslocamento").status_code == 401
        cliente.headers["Authorization"] = f"Bearer {criar_token_de_acesso(_CONTA, _configuracao())}"
        um = cliente.get(f"{base}/dias/{_DIA}/acoes-de-deslocamento")
        todos = cliente.get(f"{base}/acoes-de-deslocamento")
        recusa = cliente.post(f"{base}/dias/{_DIA}/trajetos/calculo", json={})
    assert um.status_code == 200 and um.json()["pode_calcular"] is True and um.json()["codigo_propor"] == "sem_segmento_localizavel"
    assert todos.json()["dias"][0]["numero_do_dia"] == 1
    assert recusa.status_code == 422
    corpo = recusa.json()
    assert corpo["codigo"] == "acao_indisponivel" and corpo["motivo"] == "sem_trecho_localizavel"
    assert corpo["paradas_sem_localizacao"][0]["nome"] == "Museu X"
    assert "cole-aqui" not in recusa.text


# ---------- B3: A5 (erro de serviço não é falha) e D13 (geração, limite, premissa) ----------


def test_A5_cota_esgotada_nao_vira_local_nao_encontrado(monkeypatch):
    from app.mapas.erros import CotaDoGoogleExcedida

    servico = _servico(DeslocamentoServico)
    a, la = _com_lugar(1)
    nova = _parada(2, nome="Museu X")
    outra = _parada(3, nome="Mercado Y")
    servico._paradas.listar.return_value = [a, nova, outra]
    servico._lugares.buscar_por_ids.return_value = [la]

    async def cota(*_a, **_k):
        raise CotaDoGoogleExcedida()

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", _proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", cota)
    # a primeira parada a identificar esgota a cota; a segunda nem é consultada: nenhuma é "falha definitiva"
    with pytest.raises(AcaoIndisponivel) as erro:
        asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao()))
    assert erro.value.motivo == "sem_trecho_localizavel"

    d = asyncio.run(servico.disponibilidade_do_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA))
    assert d.pode_calcular is True  # os botões NÃO somem por oscilação do Google
    assert {p.nome for p in d.paradas_a_identificar} == {"Museu X", "Mercado Y"} and d.paradas_sem_localizacao == []


def test_A5_otimizacao_tambem_nao_registra_erro_de_servico(monkeypatch):
    from app.mapas.erros import CotaDoGoogleExcedida

    servico = _servico(OtimizacaoServico)
    a, la = _com_lugar(1)
    nova = _parada(2, nome="Museu X")
    servico._paradas.listar.return_value = [a, nova]
    servico._lugares.buscar_por_ids.return_value = [la]

    async def cota(*_a, **_k):
        raise CotaDoGoogleExcedida()

    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", _proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", cota)
    with pytest.raises(AcaoIndisponivel):
        asyncio.run(servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao()))
    from app.servicos.disponibilidade_de_deslocamento import identificacao_ja_falhou

    assert identificacao_ja_falhou(nova.id) is False


def test_D13_falha_definitiva_na_geracao_tambem_conta_e_erro_de_servico_nao(monkeypatch):
    from app.mapas.erros import CotaDoGoogleExcedida
    from app.servicos.disponibilidade_de_deslocamento import identificacao_ja_falhou

    servico = _servico(DeslocamentoServico)
    sem_resultado = _parada(1, nome="Museu X")
    por_cota = _parada(2, nome="Mercado Y")

    async def busca(_cfg, pedido, **_k):
        if pedido.texto.startswith("Mercado"):
            raise CotaDoGoogleExcedida()
        return []

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", busca)
    identificacao = servico._identificacao(_configuracao())
    resultado = asyncio.run(identificacao.associar(_VIAGEM, [sem_resultado, por_cota]))

    assert {p.id for p in resultado.nao_confirmadas} == {sem_resultado.id, por_cota.id}
    assert identificacao.nao_consultadas == {por_cota.id}
    assert identificacao_ja_falhou(sem_resultado.id) is True  # resposta válida sem resultado: falha definitiva
    assert identificacao_ja_falhou(por_cota.id) is False  # cota: não


def test_D13_o_registro_em_memoria_tem_limite_de_tamanho(monkeypatch):
    import app.servicos.disponibilidade_de_deslocamento as modulo

    monkeypatch.setattr(modulo, "LIMITE_DE_FALHAS_GUARDADAS", 50)
    ids = [uuid.uuid4() for _ in range(80)]
    modulo.registrar_falha_de_identificacao(ids)
    assert len(modulo._falhas) == 50
    assert modulo.identificacao_ja_falhou(ids[-1]) is True and modulo.identificacao_ja_falhou(ids[0]) is False
    assert "único processo" in modulo.registrar_falha_de_identificacao.__doc__  # premissa registrada (D13)


def test_M4_get_e_post_da_otimizacao_concordam_no_parcial(monkeypatch):
    servico = _servico(OtimizacaoServico)
    chegada = _parada(1, "chegada", nome="Chegada")
    a, la = _com_lugar(2)
    b, lb = _com_lugar(3)
    servico._paradas.listar.return_value = [chegada, a, b]
    servico._lugares.buscar_por_ids.return_value = [la, lb]
    get = avaliar_dia(_DIA, 1, [chegada, a, b], {la.id: la, lb.id: lb}).disponibilidade

    async def matriz(_cfg, pontos, _t):
        return _matriz(len(pontos), lambda i, j: 10)

    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", matriz)
    post = asyncio.run(servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao()))

    assert get.parcial is False and post.parcial is False
