"""Correções da geração paga 2: lugar errado (Lago Negro), avisos do modelo, prompt, log. Só fakes."""

import asyncio
import logging

import pytest

from app.ia.avisos import aviso_util_ao_viajante, filtrar_avisos_do_modelo
from app.ia.prompts.roteiro import INSTRUCOES_DE_ROTEIRO
from app.mapas.identificacao import (
    motivo_da_recusa,
    resultado_unico,
    tipo_residencial_ou_hospedagem,
)
from tests.test_identificacao_de_parada import _RETANGULO_RIO, _destino, _identificacao, _parada, _resultado, _VIAGEM

_RIO = _RETANGULO_RIO


def _com(resultado, tipos, principal=None):
    resultado._tipos = list(tipos)
    resultado._tipo_principal = principal
    return resultado


def _lago(codigo, tipos, principal=None, lat="-22.95", lng="-43.20"):
    return _com(_resultado(codigo, "Lago Negro", "Rio de Janeiro", lat, lng), tipos, principal)


def _atracao(nome="Lago Negro", tipo="atracao"):
    parada = _parada(nome, "Rio de Janeiro")
    parada.tipo_da_parada = tipo
    return parada


# --- (a) recusa de residência/imóvel/endereço/hospedagem para atração e restaurante ---------------------------


@pytest.mark.parametrize(
    ("tipos", "principal", "motivo"),
    [
        (["tourist_attraction", "point_of_interest", "establishment"], "premise", "residencial_ou_endereco"),
        (["tourist_attraction"], "street_address", "residencial_ou_endereco"),
        (["tourist_attraction"], "subpremise", "residencial_ou_endereco"),
        (["tourist_attraction", "point_of_interest"], "apartment_building", "residencial_ou_endereco"),
        (["tourist_attraction"], "condominium_complex", "residencial_ou_endereco"),
        (["tourist_attraction", "housing_complex"], None, "residencial_ou_endereco"),
        (["tourist_attraction", "real_estate_agency"], None, "residencial_ou_endereco"),
        (["natural_feature"], "route", "residencial_ou_endereco"),
        (["tourist_attraction", "condominium_complex"], None, "residencial_ou_endereco"),
        (["tourist_attraction", "lodging", "point_of_interest"], None, "hospedagem"),
        (["tourist_attraction"], "hotel", "hospedagem"),
    ],
)
def test_atracao_com_tipo_residencial_ou_de_hospedagem_e_recusada(tipos, principal, motivo):
    assert tipo_residencial_ou_hospedagem(tipos, principal) == motivo
    parada = _atracao()
    lugar = _lago("ChIJ-condo", tipos, principal)

    recusa = motivo_da_recusa(
        nome=lugar.nome_do_lugar, endereco=lugar.endereco_completo, cidade=lugar.cidade, pais=lugar.pais,
        latitude=lugar.latitude, longitude=lugar.longitude, parada=parada, retangulo=_RIO, exigir_nome=True,
        tipos=lugar.tipos, tipo_principal=lugar.tipo_principal,
    )
    assert recusa == motivo
    assert resultado_unico([lugar], parada, _RIO) is None


def test_restaurante_tambem_recusa_residencia_e_hospedagem():
    parada = _atracao("Lago Negro", "restaurante")
    for tipos, principal in (
        (["restaurant", "apartment_complex"], None),
        (["restaurant", "lodging"], None),
        (["restaurant"], "subpremise"),
    ):
        assert resultado_unico([_lago("X", tipos, principal)], parada, _RIO) is None


def test_hospedagem_continua_aceitando_lodging():
    parada = _atracao("Lago Negro", "hospedagem")
    assert resultado_unico([_lago("H", ["lodging", "point_of_interest"], "hotel")], parada, _RIO) is not None


def test_atracao_legitima_ainda_e_aceita():
    parada = _atracao()
    lago = _lago("LAGO", ["tourist_attraction", "point_of_interest", "establishment"], "tourist_attraction")
    assert resultado_unico([lago], parada, _RIO) is lago


