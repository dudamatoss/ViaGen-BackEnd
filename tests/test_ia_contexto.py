import asyncio
import json
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

from app.erros import RecursoNaoEncontrado
from app.servicos.contexto_da_viagem import (
    DESLOCAMENTO_FORA_DAS_PARADAS,
    DESTINOS_AUSENTES,
    DIAS_AUSENTES,
    HORARIO_INVERTIDO,
    LUGAR_DA_PARADA_AUSENTE,
    LUGAR_DE_PARTIDA_AUSENTE,
    LUGAR_DO_DESTINO_AUSENTE,
    PARADAS_AUSENTES,
    PREFERENCIAS_AUSENTES,
    PROPOSTA_VIGENTE_AUSENTE,
    ContextoDaViagem,
    ContextoServico,
    Recorte,
    organizar_contexto,
)
from app.modelos.aviso_roteiro import AvisoRoteiro
from app.modelos.destino import Destino
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.ponto_destino import PontoDestino
from app.modelos.preferencia import Preferencia
from app.modelos.proposta import Proposta
from app.modelos.trajeto import Trajeto
from app.modelos.viagem import Viagem
from app.persistencia import Base, registrar_modelos
from app.repositorios.lugar import LugarRepository
from app.repositorios.ponto_destino import PontoDestinoRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.trajeto import TrajetoRepository

registrar_modelos()

_AGORA = datetime(2026, 11, 4, tzinfo=timezone.utc)
_CONTA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_OUTRA = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")


def _viagem(**alteracoes) -> Viagem:
    dados = {
        "id": uuid.uuid4(),
        "id_do_usuario": _CONTA,
        "local_de_partida": "São Paulo",
        "quantidade_de_dias": 5,
        "quantidade_de_viajantes": 2,
        "data_de_inicio": date(2026, 12, 1),
        "faixa_de_orcamento": "ate_3000",
        "moeda": "BRL",
        "atracoes": "museus",
        "observacoes": "sem escada",
        "resumo_do_roteiro": "cidade e praia",
        "data_criacao": _AGORA,
        "data_atualizacao": _AGORA,
    }
    dados.update(alteracoes)
    return Viagem(**dados)


def _preferencia(**alteracoes) -> Preferencia:
    dados = {
        "id_do_usuario": _CONTA,
        "estilo_de_viagem": "cultural",
        "tipo_de_acomodacao": "pousada",
        "interesses": "museus",
        "destinos_que_quer_evitar": "aeroportos grandes",
        "data_atualizacao": _AGORA,
    }
    dados.update(alteracoes)
    return Preferencia(**dados)


def _lugar(**alteracoes) -> Lugar:
    dados = {
        "id": uuid.uuid4(),
        "id_google": f"google-{uuid.uuid4()}",
        "nome_do_lugar": "Pinacoteca",
        "endereco_completo": "Praça da Luz",
        "cidade": "São Paulo",
        "pais": "Brasil",
        "sigla_do_pais": "BR",
        "latitude": Decimal("-23.534443"),
        "longitude": Decimal("-46.633308"),
        "tipo_busca": "busca_de_texto_no_google",
        "data_consulta": _AGORA,
    }
    dados.update(alteracoes)
    return Lugar(**dados)


def _destino(viagem: Viagem, **alteracoes) -> Destino:
    dados = {
        "id": uuid.uuid4(),
        "id_da_viagem": viagem.id,
        "ordem_do_destino": 1,
        "nome_destino": "São Paulo",
    }
    dados.update(alteracoes)
    return Destino(**dados)


def _proposta(viagem: Viagem, **alteracoes) -> Proposta:
    dados = {
        "id": uuid.uuid4(),
        "id_da_viagem": viagem.id,
        "numero_da_proposta": 2,
        "status_exibicao": "aprovado",
        "atual": True,
        "data_inicio": date(2026, 12, 1),
        "quantidade_de_dias": 2,
        "data_criacao": _AGORA,
    }
    dados.update(alteracoes)
    return Proposta(**dados)


