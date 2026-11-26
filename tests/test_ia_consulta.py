"""Consulta geográfica com serviços falsos. Não chama Google nem OpenAI nem grava."""

import asyncio
import uuid

import pytest
from datetime import date, time
from decimal import Decimal

from app.erros import CalculoDeRotaRecusado
from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.ia.consulta import aplicar_consulta
from app.servicos.contexto_da_viagem import (
    ContextoDaViagem,
    DeslocamentoDoContexto,
    DestinoDoContexto,
    DiaDoContexto,
    LugarDoContexto,
    ParadaDoContexto,
    PropostaDoContexto,
    ViagemDoContexto,
)
from app.ia.prompts.saida import ConsultaGeografica
from app.mapas.deslocamento import TrechoMedido
from app.mapas.erros import PrazoDoGoogleMapsEsgotado, RotaDoGoogleNaoEncontrada
from app.mapas.ordem import OrdemEscolhida

_DIA = date(2026, 12, 1)


def _lugar(nome: str, latitude: str | None = "-12.970", longitude: str | None = "-38.510") -> LugarDoContexto:
    return LugarDoContexto(
        id=uuid.uuid4(),
        nome_do_lugar=nome,
        endereco_completo=None,
        cidade="Salvador",
        pais="Brasil",
        sigla_do_pais="BR",
        latitude=None if latitude is None else Decimal(latitude),
        longitude=None if longitude is None else Decimal(longitude),
    )


def _parada(
    ordem: int,
    nome: str,
    lugar: LugarDoContexto | None,
    deslocamento: DeslocamentoDoContexto | None = None,
) -> ParadaDoContexto:
    return ParadaDoContexto(
        id=uuid.uuid4(),
        ordem_no_dia=ordem,
        nome_da_parada=nome,
        cidade="Salvador",
        pais="Brasil",
        hora_de_inicio=None,
        hora_de_fim=None,
        duracao_em_minutos=None,
        horario_visita="ainda_nao_verificado",
        comentario=None,
        lugar=lugar,
        deslocamento=deslocamento,
    )


def _contexto(paradas: list[ParadaDoContexto], dias: int = 1) -> ContextoDaViagem:
    dia = DiaDoContexto(
        id=uuid.uuid4(),
        numero_do_dia=1,
        data_dia=_DIA,
        titulo_do_dia=None,
        paradas=paradas,
    )
    outros = []
    if dias > 1:
        outros.append(
            DiaDoContexto(
                id=uuid.uuid4(),
                numero_do_dia=2,
                data_dia=date(2026, 12, 2),
                titulo_do_dia=None,
                paradas=[],
            )
        )
    return ContextoDaViagem(
        preferencias=None,
        viagem=ViagemDoContexto(
            id=uuid.uuid4(),
            local_de_partida="Salvador",
            lugar_de_partida=None,
            quantidade_de_dias=dias,
            quantidade_de_viajantes=2,
            data_de_inicio=_DIA,
            data_de_termino=_DIA,
            faixa_de_orcamento="nao_definido",
            moeda="BRL",
            atracoes=None,
            observacoes=None,
            resumo_do_roteiro=None,
        ),
        destinos=[
            DestinoDoContexto(
                id=uuid.uuid4(),
                ordem_do_destino=1,
                nome_destino="Salvador",
                lugar=None,
            )
        ],
        proposta=PropostaDoContexto(
            id=uuid.uuid4(),
            numero_da_proposta=1,
            status_exibicao="rascunho",
            atual=False,
            data_inicio=_DIA,
            data_de_termino=_DIA,
            quantidade_de_dias=dias,
            dias=[dia, *outros],
            avisos=[],
        ),
        ausencias=[],
    )


def _rodar(contexto, consulta, **funcoes):
    async def proibido(*_args, **_kwargs):
        raise AssertionError("não deve consultar o google")

    return asyncio.run(
        aplicar_consulta(
            object(),
            contexto,
            consulta,
            pesquisar=funcoes.get("pesquisar", proibido),
            medir=funcoes.get("medir", proibido),
            propor=funcoes.get("propor", proibido),
        )
    )


def test_pesquisa_usa_so_os_lugares_devolvidos_e_limita_o_pedido():
    contexto = _contexto([_parada(1, "Farol", _lugar("Farol"))])
    pedidos = []

    async def pesquisar(_configuracao, pedido):
        pedidos.append(pedido)
        return [
            ResultadoDePesquisa(id_google="places/secreto", nome_do_lugar="Casa Real", endereco_completo="Rua 1"),
            ResultadoDePesquisa(id_google="places/outro", nome_do_lugar="   "),
        ]

    resultado = _rodar(
        contexto,
        ConsultaGeografica(operacao="pesquisar_lugares", texto="restaurante", categoria="restaurante", ordem_no_dia=1),
        pesquisar=pesquisar,
    )

    assert resultado.chamou_google is True
    assert "Casa Real" in resultado.texto
    assert "não foram gravados" in resultado.texto
    assert "places/secreto" not in resultado.texto
    assert "Inventado" not in resultado.texto
    assert pedidos[0].limite == 5
    assert pedidos[0].destino == "Salvador"
    assert pedidos[0].latitude == Decimal("-12.970")
    assert pedidos[0].raio_metros == 2000
    assert len(pedidos) == 1