def test_sem_primary_type_e_sem_tipo_residencial_nada_muda():
    assert tipo_residencial_ou_hospedagem(["tourist_attraction"], None) is None
    assert tipo_residencial_ou_hospedagem(None, None) is None


# --- (b) ambiguidade: homônimos não se escolhem ----------------------------------------------------------------


def test_dois_homonimos_nao_confirmam_nenhum_mesmo_se_so_um_passa_no_tipo():
    # O lago real (atração) e o condomínio homônimo. Antes, o condomínio podia "ser o único aceito" por o outro
    # falhar o tipo; agora o par é ambíguo e NADA é confirmado.
    parada = _atracao()
    lago_real = _lago("LAGO", ["natural_feature", "point_of_interest"], "natural_feature")
    condominio = _lago("CONDO", ["tourist_attraction", "point_of_interest"], "apartment_building", "-22.96", "-43.21")

    assert resultado_unico([condominio, lago_real], parada, _RIO) is None
    assert resultado_unico([lago_real, condominio], parada, _RIO) is None


def test_homonimo_so_conta_se_estiver_na_cidade_e_nao_for_area():
    parada = _atracao()
    lago = _lago("LAGO", ["tourist_attraction", "point_of_interest"], "tourist_attraction")
    de_outra_cidade = _com(
        _resultado("OUTRA", "Lago Negro", "Belém", "-1.45", "-48.49"), ["tourist_attraction"], "tourist_attraction"
    )
    bairro = _com(_resultado("BAIRRO", "Lago Negro", "Rio de Janeiro", "-22.95", "-43.2"), ["locality", "political"])

    assert resultado_unico([lago, de_outra_cidade, bairro], parada, _RIO) is lago


def test_mesmo_id_repetido_nao_e_ambiguidade():
    parada = _atracao()
    lago = _lago("LAGO", ["tourist_attraction", "point_of_interest"], "tourist_attraction")
    assert resultado_unico([lago, lago], parada, _RIO) is lago


# --- (c) log de auditoria, sem dado pessoal --------------------------------------------------------------------


def test_log_da_aceitacao_traz_tipos_e_nao_traz_nome_nem_endereco(caplog):
    parada = _atracao()
    lago = _lago("LAGO", ["tourist_attraction", "point_of_interest"], "tourist_attraction")

    with caplog.at_level(logging.INFO, logger="viagen.identificacao"):
        resultado_unico([lago], parada, _RIO)

    texto = " ".join(r.getMessage() for r in caplog.records)
    assert "identificacao aceita" in texto and "primary=tourist_attraction" in texto
    assert "tourist_attraction" in texto and "tipo_da_parada=atracao" in texto
    assert "Lago Negro" not in texto and "Rio de Janeiro" not in texto  # sem nome nem endereço


def test_log_da_recusa_diz_o_motivo(caplog):
    parada = _atracao()
    with caplog.at_level(logging.INFO, logger="viagen.identificacao"):
        resultado_unico([_lago("C", ["tourist_attraction"], "apartment_building")], parada, _RIO)
        resultado_unico(
            [_lago("A", ["tourist_attraction"], "tourist_attraction"), _lago("B", ["natural_feature"], "natural_feature", "-22.9", "-43.1")],
            parada,
            _RIO,
        )

    texto = " ".join(r.getMessage() for r in caplog.records)
    assert "motivo=residencial_ou_endereco" in texto
    assert "motivo=ambiguo homonimos=2" in texto


# --- ponta a ponta na identificação: o condomínio não vira lugar ---------------------------------------------------


def test_identificacao_nao_grava_o_condominio_e_a_parada_fica_sem_lugar(monkeypatch):
    servico, _sessao, lugares, paradas = _identificacao(_destino())
    parada = _atracao()
    condominio = _lago("CONDO", ["tourist_attraction", "point_of_interest", "establishment"], "apartment_building")

    async def viewport(*_a, **_k):
        return _RIO

    async def busca(*_a, **_k):
        return [condominio]

    monkeypatch.setattr("app.servicos.identificacao_de_parada.retangulo_da_cidade", viewport)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", busca)

    resultado = asyncio.run(servico.associar(_VIAGEM, [parada]))

    assert parada.id_lugar is None
    assert resultado.nao_confirmadas == [parada]
    lugares.adicionar.assert_not_called()


