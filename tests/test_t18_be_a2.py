"""T18 / BE-A2: âncoras reais, pontos obrigatórios, laço de recuperação e fim honesto da geração.

Só dublês: sem rede, sem banco, sem OpenAI e sem Google. Reaproveita a "memória" dos testes antigos da geração.
"""

import asyncio
import json
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.ia.ancoras import Ancora, Ancoras
from app.ia.cliente import UsoDaSubstituicao
from app.ia.obrigatorios import (
    aplicar_refs_de_pontos,
    fechado_no_dia,
    garantir_obrigatorios,
    pontos_do_contexto,
)
from app.ia.orquestrador import GeracaoDeRoteiroServico
from app.ia.prompts.roteiro import montar_geracao
from app.ia.prompts.saida import AvisoDoCandidato, ParadaSubstituta, SaidaDeSubstituicao
from app.ia.validacao import CandidatoRejeitado, sanear_candidato, validar_candidato
from app.servicos.contexto_da_viagem import LugarDoContexto, PontoDoContexto
from app.servicos.identificacao_de_parada import IdentificacaoDeParada, ResultadoDaAssociacao
from tests.test_ia_geracao_roteiro import (
    _CONTA,
    _VIAGEM,
    _Memoria,
    _configuracao,
    _contexto,
    _fabrica,
    _ligar,
    _parada,
    _saida,
    _segunda,
    _uso,
)

_LUGAR_DO_CRISTO = uuid.uuid4()


def _ponto(nome="Cristo Redentor", place_id="ChIJcristo-0001", com_lugar=True) -> PontoDoContexto:
    lugar = (
        LugarDoContexto(
            id=_LUGAR_DO_CRISTO,
            nome_do_lugar=nome,
            endereco_completo="Parque Nacional da Tijuca",
            cidade="Salvador",
            pais="Brasil",
            sigla_do_pais="BR",
            latitude=Decimal("-12.97"),
            longitude=Decimal("-38.50"),
        )
        if com_lugar
        else None
    )
    return PontoDoContexto(
        ordem=1, nome=nome, place_id=place_id, texto=None, local=None, cidade="Salvador", pais="Brasil", lugar=lugar
    )


def _contexto_com_ponto(**opcoes):
    contexto = _contexto()
    destino = contexto.destinos[0].model_copy(update={"pontos": [_ponto(**opcoes)]})
    return contexto.model_copy(update={"destinos": [destino]})


def _identificar(monkeypatch, confirmar: set[str], *, nao_consultar_na_1a: set[str] = frozenset()):
    """Confirma os nomes pedidos e quem já chega com lugar. `nao_consultar_na_1a`: não consultadas na 1ª chamada (vale retomar)."""

    consultadas: list[list[str]] = []

    async def associar(self, _id_da_viagem, paradas, **_opcoes):
        consultadas.append([p.nome_da_parada for p in paradas])
        primeira = len(consultadas) == 1
        resultado = ResultadoDaAssociacao()
        for parada in paradas:
            if primeira and parada.nome_da_parada in nao_consultar_na_1a:
                resultado.nao_confirmadas.append(parada)
                resultado.nao_consultadas.append(parada)
                resultado.motivos[parada.id] = "google_indisponivel"
                resultado.falhas_do_google += 1
            elif parada.id_lugar is not None or parada.nome_da_parada in confirmar:
                if parada.id_lugar is None:
                    parada.id_lugar = uuid.uuid4()
                    if self._so_resolver:
                        self.ligacoes[parada.id] = SimpleNamespace(id=parada.id_lugar)
                resultado.confirmadas.append(parada.id)
            elif parada.tipo_da_parada in {"atracao", "restaurante", "hospedagem"}:
                resultado.nao_confirmadas.append(parada)
                resultado.recusadas.append(parada)
                resultado.motivos[parada.id] = "nao_encontrado"
        return resultado

    monkeypatch.setattr(IdentificacaoDeParada, "associar", associar)
    return consultadas