def _dia(proposta: Proposta, **alteracoes) -> DiaRoteiro:
    dados = {
        "id": uuid.uuid4(),
        "id_proposta": proposta.id,
        "numero_do_dia": 1,
        "data_dia": date(2026, 12, 1),
        "titulo_do_dia": "Centro",
    }
    dados.update(alteracoes)
    return DiaRoteiro(**dados)


def _parada(dia: DiaRoteiro, **alteracoes) -> Parada:
    dados = {
        "id": uuid.uuid4(),
        "id_do_dia": dia.id,
        "ordem_no_dia": 1,
        "nome_da_parada": "Pinacoteca",
        "cidade": "São Paulo",
        "pais": "Brasil",
        "hora_de_inicio": time(10, 0),
        "hora_de_fim": time(11, 30),
        "horario_visita": "ainda_nao_verificado",
        "comentario": "ingresso antecipado",
    }
    dados.update(alteracoes)
    return Parada(**dados)


def _trajeto(saida: Parada, chegada: Parada, **alteracoes) -> Trajeto:
    dados = {
        "id": uuid.uuid4(),
        "id_saida": saida.id,
        "id_chegada": chegada.id,
        "transporte": "a_pe",
        "distancia_em_metros": 800,
        "tempo_em_segundos": 600,
        "servico": "rotas_do_google",
    }
    dados.update(alteracoes)
    return Trajeto(**dados)


def _aviso(proposta: Proposta, **alteracoes) -> AvisoRoteiro:
    dados = {
        "id": uuid.uuid4(),
        "id_proposta": proposta.id,
        "conferencia": "horario",
        "decisao": "mostrar_com_aviso",
        "problema": "janela curta",
        "mensagem": "O horário ainda não foi conferido.",
        "data_criacao": _AGORA,
    }
    dados.update(alteracoes)
    return AvisoRoteiro(**dados)


def _servico() -> ContextoServico:
    servico = ContextoServico(AsyncMock())
    for nome in (
        "_viagens",
        "_preferencias",
        "_destinos",
        "_pontos",
        "_propostas",
        "_dias",
        "_paradas",
        "_lugares",
        "_trajetos",
        "_avisos",
    ):
        repositorio = AsyncMock()
        repositorio.LIMITE_MAXIMO = 100
        setattr(servico, nome, repositorio)
    servico._viagens.buscar_do_usuario.return_value = None
    servico._preferencias.buscar_por_usuario.return_value = None
    servico._destinos.listar.return_value = []
    servico._pontos.listar_dos_destinos.return_value = []
    servico._lugares.buscar_por_ids_google.return_value = []
    servico._propostas.buscar_atual.return_value = None
    servico._dias.listar.return_value = []
    servico._paradas.listar_dos_dias.return_value = []
    servico._lugares.buscar_por_ids.return_value = []
    servico._trajetos.listar_por_saidas.return_value = []
    servico._avisos.listar.return_value = []
    return servico


def _tem_orm(valor) -> bool:
    if isinstance(valor, Base):
        return True
    if isinstance(valor, list):
        return any(_tem_orm(item) for item in valor)
    if isinstance(valor, ContextoDaViagem) or hasattr(valor, "__dict__") and valor.__class__.__module__.startswith(
        "app.ia"
    ):
        return any(_tem_orm(item) for item in vars(valor).values())
    return False


