"""Geração com local confirmado, nova tentativa e falha final (Tarefa 9). Só fakes: sem rede, sem banco."""

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from app.ia.cliente import UsoDaSubstituicao
from app.ia.erros import OpenAIIndisponivel
from app.ia.orquestrador import GeracaoDeRoteiroServico
from app.ia.prompts.saida import ParadaSubstituta, SaidaDeSubstituicao
from app.servicos.identificacao_de_parada import IdentificacaoDeParada, ResultadoDaAssociacao
from tests.test_ia_geracao_roteiro import (
    _CONTA,
    _VIAGEM,
    _Memoria,
    _configuracao,
    _fabrica,
    _ligar,
    _parada,
    _saida,
    _segunda,
    _uso,
)

_SEM_LOCAL = "Este roteiro está INCOMPLETO: 1 local(is) não foi(ram) confirmado(s) no mapa."  # T18: fim honesto (antes: "Local não confirmado")


def _identificar(monkeypatch, confirmar: set[str], *, cota: bool = False, falhas: int = 0):
    """Troca a identificação por um fake que confirma só os nomes pedidos. Devolve o que foi consultado."""

    consultadas: list[list[str]] = []

    async def associar(_self, _id_da_viagem, paradas, **_opcoes):
        consultadas.append([parada.nome_da_parada for parada in paradas])
        resultado = ResultadoDaAssociacao(cota_esgotada=cota, falhas_do_google=falhas)
        for parada in paradas:
            if parada.nome_da_parada in confirmar and not cota:
                parada.id_lugar = uuid.uuid4()
                if _self._so_resolver:  # T14-06 entrega 2: a 2ª rodada só resolve; a ligação vai em `ligacoes`
                    _self.ligacoes[parada.id] = SimpleNamespace(id=parada.id_lugar)
                resultado.confirmadas.append(parada.id)
            elif parada.tipo_da_parada in {"atracao", "restaurante", "hospedagem"}:
                resultado.nao_confirmadas.append(parada)
        return resultado

    monkeypatch.setattr(IdentificacaoDeParada, "associar", associar)
    return consultadas


def _substitutas(*itens: dict | ParadaSubstituta, erro: Exception | None = None):
    chamadas: list[dict[str, object]] = []

    async def substituir(_configuracao, *, instrucoes, entrada):
        chamadas.append({"instrucoes": instrucoes, "entrada": entrada})
        if erro is not None:
            raise erro
        return UsoDaSubstituicao(
            modelo="modelo-de-teste",
            saida=SaidaDeSubstituicao(substitutas=[ParadaSubstituta.model_validate(i) for i in itens]),
            texto_enviado=9,
            texto_reusado=0,
            texto_resposta=4,
        )

    substituir.chamadas = chamadas
    return substituir


def _sub(nome="Museu de Arte da Bahia", **trocas):
    base = {
        "numero_do_dia": 1,
        "ordem_no_dia": 2,
        "tipo_da_parada": "atracao",
        "nome_da_parada": nome,
        "atividade_principal": "Percorrer as salas do acervo",
        "descricao": "Museu no centro com peças da arte baiana.",
        "destaques": ["Acervo baiano"],
        "dicas": ["Reserve duas horas."],
        "comentario": "Estimativa de planejamento. Visita à tarde.",
    }
    base.update(trocas)
    return base


def _gerar(monkeypatch, memoria, substituir, saida=None):
    _pedidos, _chamadas, pedir = _ligar(monkeypatch, memoria)
    if saida is not None:

        async def com_saida(_configuracao, *, instrucoes, entrada):
            return _uso(saida)

        pedir = com_saida
    servico = GeracaoDeRoteiroServico(
        _fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_substituicao=substituir
    )
    return asyncio.run(servico.gerar(_CONTA, _VIAGEM))


# --- fluxo confirmado ---------------------------------------------------------------------------