def _sub(nome, ordem=2, **trocas):
    base = {
        "numero_do_dia": 1,
        "ordem_no_dia": ordem,
        "tipo_da_parada": "atracao",
        "nome_da_parada": nome,
        "atividade_principal": "Percorrer as salas do acervo",
        "descricao": "Museu no centro com peças da arte baiana.",
        "destaques": ["Acervo baiano"],
        "dicas": ["Reserve duas horas."],
        "comentario": "Estimativa de planejamento. Confirme o horário no local.",
        "nome_local": None,
    }
    base.update(trocas)
    return ParadaSubstituta.model_validate(base)


def _substituidor(*rodadas):
    """Uma lista de substitutas por rodada, na ordem das chamadas."""

    chamadas: list[dict] = []

    async def substituir(_configuracao, *, instrucoes, entrada):
        chamadas.append({"instrucoes": instrucoes, "entrada": entrada})
        itens = rodadas[min(len(chamadas) - 1, len(rodadas) - 1)] if rodadas else []
        return UsoDaSubstituicao(
            modelo="modelo-de-teste",
            saida=SaidaDeSubstituicao(substitutas=list(itens)),
            texto_enviado=9,
            texto_reusado=0,
            texto_resposta=4,
        )

    substituir.chamadas = chamadas
    return substituir


def _gerar(monkeypatch, memoria, *, contexto=None, saida=None, substituir=None, ancoras=None, horarios=None, configuracao=None, depois_de_ligar=None):
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria, contexto)
    if depois_de_ligar is not None:
        depois_de_ligar()
    pedidos_a_ia: list[dict] = []

    async def com_saida(_configuracao, *, instrucoes, entrada):
        pedidos_a_ia.append({"instrucoes": instrucoes, "entrada": entrada})
        return _uso(saida) if saida is not None else _uso()

    if ancoras is not None:

        async def buscar(*_a, **_k):
            return ancoras

        monkeypatch.setattr("app.ia.orquestrador.buscar_ancoras", buscar)
    if horarios is not None:

        async def ler(*_a, **_k):
            return horarios

        monkeypatch.setattr("app.ia.orquestrador.horarios_dos_pontos", ler)
    servico = GeracaoDeRoteiroServico(
        _fabrica(memoria),
        configuracao or _configuracao(),
        solicitar=com_saida,
        solicitar_substituicao=substituir or _substituidor(),
    )
    resultado = asyncio.run(servico.gerar(_CONTA, _VIAGEM))
    resultado._pedidos_a_ia = pedidos_a_ia  # type: ignore[attr-defined]
    return resultado


def _resultado_do_google(nome, cidade="Salvador"):
    r = ResultadoDePesquisa(
        id_google=f"ChIJ-{nome}",
        nome_do_lugar=nome,
        endereco_completo=f"Rua do {nome}, {cidade}",
        cidade=cidade,
        pais="Brasil",
        latitude=Decimal("-12.97"),
        longitude=Decimal("-38.50"),
    )
    r._tipos = ["tourist_attraction", "point_of_interest"]
    return r


def _ancoras(*itens):
    a = Ancoras()
    for ref, tipo, nome, cidade in itens:
        a.por_ref[ref] = Ancora(ref=ref, tipo_da_parada=tipo, cidade=cidade, resultado=_resultado_do_google(nome, cidade))
    return a


# --- âncoras reais no prompt e ligação sem busca -------------------------------------------------------------------


def test_prompt_traz_pontos_obrigatorios_e_lugares_reais_e_nao_permite_omitir(monkeypatch):
    memoria = _Memoria()
    ancoras = _ancoras(("a1", "atracao", "Mercado Modelo", "Salvador"), ("r1", "restaurante", "Casa de Tereza", "Salvador"))
    _identificar(monkeypatch, {"Mercado Modelo", "Elevador Lacerda"})

    resultado = _gerar(monkeypatch, memoria, contexto=_contexto_com_ponto(), ancoras=ancoras)

    pedido = resultado._pedidos_a_ia[0]
    corpo = json.loads(pedido["entrada"][0]["content"].split("\n", 1)[1])
    assert corpo["pontos_obrigatorios"] == [{"ref": "p1", "nome": "Cristo Redentor", "cidade": "Salvador"}]
    cidade = corpo["lugares_reais"][0]
    assert cidade["cidade"] == "Salvador"
    assert cidade["atracoes"][0]["ref"] == "a1" and cidade["atracoes"][0]["nome"] == "Mercado Modelo"
    assert cidade["restaurantes"][0]["ref"] == "r1" and cidade["hospedagens"] == []
    instrucoes = pedido["instrucoes"]
    assert "ref_do_ponto" in instrucoes and "ref_do_lugar" in instrucoes and "ponto_nao_incluido" not in instrucoes
    assert "Nunca omita" in instrucoes