def test_contexto_completo_reune_perfil_roteiro_e_lugares():
    servico = _servico()
    viagem = _viagem(id_lugar_partida=uuid.uuid4())
    partida = _lugar(id=viagem.id_lugar_partida, nome_do_lugar="Congonhas")
    destino_lugar = _lugar(nome_do_lugar="São Paulo", cidade="São Paulo", pais="Brasil")
    primeiro = _destino(viagem, ordem_do_destino=1, nome_destino="São Paulo", id_lugar=destino_lugar.id)
    segundo = _destino(viagem, ordem_do_destino=2, nome_destino="Santos")
    proposta = _proposta(viagem)
    dia = _dia(proposta)
    lugar_parada = _lugar(nome_do_lugar="Pinacoteca")
    outra = _parada(dia, ordem_no_dia=2, nome_da_parada="Mercado", hora_de_inicio=time(12, 0), hora_de_fim=time(13, 0))
    primeira = _parada(dia, ordem_no_dia=1, id_lugar=lugar_parada.id)
    trajeto = _trajeto(primeira, outra)
    aviso = _aviso(proposta, id_parada=primeira.id)
    servico._viagens.buscar_do_usuario.return_value = viagem
    servico._preferencias.buscar_por_usuario.return_value = _preferencia()
    servico._destinos.listar.return_value = [segundo, primeiro]
    servico._propostas.buscar_atual.return_value = proposta
    servico._dias.listar.return_value = [dia]
    servico._paradas.listar_dos_dias.return_value = [outra, primeira]
    servico._lugares.buscar_por_ids.return_value = [partida, destino_lugar, lugar_parada]
    servico._trajetos.listar_por_saidas.return_value = [trajeto]
    servico._avisos.listar.return_value = [aviso]

    contexto = asyncio.run(servico.montar(_CONTA, viagem.id))

    assert contexto.preferencias.estilo_de_viagem == "cultural"
    assert contexto.preferencias.tipo_de_acomodacao == "pousada"
    assert contexto.preferencias.interesses == "museus"
    assert contexto.preferencias.destinos_que_quer_evitar == "aeroportos grandes"
    assert contexto.viagem.local_de_partida == "São Paulo"
    assert contexto.viagem.data_de_inicio == date(2026, 12, 1)
    assert contexto.viagem.data_de_termino == date(2026, 12, 5)
    assert contexto.viagem.faixa_de_orcamento == "ate_3000"
    assert contexto.viagem.moeda == "BRL"
    assert contexto.viagem.lugar_de_partida.nome_do_lugar == "Congonhas"
    assert [destino.nome_destino for destino in contexto.destinos] == ["São Paulo", "Santos"]
    assert contexto.destinos[0].lugar.pais == "Brasil"
    assert contexto.destinos[1].lugar is None
    assert contexto.proposta.status_exibicao == "aprovado"
    assert contexto.proposta.atual is True
    assert contexto.proposta.data_de_termino == date(2026, 12, 2)
    assert contexto.proposta.dias[0].titulo_do_dia == "Centro"
    assert [parada.nome_da_parada for parada in contexto.proposta.dias[0].paradas] == [
        "Pinacoteca",
        "Mercado",
    ]
    assert contexto.proposta.dias[0].paradas[0].lugar.nome_do_lugar == "Pinacoteca"
    assert contexto.proposta.dias[0].paradas[0].duracao_em_minutos == 90
    assert contexto.proposta.dias[0].paradas[0].deslocamento.transporte == "a_pe"
    assert contexto.proposta.dias[0].paradas[0].deslocamento.distancia_em_metros == 800
    assert contexto.proposta.avisos[0].mensagem == "O horário ainda não foi conferido."
    assert LUGAR_DO_DESTINO_AUSENTE in {item.codigo for item in contexto.ausencias}
    servico._preferencias.buscar_por_usuario.assert_awaited_once_with(_CONTA)
    servico._paradas.listar_dos_dias.assert_awaited_once_with([dia.id])
    servico._sessao.commit.assert_not_called()


def test_sem_preferencias_e_sem_proposta_nao_le_o_roteiro():
    servico = _servico()
    viagem = _viagem()
    servico._viagens.buscar_do_usuario.return_value = viagem

    contexto = asyncio.run(servico.montar(_CONTA, viagem.id))

    assert contexto.preferencias is None
    assert contexto.proposta is None
    assert contexto.destinos == []
    assert [item.codigo for item in contexto.ausencias] == [
        PREFERENCIAS_AUSENTES,
        LUGAR_DE_PARTIDA_AUSENTE,
        DESTINOS_AUSENTES,
        PROPOSTA_VIGENTE_AUSENTE,
    ]
    servico._dias.listar.assert_not_called()
    servico._paradas.listar_dos_dias.assert_not_called()
    servico._avisos.listar.assert_not_called()