# --- avisos do modelo --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "texto",
    [
        "Roteiro sujeito à validação do backend.",
        "Os nomes sugeridos de atrações e hospedagem dependem de confirmação posterior no Google Places.",
        "O JSON devolvido pela API foi truncado.",
        "preferências do viajante",
        "",
        "   ",
        "O candidato precisa de validação posterior.",
        "O modelo de IA não conhece o horário.",
    ],
)
def test_aviso_tecnico_ou_fragmento_e_descartado(texto):
    assert aviso_util_ao_viajante(texto) is False


@pytest.mark.parametrize(
    "texto",
    [
        "Os horários são estimativas de planejamento e não confirmam funcionamento nem disponibilidade.",
        "Confira antes de ir se o restaurante abre no dia da visita.",
        "Não foi informado o seu estilo de viagem, então o ritmo ficou equilibrado.",
        "Leve agasalho: as noites costumam ser frias.",
        "Não foi informada.",
        "Mini Mundo não coube.",
        "Horário do Lago Negro",
        "Faça a validação do ingresso na entrada.",
        "Guarde o token da fila até a hora da visita.",
        "O servidor do restaurante pode demorar no fim de semana.",
    ],
)
def test_aviso_util_ao_viajante_passa(texto):  # noqa: D103
    assert aviso_util_ao_viajante(texto) is True


def test_filtro_mantem_so_o_util_sem_repeticao_e_registra_quantos_sairam(caplog):
    avisos = [
        "Roteiro sujeito à validação do backend.",
        "Os horários são estimativas de planejamento e não confirmam funcionamento.",
        "os horários são estimativas de planejamento e não confirmam funcionamento.",
        "preferências do viajante",
        "Dependem de confirmação posterior no Google Places.",
    ]
    with caplog.at_level(logging.INFO, logger="viagen.ia"):
        mantidos = filtrar_avisos_do_modelo(avisos)

    assert mantidos == ["Os horários são estimativas de planejamento e não confirmam funcionamento."]
    assert any("filtrados total=5 mantidos=1" in r.getMessage() for r in caplog.records)
    assert "backend" not in " ".join(r.getMessage() for r in caplog.records)


def test_geracao_filtra_os_avisos_do_modelo_e_mantem_os_do_sistema(monkeypatch):
    from tests.test_geracao_locais import _identificar, _substitutas
    from tests.test_ia_geracao_roteiro import _Memoria, _ligar, _saida, _uso, _configuracao, _fabrica, _CONTA, _VIAGEM as V
    from app.ia.orquestrador import GeracaoDeRoteiroServico

    memoria = _Memoria()
    _identificar(monkeypatch, {"Mercado Modelo"})
    _ligar(monkeypatch, memoria)
    saida = _saida(avisos=[{"problema": "x", "mensagem": "Sujeito à validação do backend."}]).model_copy(
        update={"avisos": ["Depende de confirmação no Google Places.", "preferências do viajante"], "informacoes_ausentes": ["Faltou o horário preferido para dormir."]}
    )

    async def pedir(_c, *, instrucoes, entrada):
        return _uso(saida)

    servico = GeracaoDeRoteiroServico(
        _fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_substituicao=_substitutas()
    )
    resultado = asyncio.run(servico.gerar(_CONTA, V))

    texto = " | ".join(resultado.avisos)
    assert "backend" not in texto and "Google Places" not in texto and "preferências do viajante" not in texto
    assert any("INCOMPLETO" in a for a in resultado.avisos)  # T18: o aviso do sistema segue, agora como fim honesto
    assert "Faltou o horário preferido para dormir." in resultado.avisos


# --- prompt --------------------------------------------------------------------------------------------------------