def test_ref_do_lugar_valida_liga_o_resultado_ja_validado_e_ref_incompativel_vira_fora_da_lista(monkeypatch):
    memoria = _Memoria()
    ancoras = _ancoras(
        ("a1", "atracao", "Elevador Lacerda Oficial", "Salvador"),
        ("r1", "restaurante", "Casa de Tereza", "Salvador"),
        ("a2", "atracao", "Outro Lugar", "Recife"),
    )
    saida = _saida(
        paradas=[
            _parada(nome_da_parada="elevador lacerda", ref_do_lugar="a1"),  # ok: copia o nome real do candidato
            _segunda(nome_da_parada="Casa Qualquer", ref_do_lugar="r1", tipo_da_parada="atracao"),  # tipo incompatível (C3)
        ]
    )
    _identificar(monkeypatch, {"Elevador Lacerda Oficial", "Casa Qualquer"})

    resultado = _gerar(monkeypatch, memoria, saida=saida, ancoras=ancoras)

    nomes = [p.nome_da_parada for p in resultado.dias[0].paradas]
    assert nomes == ["Elevador Lacerda Oficial", "Casa Qualquer"]  # nome forçado só na âncora válida
    gravada = next(p for p in memoria.paradas if p.nome_da_parada == "Elevador Lacerda Oficial")
    assert gravada.resultado_candidato is not None and gravada.resultado_candidato.id_google == "ChIJ-Elevador Lacerda Oficial"
    outra = next(p for p in memoria.paradas if p.nome_da_parada == "Casa Qualquer")
    assert outra.resultado_candidato is None  # ref de outro tipo: tratada como fora da lista
    assert resultado.diagnostico.ancoradas_em_lugar_real == 1 and resultado.diagnostico.fora_da_lista == 1


def test_ref_de_outra_cidade_nao_liga(monkeypatch):
    memoria = _Memoria()
    ancoras = _ancoras(("a1", "atracao", "Museu de Recife", "Recife"))
    saida = _saida(paradas=[_parada(nome_da_parada="Museu de Recife", ref_do_lugar="a1"), _segunda()])
    _identificar(monkeypatch, {"Museu de Recife", "Elevador Lacerda"})
    resultado = _gerar(monkeypatch, memoria, saida=saida, ancoras=ancoras)
    gravada = next(p for p in memoria.paradas if p.nome_da_parada == "Museu de Recife")
    assert gravada.resultado_candidato is None
    assert resultado.diagnostico.fora_da_lista >= 1


# --- obrigatórios -------------------------------------------------------------------------------------------------------


def test_obrigatorio_omitido_pela_ia_e_reinserido_ligado_ao_lugar_do_ponto_sem_google(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, {"Mercado Modelo", "Elevador Lacerda"})

    resultado = _gerar(monkeypatch, memoria, contexto=_contexto_com_ponto())  # a IA devolve só as duas sugestões

    nomes = [p.nome_da_parada for p in resultado.dias[0].paradas]
    assert "Cristo Redentor" in nomes
    cristo = next(p for p in resultado.dias[0].paradas if p.nome_da_parada == "Cristo Redentor")
    assert cristo.id_lugar == _LUGAR_DO_CRISTO  # ligado direto ao Lugar do ponto, sem busca
    assert cristo.obrigatoria is True and cristo.origem == "solicitado_pelo_cliente"
    assert cristo.hora_de_inicio is not None and cristo.hora_de_fim is not None
    horarios = sorted((p.hora_de_inicio, p.hora_de_fim) for p in resultado.dias[0].paradas)
    assert all(a[1] <= b[0] for a, b in zip(horarios, horarios[1:])), "obrigatório não pode sobrepor outra parada"
    assert [p.ordem_no_dia for p in resultado.dias[0].paradas] == [1, 2, 3]
    assert resultado.completa is True and resultado.geracao.status_geracao == "concluida"
    assert [(o.ref, o.situacao) for o in resultado.obrigatorios] == [("p1", "incluido")]
    outra = next(p for p in resultado.dias[0].paradas if p.nome_da_parada == "Mercado Modelo")
    assert outra.obrigatoria is False and outra.origem == "sugerido_pelo_viagen"