def test_proposta_sem_dias_e_dia_sem_parada_e_parada_sem_lugar():
    servico = _servico()
    viagem = _viagem(atracoes=None, observacoes=None, resumo_do_roteiro=None)
    proposta = _proposta(viagem)
    dia = _dia(proposta, titulo_do_dia=None)
    dia_vazio = _dia(proposta, numero_do_dia=2, data_dia=date(2026, 12, 2), titulo_do_dia=None)
    parada = _parada(
        dia,
        id_lugar=None,
        hora_de_inicio=time(18, 0),
        hora_de_fim=time(10, 0),
        comentario=None,
    )
    servico._viagens.buscar_do_usuario.return_value = viagem
    servico._propostas.buscar_atual.return_value = proposta
    servico._dias.listar.side_effect = [[], [dia]]

    vazio = asyncio.run(servico.montar(_CONTA, viagem.id))

    servico._dias.listar.side_effect = None
    servico._dias.listar.return_value = [dia, dia_vazio]
    servico._paradas.listar_dos_dias.return_value = [parada]
    incompleto = asyncio.run(servico.montar(_CONTA, viagem.id))

    assert DIAS_AUSENTES in {item.codigo for item in vazio.ausencias}
    assert vazio.proposta.dias == []
    assert incompleto.viagem.atracoes is None
    assert incompleto.proposta.dias[0].paradas[0].lugar is None
    assert incompleto.proposta.dias[0].paradas[0].duracao_em_minutos is None
    assert any(
        item.codigo == PARADAS_AUSENTES and item.id_referencia == dia_vazio.id
        for item in incompleto.ausencias
    )
    assert LUGAR_DA_PARADA_AUSENTE in {item.codigo for item in incompleto.ausencias}
    assert HORARIO_INVERTIDO in {item.codigo for item in incompleto.ausencias}


def test_outra_conta_nao_le_preferencia_nem_destino():
    servico = _servico()
    viagem = _viagem()

    try:
        asyncio.run(servico.montar(_OUTRA, viagem.id))
    except RecursoNaoEncontrado:
        pass
    else:
        raise AssertionError("viagem de outra conta")

    servico._viagens.buscar_do_usuario.assert_awaited_once_with(viagem.id, _OUTRA)
    servico._preferencias.buscar_por_usuario.assert_not_called()
    servico._destinos.listar.assert_not_called()
    servico._propostas.buscar_atual.assert_not_called()


def test_viagem_com_dono_diferente_do_solicitante_para_antes_do_perfil():
    servico = _servico()
    servico._viagens.buscar_do_usuario.return_value = _viagem(id_do_usuario=_OUTRA)

    try:
        asyncio.run(servico.montar(_CONTA, uuid.uuid4()))
    except RecursoNaoEncontrado:
        pass
    else:
        raise AssertionError("dono divergente")

    servico._preferencias.buscar_por_usuario.assert_not_called()


def test_pagina_destinos_e_ignora_destino_de_outra_viagem():
    servico = _servico()
    viagem = _viagem()
    primeiro = _destino(viagem, ordem_do_destino=1, nome_destino="São Paulo")
    segundo = _destino(viagem, ordem_do_destino=2, nome_destino="Santos")
    alheio = _destino(viagem, id_da_viagem=uuid.uuid4(), nome_destino="Lisboa")
    servico._viagens.buscar_do_usuario.return_value = viagem
    servico._destinos.LIMITE_MAXIMO = 1

    async def paginas(_identificador, *, limite, deslocamento):
        linhas = [primeiro, alheio, segundo]
        return linhas[deslocamento : deslocamento + limite]

    servico._destinos.listar.side_effect = paginas

    contexto = asyncio.run(servico.montar(_CONTA, viagem.id))

    assert [destino.nome_destino for destino in contexto.destinos] == ["São Paulo", "Santos"]
    assert servico._destinos.listar.await_count == 4