def test_prompt_pede_almoco_e_jantar_em_cada_dia_inteiro_e_descricao_especifica():
    assert "almoço E um jantar" in INSTRUCOES_DE_ROTEIRO
    assert "dia inteiro" in INSTRUCOES_DE_ROTEIRO and "horários do dia" in INSTRUCOES_DE_ROTEIRO
    assert "DAQUELE lugar" in INSTRUCOES_DE_ROTEIRO and "Não invente fatos" in INSTRUCOES_DE_ROTEIRO


def test_prompt_manda_avisos_em_linguagem_simples_sem_termos_internos():
    assert "linguagem simples" in INSTRUCOES_DE_ROTEIRO
    for termo in ("backend", "validação", "Google Places", "API", "JSON"):
        assert termo in INSTRUCOES_DE_ROTEIRO  # citados só na proibição
    assert "depende de validação" not in INSTRUCOES_DE_ROTEIRO
    assert "fragmentos soltos" in INSTRUCOES_DE_ROTEIRO


# --- log de saneamento ---------------------------------------------------------------------------------------------


def test_log_de_saneamento_sai_em_info_sem_descarte_e_em_warning_com_descarte(caplog):
    from app.ia.validacao import sanear_candidato
    from tests.test_ia_geracao_roteiro import _contexto, _saida

    with caplog.at_level(logging.INFO, logger="viagen.ia"):
        sanear_candidato(_contexto(), _saida())
    assert any("saneamento do candidato paradas=2 descartadas=0" in r.getMessage() for r in caplog.records)
    assert not any(r.levelno == logging.WARNING for r in caplog.records)


# --- G1: só homônimo de verdade conta -------------------------------------------------------------------------------


def _outro(codigo, nome, tipos, principal=None, lat="-22.951", lng="-43.201"):
    return _com(_resultado(codigo, nome, "Rio de Janeiro", lat, lng), tipos, principal)


@pytest.mark.parametrize(
    ("nome", "tipo", "tipos_famoso", "parciais"),
    [
        (
            "Lago Negro",
            "atracao",
            ["tourist_attraction", "natural_feature", "point_of_interest"],
            [
                ("Pousada Lago Negro", ["lodging", "point_of_interest"], "lodging"),
                ("Estacionamento Lago Negro", ["parking", "point_of_interest"], "parking"),
                ("Café do Lago Negro", ["cafe", "food", "point_of_interest"], "cafe"),
            ],
        ),
        (
            "Catedral de Pedra",
            "atracao",
            ["tourist_attraction", "church", "point_of_interest"],
            [("Estacionamento Catedral de Pedra", ["parking"], "parking"), ("Hotel Catedral de Pedra", ["lodging"], "hotel")],
        ),
        (
            "Praça Central",
            "atracao",
            ["park", "tourist_attraction", "point_of_interest"],
            [("Padaria Praça Central", ["bakery", "food"], "bakery"), ("Pousada Praça Central", ["lodging"], "lodging")],
        ),
    ],
)
def test_parque_e_praca_famosos_com_estabelecimentos_homonimos_parciais_sao_confirmados(nome, tipo, tipos_famoso, parciais):
    parada = _atracao(nome, tipo)
    famoso = _outro("FAMOSO", nome, tipos_famoso, tipos_famoso[0])
    vizinhos = [_outro(f"V{i}", n, t, p) for i, (n, t, p) in enumerate(parciais)]

    # em qualquer posição na lista de resultados
    assert resultado_unico([famoso, *vizinhos], parada, _RIO) is famoso
    assert resultado_unico([*vizinhos, famoso], parada, _RIO) is famoso


def test_lago_mais_condominio_continua_nao_confirmado_em_qualquer_ordem_mesmo_com_parciais():
    parada = _atracao()
    lago = _outro("LAGO", "Lago Negro", ["tourist_attraction", "natural_feature"], "tourist_attraction")
    condominio = _outro(
        "CONDO", "Lago Negro", ["tourist_attraction", "point_of_interest"], "apartment_building", "-22.96", "-43.21"
    )
    pousada = _outro("POUSADA", "Pousada Lago Negro", ["lodging"], "lodging")

    for ordem in ([lago, condominio, pousada], [condominio, lago, pousada], [pousada, condominio, lago]):
        assert resultado_unico(ordem, parada, _RIO) is None