def test_ref_do_ponto_numa_atracao_de_nome_parecido_forca_o_nome_do_ponto(monkeypatch):
    memoria = _Memoria()
    saida = _saida(paradas=[_parada(nome_da_parada="Estátua do Cristo", ref_do_ponto="p1"), _segunda()])
    _identificar(monkeypatch, {"Elevador Lacerda"})
    resultado = _gerar(monkeypatch, memoria, contexto=_contexto_com_ponto(), saida=saida)
    primeira = resultado.dias[0].paradas[0]
    assert primeira.nome_da_parada == "Cristo Redentor" and primeira.tipo_da_parada == "atracao"  # nome do ponto, não o da IA
    assert len([p for p in resultado.dias[0].paradas if p.nome_da_parada == "Cristo Redentor"]) == 1


def test_ref_do_ponto_numa_refeicao_nao_apaga_a_refeicao_e_o_ponto_entra_em_outra_janela(monkeypatch):
    """BE-7: a IA pôs `ref_do_ponto=p1` no almoço. O almoço fica; o ponto obrigatório é incluído à parte."""

    memoria = _Memoria()
    saida = _saida(
        paradas=[
            _parada(ordem_no_dia=1, nome_da_parada="Almoço no Mercado", ref_do_ponto="p1", tipo_da_parada="restaurante",
                    hora_de_inicio="12:00:00", hora_de_fim="13:30:00"),
            _segunda(),
        ]
    )
    _identificar(monkeypatch, {"Almoço no Mercado", "Elevador Lacerda"})
    resultado = _gerar(monkeypatch, memoria, contexto=_contexto_com_ponto(), saida=saida)
    nomes = {p.nome_da_parada: p for p in resultado.dias[0].paradas}
    assert nomes["Almoço no Mercado"].tipo_da_parada == "restaurante"  # a refeição não some nem vira o ponto
    assert "Cristo Redentor" in nomes and nomes["Cristo Redentor"].tipo_da_parada == "atracao"
    assert resultado.obrigatorios[0].situacao == "incluido"


def test_ref_do_lugar_com_nome_de_outro_lugar_nao_renomeia_nem_liga(monkeypatch):
    """BE-7: a IA escreve "Museu X" com `ref_do_lugar=a1` (Parque Y). Nada é renomeado; conta como fora da lista."""

    memoria = _Memoria()
    ancoras = _ancoras(("a1", "atracao", "Parque Y", "Salvador"))
    saida = _saida(paradas=[_parada(nome_da_parada="Museu X", ref_do_lugar="a1"), _segunda()])
    _identificar(monkeypatch, {"Museu X", "Elevador Lacerda"})
    resultado = _gerar(monkeypatch, memoria, saida=saida, ancoras=ancoras)
    assert resultado.dias[0].paradas[0].nome_da_parada == "Museu X"
    assert next(p for p in memoria.paradas if p.nome_da_parada == "Museu X").resultado_candidato is None
    assert resultado.diagnostico.ancoradas_em_lugar_real == 0 and resultado.diagnostico.fora_da_lista >= 1