def test_organizar_descarta_aviso_e_dia_de_outra_proposta():
    viagem = _viagem()
    proposta = _proposta(viagem)
    dia = _dia(proposta)
    parada = _parada(dia, hora_de_inicio=None, hora_de_fim=None)
    outro_dia = _dia(_proposta(viagem), titulo_do_dia="Alheio")
    outra_parada = _parada(outro_dia, nome_da_parada="Fora")
    fora = _trajeto(parada, outra_parada)
    aviso_valido = _aviso(proposta)
    aviso_alheio = _aviso(proposta, id_parada=outra_parada.id, mensagem="não mostrar")
    contexto = organizar_contexto(
        Recorte(
            viagem=viagem,
            preferencia=_preferencia(id_do_usuario=_OUTRA),
            destinos=[],
            proposta=proposta,
            dias=[dia, outro_dia],
            paradas=[parada, outra_parada],
            lugares=[],
            trajetos=[fora],
            avisos=[aviso_valido, aviso_alheio],
        )
    )

    assert contexto.preferencias is None
    assert contexto.proposta.dias[0].titulo_do_dia == "Centro"
    assert contexto.proposta.dias[0].paradas[0].deslocamento is None
    assert [aviso.mensagem for aviso in contexto.proposta.avisos] == [
        "O horário ainda não foi conferido."
    ]
    assert DESLOCAMENTO_FORA_DAS_PARADAS in {item.codigo for item in contexto.ausencias}
    texto = json.dumps(contexto.para_json())
    assert "Fora" not in texto
    assert "não mostrar" not in texto
    assert "google-" not in texto
    assert str(_OUTRA) not in texto


def test_rascunho_nao_e_proposta_vigente():
    viagem = _viagem()
    contexto = organizar_contexto(
        Recorte(
            viagem=viagem,
            preferencia=None,
            destinos=[],
            proposta=_proposta(viagem, atual=False, status_exibicao="rascunho"),
            dias=[_dia(_proposta(viagem))],
            paradas=[],
            lugares=[],
            trajetos=[],
            avisos=[],
        )
    )

    assert contexto.proposta is None
    assert PROPOSTA_VIGENTE_AUSENTE in {item.codigo for item in contexto.ausencias}


def test_conversa_inclui_o_rascunho_gerado():
    viagem = _viagem()
    proposta = _proposta(viagem, atual=False, status_exibicao="rascunho")
    dia = _dia(proposta, numero_do_dia=2, titulo_do_dia="Segundo")
    parada = _parada(dia, nome_da_parada="Pão de Açúcar")
    contexto = organizar_contexto(
        Recorte(
            viagem=viagem,
            preferencia=None,
            destinos=[],
            proposta=proposta,
            dias=[dia],
            paradas=[parada],
            lugares=[],
            trajetos=[],
            avisos=[],
        ),
        incluir_rascunho=True,
    )

    assert contexto.proposta is not None
    assert contexto.proposta.atual is False
    assert contexto.proposta.status_exibicao == "rascunho"
    assert contexto.proposta.dias[0].numero_do_dia == 2
    assert contexto.proposta.dias[0].paradas[0].nome_da_parada == "Pão de Açúcar"
    assert PROPOSTA_VIGENTE_AUSENTE not in {item.codigo for item in contexto.ausencias}


def test_bloqueio_continua_fora_mesmo_na_conversa():
    viagem = _viagem()
    contexto = organizar_contexto(
        Recorte(
            viagem=viagem,
            preferencia=None,
            destinos=[],
            proposta=_proposta(viagem, atual=False, status_exibicao="bloqueado"),
            dias=[],
            paradas=[],
            lugares=[],
            trajetos=[],
            avisos=[],
        ),
        incluir_rascunho=True,
    )

    assert contexto.proposta is None
    assert PROPOSTA_VIGENTE_AUSENTE in {item.codigo for item in contexto.ausencias}