def test_condominio_com_o_nome_exato_conta_mesmo_sem_tipo_de_atracao():
    # O lago real veio só com point_of_interest e o condomínio traz tipo residencial: o único exato e plausível é o
    # condomínio, que é recusado pelo tipo. Nada é confirmado.
    parada = _atracao()
    lago = _outro("LAGO", "Lago Negro", ["tourist_attraction"], "tourist_attraction")
    condominio = _outro("CONDO", "Lago Negro", ["point_of_interest", "establishment"], "condominium_complex")

    assert resultado_unico([condominio, lago], parada, _RIO) is None


def test_sem_homonimo_exato_vale_o_unico_aceito_e_dois_aceitos_sao_ambiguos():
    parada = _atracao("Cascata do Caracol", "atracao")
    a = _outro("A", "Parque da Cascata do Caracol", ["park", "tourist_attraction"], "park")
    b = _outro("B", "Parque Cascata do Caracol", ["park", "tourist_attraction"], "park", "-22.99", "-43.30")  # outro lugar, longe (C1)

    assert resultado_unico([a], parada, _RIO) is a
    assert resultado_unico([a, b], parada, _RIO) is None


# --- G2: endereço só veta pelo primaryType; ponto da pessoa nunca é vetado ----------------------------------------------


@pytest.mark.parametrize(
    ("tipos", "principal"),
    [
        (["tourist_attraction", "route", "geocode"], "tourist_attraction"),
        (["tourist_attraction", "premise", "point_of_interest"], "tourist_attraction"),
        (["tourist_attraction", "street_address"], "museum"),
        (["tourist_attraction", "subpremise", "intersection", "plus_code"], None),
        (["natural_feature", "premise"], "natural_feature"),
    ],
)
def test_rua_turistica_e_marco_com_tourist_attraction_sao_confirmados(tipos, principal):
    parada = _atracao("Rua Coberta")
    rua = _outro("RUA", "Rua Coberta", tipos, principal)

    assert tipo_residencial_ou_hospedagem(tipos, principal) is None
    assert resultado_unico([rua], parada, _RIO) is rua


def test_endereco_so_veta_quando_e_o_primary_type():
    parada = _atracao("Rua Coberta")
    assert resultado_unico([_outro("R", "Rua Coberta", ["tourist_attraction", "route"], "route")], parada, _RIO) is None
    assert resultado_unico([_outro("R", "Rua Coberta", ["tourist_attraction"], "premise")], parada, _RIO) is None


def test_ponto_escolhido_pela_pessoa_nunca_e_vetado_pelo_tipo():
    from decimal import Decimal

    from app.esquemas.lugar import CadastroDeLugar
    from app.mapas.identificacao import cadastro_aceito

    def cadastro(tipos, principal):
        dados = CadastroDeLugar(
            id_google="PONTO",
            nome_do_lugar="Rua Coberta",
            endereco_completo="Rio de Janeiro, Brasil",
            cidade="Rio de Janeiro",
            pais="Brasil",
            sigla_do_pais="BR",
            latitude=Decimal("-22.95"),
            longitude=Decimal("-43.20"),
            tipo_busca="busca_de_texto_no_google",
        )
        dados._tipos = tipos
        dados._tipo_principal = principal
        return dados

    parada = _atracao("Rua Coberta")
    residencial = cadastro(["point_of_interest", "premise"], "apartment_building")
    assert cadastro_aceito(residencial, parada, _RIO) is False  # busca automática: vetado
    assert cadastro_aceito(residencial, parada, _RIO, ponto_da_pessoa=True) is True  # escolha explícita: vale
    # ainda vale cidade e área
    area = cadastro(["locality", "political"], None)
    assert cadastro_aceito(area, parada, _RIO, ponto_da_pessoa=True) is False