def _dia_cheio():
    """Dia 08:00–22:00 sem folga de 60 min: duas atrações curtas (cedíveis) e refeições/hospedagem que nunca cedem."""

    def p(ordem, nome, ini, fim, tipo):
        return _parada(ordem_no_dia=ordem, nome_da_parada=nome, hora_de_inicio=ini, hora_de_fim=fim, tipo_da_parada=tipo)

    return [
        p(1, "Café da Manhã", "08:00:00", "09:00:00", "restaurante"),
        p(2, "Museu X", "09:10:00", "10:20:00", "atracao"),
        p(3, "Almoço A", "10:30:00", "12:00:00", "restaurante"),
        p(4, "Parque Y", "12:10:00", "13:20:00", "atracao"),
        p(5, "Almoço B", "13:30:00", "15:00:00", "restaurante"),
        p(6, "Hotel", "15:10:00", "16:30:00", "hospedagem"),
        p(7, "Jantar", "16:40:00", "22:00:00", "restaurante"),
    ]


def test_sem_janela_cede_a_vez_de_uma_sugestao_e_informa(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, set(), nao_consultar_na_1a=set())
    saida = _saida(paradas=_dia_cheio())
    resultado = _gerar(monkeypatch, memoria, contexto=_contexto_com_ponto(), saida=saida)
    nomes = [p.nome_da_parada for p in resultado.dias[0].paradas]
    assert "Cristo Redentor" in nomes
    assert len(resultado.ajustes) == 1 and resultado.ajustes[0].motivo_ponto == "Cristo Redentor"
    assert resultado.ajustes[0].nome in {"Museu X", "Parque Y"} and resultado.ajustes[0].nome not in nomes
    assert any("retiramos" in a for a in resultado.avisos)
    horarios = sorted((p.hora_de_inicio, p.hora_de_fim) for p in resultado.dias[0].paradas)
    assert all(a[1] <= b[0] for a, b in zip(horarios, horarios[1:]))


def test_sem_janela_e_sem_sugestao_para_ceder_bloqueia_com_conflito_e_alternativas(monkeypatch):
    memoria = _Memoria()

    def p(ordem, nome, ini, fim, tipo):
        return _parada(ordem_no_dia=ordem, nome_da_parada=nome, hora_de_inicio=ini, hora_de_fim=fim, tipo_da_parada=tipo)

    saida = _saida(
        paradas=[
            p(1, "Café", "08:00:00", "10:00:00", "restaurante"),
            p(2, "Almoço", "10:10:00", "14:00:00", "restaurante"),
            p(3, "Jantar", "14:10:00", "22:00:00", "restaurante"),
        ]
    )
    _identificar(monkeypatch, set())
    resultado = _gerar(monkeypatch, memoria, contexto=_contexto_com_ponto(), saida=saida)

    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == "ponto_obrigatorio_sem_janela"
    assert resultado.completa is False
    assert [(c.codigo, c.ref, c.ponto) for c in resultado.conflitos] == [("sem_janela", "p1", "Cristo Redentor")]
    assert resultado.conflitos[0].alternativas  # nunca vazio
    assert resultado.obrigatorios[0].situacao == "em_conflito" and resultado.obrigatorios[0].id_da_parada is None
    assert "Cristo Redentor" not in [p.nome_da_parada for p in resultado.dias[0].paradas]
    assert "INCOMPLETO" in resultado.avisos[0]
    # nunca grava um obrigatório sem horário ou sobreposto
    assert all(p.hora_de_inicio is not None for p in memoria.paradas)


def test_obrigatorio_em_dia_fechado_gera_conflito_de_funcionamento_mas_fica_no_roteiro(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, {"Mercado Modelo", "Elevador Lacerda"})
    fechado = ["segunda-feira: Fechado", "terça-feira: Fechado", "quarta-feira: Fechado", "quinta-feira: Fechado",
               "sexta-feira: Fechado", "sábado: Fechado", "domingo: Fechado"]
    resultado = _gerar(
        monkeypatch, memoria, contexto=_contexto_com_ponto(), horarios={"ChIJcristo-0001": fechado}
    )
    assert "Cristo Redentor" in [p.nome_da_parada for p in resultado.dias[0].paradas]
    assert [c.codigo for c in resultado.conflitos] == ["horario_funcionamento"]
    assert resultado.conflitos[0].ref == "p1"