def test_retorno_nao_carrega_objeto_do_orm():
    viagem = _viagem()
    contexto = organizar_contexto(
        Recorte(
            viagem=viagem,
            preferencia=_preferencia(),
            destinos=[_destino(viagem)],
            proposta=None,
            dias=[],
            paradas=[],
            lugares=[],
            trajetos=[],
            avisos=[],
        )
    )

    assert isinstance(contexto, ContextoDaViagem)
    assert _tem_orm(contexto) is False
    texto = json.dumps(contexto.para_json())
    assert "id_do_usuario" not in texto
    assert "id_google" not in texto
    assert "link_da_imagem_de_capa" not in texto


def test_listas_vazias_nao_consultam_o_banco():
    sessao = AsyncMock()

    async def vazio():
        assert await ParadaRepository(sessao).listar_dos_dias([]) == []
        assert await LugarRepository(sessao).buscar_por_ids([]) == []
        assert await LugarRepository(sessao).buscar_por_ids_google([]) == []
        assert await PontoDestinoRepository(sessao).listar_dos_destinos([]) == []
        assert await TrajetoRepository(sessao).listar_por_saidas([]) == []

    asyncio.run(vazio())
    sessao.execute.assert_not_called()


def test_questionario_entra_no_contexto_sem_locomocao_nem_pedagio():
    servico = _servico()
    viagem = _viagem(
        quantidade_de_dias=7,
        quantidade_de_viajantes=1,
        faixa_de_orcamento="personalizado",
        orcamento_por_pessoa=Decimal("350.00"),
        local_de_partida="Niterói",
    )
    destino = _destino(
        viagem,
        nome_destino="Rio de Janeiro",
        pais="Brasil",
        sigla_do_pais="BR",
        cidade="Rio de Janeiro",
        id_google_cidade="ChIJrio",
        quantidade_de_dias=7,
    )
    cristo = PontoDestino(
        id=uuid.uuid4(),
        id_do_destino=destino.id,
        ordem=1,
        nome="Cristo Redentor",
        id_google="ChIJcristo",
        cidade="Rio de Janeiro",
        pais="Brasil",
    )
    pao = PontoDestino(
        id=uuid.uuid4(),
        id_do_destino=destino.id,
        ordem=2,
        nome="Pão de Açúcar",
        id_google="ChIJpao",
        cidade="Rio de Janeiro",
        pais="Brasil",
    )
    catalogo = _lugar(
        nome_do_lugar="Cristo Redentor",
        cidade="Rio de Janeiro",
        pais="Brasil",
        id_google="ChIJcristo",
        latitude=Decimal("-22.9519"),
        longitude=Decimal("-43.2105"),
    )
    servico._viagens.buscar_do_usuario.return_value = viagem
    servico._destinos.listar.return_value = [destino]
    servico._pontos.listar_dos_destinos.return_value = [pao, cristo]
    servico._lugares.buscar_por_ids_google.return_value = [catalogo]

    contexto = asyncio.run(servico.montar(_CONTA, viagem.id))

    # Tarefa 9: o contexto da IA não traz mais meio de locomoção nem pedágio.
    assert "meio_de_locomocao" not in contexto.viagem.model_dump()
    assert contexto.viagem.orcamento_por_pessoa == Decimal("350.00")
    assert contexto.viagem.quantidade_de_viajantes == 1
    assert "evitar_pedagios" not in contexto.viagem.model_dump()
    rio = contexto.destinos[0]
    assert rio.pais == "Brasil"
    assert rio.sigla_do_pais == "BR"
    assert rio.cidade == "Rio de Janeiro"
    assert rio.place_id_da_cidade == "ChIJrio"
    assert rio.quantidade_de_dias == 7
    assert [ponto.nome for ponto in rio.pontos] == ["Cristo Redentor", "Pão de Açúcar"]
    assert [ponto.place_id for ponto in rio.pontos] == ["ChIJcristo", "ChIJpao"]
    assert rio.pontos[0].lugar.latitude == Decimal("-22.9519")
    assert rio.pontos[1].lugar is None
    servico._pontos.listar_dos_destinos.assert_awaited_once()
    servico._sessao.commit.assert_not_called()