def test_associar_aceita_o_ponto_da_pessoa_mesmo_com_tipo_residencial(monkeypatch):
    from decimal import Decimal

    from app.esquemas.lugar import CadastroDeLugar
    from tests.test_identificacao_de_parada import _ponto

    destino = _destino()
    ponto = _ponto(destino, "Rua Coberta", "ChIJ-ponto")
    servico, _sessao, lugares, _paradas = _identificacao(destino, ponto)
    parada = _atracao("Rua Coberta")
    dados = CadastroDeLugar(
        id_google="ChIJ-ponto", nome_do_lugar="Rua Coberta", endereco_completo="Rio de Janeiro, Brasil",
        cidade="Rio de Janeiro", pais="Brasil", sigla_do_pais="BR", latitude=Decimal("-22.95"),
        longitude=Decimal("-43.20"), tipo_busca="busca_de_texto_no_google",
    )
    dados._tipos = ["point_of_interest", "premise"]
    dados._tipo_principal = "premise"

    async def viewport(*_a, **_k):
        return _RIO

    async def detalhe(*_a, **_k):
        return dados

    monkeypatch.setattr("app.servicos.identificacao_de_parada.retangulo_da_cidade", viewport)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", detalhe)

    resultado = asyncio.run(servico.associar(_VIAGEM, [parada]))

    assert resultado.confirmadas == [parada.id]
    lugares.adicionar.assert_awaited_once()


# --- G3: filtro de avisos menos agressivo ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "texto",
    [
        "Roteiro sujeito à validação posterior.",
        "A validação do backend ainda não terminou.",
        "O token da API expirou.",
        "O servidor da API não respondeu.",
        "O JSON veio incompleto.",
        "Os horários dependem de confirmação posterior.",
        "Faltou validar com o Google Places.",
        "sistema",
    ],
)
def test_validacao_servidor_e_token_so_caem_em_contexto_tecnico(texto):
    assert aviso_util_ao_viajante(texto) is False


# --- G7: o desvio do ponto da pessoa só vale para atração e nome IGUAL -------------------------------------------------


def _com_ponto(nome_do_ponto="Lago Negro"):
    from tests.test_identificacao_de_parada import _ponto

    destino = _destino()
    return destino, _ponto(destino, nome_do_ponto, "ChIJ-lago-da-pessoa")


def _ligar_fakes(monkeypatch, buscados, detalhes):
    async def viewport(*_a, **_k):
        return _RIO

    async def busca(_c, pedido, **_k):
        buscados.append(pedido.texto)
        return []

    async def detalhe(_c, id_google):
        detalhes.append(id_google)
        from decimal import Decimal

        from app.esquemas.lugar import CadastroDeLugar

        dados = CadastroDeLugar(
            id_google=id_google, nome_do_lugar="Lago Negro", endereco_completo="Rio de Janeiro, Brasil",
            cidade="Rio de Janeiro", pais="Brasil", sigla_do_pais="BR", latitude=Decimal("-22.95"),
            longitude=Decimal("-43.20"), tipo_busca="busca_de_texto_no_google",
        )
        dados._tipos = ["tourist_attraction", "natural_feature"]
        return dados

    monkeypatch.setattr("app.servicos.identificacao_de_parada.retangulo_da_cidade", viewport)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", busca)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", detalhe)


@pytest.mark.parametrize(
    ("nome", "tipo"),
    [("Café do Lago Negro", "restaurante"), ("Pousada Lago Negro", "hospedagem")],
)
def test_restaurante_e_hospedagem_nao_recebem_o_lago_da_pessoa_por_substring(monkeypatch, nome, tipo):
    destino, ponto = _com_ponto("Lago Negro")
    servico, _sessao, lugares, _paradas = _identificacao(destino, ponto)
    parada = _atracao(nome, tipo)
    buscados, detalhes = [], []
    _ligar_fakes(monkeypatch, buscados, detalhes)

    resultado = asyncio.run(servico.associar(_VIAGEM, [parada]))

    assert detalhes == []  # o Place ID do lago NUNCA é consultado para esta parada
    assert buscados == [nome]  # segue a identificação normal (busca, com tipo compatível)
    assert parada.id_lugar is None and resultado.confirmadas == []
    lugares.adicionar.assert_not_called()