def test_fechado_no_dia_usa_o_dia_da_semana_da_data_civil():
    linhas = ["segunda-feira: 09:00 – 18:00", "terça-feira: Fechado", "quarta-feira: 09:00 – 18:00"]
    assert fechado_no_dia(linhas, date(2026, 12, 1)) is True  # terça-feira
    assert fechado_no_dia(linhas, date(2026, 11, 30)) is False  # segunda-feira
    assert fechado_no_dia(None, date(2026, 12, 1)) is False  # sem dado do Google: nunca inventa


def test_validacao_estrita_nao_aceita_mais_aviso_de_ponto_nao_incluido():
    contexto = _contexto_com_ponto()
    saida = _saida()
    saida = saida.model_copy(
        update={
            "candidato": saida.candidato.model_copy(
                update={"avisos": [AvisoDoCandidato(problema="ponto_nao_incluido", mensagem="Cristo Redentor não coube.")]}
            )
        }
    )
    validar_candidato(contexto, saida, parcial=True)  # caminho antigo (assistente) continua aceitando
    with pytest.raises(CandidatoRejeitado) as erro:
        validar_candidato(contexto, saida, parcial=True, estrito_com_pontos=True)
    assert erro.value.codigo == "ponto_omitido"
    validar_candidato(contexto, saida, parcial=True, estrito_com_pontos=True, pontos_dispensados=frozenset({"cristo redentor"}))


def test_garantia_e_deterministica_e_nao_mexe_em_ponto_ja_presente():
    contexto = _contexto_com_ponto()
    obrigatorios = pontos_do_contexto(contexto)
    saida = aplicar_refs_de_pontos(_saida(paradas=[_parada(nome_da_parada="Cristo Redentor", ref_do_ponto="p1"), _segunda()]), obrigatorios)
    garantia = garantir_obrigatorios(contexto, saida, obrigatorios)
    assert garantia.saida == saida and garantia.ajustes == [] and garantia.conflitos == [] and garantia.incluidos == {"p1": (1, "cristo redentor")}


# --- aeroporto não informado -------------------------------------------------------------------------------------------


def test_aeroporto_nao_informado_nao_vira_atracao():
    contexto = _contexto()
    saida = _saida(
        paradas=[
            _parada(nome_da_parada="Aeroporto Internacional de Salvador"),
            _segunda(),
            _parada(ordem_no_dia=3, nome_da_parada="Chegada ao aeroporto", tipo_da_parada="chegada", hora_de_inicio="17:00:00", hora_de_fim="18:00:00"),
        ]
    )
    saneada, descartes = sanear_candidato(contexto, saida)
    assert [d.motivo for d in descartes] == ["aeroporto"]
    nomes = [p.nome_da_parada for p in saneada.candidato.dias[0].paradas]
    assert "Aeroporto Internacional de Salvador" not in nomes and "Chegada ao aeroporto" in nomes  # genérico em chegada fica


def test_aeroporto_informado_pode_ser_citado():
    contexto = _contexto()
    aeroporto = LugarDoContexto(
        id=uuid.uuid4(), nome_do_lugar="Aeroporto de Salvador", endereco_completo=None, cidade="Salvador", pais="Brasil",
        sigla_do_pais="BR", latitude=Decimal("-12.9"), longitude=Decimal("-38.3"),
    )
    contexto = contexto.model_copy(update={"viagem": contexto.viagem.model_copy(update={"aeroporto_de_chegada": aeroporto})})
    saida = _saida(paradas=[_parada(nome_da_parada="Aeroporto Internacional de Salvador"), _segunda()])
    _saneada, descartes = sanear_candidato(contexto, saida)
    assert descartes == []


# --- laço de recuperação e fim honesto ---------------------------------------------------------------------------------