def test_pesquisa_incompleta_nao_confirma_lugar():
    contexto = _contexto([_parada(1, "Farol", _lugar("Farol"))])

    async def pesquisar(_configuracao, _pedido):
        return [ResultadoDePesquisa(id_google="places/vazio", nome_do_lugar=" ")]

    resultado = _rodar(
        contexto,
        ConsultaGeografica(operacao="pesquisar_lugares", texto="museu"),
        pesquisar=pesquisar,
    )

    assert "não" in resultado.texto.casefold() or "Nenhum" in resultado.texto
    assert "places/vazio" not in resultado.texto


def test_pesquisa_com_falha_nao_inventa_estabelecimento():
    contexto = _contexto([_parada(1, "Farol", _lugar("Farol"))])

    async def pesquisar(_configuracao, _pedido):
        raise PrazoDoGoogleMapsEsgotado()

    resultado = _rodar(
        contexto,
        ConsultaGeografica(operacao="pesquisar_lugares", categoria="ponto_turistico"),
        pesquisar=pesquisar,
    )

    assert resultado.chamou_google is True
    assert "falhou" in resultado.texto
    assert "gravado" in resultado.texto


def test_dia_de_outra_viagem_nao_pesquisa():
    contexto = _contexto([_parada(1, "Farol", _lugar("Farol"))])
    resultado = _rodar(
        contexto,
        ConsultaGeografica(operacao="pesquisar_lugares", texto="restaurante", numero_do_dia=9),
    )

    assert resultado.chamou_google is False
    assert "não pertence" in resultado.texto


def test_deslocamento_guardado_nao_chama_o_google():
    chegada = uuid.uuid4()
    contexto = _contexto(
        [
            _parada(
                1,
                "Farol",
                _lugar("Farol"),
                DeslocamentoDoContexto(
                    id=uuid.uuid4(),
                    id_chegada=chegada,
                    transporte="carro",
                    distancia_em_metros=400,
                    tempo_em_segundos=300,
                ),
            ),
            _parada(2, "Mercado", _lugar("Mercado", "-12.975", "-38.513")),
        ]
    )
    resultado = _rodar(
        contexto,
        ConsultaGeografica(operacao="medir_deslocamento", numero_do_dia=1),
    )

    assert resultado.chamou_google is False
    assert "400 metros" in resultado.texto
    assert "300 segundos" in resultado.texto
    assert "já gravado" in resultado.texto


def test_deslocamento_ausente_mede_sem_gravar():
    contexto = _contexto(
        [
            _parada(1, "Farol", _lugar("Farol")),
            _parada(2, "Mercado", _lugar("Mercado", "-12.975", "-38.513")),
        ]
    )
    chamadas = []

    async def medir(*args, **kwargs):
        chamadas.append((args, kwargs))
        return [TrechoMedido(900, 700, None)]

    resultado = _rodar(
        contexto,
        ConsultaGeografica(operacao="medir_deslocamento", numero_do_dia=1),
        medir=medir,
    )

    assert resultado.chamou_google is True
    assert "900 metros" in resultado.texto
    assert "700 segundos" in resultado.texto
    assert "não gravado" in resultado.texto
    assert kwargs_de(chamadas)["incluir_linha"] is False
    assert len(chamadas) == 1


def test_rota_ausente_nao_inventa_tempo():
    contexto = _contexto(
        [
            _parada(1, "Farol", _lugar("Farol")),
            _parada(2, "Mercado", _lugar("Mercado")),
        ]
    )

    async def medir(*_args, **_kwargs):
        raise RotaDoGoogleNaoEncontrada()

    resultado = _rodar(
        contexto,
        ConsultaGeografica(operacao="medir_deslocamento", numero_do_dia=1),
        medir=medir,
    )

    assert "falhou" in resultado.texto
    assert "0 segundos" not in resultado.texto


def test_sem_coordenada_nao_mede():
    contexto = _contexto(
        [
            _parada(1, "Farol", _lugar("Farol", None, None)),
            _parada(2, "Mercado", _lugar("Mercado")),
        ]
    )
    resultado = _rodar(
        contexto,
        ConsultaGeografica(operacao="medir_deslocamento", numero_do_dia=1),
    )

    assert resultado.chamou_google is False
    assert "coordenadas" in resultado.texto