def test_locais_confirmados_nao_pedem_segunda_tentativa_e_gravam_o_conteudo(monkeypatch):
    memoria = _Memoria()
    substituir = _substitutas()
    _identificar(monkeypatch, {"Mercado Modelo", "Elevador Lacerda"})

    resultado = _gerar(monkeypatch, memoria, substituir)

    assert substituir.chamadas == []
    assert resultado.geracao.status_geracao == "concluida"
    assert all(p.id_lugar is not None for p in resultado.dias[0].paradas)
    assert not any("sem local" in aviso for aviso in resultado.avisos)
    primeira = resultado.dias[0].paradas[0]
    assert primeira.tipo_da_parada == "atracao"
    assert primeira.atividade_principal == "Passear pelo mercado e conhecer o artesanato local"
    assert primeira.destaques == ["Artesanato", "Vista da baía"]
    gravada = next(p for p in memoria.paradas if p.nome_da_parada == "Mercado Modelo")
    assert (gravada.tipo_da_parada, gravada.dicas) == ("atracao", ["Vá com tempo para caminhar."])
    assert [c.ordem_da_chamada for c in memoria.chamadas] == [1]


# --- re-tentativa ---------------------------------------------------------------------------------


def test_so_a_vaga_nao_confirmada_e_refeita_e_o_horario_fica(monkeypatch):
    memoria = _Memoria()
    substituir = _substitutas(_sub())
    consultadas = _identificar(monkeypatch, {"Mercado Modelo", "Museu de Arte da Bahia"})

    resultado = _gerar(monkeypatch, memoria, substituir)

    assert len(substituir.chamadas) == 1
    pedido = substituir.chamadas[0]["entrada"][-1]["content"]
    assert "Elevador Lacerda" in pedido and "nome_recusado" in pedido
    assert "Mercado Modelo" in pedido  # só como nome já usado, não como vaga
    # 1ª consulta: o roteiro todo. 2ª: só a sugestão nova, no lugar da vaga.
    assert consultadas == [["Mercado Modelo", "Elevador Lacerda"], ["Museu de Arte da Bahia"]]
    segunda = resultado.dias[0].paradas[1]
    assert segunda.nome_da_parada == "Museu de Arte da Bahia"
    assert segunda.id_lugar is not None
    assert segunda.atividade_principal == "Percorrer as salas do acervo"
    # horário, ordem, cidade e país são da vaga
    assert (segunda.hora_de_inicio.isoformat(), segunda.hora_de_fim.isoformat()) == ("14:00:00", "16:00:00")
    assert (segunda.ordem_no_dia, segunda.cidade, segunda.pais) == (2, "Salvador", "Brasil")
    assert not any("sem local" in aviso for aviso in resultado.avisos)
    assert [(c.ordem_da_chamada, c.motivo, c.resultado) for c in memoria.chamadas] == [
        (1, "gerar_roteiro", "concluida"),
        (2, "corrigir_roteiro", "concluida"),
    ]
    persistida = next(p for p in memoria.paradas if p.id == segunda.id)
    assert persistida.nome_da_parada == "Museu de Arte da Bahia"
    assert persistida.hora_de_inicio is not None


def test_falha_final_deixa_a_atividade_original_sem_lugar_e_avisa(monkeypatch):
    memoria = _Memoria()
    substituir = _substitutas(_sub())
    _identificar(monkeypatch, {"Mercado Modelo"})  # nem a sugestão nova é confirmada

    resultado = _gerar(monkeypatch, memoria, substituir)

    # T18: até 3 rodadas (antes, uma só: D2). A 2ª repete a vaga, a IA devolve a mesma sugestão já tentada (que o servidor
    # recusa por já ter falhado) e o laço PARA: exatamente 2 chamadas, e a 2ª já traz o nome tentado em `nomes_ja_usados`.
    assert len(substituir.chamadas) == 2
    assert "Museu de Arte da Bahia" in substituir.chamadas[1]["entrada"][-1]["content"]
    segunda = resultado.dias[0].paradas[1]
    assert segunda.nome_da_parada == "Elevador Lacerda"  # volta ao que era
    assert segunda.id_lugar is None
    persistida = next(p for p in memoria.paradas if p.id == segunda.id)
    assert persistida.nome_da_parada == "Elevador Lacerda" and persistida.id_lugar is None
    assert persistida.atividade_principal == "Passear pelo mercado e conhecer o artesanato local"
    assert resultado.avisos[0].startswith(_SEM_LOCAL)


