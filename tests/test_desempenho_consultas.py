"""Tarefa 14 / E3: quantas consultas ao banco cada leitura faz, com N dias ou paradas. Sem banco, sem Google.

Cada método de repositório é uma consulta (`sessao.execute`), então contar as esperas dos repositórios
substitutos mede as idas ao banco. O teste fixa o teto de consultas e a saída JSON idêntica.
"""

import asyncio
import hashlib
import json
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.modelos.parada import Parada
from app.modelos.trajeto import Trajeto
from app.persistencia import registrar_modelos
from app.servicos.roteiro_completo import RoteiroCompletoServico
from app.servicos.trajeto import TrajetoServico

registrar_modelos()

_CONTA = uuid.UUID("11111111-2222-3333-4444-555555555555")
_VIAGEM, _PROPOSTA = uuid.UUID(int=1), uuid.UUID(int=2)
_PARADAS_POR_DIA = 4


def _id(prefixo: int, n: int) -> uuid.UUID:
    return uuid.UUID(int=(prefixo << 64) | n)


def _consultas(*repositorios: AsyncMock) -> int:
    return sum(
        getattr(filho, "await_count", 0)
        for repositorio in repositorios
        for filho in (getattr(repositorio, nome) for nome in dir(repositorio) if not nome.startswith("_"))
        if hasattr(filho, "await_count")
    )


def _mundo(dias_n: int):
    """`dias_n` dias com 4 paradas cada; uma parada por dia já tem trajeto para a seguinte."""

    viagem = SimpleNamespace(
        id=_VIAGEM, id_do_usuario=_CONTA, local_de_partida="São Paulo", quantidade_de_viajantes=2, data_de_inicio=date(2026, 12, 1),
        faixa_de_orcamento="moderado", orcamento_por_pessoa=Decimal("1500.50"), moeda="BRL", atracoes="Museus", observacoes=None,
        resumo_do_roteiro="Resumo.", link_da_imagem_de_capa=None, id_lugar_aeroporto_chegada=None, id_lugar_aeroporto_saida=None,
        hora_de_chegada=None, hora_de_saida=None, antecedencia_da_saida_em_minutos=None,
    )
    proposta = SimpleNamespace(id=_PROPOSTA, numero_da_proposta=1, status_exibicao="exibida", atual=True, data_inicio=date(2026, 12, 1), quantidade_de_dias=dias_n)
    destino = SimpleNamespace(id=_id(5, 1), id_da_viagem=_VIAGEM, id_google_cidade=None, ordem_do_destino=1, nome_destino="Lisboa", cidade="Lisboa", pais="Portugal", sigla_do_pais="PT", quantidade_de_dias=dias_n, id_lugar=None)
    dias, por_dia, trajetos = [], {}, []
    for d in range(1, dias_n + 1):
        dia = SimpleNamespace(id=_id(10, d), numero_do_dia=d, data_dia=date(2026, 12, d), titulo_do_dia=f"Dia {d}")
        dias.append(dia)
        paradas = [
            Parada(id=_id(20 + d, o), id_do_dia=dia.id, ordem_no_dia=o, id_lugar=None, nome_da_parada=f"P{d}.{o}", cidade="Lisboa", pais="Portugal",
                   hora_de_inicio=time(8 + o), hora_de_fim=time(9 + o), horario_visita="ainda_nao_verificado", tipo_da_parada="atracao",
                   descricao="d", destaques=["a"], dicas=None)
            for o in range(1, _PARADAS_POR_DIA + 1)
        ]
        por_dia[dia.id] = paradas
        trajetos.append(Trajeto(id=_id(30, d), id_saida=paradas[1].id, id_chegada=paradas[2].id, transporte="carro",
                                distancia_em_metros=1000 + d, tempo_em_segundos=600 + d, servico="rotas_do_google"))
    return viagem, proposta, destino, dias, por_dia, trajetos


def _roteiro(dias_n: int):
    servico = RoteiroCompletoServico(AsyncMock())
    nomes = ("_viagens", "_propostas", "_dias", "_paradas", "_lugares", "_destinos", "_trajetos", "_trechos")
    for nome in nomes:
        setattr(servico, nome, AsyncMock())
    viagem, proposta, destino, dias, por_dia, trajetos = _mundo(dias_n)
    servico._viagens.buscar_do_usuario.return_value = viagem
    servico._propostas.buscar_da_viagem.return_value = proposta
    servico._destinos.listar.return_value = [destino]
    servico._dias.listar.return_value = dias
    servico._paradas.listar.side_effect = lambda dia, **_k: por_dia[dia]
    servico._paradas.listar_dos_dias.side_effect = lambda ids: [p for i in dict.fromkeys(ids) for p in por_dia[i]]
    servico._lugares.buscar_por_ids.return_value = []
    servico._trajetos.listar_por_saidas.return_value = trajetos
    servico._trechos.listar_dos_dias.return_value = []
    # T18 (BE-8/BE-9): a situação do rascunho roda DE VERDADE aqui; ela lê só `pontos_destino` e `avisos_roteiro` (o resto vem
    # do que o serviço já carregou). Essas duas idas ao banco passam pela sessão, e o teste as conta.
    vazio = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
    servico._sessao.execute = AsyncMock(return_value=vazio)
    return servico, [getattr(servico, n) for n in nomes]