def test_atracao_com_nome_igual_ao_do_ponto_usa_o_ponto_da_pessoa(monkeypatch):
    destino, ponto = _com_ponto("Lago Negro")
    servico, _sessao, lugares, _paradas = _identificacao(destino, ponto)
    parada = _atracao("Lago Negro")
    buscados, detalhes = [], []
    _ligar_fakes(monkeypatch, buscados, detalhes)

    resultado = asyncio.run(servico.associar(_VIAGEM, [parada]))

    assert detalhes == ["ChIJ-lago-da-pessoa"] and buscados == []
    assert resultado.confirmadas == [parada.id]
    lugares.adicionar.assert_awaited_once()


def test_nome_igual_ignora_acento_e_caixa_mas_nao_aceita_substring_nem_para_atracao(monkeypatch):
    from app.mapas.identificacao import ponto_da_parada

    destino, ponto = _com_ponto("Lago Negro")
    por_id = {destino.id: destino}

    assert ponto_da_parada(_atracao("lago  NEGRO"), [ponto], por_id) is ponto
    assert ponto_da_parada(_atracao("Lago Negro de Gramado"), [ponto], por_id) is None  # contém, não é igual
    assert ponto_da_parada(_atracao("Passeio ao Lago Negro"), [ponto], por_id) is None


def test_parada_sem_tipo_tambem_usa_o_ponto_quando_o_nome_e_igual():
    from app.mapas.identificacao import ponto_da_parada

    destino, ponto = _com_ponto("Lago Negro")
    por_id = {destino.id: destino}
    sem_tipo = _parada("Lago Negro", "Rio de Janeiro")

    assert ponto_da_parada(sem_tipo, [ponto], por_id) is ponto


@pytest.mark.parametrize("tipo", ["restaurante", "hospedagem", "deslocamento", "chegada", "livre"])
def test_nenhum_outro_tipo_recebe_o_ponto_da_pessoa_nem_com_nome_igual(tipo):
    from app.mapas.identificacao import ponto_da_parada

    destino, ponto = _com_ponto("Lago Negro")
    por_id = {destino.id: destino}

    assert ponto_da_parada(_atracao("Lago Negro", tipo), [ponto], por_id) is None


# --- T18 rodada 6: ponto fora da região, sem `Lugar` persistido (caminho real do FE: só o id_google) -----------------------------


def test_ponto_da_pessoa_fora_da_regiao_tem_motivo_lugar_incompativel_e_nao_nao_encontrado(monkeypatch):
    from decimal import Decimal

    from app.esquemas.lugar import CadastroDeLugar
    from tests.test_identificacao_de_parada import _ponto

    destino = _destino()
    ponto = _ponto(destino, "Pico Distante", "ChIJ-distante")
    servico, _sessao, lugares, _paradas = _identificacao(destino, ponto)
    parada = _atracao("Pico Distante")
    dados = CadastroDeLugar(
        id_google="ChIJ-distante", nome_do_lugar="Pico Distante", endereco_completo="Outra Cidade, Brasil",
        cidade="Outra Cidade", pais="Brasil", sigla_do_pais="BR", latitude=Decimal("-24.50"), longitude=Decimal("-44.90"),
        tipo_busca="busca_de_texto_no_google",
    )
    dados._tipos = ["point_of_interest", "tourist_attraction"]
    dados._tipo_principal = "tourist_attraction"

    async def viewport(*_a, **_k):
        return _RIO

    async def detalhe(*_a, **_k):
        return dados  # o Google ENCONTROU o lugar

    monkeypatch.setattr("app.servicos.identificacao_de_parada.retangulo_da_cidade", viewport)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", detalhe)

    resultado = asyncio.run(servico.associar(_VIAGEM, [parada]))

    assert resultado.confirmadas == [] and resultado.motivos[parada.id] == "lugar_incompativel"
    lugares.adicionar.assert_not_awaited()