def test_falha_da_openai_na_segunda_tentativa_nao_derruba_o_roteiro(monkeypatch):
    memoria = _Memoria()
    substituir = _substitutas(erro=OpenAIIndisponivel())
    _identificar(monkeypatch, {"Mercado Modelo"})

    resultado = _gerar(monkeypatch, memoria, substituir)

    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.dias[0].paradas[1].id_lugar is None
    assert resultado.avisos[0].startswith(_SEM_LOCAL)
    assert [(c.ordem_da_chamada, c.resultado) for c in memoria.chamadas] == [(1, "concluida"), (2, "falhou")]


@pytest.mark.parametrize(
    "ruim",
    [
        _sub(tipo_da_parada="restaurante"),  # tipo diferente do da vaga
        _sub(nome="Mercado Modelo"),  # nome já usado no roteiro
        _sub(nome="elevador   lacerda"),  # o nome recusado de novo
        _sub(ordem_no_dia=9),  # vaga que não foi pedida
        _sub(atividade_principal="Entrada por R$ 30"),  # texto não verificável vira vazio e a sugestão cai
    ],
)
def test_sugestao_que_nao_obedece_o_pedido_e_descartada(monkeypatch, ruim):
    memoria = _Memoria()
    consultadas = _identificar(monkeypatch, {"Mercado Modelo", "Museu de Arte da Bahia"})

    resultado = _gerar(monkeypatch, memoria, _substitutas(ruim))

    assert consultadas == [["Mercado Modelo", "Elevador Lacerda"]]  # nada foi reidentificado
    assert resultado.dias[0].paradas[1].nome_da_parada == "Elevador Lacerda"
    assert resultado.avisos[0].startswith(_SEM_LOCAL)


# --- Google falhando: sinalizar, não engolir -------------------------------------------------------


def test_cota_do_google_avisa_e_nao_gasta_a_openai_a_toa(monkeypatch):
    memoria = _Memoria()
    substituir = _substitutas(_sub())
    _identificar(monkeypatch, set(), cota=True, falhas=1)

    resultado = _gerar(monkeypatch, memoria, substituir)

    assert substituir.chamadas == []  # repetir só falharia de novo
    assert resultado.geracao.status_geracao == "bloqueada"
    assert any("limite de consultas ao mapa" in aviso for aviso in resultado.avisos)
    assert any("INCOMPLETO" in aviso for aviso in resultado.avisos)


def test_falha_do_mapa_avisa_sem_segunda_tentativa(monkeypatch):
    memoria = _Memoria()
    substituir = _substitutas(_sub())
    _identificar(monkeypatch, {"Mercado Modelo"}, falhas=1)

    resultado = _gerar(monkeypatch, memoria, substituir)

    assert substituir.chamadas == []
    assert any("O mapa não respondeu" in aviso for aviso in resultado.avisos)


# --- texto gerado ---------------------------------------------------------------------------------


def test_texto_com_dado_nao_verificavel_e_omitido_antes_de_gravar(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, {"Mercado Modelo", "Elevador Lacerda"})
    saida = _saida(
        [
            _parada(
                descricao="Entrada R$ 20. Mercado à beira-mar com artesanato.",
                destaques=["Telefone +55 71 99999-0000", "Artesanato"],
                dicas=["Veja a nota 4,8 no site www.mercado.com"],
            ),
            _segunda(),
        ]
    )

    resultado = _gerar(monkeypatch, memoria, _substitutas(), saida=saida)

    primeira = resultado.dias[0].paradas[0]
    assert primeira.descricao is None  # a frase inteira tinha preço
    assert primeira.destaques == ["Artesanato"]
    assert primeira.dicas is None
    assert any("não consegue verificar" in aviso for aviso in resultado.avisos)
    gravada = next(p for p in memoria.paradas if p.id == primeira.id)
    assert gravada.descricao is None and gravada.dicas is None