def test_recuperacao_em_ate_3_rodadas_sem_o_teto_de_8_e_nao_repete_o_que_falhou(monkeypatch):
    memoria = _Memoria()
    # 2 vagas; 1ª rodada: uma confirma e outra não; 2ª rodada resolve a que faltou com outro nome
    saida = _saida(paradas=[_parada(), _segunda()])
    consultadas = _identificar(monkeypatch, {"Sugestao Boa", "Sugestao Outra"})
    substituir = _substituidor(
        [_sub("Sugestao Boa", ordem=1), _sub("Sugestao Ruim", ordem=2)],
        [_sub("Sugestao Outra", ordem=2)],
    )
    from app.repositorios.chamada_ia import ChamadaIARepository

    async def listar_chamadas(self, id_geracao, *, limite, deslocamento):
        return [c for c in memoria.chamadas if c.id_geracao == id_geracao][deslocamento : deslocamento + limite]

    monkeypatch.setattr(ChamadaIARepository, "listar", listar_chamadas)
    resultado = _gerar(monkeypatch, memoria, saida=saida, substituir=substituir)

    assert len(substituir.chamadas) == 2  # duas rodadas, em lote
    segundo_pedido = substituir.chamadas[1]["entrada"][-1]["content"]
    assert "Sugestao Ruim" in segundo_pedido  # o que já falhou entra em "nomes_ja_usados": a IA não o repete
    nomes = [p.nome_da_parada for p in resultado.dias[0].paradas]
    assert nomes == ["Sugestao Boa", "Sugestao Outra"]
    assert resultado.geracao.status_geracao == "concluida" and resultado.completa is True
    assert resultado.diagnostico.rodadas_de_recuperacao == 2
    ordens = sorted(c.ordem_da_chamada for c in memoria.chamadas)
    assert ordens == [1, 2, 3]  # ordem única por chamada (UNIQUE id_geracao, ordem)


def test_nao_consultada_e_reassociada_sem_gastar_ia(monkeypatch):
    memoria = _Memoria()
    consultadas = _identificar(monkeypatch, {"Mercado Modelo", "Elevador Lacerda"}, nao_consultar_na_1a={"Mercado Modelo", "Elevador Lacerda"})
    substituir = _substituidor()
    resultado = _gerar(monkeypatch, memoria, substituir=substituir)

    assert substituir.chamadas == []  # transitório: reconsulta o Google, não pede outra sugestão à IA
    assert len(consultadas) == 2 and sorted(consultadas[1]) == ["Elevador Lacerda", "Mercado Modelo"]
    assert all(p.id_lugar is not None for p in resultado.dias[0].paradas)
    assert resultado.geracao.status_geracao == "concluida" and resultado.completa is True


def test_falha_total_termina_bloqueada_com_pendencias_e_motivo_e_nunca_concluida(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, set())
    resultado = _gerar(monkeypatch, memoria)  # nenhuma confirmada, IA não traz substituta

    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == "locais_nao_confirmados"
    assert resultado.geracao.id_proposta_gerada == resultado.proposta.id  # o rascunho fica gravado
    assert resultado.completa is False
    assert {p.nome for p in resultado.pendencias} == {"Mercado Modelo", "Elevador Lacerda"}
    assert {p.motivo for p in resultado.pendencias} == {"nao_encontrado"}
    assert "INCOMPLETO" in resultado.avisos[0]
    assert memoria.geracoes[resultado.geracao.id].status_geracao == "bloqueada"
    assert memoria.geracoes[resultado.geracao.id].data_fim is not None


def test_orcamento_de_google_da_geracao_e_reservado_antes_das_ancoras(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, {"Mercado Modelo", "Elevador Lacerda"})
    vistos = []

    async def buscar(*_a, **_k):
        from app.mapas.uso import orcamento_atual

        vistos.append((orcamento_atual().maximo, orcamento_atual().definido))
        return Ancoras()

    monkeypatch.setattr("app.ia.orquestrador.buscar_ancoras", buscar)
    _gerar(monkeypatch, memoria)
    assert vistos == [(1 * 6 * 4 + 20, True)]  # dias × 6 paradas × 4 + base 20


def test_prompt_com_blocos_do_servidor_nao_altera_o_pedido_sem_eles():
    contexto = _contexto()
    sem = montar_geracao(contexto)
    com = montar_geracao(contexto, pontos_obrigatorios=[{"ref": "p1", "nome": "X", "cidade": "Y"}])
    assert "pontos_obrigatorios" not in sem.entrada[0].texto and "lugares_reais" not in sem.entrada[0].texto
    assert '"pontos_obrigatorios":[{"ref":"p1","nome":"X","cidade":"Y"}]' in com.entrada[0].texto