def medir_roteiro_completo(dias_n: int) -> tuple[int, str]:
    servico, repositorios = _roteiro(dias_n)
    corpo = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA)).para_json()
    # T17: os campos NOVOS (aditivos) saem da conta: o hash prova que os campos que já existiam não mudaram.
    for novo in ("completa", "quantidade_de_pendencias", "conflitos"):  # T18: campos aditivos do roteiro
        corpo.pop(novo)
    for dia in corpo["dias"]:
        for novo in ("trecho_de_chegada", "situacao_dos_trechos_extras", "recalculavel", "situacao_dos_deslocamentos", "assinatura_da_rota"):
            dia.pop(novo)
        for parada in dia["paradas"]:
            parada.pop("situacao_do_deslocamento")
            parada.pop("origem")  # T18: aditivos da parada
            parada.pop("obrigatoria")
    corpo.pop("destinos_sem_hospedagem")  # T20: aditivo, e o aviso do destino sem hotel nos dias dele
    for dia in corpo["dias"]:
        dia["avisos"] = [aviso for aviso in dia["avisos"] if not aviso.startswith("Sem hospedagem definida")]
    texto = json.dumps(corpo, sort_keys=True, default=str, ensure_ascii=False)
    return _consultas(*repositorios) + servico._sessao.execute.await_count, hashlib.sha256(texto.encode()).hexdigest()


def medir_trajeto_do_dia(paradas_n: int) -> tuple[int, str]:
    """`buscar` de um trajeto cuja parada de saída é a última do dia (pior caso: varre todas)."""

    dia = _id(10, 1)
    paradas = [
        Parada(id=_id(40, o), id_do_dia=dia, ordem_no_dia=o, nome_da_parada=f"P{o}", cidade="Lisboa", pais="Portugal", horario_visita="ainda_nao_verificado")
        for o in range(1, paradas_n + 1)
    ]
    alvo = Trajeto(id=_id(50, 1), id_saida=paradas[-1].id, id_chegada=_id(40, 999), transporte="carro",
                   distancia_em_metros=500, tempo_em_segundos=300, servico="rotas_do_google")
    chegada = Parada(id=alvo.id_chegada, id_do_dia=dia, ordem_no_dia=paradas_n + 1, nome_da_parada="F", cidade="Lisboa", pais="Portugal", horario_visita="ainda_nao_verificado")
    servico = TrajetoServico(AsyncMock())
    for nome in ("_viagens", "_propostas", "_dias", "_paradas", "_trajetos"):
        setattr(servico, nome, AsyncMock())
    servico._viagens.pertence_ao_usuario.return_value = True
    servico._propostas.buscar_da_viagem.return_value = SimpleNamespace(id=_PROPOSTA)
    servico._dias.buscar_da_proposta.return_value = SimpleNamespace(id=dia)
    servico._paradas.listar.side_effect = lambda _dia, limite, deslocamento: paradas[deslocamento:deslocamento + limite]
    servico._paradas.listar_dos_dias.side_effect = lambda ids: list(paradas)
    servico._paradas.buscar_do_dia.return_value = chegada
    servico._trajetos.listar_por_saida.side_effect = lambda i: [alvo] if i == alvo.id_saida else []
    servico._trajetos.listar_por_saidas.side_effect = lambda ids: [alvo] if alvo.id_saida in ids else []
    trajeto = asyncio.run(servico._do_dia(dia, alvo.id))
    texto = json.dumps({"id": str(trajeto.id), "saida": str(trajeto.id_saida), "chegada": str(trajeto.id_chegada)})
    return _consultas(servico._paradas, servico._trajetos), hashlib.sha256(texto.encode()).hexdigest()


@pytest.mark.guardas_t18_reais
@pytest.mark.parametrize("dias", [1, 5, 10])
def test_roteiro_completo_nao_faz_uma_consulta_por_dia(dias):
    consultas, _ = medir_roteiro_completo(dias)
    # viagem, proposta, destinos, dias, paradas, lugares, trajetos, trechos + (T18) pontos_destino e avisos_roteiro: constante
    assert consultas == 10


@pytest.mark.guardas_t18_reais
def test_roteiro_completo_devolve_o_mesmo_json_de_antes():
    # hashes gravados na medição ANTES da mudança (metricas/e3-be-p1-antes.txt)
    assert {n: medir_roteiro_completo(n)[1] for n in (1, 5, 10)} == _HASH_ROTEIRO


@pytest.mark.parametrize("paradas", [1, 5, 10])
def test_trajeto_do_dia_nao_faz_uma_consulta_por_parada(paradas):
    consultas, _ = medir_trajeto_do_dia(paradas)
    assert consultas == 3  # uma página de paradas, os trajetos dela de uma vez e a parada de chegada: constante


# Hashes gravados ANTES da T14/E3 e mantidos: os campos aditivos da T17 e da T18 saem da conta em `medir_roteiro_completo`,
# então o hash prova que NENHUM campo que já existia mudou de valor (a situação do rascunho roda de verdade neste teste).
_HASH_ROTEIRO = {
    1: "b95dcbfa9800e5998074627190bbf5b80965a2fe93d28ea2bfcf59f3a503dcfb",
    5: "91786b325726c060cf3435c8bceff1d3647ab3239824d1181e39cde8fd6b48f6",
    10: "249c6132225264c523fa52c02a5b5e3619d5aae29a2a92f3f364c58fc87e0fff",
}