def test_geracao_sem_tipo_na_maioria_e_recusada_mas_sem_atividade_usa_o_nome_da_parada(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, set())
    # tipo ausente em UMA parada é tolerado (legado, com aviso); na maioria é estrutural e bloqueia
    resultado = _gerar(
        monkeypatch,
        memoria,
        _substitutas(),
        saida=_saida([_parada(tipo_da_parada=None), _segunda(tipo_da_parada=None)]),
    )

    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == "tipo_ausente"
    assert memoria.paradas == []  # nada gravado

    # M4: atividade ausente ou com dado não verificável não derruba a geração paga: vira o nome da parada.
    for ruim in (None, "Jantar no X, avaliação 4,5", "Entrada R$ 30"):
        memoria = _Memoria()
        _identificar(monkeypatch, {"Mercado Modelo", "Elevador Lacerda"})
        resultado = _gerar(
            monkeypatch,
            memoria,
            _substitutas(),
            saida=_saida([_parada(atividade_principal=ruim), _segunda()]),
        )
        assert resultado.geracao.status_geracao == "concluida"
        assert resultado.dias[0].paradas[0].atividade_principal == "Mercado Modelo"


def test_roteiro_antigo_sem_os_campos_novos_vale_na_alteracao_mas_nao_na_geracao():
    from app.ia.validacao import CandidatoRejeitado, validar_candidato
    from tests.test_ia_geracao_roteiro import _contexto

    antigo = _saida(
        [
            _parada(tipo_da_parada=None, atividade_principal=None, descricao=None, destaques=None, dicas=None),
            _segunda(tipo_da_parada=None, atividade_principal=None, descricao=None, destaques=None, dicas=None),
        ]
    )

    validar_candidato(_contexto(), antigo, exigir_conteudo=False)  # alteração do assistente
    with pytest.raises(CandidatoRejeitado) as erro:
        validar_candidato(_contexto(), antigo)  # geração nova exige tipo e atividade principal
    assert erro.value.codigo == "tipo_ausente"


# --- R1: avisos do sistema vêm antes dos do modelo ------------------------------------------------------


def test_avisos_do_sistema_vem_antes_dos_do_modelo(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, {"Mercado Modelo"}, falhas=1)
    saida = _saida(
        [_parada(descricao="Entrada R$ 20 e vista ampla."), _segunda()],
        avisos=[{"problema": "x", "mensagem": "Confira o horário antes de sair de casa."}],
    )

    resultado = _gerar(monkeypatch, memoria, _substitutas(), saida=saida)

    avisos = resultado.avisos
    posicao = {nome: next((i for i, a in enumerate(avisos) if trecho in a), None) for nome, trecho in {
        "mapa": "O mapa não respondeu",
        "sem_local": "INCOMPLETO",
        "texto": "não consegue verificar",
        "modelo": "Confirme o horário no local.",
        "candidato": "Confira o horário antes de sair de casa.",
    }.items()}
    assert None not in posicao.values()
    sistema = max(posicao["mapa"], posicao["sem_local"], posicao["texto"])
    modelo = min(posicao["modelo"], posicao["candidato"])
    assert sistema < modelo  # todo aviso do sistema antes de qualquer aviso do modelo


def test_aviso_de_falta_de_tempo_tambem_vem_antes(monkeypatch):
    monkeypatch.setattr("app.ia.orquestrador.ORCAMENTO_TOTAL_DA_GERACAO_EM_SEGUNDOS", 100.0)
    memoria = _Memoria()
    _identificar(monkeypatch, {"Mercado Modelo"})

    resultado = _gerar(monkeypatch, memoria, _substitutas())

    assert "INCOMPLETO" in resultado.avisos[0]  # T18: o fim honesto vem primeiro
    assert "não deixou espaço" in resultado.avisos[1]
    assert resultado.avisos.index("Confirme o horário no local.") > 1