# --- conflito de distância (acréscimo do Maestro): em linha reta, sem Routes ----------------------------------------------


def _ancora_em(ref, nome, latitude, longitude):
    a = Ancoras()
    resultado = _resultado_do_google(nome)
    resultado.latitude, resultado.longitude = Decimal(latitude), Decimal(longitude)
    a.por_ref[ref] = Ancora(ref=ref, tipo_da_parada="atracao", cidade="Salvador", resultado=resultado)
    return a


def test_ponto_obrigatorio_longe_em_linha_reta_gera_conflito_de_distancia_sem_rotear(monkeypatch):
    memoria = _Memoria()
    ancoras = _ancora_em("a1", "Atracao Distante", "-22.90", "-43.20")  # ~1.200 km do ponto (-12.97, -38.50)
    saida = _saida(paradas=[_parada(nome_da_parada="Atracao Distante", ref_do_lugar="a1"), _segunda()])
    _identificar(monkeypatch, {"Atracao Distante", "Elevador Lacerda"})

    resultado = _gerar(monkeypatch, memoria, contexto=_contexto_com_ponto(), saida=saida, ancoras=ancoras)

    conflito = next(c for c in resultado.conflitos if c.codigo == "distancia")
    assert conflito.ref == "p1" and conflito.ponto == "Cristo Redentor"
    assert "em linha reta" in conflito.explicacao and "não o tempo de viagem" in conflito.explicacao
    assert "Atracao Distante" in conflito.explicacao
    tipos = [a.tipo for a in conflito.alternativas]
    assert "dia_dedicado" in tipos and "trocar_sugestao" in tipos
    assert resultado.diagnostico.requisicoes_google.get("routes", 0) == 0  # nenhuma chamada de rota
    # informativo: o ponto fica no roteiro, a geração conclui, o obrigatório continua "incluido"
    assert "Cristo Redentor" in [p.nome_da_parada for p in resultado.dias[0].paradas]
    assert resultado.completa is True and resultado.geracao.status_geracao == "concluida"
    assert [o.situacao for o in resultado.obrigatorios] == ["incluido"]


def test_ponto_perto_ou_sem_coordenada_conhecida_nao_gera_conflito_de_distancia(monkeypatch):
    memoria = _Memoria()
    ancoras = _ancora_em("a1", "Atracao Vizinha", "-12.98", "-38.51")  # ~1,5 km
    saida = _saida(paradas=[_parada(nome_da_parada="Atracao Vizinha", ref_do_lugar="a1"), _segunda()])
    _identificar(monkeypatch, {"Atracao Vizinha", "Elevador Lacerda"})
    resultado = _gerar(monkeypatch, memoria, contexto=_contexto_com_ponto(), saida=saida, ancoras=ancoras)
    assert [c.codigo for c in resultado.conflitos] == []
    # sem coordenada conhecida do outro local (IA nomeou por conta própria): nada é estimado nem inventado
    memoria = _Memoria()
    resultado = _gerar(monkeypatch, memoria, contexto=_contexto_com_ponto())
    assert [c.codigo for c in resultado.conflitos] == []


def test_limiar_de_distancia_e_configuravel(monkeypatch):
    memoria = _Memoria()
    ancoras = _ancora_em("a1", "Atracao Media", "-13.50", "-38.50")  # ~59 km
    saida = _saida(paradas=[_parada(nome_da_parada="Atracao Media", ref_do_lugar="a1"), _segunda()])
    _identificar(monkeypatch, {"Atracao Media", "Elevador Lacerda"})
    padrao = _gerar(monkeypatch, memoria, contexto=_contexto_com_ponto(), saida=saida, ancoras=ancoras)
    assert [c.codigo for c in padrao.conflitos] == []  # abaixo de 80 km
    memoria = _Memoria()
    estreito = _gerar(
        monkeypatch, memoria, contexto=_contexto_com_ponto(), saida=saida, ancoras=ancoras,
        configuracao=_configuracao(viagen_distancia_em_linha_reta_km=30),
    )
    assert [c.codigo for c in estreito.conflitos] == ["distancia"]