def test_proposta_de_ordem_nao_grava():
    contexto = _contexto(
        [
            _parada(1, "Farol", _lugar("Farol")),
            _parada(2, "Mercado", _lugar("Mercado", "-12.975", "-38.513")),
            _parada(3, "Igreja", _lugar("Igreja", "-12.980", "-38.520")),
        ]
    )

    async def propor(_configuracao, _pontos, transporte, _atividades):
        assert transporte == "carro"
        return OrdemEscolhida((0, 2, 1), False, 400, 800, 50, 90, "A ordem sugerida reduz o tempo total de deslocamento.")

    resultado = _rodar(
        contexto,
        ConsultaGeografica(operacao="propor_ordem", numero_do_dia=1),
        propor=propor,
    )

    assert resultado.chamou_google is True
    assert "não foi gravada" in resultado.texto
    assert "Farol, Igreja, Mercado" in resultado.texto
    assert "50 segundos" in resultado.texto
    assert "800 metros" in resultado.texto


def test_horarios_que_se_cruzam_nao_pedem_matriz():
    primeira = _parada(1, "Farol", _lugar("Farol"))
    segunda = _parada(2, "Mercado", _lugar("Mercado"))
    primeira.hora_de_inicio = time(9, 0)
    primeira.hora_de_fim = time(12, 0)
    segunda.hora_de_inicio = time(11, 0)
    segunda.hora_de_fim = time(13, 0)
    resultado = _rodar(
        _contexto([primeira, segunda]),
        ConsultaGeografica(operacao="propor_ordem", numero_do_dia=1),
    )

    assert resultado.chamou_google is False
    assert "não cabem" in resultado.texto


def test_contexto_suficiente_nao_consulta_mapa():
    resultado = _rodar(_contexto([]), ConsultaGeografica())

    assert resultado.chamou_google is False


def test_medida_gravada_em_outro_meio_nao_vale_e_o_dia_e_medido_em_carro():
    # Tarefa 9: só o deslocamento gravado em carro é reaproveitado. Trecho antigo em outro meio é
    # medido de novo, em carro.
    chegada = uuid.uuid4()
    contexto = _contexto(
        [
            _parada(
                1,
                "Farol",
                _lugar("Farol"),
                DeslocamentoDoContexto(
                    id=uuid.uuid4(),
                    id_chegada=chegada,
                    transporte="caminhada",
                    distancia_em_metros=400,
                    tempo_em_segundos=300,
                ),
            ),
            _parada(2, "Mercado", _lugar("Mercado", "-12.975", "-38.513")),
        ]
    )
    chamadas = []

    async def medir(*args, **kwargs):
        chamadas.append(args)
        return [TrechoMedido(900, 700, None)]

    resultado = _rodar(
        contexto,
        ConsultaGeografica(operacao="medir_deslocamento", numero_do_dia=1),
        medir=medir,
    )

    assert resultado.chamou_google is True
    assert "de carro" in resultado.texto
    assert chamadas[0][4] == "carro"


def test_o_modelo_nao_escolhe_o_meio():
    # O campo transporte saiu da consulta: o contrato não aceita mais outro meio.
    with pytest.raises(Exception):
        ConsultaGeografica.model_validate(
            {"operacao": "medir_deslocamento", "numero_do_dia": 1, "transporte": "caminhada"}
        )
    assert "transporte" not in ConsultaGeografica.model_fields


def test_falha_da_proposta_nao_grava_ordem():
    contexto = _contexto(
        [
            _parada(1, "Farol", _lugar("Farol")),
            _parada(2, "Mercado", _lugar("Mercado")),
        ]
    )

    async def propor(*_args, **_kwargs):
        raise CalculoDeRotaRecusado("Os horários definidos não cabem no deslocamento medido.")

    resultado = _rodar(
        contexto,
        ConsultaGeografica(operacao="propor_ordem", numero_do_dia=1),
        propor=propor,
    )

    assert "não foi gravada" in resultado.texto or "Nenhuma ordem foi gravada" in resultado.texto


def kwargs_de(chamadas):
    return chamadas[0][1]


def test_consulta_sem_pesquisar_usa_a_pesquisa_do_assistente_e_nao_quebra(monkeypatch):
    """C1: o modo `legado` chama `aplicar_consulta` sem `pesquisar`. O padrão precisa declarar a finalidade
    (máscara do assistente); sem isso `pesquisar_no_google` levanta `ValueError` e o turno vira 500."""

    from app.mapas import pesquisa
    from tests.test_pesquisa_lugar import _Cliente, _configuracao, _LUGAR, _Resposta

    cliente = _Cliente(_Resposta(200, {"places": [_LUGAR]}))
    monkeypatch.setattr(pesquisa, "obter_cliente", lambda _configuracao: cliente)
    contexto = _contexto([_parada(1, "Farol", _lugar("Farol"))])

    resultado = asyncio.run(
        aplicar_consulta(
            _configuracao(),
            contexto,
            ConsultaGeografica(operacao="pesquisar_lugares", texto="museu", ordem_no_dia=1),
        )
    )

    assert resultado.chamou_google is True
    assert cliente.pedidos[0][2]["X-Goog-FieldMask"] == pesquisa._MASCARA_DO_ASSISTENTE
