"""Resolução geográfica de paradas (Tarefa 13, E1). Google simulado por fixtures: nenhuma chamada paga.

As fixtures reproduzem o FORMATO das respostas do Places (Text Search, máscara de identificação). Três delas vêm
da prova mínima real de 24/11/2026 (Coliseu pt-BR, Gruta do Lago Azul, Casa do João em Bonito, e o viewport de
Bonito). As demais são SINTÉTICAS (nomes e tipos plausíveis, coordenadas aproximadas) e valem para provar as
regras de aceite e recusa, não a taxa real de acerto: essa vem da bateria real, com o Tester.
"""

import asyncio
import uuid
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest

from app.configuracao import Configuracao
from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.mapas import cliente as mapas
from app.mapas.erros import GoogleMapsIndisponivel
from app.mapas.identificacao import resultado_unico
from app.mapas.pontos import ContextoDaCidade, ler_contexto
from app.mapas.resolucao import (
    LIMIAR_DE_NOME_BRANDO,
    RAIO_REGIONAL_KM,
    Regiao,
    aceito_na_regiao,
    alvos_do_nome,
    distancia_em_km,
    parece_bar_ou_balada,
    plano_de_consultas,
    tipo_corrigido,
)
from app.mapas.texto import normalizar, similaridade_de_nome, variantes_do_nome
from app.mapas.uso import consulta_interna, definir_cobranca, restaurar_cobranca
from app.modelos.destino import Destino
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.servicos.identificacao_de_parada import IdentificacaoDeParada

_VIAGEM = uuid.uuid4()
_DIA = uuid.uuid4()

# --------------------------------------------------------------------------------------------------------------
# Cidades (viewport, centro, estado, país). Bonito: viewport e centro REAIS da prova mínima.
# --------------------------------------------------------------------------------------------------------------
_CIDADES = {
    "Roma": ContextoDaCidade((41.76, 12.36, 42.05, 12.65), (41.8933, 12.4829), "Lazio", "IT"),
    "Bonito": ContextoDaCidade(
        (-21.142571, -56.512244, -21.105269, -56.469444), (-21.128210, -56.487894), "Mato Grosso do Sul", "BR", "MS"
    ),
    "Rio de Janeiro": ContextoDaCidade((-23.08, -43.80, -22.74, -43.10), (-22.9068, -43.1729), "Rio de Janeiro", "BR", "RJ"),
    "Tiradentes": ContextoDaCidade((-21.12, -44.19, -21.10, -44.16), (-21.1103, -44.1745), "Minas Gerais", "BR", "MG"),
}
_PAISES = {"Roma": "Itália", "Bonito": "Brasil", "Rio de Janeiro": "Brasil", "Tiradentes": "Brasil"}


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


def _r(
    codigo: str,
    nome: str,
    cidade: str,
    latitude: str,
    longitude: str,
    tipos: list[str],
    principal: str | None = None,
    pais: str = "Brasil",
    endereco: str | None = None,
) -> ResultadoDePesquisa:
    resultado = ResultadoDePesquisa(
        id_google=codigo,
        nome_do_lugar=nome,
        endereco_completo=endereco or f"{cidade}, {pais}",
        cidade=cidade,
        pais=pais,
        latitude=Decimal(latitude),
        longitude=Decimal(longitude),
    )
    resultado._tipos = tipos
    resultado._tipo_principal = principal or (tipos[0] if tipos else None)
    return resultado


def _parada(nome: str, cidade: str, tipo: str | None = "atracao", nome_local: str | None = None) -> Parada:
    parada = Parada(
        id=uuid.uuid4(),
        id_do_dia=_DIA,
        ordem_no_dia=1,
        nome_da_parada=nome,
        cidade=cidade,
        pais=_PAISES[cidade],
        tipo_da_parada=tipo,
    )
    parada.nome_local = nome_local
    return parada


def _destino(cidade: str) -> Destino:
    return Destino(
        id=uuid.uuid4(),
        id_da_viagem=_VIAGEM,
        ordem_do_destino=1,
        nome_destino=cidade,
        cidade=cidade,
        pais=_PAISES[cidade],
        sigla_do_pais=_CIDADES[cidade].sigla_do_pais,
        id_google_cidade=f"ChIJ-{cidade}",
    )


def _servico(cidade: str):
    destino = _destino(cidade)
    sessao, lugares, paradas, destinos, pontos = (AsyncMock() for _ in range(5))
    lugares.buscar_por_ids.return_value = []
    lugares.buscar_por_id_google.return_value = None
    destinos.listar.return_value = [destino]
    pontos.listar_dos_destinos.return_value = []

    async def guardar(lugar: Lugar) -> Lugar:
        lugar.id = lugar.id or uuid.uuid4()
        return lugar

    lugares.adicionar.side_effect = guardar
    return IdentificacaoDeParada(sessao, lugares, paradas, destinos, pontos, _configuracao()), lugares


class _GoogleDeFixtures:
    """Text Search simulado: devolve a lista da fixture cujo texto normalizado bate; registra cada consulta."""

    def __init__(self, respostas: dict[str, list[ResultadoDePesquisa]]) -> None:
        self.respostas = {normalizar(chave): valor for chave, valor in respostas.items()}
        self.consultas: list[dict] = []
        self.autocompletes: list[str] = []

    async def pesquisar(self, _configuracao, pedido, para_identificacao=False):
        self.consultas.append(
            {
                "texto": pedido.texto,
                "destino": pedido.destino,
                "idioma": getattr(pedido, "idioma", None),
                "regiao": getattr(pedido, "codigo_de_regiao", None),
                "vies": pedido.raio_metros,
            }
        )
        return list(self.respostas.get(normalizar(pedido.texto), []))


def _resolver(monkeypatch, cidade: str, parada: Parada, respostas, autocomplete=None):
    google = _GoogleDeFixtures(respostas)
    contexto = _CIDADES[cidade]

    async def viewport(*_a, **_k):
        return contexto.retangulo

    async def sem_autocomplete(*_a, **_k):
        google.autocompletes.append("chamado")
        return autocomplete or []

    modulo = "app.servicos.identificacao_de_parada"
    monkeypatch.setattr(f"{modulo}.retangulo_da_cidade", viewport)
    monkeypatch.setattr(f"{modulo}.obter_cliente", lambda _c: object())  # nenhum cliente HTTP real (nem laço de eventos preso)
    monkeypatch.setattr(f"{modulo}.contexto_em_cache", lambda _codigo: contexto)
    monkeypatch.setattr(f"{modulo}.pesquisar_no_google", google.pesquisar)
    monkeypatch.setattr(f"{modulo}.autocompletar_lugar", sem_autocomplete)
    servico, lugares = _servico(cidade)
    resultado = asyncio.run(servico.associar(_VIAGEM, [parada]))
    return resultado, google, parada, lugares


# --------------------------------------------------------------------------------------------------------------
# Texto: normalização única, similaridade entre idiomas, variantes
# --------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("ia", "google"),
    [
        ("Coliseu", "Colosseum"),
        ("Coliseu", "Colosseo"),
        ("Coliseo", "Coliseu"),  # erro de digitação
        ("Fontana di Trevi", "Trevi Fountain"),
        ("Foro Romano", "Roman Forum"),
        ("Panteão", "Pantheon"),
        ("Gruta do Lago Azul", "Gruta do Lago Azul"),
        ("Confeiteria Colombo", "Confeitaria Colombo"),
        ("Igreja Matris de Santo Antonio", "Igreja Matriz de Santo Antônio"),
        ("Pantanal Grill", "Restaurante Pantanal Grill"),
    ],
)
def test_nomes_do_mesmo_lugar_em_idiomas_ou_grafias_diferentes_se_parecem(ia, google):
    assert similaridade_de_nome(ia, google) >= 0.8


@pytest.mark.parametrize(
    ("ia", "google"),
    [
        ("Casa do João", "Casa da Maria"),
        ("Coliseu", "Circo Massimo"),
        ("Bar", "Bar do Zé"),  # palavra única curta não ganha o piso de contenção
        ("Roscioli", "Armando al Pantheon"),
        ("Museu do Amanhã", "Museu de Arte do Rio"),
    ],
)
def test_nomes_de_lugares_diferentes_nao_se_confundem(ia, google):
    assert similaridade_de_nome(ia, google) < 0.8


def test_variantes_removem_prefixo_de_atividade_e_sufixos_descritivos():
    assert variantes_do_nome("Flutuação no Rio da Prata") == ["Rio da Prata"]
    assert variantes_do_nome("Almoço Restaurante Pantanal Grill")[0] == "Restaurante Pantanal Grill"
    assert variantes_do_nome("Panteão e entorno da Piazza della Rotonda") == ["Panteão"]
    assert variantes_do_nome("Pão de Açúcar") == []  # nada a limpar: sem variante inútil
    assert "Coliseu" not in variantes_do_nome("Coliseu")


def test_normalizacao_tem_fonte_unica():
    from app.mapas import identificacao, pesquisa, pontos, texto

    assert identificacao.normalizar is texto.normalizar
    assert pesquisa._sem_acento is texto.sem_acento
    assert pontos._sem_acento is texto.sem_acento
    assert identificacao.menciona_cidade is texto.menciona_cidade
    assert normalizar("  AÇÚCAR   Café ") == "acucar cafe"


def test_hospedagem_tem_fonte_unica_de_tipos():
    from app.mapas import identificacao, pesquisa, tipos

    assert identificacao._TIPOS_DE_HOSPEDAGEM is tipos.HOSPEDAGEM
    assert pesquisa._HOSPEDAGEM is tipos.HOSPEDAGEM


# --------------------------------------------------------------------------------------------------------------
# Região: viewport real de Bonito, raio de 60 km, só atração natural/turística
# --------------------------------------------------------------------------------------------------------------
def test_ler_contexto_traz_centro_estado_e_pais_da_mesma_leitura():
    corpo = {
        "viewport": {
            "low": {"latitude": -21.142571443438953, "longitude": -56.51224362794341},
            "high": {"latitude": -21.105269106333772, "longitude": -56.4694446010173},
        },
        "location": {"latitude": -21.1282098, "longitude": -56.4878942},
        "addressComponents": [
            {"longText": "Bonito", "types": ["locality", "political"]},
            {"longText": "Mato Grosso do Sul", "shortText": "MS", "types": ["administrative_area_level_1", "political"]},
            {"longText": "Brazil", "shortText": "BR", "types": ["country", "political"]},
        ],
    }
    contexto = ler_contexto(corpo)
    assert contexto.estado == "Mato Grosso do Sul"
    assert contexto.sigla_do_pais == "BR"
    assert contexto.centro == pytest.approx((-21.1282098, -56.4878942))
    assert contexto.retangulo[0] < contexto.retangulo[2]
    sem_extras = ler_contexto({"viewport": corpo["viewport"]})  # centro/estado ausentes não derrubam a leitura
    assert sem_extras.centro is None and sem_extras.estado is None


def test_gruta_do_lago_azul_esta_fora_do_viewport_urbano_mas_dentro_do_raio():
    """D-c da prova mínima: a Gruta (-21,145 / -56,591) fica fora do viewport de ~4 km e a 10 km do centro."""

    regiao = Regiao(
        centro=(-21.128210, -56.487894),
        retangulo=_CIDADES["Bonito"].retangulo,
        estado="Mato Grosso do Sul",
        sigla_do_pais="BR",
    )
    assert 9 < distancia_em_km(regiao.centro, (-21.145, -56.591)) < 12
    assert aceito_na_regiao(
        regiao, -21.145, -56.591, "atracao", ["tourist_attraction", "point_of_interest"], nomes=("Gruta do Lago Azul",)
    )


@pytest.mark.parametrize(
    ("latitude", "longitude", "tipo", "tipos", "esperado"),
    [
        (-21.145, -56.591, "atracao", ["natural_feature"], True),
        (-21.145, -56.591, "restaurante", ["restaurant"], False),  # restaurante preso à cidade
        (-21.145, -56.591, "hospedagem", ["lodging"], False),
        (-21.145, -56.591, "atracao", [], False),  # sem tipos do Google não há como julgar
        (-21.145, -56.591, "atracao", ["store"], False),  # não é atração natural/turística
        (-21.145, -56.591, None, ["tourist_attraction"], False),  # parada sem tipo segue a regra estrita
        (-20.40, -56.50, "atracao", ["tourist_attraction"], False),  # ~80 km: fora do raio de 60 km
    ],
)
def test_aceite_regional_so_vale_para_atracao_natural_ou_turistica_dentro_do_raio(latitude, longitude, tipo, tipos, esperado):
    regiao = Regiao(centro=(-21.128210, -56.487894), sigla_do_pais="BR")
    assert RAIO_REGIONAL_KM == 60.0
    assert aceito_na_regiao(regiao, latitude, longitude, tipo, tipos) is esperado


def test_ponto_escolhido_pela_pessoa_nao_exige_tipo_mas_continua_preso_ao_raio():
    regiao = Regiao(centro=(-21.128210, -56.487894))
    assert aceito_na_regiao(regiao, -21.145, -56.591, "atracao", None, ponto_da_pessoa=True)
    assert not aceito_na_regiao(regiao, -20.40, -56.50, "atracao", None, ponto_da_pessoa=True)
    assert not aceito_na_regiao(None, -21.145, -56.591, "atracao", ["tourist_attraction"])


# --------------------------------------------------------------------------------------------------------------
# Plano de tentativas
# --------------------------------------------------------------------------------------------------------------
def test_plano_de_consultas_segue_a_ordem_e_respeita_o_teto():
    roma = Regiao(sigla_do_pais="IT")
    plano = plano_de_consultas("Coliseu", "Colosseo", roma)
    assert [c.origem for c in plano] == ["original", "nome_local", "autocomplete"]
    assert plano[0].idioma == "pt-BR" and plano[1].idioma == "it"
    assert plano[1].texto == "Colosseo" and plano[2].autocomplete

    bonito = plano_de_consultas("Flutuação no Rio da Prata", None, Regiao(sigla_do_pais="BR"))
    assert [c.origem for c in bonito] == ["original", "variante", "autocomplete"]  # país de língua da pessoa: sem 3ª busca

    longo = plano_de_consultas("Almoço no Roscioli Salumeria", "Roscioli", roma)
    assert len(longo) <= 4  # teto de tentativas por parada


def test_alvos_incluem_nome_local_e_variantes_sem_repetir_o_original():
    alvos = alvos_do_nome("Flutuação no Rio da Prata", "Recanto Ecológico Rio da Prata")
    assert "Recanto Ecológico Rio da Prata" in alvos and "Rio da Prata" in alvos
    assert normalizar("Flutuação no Rio da Prata") not in [normalizar(a) for a in alvos]


# --------------------------------------------------------------------------------------------------------------
# Pipeline completo (IdentificacaoDeParada) com fixtures: ROMA
# --------------------------------------------------------------------------------------------------------------
_COLISEU = _r(
    "ChIJ-colosseo", "Coliseu", "Roma", "41.890210", "12.492231",
    ["historical_landmark", "tourist_attraction", "point_of_interest"], pais="Itália",
)
_TREVI = _r("ChIJ-trevi", "Trevi Fountain", "Roma", "41.900932", "12.483313", ["fountain", "tourist_attraction"], pais="Itália")
_PANTHEON = _r("ChIJ-pantheon", "Pantheon", "Roma", "41.898611", "12.476873", ["historical_landmark", "tourist_attraction"], pais="Itália")


def test_roma_coliseu_pt_br_confirma_na_primeira_busca_com_vies_e_regiao(monkeypatch):
    resultado, google, parada, _lugares = _resolver(monkeypatch, "Roma", _parada("Coliseu", "Roma"), {"Coliseu": [_COLISEU]})
    assert resultado.confirmadas == [parada.id] and not resultado.nao_confirmadas
    assert len(google.consultas) == 1  # 1ª tentativa resolveu: 1 requisição
    consulta = google.consultas[0]
    assert consulta["idioma"] == "pt-BR" and consulta["regiao"] == "IT"
    assert consulta["vies"] == 30000  # viés geográfico em torno do centro de Roma
    assert consulta["destino"] == "Roma, Lazio, Itália"


def test_roma_coliseu_devolvido_como_colosseum_ainda_e_confirmado(monkeypatch):
    colosseum = _r(
        "ChIJ-colosseo", "Colosseum", "Roma", "41.890210", "12.492231", ["historical_landmark", "tourist_attraction"], pais="Itália"
    )
    resultado, _g, parada, _l = _resolver(monkeypatch, "Roma", _parada("Coliseu", "Roma"), {"Coliseu": [colosseum]})
    assert resultado.confirmadas == [parada.id]  # a regra lexical antiga recusava ("coliseu" x "colosseum")


def test_roma_coliseo_com_erro_de_digitacao_acha_pelo_nome_local_no_idioma_do_pais(monkeypatch):
    colosseo = _r(
        "ChIJ-colosseo", "Colosseo", "Roma", "41.890210", "12.492231", ["historical_landmark", "tourist_attraction"], pais="Itália"
    )
    respostas = {"Coliseo": [], "Colosseo": [colosseo]}
    resultado, google, parada, _l = _resolver(monkeypatch, "Roma", _parada("Coliseo", "Roma", nome_local="Colosseo"), respostas)
    assert resultado.confirmadas == [parada.id]
    assert [c["texto"] for c in google.consultas] == ["Coliseo", "Colosseo"]
    assert google.consultas[1]["idioma"] == "it"


def test_roma_coliseo_sem_nome_local_cai_no_autocomplete_e_o_detalhe_e_validado(monkeypatch):
    """Última tentativa: o autocomplete tolera o erro de digitação; o candidato passa pelas mesmas validações."""

    from app.esquemas.lugar import CadastroDeLugar
    from app.mapas.pesquisa import SugestaoDeLugar

    cadastro = CadastroDeLugar(
        id_google="ChIJ-colosseo",
        nome_do_lugar="Colosseo",
        endereco_completo="Piazza del Colosseo, Roma",
        cidade="Roma",
        pais="Itália",
        sigla_do_pais="IT",
        latitude=Decimal("41.890210"),
        longitude=Decimal("12.492231"),
        tipo_busca="busca_de_texto_no_google",
    )
    cadastro._tipos = ["historical_landmark", "tourist_attraction"]
    cadastro._tipo_principal = "historical_landmark"

    async def detalhe(*_a, **_k):
        return cadastro

    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", detalhe)
    sugestoes = [SugestaoDeLugar("ChIJ-colosseo", "Colosseo", ["tourist_attraction"])]
    resultado, google, parada, _l = _resolver(
        monkeypatch, "Roma", _parada("Coliseo", "Roma"), {"Coliseo": []}, autocomplete=sugestoes
    )
    assert resultado.confirmadas == [parada.id]
    assert google.autocompletes == ["chamado"]


def test_roma_fontana_di_trevi_e_panteao_em_outra_lingua(monkeypatch):
    resultado, _g, parada, _l = _resolver(monkeypatch, "Roma", _parada("Fontana di Trevi", "Roma"), {"Fontana di Trevi": [_TREVI]})
    assert resultado.confirmadas == [parada.id]
    resultado, _g, parada, _l = _resolver(
        monkeypatch,
        "Roma",
        _parada("Panteão e entorno da Piazza della Rotonda", "Roma"),
        {"Panteão e entorno da Piazza della Rotonda": [], "Panteão": [_PANTHEON]},
    )
    assert resultado.confirmadas == [parada.id]  # 2ª tentativa: variante limpa "Panteão"


def test_roma_bairro_e_aceito_como_passeio_quando_o_nome_confere_de_forma_estrita(monkeypatch):
    """M8 (C4): Trastevere (`neighborhood, political`) vale para uma parada de passeio/atração."""

    trastevere = _r("ChIJ-trastevere", "Trastevere", "Roma", "41.8890", "12.4690", ["neighborhood", "political"], pais="Itália")
    resultado, _g, parada, lugares = _resolver(
        monkeypatch, "Roma", _parada("Bairro de Trastevere", "Roma"), {"Bairro de Trastevere": [], "Trastevere": [trastevere]}
    )
    assert resultado.confirmadas == [parada.id]
    assert lugares.adicionar.await_args.args[0].id_google == "ChIJ-trastevere"


def test_bairro_de_nome_diferente_ou_para_restaurante_continua_recusado(monkeypatch):
    monteverde = _r("ChIJ-monteverde", "Monteverde", "Roma", "41.8800", "12.4600", ["neighborhood", "political"], pais="Itália")
    resultado, _g, parada, _l = _resolver(
        monkeypatch, "Roma", _parada("Bairro de Trastevere", "Roma"), {"Bairro de Trastevere": [monteverde], "Trastevere": [monteverde]}
    )
    assert resultado.nao_confirmadas == [parada]  # nome diferente: nunca "o único bairro devolvido"
    trastevere = _r("ChIJ-trastevere", "Trastevere", "Roma", "41.8890", "12.4690", ["neighborhood", "political"], pais="Itália")
    resultado, _g, parada, _l = _resolver(monkeypatch, "Roma", _parada("Trastevere", "Roma", "restaurante"), {"Trastevere": [trastevere]})
    assert resultado.nao_confirmadas == [parada]  # bairro só vale para atração/passeio


def test_roma_restaurante_homonimo_de_outra_cidade_nao_e_associado(monkeypatch):
    milao = _r("ChIJ-milao", "Roscioli", "Milão", "45.4642", "9.1900", ["restaurant"], pais="Itália")
    resultado, _g, parada, _l = _resolver(monkeypatch, "Roma", _parada("Roscioli", "Roma", "restaurante"), {"Roscioli": [milao]})
    assert resultado.nao_confirmadas == [parada] and parada.id_lugar is None


# --------------------------------------------------------------------------------------------------------------
# BONITO-MS
# --------------------------------------------------------------------------------------------------------------
_GRUTA = _r(
    "ChIJ-gruta", "Gruta do Lago Azul", "Bonito", "-21.145", "-56.591", ["tourist_attraction", "point_of_interest"],
    endereco="Rodovia Frida Garzella dos Santos, KM 20 Rural - Bonito, MS, 79290-000",
)
_CASA_DO_JOAO = _r(
    "ChIJ-casa", "Casa do João", "Bonito", "-21.128", "-56.482", ["family_restaurant", "restaurant", "food"],
    endereco="R. Cel. Nelson Felício dos Santos, 664 - Centro, Bonito - MS, 79290-000",
)


def test_bonito_gruta_do_lago_azul_fora_do_viewport_e_aceita_pelo_raio(monkeypatch):
    resultado, google, parada, _l = _resolver(
        monkeypatch, "Bonito", _parada("Gruta do Lago Azul", "Bonito"), {"Gruta do Lago Azul": [_GRUTA]}
    )
    assert resultado.confirmadas == [parada.id]
    assert google.consultas[0]["destino"] == "Bonito, Mato Grosso do Sul, Brasil"  # estado no texto da busca


def test_bonito_rio_da_prata_em_jardim_vem_pelo_nome_oficial_e_mantem_o_rotulo_do_municipio(monkeypatch):
    recanto = _r(
        "ChIJ-prata", "Recanto Ecológico Rio da Prata", "Jardim", "-21.30", "-56.70", ["tourist_attraction", "natural_feature"],
        endereco="Estrada Vicinal, Jardim - MS",
    )
    parada = _parada("Flutuação no Rio da Prata", "Bonito", nome_local="Recanto Ecológico Rio da Prata")
    respostas = {"Flutuação no Rio da Prata": [], "Rio da Prata": [], "Recanto Ecológico Rio da Prata": [recanto]}
    resultado, google, parada, lugares = _resolver(monkeypatch, "Bonito", parada, respostas)
    assert resultado.confirmadas == [parada.id]
    gravado = lugares.adicionar.await_args.args[0]
    assert gravado.cidade == "Jardim"  # o rótulo do município real fica no lugar, não o de Bonito
    assert len(google.consultas) <= 4


def test_bonito_buraco_das_araras_em_jardim_e_aceito_no_raio(monkeypatch):
    buraco = _r("ChIJ-araras", "Buraco das Araras", "Jardim", "-21.41", "-56.54", ["tourist_attraction", "natural_feature"], endereco="Jardim - MS")
    resultado, _g, parada, _l = _resolver(monkeypatch, "Bonito", _parada("Buraco das Araras", "Bonito"), {"Buraco das Araras": [buraco]})
    assert resultado.confirmadas == [parada.id]


def test_bonito_homonimos_de_outros_estados_nao_sao_escolhidos(monkeypatch):
    pe = _r("ChIJ-pe", "Casa do João", "Bonito", "-8.47", "-35.72", ["restaurant"], endereco="Bonito - PE")
    ba = _r("ChIJ-ba", "Casa do João", "Bonito", "-11.97", "-41.27", ["restaurant"], endereco="Bonito - BA")
    pa = _r("ChIJ-pa", "Casa do João", "Bonito", "-1.37", "-47.31", ["restaurant"], endereco="Bonito - PA")
    resultado, _g, parada, lugares = _resolver(
        monkeypatch, "Bonito", _parada("Casa do João", "Bonito", "restaurante"), {"Casa do João": [pe, ba, _CASA_DO_JOAO, pa]}
    )
    assert resultado.confirmadas == [parada.id]
    assert lugares.adicionar.await_args.args[0].id_google == "ChIJ-casa"  # o de Bonito-MS, não o primeiro


def test_bonito_so_homonimos_de_outros_estados_fica_pendente(monkeypatch):
    pe = _r("ChIJ-pe", "Gruta Azul", "Bonito", "-8.47", "-35.72", ["tourist_attraction"], endereco="Bonito - PE")
    resultado, _g, parada, _l = _resolver(monkeypatch, "Bonito", _parada("Gruta Azul", "Bonito"), {"Gruta Azul": [pe]})
    assert resultado.nao_confirmadas == [parada] and parada.id_lugar is None


def test_bonito_restaurante_em_municipio_vizinho_nao_vale_mesmo_dentro_do_raio(monkeypatch):
    jardim = _r("ChIJ-jardim", "Restaurante Tapera", "Jardim", "-21.48", "-56.14", ["restaurant"], endereco="Jardim - MS")
    perto = _r("ChIJ-perto", "Restaurante Tapera", "Jardim", "-21.30", "-56.60", ["restaurant"], endereco="Jardim - MS")
    resultado, _g, parada, _l = _resolver(
        monkeypatch, "Bonito", _parada("Restaurante Tapera", "Bonito", "restaurante"), {"Restaurante Tapera": [jardim, perto]}
    )
    assert resultado.nao_confirmadas == [parada]


def test_bonito_almoco_com_prefixo_de_atividade_acha_pela_variante(monkeypatch):
    pantanal = _r("ChIJ-pantanal", "Pantanal Grill", "Bonito", "-21.126", "-56.484", ["restaurant"], endereco="Centro, Bonito - MS")
    parada = _parada("Almoço Restaurante Pantanal Grill", "Bonito", "restaurante")
    respostas = {"Almoço Restaurante Pantanal Grill": [], "Restaurante Pantanal Grill": [pantanal]}
    resultado, google, parada, _l = _resolver(monkeypatch, "Bonito", parada, respostas)
    assert resultado.confirmadas == [parada.id]
    assert [c["texto"] for c in google.consultas] == ["Almoço Restaurante Pantanal Grill", "Restaurante Pantanal Grill"]


# --------------------------------------------------------------------------------------------------------------
# RIO e TIRADENTES
# --------------------------------------------------------------------------------------------------------------
def test_rio_atracao_e_comercio_com_digitacao_e_sem_acento(monkeypatch):
    cristo = _r("ChIJ-cristo", "Cristo Redentor", "Rio de Janeiro", "-22.9519", "-43.2105", ["tourist_attraction", "historical_landmark"])
    colombo = _r(
        "ChIJ-colombo", "Confeitaria Colombo", "Rio de Janeiro", "-22.9034", "-43.1763", ["cafe", "bakery"],
        endereco="Centro, Rio de Janeiro - RJ",
    )
    resultado, _g, parada, _l = _resolver(
        monkeypatch, "Rio de Janeiro", _parada("Cristo Redentor", "Rio de Janeiro"), {"Cristo Redentor": [cristo]}
    )
    assert resultado.confirmadas == [parada.id]
    resultado, _g, parada, _l = _resolver(
        monkeypatch, "Rio de Janeiro", _parada("Confeiteria Colombo", "Rio de Janeiro", "restaurante"), {"Confeiteria Colombo": [colombo]}
    )
    assert resultado.confirmadas == [parada.id]  # "Confeiteria" (grafia errada) x "Confeitaria"
    resultado, _g, parada, _l = _resolver(
        monkeypatch, "Rio de Janeiro", _parada("Confeitaria Colombo", "Rio de Janeiro", "restaurante"), {"Confeitaria Colombo": [colombo]}
    )
    assert resultado.confirmadas == [parada.id]


def test_rio_estabelecimento_com_nome_popular_diferente_do_oficial(monkeypatch):
    oficial = _r(
        "ChIJ-arcos", "Arcos da Lapa (Aqueduto da Carioca)", "Rio de Janeiro", "-22.9132", "-43.1798",
        ["tourist_attraction", "historical_landmark"],
    )
    resultado, _g, parada, _l = _resolver(
        monkeypatch, "Rio de Janeiro", _parada("Arcos da Lapa", "Rio de Janeiro"), {"Arcos da Lapa": [oficial]}
    )
    assert resultado.confirmadas == [parada.id]


def test_rio_apartamento_homonimo_de_atracao_e_recusado(monkeypatch):
    condominio = _r(
        "ChIJ-cond", "Lago Negro", "Rio de Janeiro", "-22.95", "-43.20", ["apartment_complex", "establishment"],
        endereco="Rio de Janeiro - RJ",
    )
    resultado, _g, parada, _l = _resolver(
        monkeypatch, "Rio de Janeiro", _parada("Lago Negro", "Rio de Janeiro"), {"Lago Negro": [condominio]}
    )
    assert resultado.nao_confirmadas == [parada]  # regressão G1/G2 preservada no novo caminho


def test_tiradentes_cidade_pequena_com_nome_popular_e_digitacao(monkeypatch):
    matriz = _r(
        "ChIJ-matriz", "Igreja Matriz de Santo Antônio", "Tiradentes", "-21.1100", "-44.1750",
        ["church", "place_of_worship", "tourist_attraction"], endereco="Largo do Ó, Tiradentes - MG",
    )
    resultado, _g, parada, _l = _resolver(
        monkeypatch, "Tiradentes", _parada("Matriz de Santo Antônio", "Tiradentes"), {"Matriz de Santo Antônio": [matriz]}
    )
    assert resultado.confirmadas == [parada.id]  # nome popular contido no oficial
    resultado, _g, parada, _l = _resolver(
        monkeypatch, "Tiradentes", _parada("Igreja Matris de Santo Antonio", "Tiradentes"), {"Igreja Matris de Santo Antonio": [matriz]}
    )
    assert resultado.confirmadas == [parada.id]  # digitação + sem acento


def test_tiradentes_nomes_semelhantes_escolhe_o_exato_e_nao_declara_ambiguidade(monkeypatch):
    exato = _r("ChIJ-largo", "Pousada do Largo", "Tiradentes", "-21.1098", "-44.1749", ["lodging", "inn"], endereco="R. Direita, 10 - Centro, Tiradentes - MG")
    parecido = _r("ChIJ-largo-o", "Pousada Largo do Ó", "Tiradentes", "-21.1101", "-44.1751", ["lodging", "inn"], endereco="R. Direita, 20 - Centro, Tiradentes - MG")
    resultado, _g, parada, lugares = _resolver(
        monkeypatch, "Tiradentes", _parada("Pousada do Largo", "Tiradentes", "hospedagem"), {"Pousada do Largo": [parecido, exato]}
    )
    assert resultado.confirmadas == [parada.id]
    assert lugares.adicionar.await_args.args[0].id_google == "ChIJ-largo"


def test_tiradentes_dois_lugares_com_o_mesmo_nome_longe_um_do_outro_continuam_ambiguos(monkeypatch):
    a = _r("ChIJ-a", "Casa do João", "Tiradentes", "-21.1098", "-44.1749", ["restaurant"], endereco="R. Direita, 10 - Centro, Tiradentes - MG")
    b = _r("ChIJ-b", "Casa do João", "Tiradentes", "-21.1230", "-44.1750", ["restaurant"], endereco="R. do Moinho, 11 - Prainha, Tiradentes - MG")  # ~1,5 km
    resultado, google, parada, _l = _resolver(
        monkeypatch, "Tiradentes", _parada("Casa do João", "Tiradentes", "restaurante"), {"Casa do João": [a, b]}
    )
    assert resultado.nao_confirmadas == [parada]
    assert len(google.consultas) == 1  # ambíguo: não insiste em outras tentativas para "desempatar"


# --------------------------------------------------------------------------------------------------------------
# Segurança do aceite: nunca o primeiro resultado às cegas, nunca nome de outro lugar
# --------------------------------------------------------------------------------------------------------------
def test_primeiro_resultado_de_nome_diferente_nao_e_aceito(monkeypatch):
    outro = _r("ChIJ-outro", "Museu de Arte Moderna", "Roma", "41.9", "12.48", ["museum", "tourist_attraction"], pais="Itália")
    resultado, google, parada, lugares = _resolver(monkeypatch, "Roma", _parada("Coliseu", "Roma"), {"Coliseu": [outro]})
    assert resultado.nao_confirmadas == [parada] and parada.id_lugar is None
    lugares.adicionar.assert_not_awaited()
    assert len(google.consultas) <= 4


def test_passada_branda_exige_tipo_do_google_e_candidato_unico():
    parada = _parada("Cantina Vila Velha Bonito", "Bonito", "restaurante")
    retangulo = _CIDADES["Bonito"].retangulo
    parcial = _r("ChIJ-t", "Cantina Vila Velha Grill", "Bonito", "-21.128", "-56.482", ["restaurant"], endereco="Bonito - MS")
    sem_tipos = _r("ChIJ-t2", "Cantina Vila Velha Grill", "Bonito", "-21.128", "-56.482", [], endereco="Bonito - MS")
    assert resultado_unico([parcial], parada, retangulo) is None  # limiar normal (0,8) recusa
    assert resultado_unico([parcial], parada, retangulo, limiar_nome=LIMIAR_DE_NOME_BRANDO, exigir_tipos=True) is parcial
    assert resultado_unico([sem_tipos], parada, retangulo, limiar_nome=LIMIAR_DE_NOME_BRANDO, exigir_tipos=True) is None


def test_teto_de_tentativas_por_parada_nao_estoura(monkeypatch):
    parada = _parada("Lugar Que Nao Existe No Mapa", "Roma", nome_local="Luogo Inesistente")
    resultado, google, parada, _l = _resolver(monkeypatch, "Roma", parada, {})
    assert resultado.nao_confirmadas == [parada]
    assert len(google.consultas) + len(google.autocompletes) <= 4


# --------------------------------------------------------------------------------------------------------------
# Cache negativo do contexto da cidade (D-f) e consultas internas fora da cota (U2)
# --------------------------------------------------------------------------------------------------------------
def test_falha_do_contexto_da_cidade_nao_e_repetida_a_cada_parada(monkeypatch):
    chamadas = {"n": 0}

    async def viewport_quebrado(*_a, **_k):
        chamadas["n"] += 1
        raise GoogleMapsIndisponivel()

    async def proibido(*_a, **_k):
        raise AssertionError("sem contexto da cidade nenhuma busca é feita")

    modulo = "app.servicos.identificacao_de_parada"
    monkeypatch.setattr(f"{modulo}.retangulo_da_cidade", viewport_quebrado)
    monkeypatch.setattr(f"{modulo}.pesquisar_no_google", proibido)
    servico, _lugares = _servico("Bonito")
    paradas = [_parada(n, "Bonito") for n in ("Gruta do Lago Azul", "Abismo Anhumas", "Estância Mimosa", "Buraco das Araras")]
    resultado = asyncio.run(servico.associar(_VIAGEM, paradas))
    assert chamadas["n"] == 1  # antes: 1 por parada (gastava cota e dinheiro sem nunca chegar à busca)
    assert resultado.falhas_do_google == 4 and len(resultado.nao_confirmadas) == 4
    assert set(servico.nao_consultadas) == {p.id for p in paradas}  # falha de serviço, não "não encontrado"


def test_consulta_interna_nao_gasta_a_cota_e_a_da_pessoa_gasta():
    gastos = {"n": 0}
    marca = definir_cobranca(lambda: gastos.__setitem__("n", gastos["n"] + 1))
    requisicao = httpx.Request("GET", "https://places.googleapis.com/v1/places/x")
    try:
        asyncio.run(mapas._contar_chamada(requisicao))
        assert gastos["n"] == 1
        with consulta_interna():
            asyncio.run(mapas._contar_chamada(requisicao))
            asyncio.run(mapas._contar_chamada(requisicao))
        assert gastos["n"] == 1  # as duas internas não contaram
        asyncio.run(mapas._contar_chamada(requisicao))
        assert gastos["n"] == 2  # a marca foi desfeita ao sair do bloco
    finally:
        restaurar_cobranca(marca)


# --------------------------------------------------------------------------------------------------------------
# M1 (bar/balada), M2 (nome_local), M3 (candidatos reais), contrato com o FE
# --------------------------------------------------------------------------------------------------------------
def test_bar_marcado_como_livre_vira_restaurante_e_tempo_livre_continua_livre():
    assert tipo_corrigido("livre", "Bar del Fico") == "restaurante"
    assert tipo_corrigido("livre", "Pub Irlandês O'Neill") == "restaurante"
    assert tipo_corrigido("livre", "Tempo livre") == "livre"
    assert tipo_corrigido("livre", "Freni e Frizioni") == "livre"  # sem palavra de bar: só o prompt resolve
    assert tipo_corrigido("atracao", "Bar del Fico") == "atracao"  # só corrige `livre`
    assert not parece_bar_ou_balada("Bar")
    assert not parece_bar_ou_balada("Noite livre no bar")


def test_nome_local_e_opcional_na_saida_da_ia_e_nao_aparece_no_contrato_publico():
    from app.esquemas.roteiro_completo import ParadaDoRoteiro
    from app.ia.prompts.saida import ParadaCandidata, ParadaSubstituta

    base = dict(ordem_no_dia=1, nome_da_parada="Coliseu", cidade="Roma", pais="Itália")
    assert ParadaCandidata(**base).nome_local is None  # saída antiga continua válida
    assert ParadaCandidata(**base, nome_local="Colosseo").nome_local == "Colosseo"
    assert "nome_local" in ParadaSubstituta.model_fields
    assert "nome_local" not in ParadaDoRoteiro.model_fields  # nunca vai ao FE


def test_regras_novas_estao_no_prompt_de_roteiro_e_de_substituicao():
    from app.ia.prompts.roteiro import INSTRUCOES_DE_ROTEIRO
    from app.ia.prompts.substituicao import INSTRUCOES_DE_SUBSTITUICAO

    assert "nome_local" in INSTRUCOES_DE_ROTEIRO
    assert "Bar, pub, balada" in INSTRUCOES_DE_ROTEIRO and "nunca livre" in INSTRUCOES_DE_ROTEIRO
    assert "candidatos_reais" in INSTRUCOES_DE_SUBSTITUICAO and "nome_local" in INSTRUCOES_DE_SUBSTITUICAO


@pytest.mark.google_simulado_no_teste
def test_candidatos_reais_usam_estado_vies_e_filtro_geografico_e_devolvem_o_place_id(monkeypatch):
    """I2: a lista da 2ª rodada tem o estado no texto, viés, validação por cidade/UF e Place ID reaproveitável."""

    from app.servicos import alternativas_reais

    buscas = []

    async def google(_configuracao, pedido, para_identificacao=False):
        buscas.append(pedido)
        return [
            _r("ChIJ-1", "Gruta do Lago Azul", "Bonito", "-21.145", "-56.591", ["tourist_attraction"], endereco="Bonito - MS"),
            _r("ChIJ-2", "Abismo Anhumas", "Bonito", "-21.20", "-56.60", ["tourist_attraction", "natural_feature"], endereco="Bonito - MS"),
            _r("ChIJ-3", "Condomínio Lago Azul", "Bonito", "-21.13", "-56.48", ["apartment_complex"], endereco="Bonito - MS"),
            _r("ChIJ-4", "Balneário Municipal", "Bonito", "-21.12", "-56.48", ["tourist_attraction"], endereco="Bonito - MS"),
            _r("ChIJ-pe", "Gruta Azul", "Bonito", "-8.47", "-35.72", ["tourist_attraction", "natural_feature"], endereco="Bonito - PE"),
        ]

    async def viewport(*_a, **_k):
        return _CIDADES["Bonito"].retangulo

    monkeypatch.setattr("app.servicos.alternativas_reais.pesquisar_no_google", google)
    monkeypatch.setattr("app.servicos.alternativas_reais.retangulo_da_cidade", viewport)
    monkeypatch.setattr("app.servicos.alternativas_reais.contexto_em_cache", lambda _c: _CIDADES["Bonito"])
    monkeypatch.setattr("app.servicos.alternativas_reais.obter_cliente", lambda _c: object())
    vagas = [
        {"numero_do_dia": 1, "ordem_no_dia": 2, "tipo_da_parada": "atracao", "cidade": "Bonito", "pais": "Brasil", "nome_recusado": "X"},
        {"numero_do_dia": 2, "ordem_no_dia": 1, "tipo_da_parada": "atracao", "cidade": "Bonito", "pais": "Brasil", "nome_recusado": "Y"},
        {"numero_do_dia": 3, "ordem_no_dia": 1, "tipo_da_parada": "livre", "cidade": "Bonito", "pais": "Brasil", "nome_recusado": "Tempo livre"},
    ]
    reais = asyncio.run(
        alternativas_reais.candidatos_reais(_configuracao(), vagas, ["Balneário Municipal"], [("Bonito", "ChIJ-Bonito", "BR")])
    )
    assert len(buscas) == 1  # uma busca por (cidade, tipo), não por vaga
    pedido = buscas[0]
    assert pedido.destino == "Bonito, Mato Grosso do Sul, Brasil" and pedido.codigo_de_regiao == "BR" and pedido.raio_metros == 30000
    nomes = [lugar.nome_do_lugar for lugar in reais[(1, 2)]]
    assert nomes == ["Gruta do Lago Azul", "Abismo Anhumas"]  # sem o condomínio, sem o já usado e sem o Bonito-PE
    assert reais[(1, 2)][0].id_google == "ChIJ-1"  # Place ID junto: a parada escolhida liga sem nova busca
    assert reais[(2, 1)] == reais[(1, 2)]
    assert (3, 1) not in reais  # `livre` não tem lugar


@pytest.mark.google_simulado_no_teste
def test_candidatos_reais_sem_contexto_da_cidade_ou_para_bar_nao_trazem_lista(monkeypatch):
    from app.servicos import alternativas_reais

    chamadas = []

    async def google(*_a, **_k):
        chamadas.append("busca")
        return []

    monkeypatch.setattr("app.servicos.alternativas_reais.pesquisar_no_google", google)
    vaga = {"numero_do_dia": 1, "ordem_no_dia": 1, "tipo_da_parada": "restaurante", "cidade": "Roma", "pais": "Itália", "nome_recusado": "Goa Club"}
    assert asyncio.run(alternativas_reais.candidatos_reais(_configuracao(), [vaga], [], [])) == {}  # sem Place ID da cidade
    bar = {**vaga, "nome_recusado": "Bar del Fico"}
    assert asyncio.run(alternativas_reais.candidatos_reais(_configuracao(), [bar], [], [("Roma", "ChIJ-Roma", "IT")])) == {}
    assert chamadas == []  # nenhuma busca paga: bar/balada não recebe lista de restaurantes (I1)


@pytest.mark.google_simulado_no_teste
def test_candidatos_reais_toleram_falha_do_mapa(monkeypatch):
    from app.servicos import alternativas_reais

    async def quebrado(*_a, **_k):
        raise GoogleMapsIndisponivel()

    async def viewport(*_a, **_k):
        return _CIDADES["Roma"].retangulo

    monkeypatch.setattr("app.servicos.alternativas_reais.pesquisar_no_google", quebrado)
    monkeypatch.setattr("app.servicos.alternativas_reais.retangulo_da_cidade", viewport)
    monkeypatch.setattr("app.servicos.alternativas_reais.contexto_em_cache", lambda _c: _CIDADES["Roma"])
    monkeypatch.setattr("app.servicos.alternativas_reais.obter_cliente", lambda _c: object())
    vagas = [{"numero_do_dia": 1, "ordem_no_dia": 1, "tipo_da_parada": "restaurante", "cidade": "Roma", "pais": "Itália", "nome_recusado": "X"}]
    assert asyncio.run(alternativas_reais.candidatos_reais(_configuracao(), vagas, [], [("Roma", "ChIJ-Roma", "IT")])) == {}


# --------------------------------------------------------------------------------------------------------------
# Script de re-resolução (a simulação não toca o Google nem grava)
# --------------------------------------------------------------------------------------------------------------
def _carregar_script():
    import importlib.util
    import pathlib

    caminho = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "re_resolver_lugares.py"
    especificacao = importlib.util.spec_from_file_location("re_resolver_lugares", caminho)
    modulo = importlib.util.module_from_spec(especificacao)
    especificacao.loader.exec_module(modulo)
    return modulo


def test_estimativa_e_argumentos_do_script_de_re_resolucao():
    modulo = _carregar_script()
    resumo = modulo.estimar({uuid.uuid4(): [_parada("A", "Bonito")] * 14, uuid.uuid4(): [_parada("B", "Roma")]})
    assert resumo["paradas"] == 15
    assert resumo["custo_tipico_usd"] < 1  # U4: a re-resolução das 15 paradas pendentes custa menos de US$ 1
    assert resumo["requisicoes_maximo"] >= resumo["requisicoes_tipico"]
    with pytest.raises(SystemExit):
        modulo.ler_argumentos(["--propor"])  # exige --propostas, --confirmo-custo e --teto-de-paradas
    with pytest.raises(SystemExit):
        modulo.ler_argumentos(["--executar", "--propostas", "p.json"])  # exige --confirmo-gravacao
    assert modulo.ler_argumentos(["--simular", "--banco", "viagen_auditoria"]).simular is True


def test_b2_script_so_olha_a_proposta_atual_e_so_grava_onde_nao_ha_lugar():
    """B2: SELECT com `Proposta.atual`, UPDATE condicionado a `id_lugar IS NULL`, só o que está nas propostas."""

    modulo = _carregar_script()
    capturadas = []

    class Resultado:
        def all(self):
            return []

        def first(self):
            return None

    class Sessao:
        async def execute(self, instrucao):
            capturadas.append(" ".join(str(instrucao.compile(compile_kwargs={"literal_binds": False})).split()))
            return Resultado()

        async def commit(self):
            capturadas.append("COMMIT")

    asyncio.run(modulo.pendentes_do_banco(Sessao(), None))
    assert "propostas.atual IS true" in capturadas[0].replace("= true", "IS true") or "propostas.atual" in capturadas[0]
    assert "paradas.id_lugar IS NULL" in capturadas[0]
    # gravar: parada que deixou de ser pendente (ou de proposta não atual) é pulada, sem UPDATE
    proposta = {
        "situacao": "proposto", "id_da_parada": str(uuid.uuid4()),
        "lugar": {"id_google": "ChIJ-x", "nome_do_lugar": "X", "endereco_completo": None, "cidade": None, "pais": None,
                  "sigla_do_pais": None, "latitude": "1.0", "longitude": "1.0"},
    }
    gravadas, puladas = asyncio.run(modulo.gravar(Sessao(), [proposta, {"situacao": "pendente"}]))
    assert (gravadas, puladas) == (0, 1)
    assert not any(instrucao.startswith("UPDATE") for instrucao in capturadas)


# --------------------------------------------------------------------------------------------------------------
# Segunda rodada de correções (reconferência do Revisor + Rio Sucuri)
# --------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("endereco", "cidade", "uf"),
    [
        ("Estrada Jardim-Bonito, MS-178, Km 30 - Jardim, MS", "Bonito", "MS"),  # N1: MS-178 não é "Bonito, MS"
        ("Rod. Bonito, MS-382, km 5 - Guia Lopes da Laguna - MS", "Bonito", "MS"),
        ("Bonito, MS-178 - Zona Rural, Jardim - MS", "Bonito", "MS"),
        ("Rua Tiradentes, MG-383 - São João del Rei - MG", "Tiradentes", "MG"),
        ("Jardim - MS, 79240-000", "Bonito", "MS"),
        ("Km 0 - Bonito, PE", "Bonito", "MS"),
    ],
)
def test_n1_endereco_so_vale_pelo_ultimo_trecho_municipio_uf(endereco, cidade, uf):
    from app.mapas.resolucao import endereco_no_municipio

    assert endereco_no_municipio(endereco, cidade, uf) is False


@pytest.mark.parametrize(
    ("endereco", "cidade", "uf"),
    [
        ("Rodovia Bonito Três Morros, Km 0 - Bonito, MS, 79290-000", "Bonito", "MS"),
        ("MS-178, km 18 - Zona Rural, Bonito - MS, 79290-000", "Bonito", "MS"),
        ("R. Nossa Sra. da Penha, 854 - Centro, Bonito - MS, 79290-000", "Bonito", "MS"),
        ("R. Direita, 52 - Centro, Tiradentes - MG, 36325-000, Brazil", "Tiradentes", "MG"),
    ],
)
def test_n1_enderecos_do_proprio_municipio_continuam_validos(endereco, cidade, uf):
    from app.mapas.resolucao import endereco_no_municipio

    assert endereco_no_municipio(endereco, cidade, uf) is True


def test_n1_restaurante_de_jardim_com_estrada_de_nome_bonito_nao_entra_em_bonito(monkeypatch):
    falso = _r(
        "ChIJ-jardim", "Restaurante Tapera", "Jardim", "-21.30", "-56.60", ["restaurant"],
        endereco="Estrada Jardim-Bonito, MS-178, Km 30 - Jardim, MS",
    )
    resultado, _g, parada, _l = _resolver(monkeypatch, "Bonito", _parada("Restaurante Tapera", "Bonito", "restaurante"), {"Restaurante Tapera": [falso]})
    assert resultado.nao_confirmadas == [parada]


@pytest.mark.parametrize(
    ("pedido", "candidato"),
    [
        ("Casa do João", "Bar do João"),  # N2: casa/sala voltam a ser parte do nome; bar é outra categoria
        ("Casa Grande", "Grande Hotel"),
        ("Sala São Paulo", "São Paulo"),
        ("Pousada Juanita", "Restaurante Juanita"),  # troca de categoria (dormir x comer)
        ("Coliseu", "Colosseum - Underground Tour"),  # n3: complemento de operador de passeio
    ],
)
def test_n2_n3_nomes_de_outro_estabelecimento_nao_se_aceitam(pedido, candidato):
    from app.mapas.identificacao import nome_confere

    assert not nome_confere(candidato, pedido, (), 0.8, ())


def test_n2_comer_e_beber_continuam_sendo_o_mesmo_grupo():
    from app.mapas.identificacao import nome_confere

    assert nome_confere("Zia Restaurant", "Trattoria da Zia", (), 0.8, ())
    assert nome_confere("Juanita Restaurante", "Juanita Bar", (), 0.8, ())


@pytest.mark.parametrize(
    ("pedido", "candidato", "tipos"),
    [
        ("Rio Formoso", "Hotel Formoso", ["hotel", "lodging"]),  # N4
        ("Lagoa Misteriosa", "Recanto Misteriosa", ["tourist_attraction"]),
        ("Igreja do Rosário", "Rosário Bar", ["bar"]),
        ("Restaurante Juanita", "Pousada Juanita", ["inn", "lodging"]),
    ],
)
def test_n4_passada_branda_exige_o_substantivo_no_nome_ou_o_tipo_do_google(pedido, candidato, tipos):
    from app.mapas.texto import pedido_inteiro_no_candidato

    assert pedido_inteiro_no_candidato(pedido, candidato, (), tipos) is False


def test_n4_igreja_do_rosario_passa_quando_o_tipo_do_google_e_igreja():
    from app.mapas.texto import pedido_inteiro_no_candidato

    titulo = "Nossa Senhora do Rosário dos Homens Pretos"
    assert pedido_inteiro_no_candidato("Igreja do Rosário", titulo, (), ["church", "place_of_worship"]) is True
    assert pedido_inteiro_no_candidato("Igreja do Rosário", titulo, (), ["restaurant"]) is False


def test_n1_agrupamento_exige_proximidade_com_todos_do_grupo(monkeypatch):
    """n1: A-B 1,8 km e B-C 1,8 km não fazem A e C (3,6 km) o mesmo lugar: continua ambíguo."""

    a = _r("ChIJ-a", "Mirante da Serra", "Tiradentes", "-21.1100", "-44.1700", ["tourist_attraction", "point_of_interest"], endereco="Tiradentes - MG")
    b = _r("ChIJ-b", "Mirante da Serra", "Tiradentes", "-21.1100", "-44.1860", ["tourist_attraction", "point_of_interest"], endereco="Tiradentes - MG")
    c = _r("ChIJ-c", "Mirante da Serra", "Tiradentes", "-21.1100", "-44.1520", ["tourist_attraction", "point_of_interest"], endereco="Tiradentes - MG")
    resultado, _g, parada, _l = _resolver(monkeypatch, "Tiradentes", _parada("Mirante da Serra", "Tiradentes"), {"Mirante da Serra": [a, b, c]})
    assert resultado.nao_confirmadas == [parada]


def test_n2_salao_de_festas_nao_e_restaurante(monkeypatch):
    """n2: `event_venue` deixou de ser tipo de restaurante (só bar, balada e casa de show claros)."""

    from app.mapas.identificacao import tipo_do_google_compativel

    assert tipo_do_google_compativel("restaurante", ["night_club"]) and tipo_do_google_compativel("restaurante", ["live_music_venue"])
    assert not tipo_do_google_compativel("restaurante", ["event_venue"])
    assert not tipo_do_google_compativel("restaurante", ["comedy_club"])


def test_n3_gravar_confere_nome_e_tipo_da_parada_e_nao_deixa_lugar_orfao():
    modulo = _carregar_script()
    adicionados, instrucoes = [], []

    class Resultado:
        def __init__(self, linha=None):
            self._linha = linha
            self.rowcount = 1

        def first(self):
            return self._linha

        def scalar_one_or_none(self):
            return None

    def sessao_com(elegivel: bool):
        class Sessao:
            def add(self, objeto):
                adicionados.append(objeto)

            async def flush(self):
                return None

            async def execute(self, instrucao):
                texto = " ".join(str(instrucao).split())
                instrucoes.append(texto)
                if texto.startswith("SELECT paradas.id"):
                    assert "paradas.nome_da_parada =" in texto and "paradas.tipo_da_parada =" in texto  # N3
                    assert "paradas.id_lugar IS NULL" in texto and "FOR UPDATE" in texto
                    return Resultado((uuid.uuid4(),) if elegivel else None)
                return Resultado()

            async def commit(self):
                instrucoes.append("COMMIT")

            async def rollback(self):
                instrucoes.append("ROLLBACK")

        return Sessao()

    proposta = {
        "situacao": "proposto", "id_da_parada": str(uuid.uuid4()), "nome_da_parada": "Gruta do Lago Azul", "tipo_da_parada": "atracao",
        "lugar": {"id_google": "ChIJ-x", "nome_do_lugar": "Gruta do Lago Azul", "endereco_completo": None, "cidade": "Bonito", "pais": "Brasil",
                  "sigla_do_pais": "BR", "latitude": "-21.1445", "longitude": "-56.5914"},
    }
    # parada trocada (o nome/tipo já não bate): nada é inserido, nem Lugar órfão
    assert asyncio.run(modulo.gravar(sessao_com(False), [proposta])) == (0, 1)
    assert adicionados == []
    # parada elegível: o Lugar é criado e ligado na mesma transação
    assert asyncio.run(modulo.gravar(sessao_com(True), [proposta])) == (1, 0)
    assert len(adicionados) == 1 and adicionados[0].id_google == "ChIJ-x"
    assert instrucoes[-1] == "COMMIT"


def test_n5_propor_grava_o_progresso_a_cada_viagem(monkeypatch, tmp_path):
    modulo = _carregar_script()
    viagens = [uuid.uuid4(), uuid.uuid4()]
    pendentes = {viagens[0]: [_parada("Gruta do Lago Azul", "Bonito")], viagens[1]: [_parada("Abismo Anhumas", "Bonito")]}
    arquivo = tmp_path / "p.json"
    chamadas = []

    class Servico:
        _regioes: dict = {}
        origens: dict = {}

        async def associar(self, viagem, lista):
            chamadas.append(viagem)
            if len(chamadas) == 2:
                import json as _json

                assert len(_json.loads(arquivo.read_text(encoding="utf-8"))) == 1  # a 1ª viagem já estava salva
                raise GoogleMapsIndisponivel()  # o Google cai na 2ª viagem
            return SimpleNamespaceResultado()

    class SimpleNamespaceResultado:
        confirmadas: list = []

    class FakeServico:
        @staticmethod
        def da_sessao(*_a, **_k):
            return Servico()

    class Sessao:
        async def rollback(self):
            return None

    monkeypatch.setattr(modulo, "IdentificacaoDeParada", FakeServico)
    with pytest.raises(GoogleMapsIndisponivel):
        asyncio.run(modulo.propor(Sessao(), _configuracao(), pendentes, str(arquivo)))
    import json

    salvo = json.loads(arquivo.read_text(encoding="utf-8"))
    assert [item["parada"] for item in salvo] == ["Gruta do Lago Azul"]  # o que já tinha sido pago não se perdeu


# --------------------------------------------------------------------------------------------------------------
# Correções 3 (Reconferência 2: R2-B1 e r1)
# --------------------------------------------------------------------------------------------------------------
def test_r2_b1_a_preferencia_pelo_endereco_de_rua_nao_desfaz_ambiguidade_entre_lugares_distintos(monkeypatch):
    """Duas "Cachoeira do Sossego" a ~33 km: uma com endereço genérico, outra com rodovia. Continua ambíguo/pendente."""

    a = _r("ChIJ-a", "Cachoeira do Sossego", "Bonito", "-21.30", "-56.60", ["tourist_attraction", "natural_feature"], endereco="Bonito - MS, 79290-000")
    b = _r("ChIJ-b", "Cachoeira do Sossego", "Bonito", "-21.05", "-56.30", ["tourist_attraction", "natural_feature"], endereco="Rodovia MS-178, Km 40 - Bonito - MS, 79290-000")
    resultado, google, parada, lugares = _resolver(monkeypatch, "Bonito", _parada("Cachoeira do Sossego", "Bonito"), {"Cachoeira do Sossego": [a, b]})
    assert resultado.nao_confirmadas == [parada] and parada.id_lugar is None
    lugares.adicionar.assert_not_awaited()
    assert len(google.consultas) == 1  # ambíguo: não insiste


def test_r2_b1_gruta_generica_vence_a_agencia_de_nome_parecido_no_centro(monkeypatch):
    """O homônimo EXATO (a gruta, endereço genérico, a 10 km) nunca cede a um nome não exato (agência com endereço de rua)."""

    gruta = _r("ChIJ-gruta", "Gruta do Lago Azul", "Bonito", "-21.1445", "-56.5914", ["tourist_attraction", "point_of_interest"], endereco="Bonito - MS, 79290-000")
    agencia = _r(
        "ChIJ-agencia", "Gruta do Lago Azul Ecoturismo", "Bonito", "-21.1300", "-56.4850", ["travel_agency", "tourist_attraction", "point_of_interest"],
        endereco="R. Cel. Pilad Rebuá, 1800 - Centro, Bonito - MS, 79290-000",
    )
    for ordem in ([gruta, agencia], [agencia, gruta]):
        resultado, _g, parada, lugares = _resolver(monkeypatch, "Bonito", _parada("Gruta do Lago Azul", "Bonito"), {"Gruta do Lago Azul": ordem})
        assert resultado.confirmadas == [parada.id]
        assert lugares.adicionar.await_args.args[0].id_google == "ChIJ-gruta"  # a gruta, não o balcão da agência


def test_pino_padrao_so_e_descartado_quando_coincide_com_outro_lugar_ou_com_o_centro():
    from app.mapas.identificacao import chave_da_coordenada, resultado_unico as unico

    regiao = Regiao(centro=(-21.1282, -56.4879), retangulo=_CIDADES["Bonito"].retangulo, estado_sigla="MS", sigla_do_pais="BR")
    parada = _parada("Rio Sucuri", "Bonito")
    generico = _r("ChIJ-g", "Rio Sucuri", "Bonito", "-21.144495", "-56.591384", ["tourist_attraction"], endereco="Bonito - MS, 79290-000")
    # sozinho e fora do centro: nada prova que é pino padrão, continua aceito
    assert unico([generico], parada, _CIDADES["Bonito"].retangulo, regiao=regiao) is generico
    # a coordenada é a de OUTRO lugar já aceito na viagem: descartado
    assert unico([generico], parada, _CIDADES["Bonito"].retangulo, regiao=regiao, coordenadas={chave_da_coordenada("-21.144546", "-56.591384"): "ChIJ-gruta"}) is None
    # a coordenada é a de outro candidato desta busca (com endereço de verdade): descartado
    operador = _r("ChIJ-op", "Rio Sucuri Ecoturismo Bonito", "Bonito", "-21.144495", "-56.591384", ["tourist_attraction"], endereco="Faz. São Geraldo, Rodovia Bonito - Bonito, MS")
    assert unico([generico, operador], parada, _CIDADES["Bonito"].retangulo, regiao=regiao) is operador
    # a coordenada é IGUAL à location da cidade (4 casas): descartado
    no_centro = _r("ChIJ-c", "Rio Sucuri", "Bonito", "-21.1282", "-56.4879", ["tourist_attraction"], endereco="Bonito - MS, 79290-000")
    assert unico([no_centro], parada, _CIDADES["Bonito"].retangulo, regiao=regiao) is None
    # a ~50 m do centro NÃO é igual: lugar de verdade (Largo das Forras genérico perto do centro continua confirmando)
    perto = _r("ChIJ-p", "Rio Sucuri", "Bonito", "-21.1286", "-56.4879", ["tourist_attraction"], endereco="Bonito - MS, 79290-000")
    assert unico([perto], parada, _CIDADES["Bonito"].retangulo, regiao=regiao) is perto
    # endereço de rua nunca é descartado por isto
    com_rua = _r("ChIJ-r", "Rio Sucuri", "Bonito", "-21.1282", "-56.4879", ["tourist_attraction"], endereco="R. X, 1 - Centro, Bonito - MS")
    assert unico([com_rua], parada, _CIDADES["Bonito"].retangulo, regiao=regiao) is com_rua


def test_o_desempate_por_endereco_de_rua_so_age_dentro_do_grupo_de_duplicatas():
    from app.mapas.identificacao import _melhor_cadastro

    generico = _r("ChIJ-1", "Estância Mimosa", "Bonito", "-21.0", "-56.5", ["tourist_attraction"], endereco="Bonito - MS, 79290-000")
    de_rua = _r("ChIJ-2", "Estância Mimosa", "Bonito", "-21.0005", "-56.5005", ["tourist_attraction"], endereco="Rodovia MS-178, S/n - Zona Rural, Bonito - MS")
    assert _melhor_cadastro([generico, de_rua]) is de_rua
    assert _melhor_cadastro([de_rua, generico]) is de_rua


@pytest.mark.parametrize(
    "candidato",
    [
        "Colosseo - Biglietti",
        "Coliseo - Entradas",
        "Colisée - Billets",
        "Colosseo - Biglietto salta la fila",
        "Colosseo - Visita guidata",
        "Coliseo - Tour y Visita",
        "Colosseum - Skip the Line Tickets",
    ],
)
def test_r1_cauda_de_operador_em_italiano_espanhol_e_frances_nao_vira_o_monumento(candidato):
    from app.mapas.identificacao import nome_confere

    assert not nome_confere(candidato, "Coliseu", (), 0.8, ("Roma",))


# --------------------------------------------------------------------------------------------------------------
# Correções 4 (Reconferência 3)
# --------------------------------------------------------------------------------------------------------------
def test_largo_das_forras_generico_perto_do_centro_continua_confirmando(monkeypatch):
    """(1) Só a coordenada IGUAL à da cidade é pino padrão; ~50 m de distância é um lugar de verdade."""

    largo = _r("ChIJ-largo", "Largo das Forras", "Tiradentes", "-21.1107", "-44.1745", ["historical_place", "tourist_attraction"], endereco="Tiradentes - MG, 36325-000")
    resultado, _g, parada, _l = _resolver(monkeypatch, "Tiradentes", _parada("Largo das Forras", "Tiradentes"), {"Largo das Forras": [largo]})
    assert resultado.confirmadas == [parada.id]
    exato = _r("ChIJ-pino", "Largo das Forras", "Tiradentes", "-21.1103", "-44.1745", ["historical_place", "tourist_attraction"], endereco="Tiradentes - MG, 36325-000")
    resultado, _g, parada, _l = _resolver(monkeypatch, "Tiradentes", _parada("Largo das Forras", "Tiradentes"), {"Largo das Forras": [exato]})
    assert resultado.nao_confirmadas == [parada]  # pino idêntico ao centro da cidade (4 casas)


def _resolver_varias(monkeypatch, cidade: str, paradas: list, respostas):
    google = _GoogleDeFixtures(respostas)
    contexto = _CIDADES[cidade]

    async def viewport(*_a, **_k):
        return contexto.retangulo

    async def sem_autocomplete(*_a, **_k):
        return []

    modulo = "app.servicos.identificacao_de_parada"
    monkeypatch.setattr(f"{modulo}.retangulo_da_cidade", viewport)
    monkeypatch.setattr(f"{modulo}.obter_cliente", lambda _c: object())
    monkeypatch.setattr(f"{modulo}.contexto_em_cache", lambda _c: contexto)
    monkeypatch.setattr(f"{modulo}.pesquisar_no_google", google.pesquisar)
    monkeypatch.setattr(f"{modulo}.autocompletar_lugar", sem_autocomplete)
    servico, lugares = _servico(cidade)
    return asyncio.run(servico.associar(_VIAGEM, paradas)), servico, lugares


def test_sucuri_antes_da_gruta_o_cadastro_generico_e_desligado_no_fim_da_associacao(monkeypatch):
    """(2) "Rio Sucuri" (genérico, pino da Gruta) vem ANTES da Gruta: no fim, os dois estão na mesma coordenada
    (4 casas) e o genérico fica pendente (vaga da 2ª rodada); a Gruta, com endereço de rua, fica."""

    sucuri = _r("ChIJ-sucuri", "Rio Sucuri", "Bonito", "-21.144495", "-56.591384", ["tourist_attraction"], endereco="Bonito - MS, 79290-000")
    gruta = _r(
        "ChIJ-gruta", "Gruta do Lago Azul", "Bonito", "-21.144546", "-56.591384", ["tourist_attraction"],
        endereco="Rodovia Frida Garzella dos Santos, KM 20 Rural - Bonito, MS, 79290-000",
    )
    primeira, segunda = _parada("Rio Sucuri", "Bonito"), _parada("Gruta do Lago Azul", "Bonito")
    resultado, servico, _lugares = _resolver_varias(
        monkeypatch, "Bonito", [primeira, segunda], {"Rio Sucuri": [sucuri], "Gruta do Lago Azul": [gruta]}
    )
    assert resultado.confirmadas == [segunda.id]
    assert resultado.nao_confirmadas == [primeira] and primeira.id_lugar is None
    assert segunda.id_lugar is not None


def test_desligar_pino_nao_mexe_em_lugar_que_ja_estava_gravado_nem_quando_todos_sao_genericos():
    from app.modelos.lugar import Lugar as LugarDoBanco

    servico, _l = _servico("Bonito")

    def lugar(codigo, endereco):
        return LugarDoBanco(
            id=uuid.uuid4(), id_google=codigo, nome_do_lugar=codigo, endereco_completo=endereco, cidade="Bonito", pais="Brasil",
            sigla_do_pais="BR", latitude=Decimal("-21.1445"), longitude=Decimal("-56.5914"), tipo_busca="busca_de_texto_no_google",
        )

    antigo = _parada("Rio Sucuri", "Bonito")
    novo = _parada("Gruta", "Bonito")
    antigo.id_lugar = uuid.uuid4()
    prontos = {antigo.id: lugar("A", "Bonito - MS, 79290-000"), novo.id: lugar("B", "R. X, 1 - Centro, Bonito - MS")}
    asyncio.run(servico._desligar_pinos_repetidos(prontos, [antigo, novo]))
    assert antigo.id in prontos and antigo.id_lugar is not None  # não foi ligada nesta associação: intocada
    servico._ligadas_agora.add(antigo.id)
    tudo_generico = {antigo.id: lugar("A", "Bonito - MS, 79290-000"), novo.id: lugar("B", "Bonito - MS, 79290-000")}
    asyncio.run(servico._desligar_pinos_repetidos(tudo_generico, [antigo, novo]))
    assert set(tudo_generico) == {antigo.id, novo.id}  # todos genéricos: nada prova qual é o pino


@pytest.mark.parametrize("candidato", ["Colosseo - Skip the Line", "Colosseo - Ticket Office", "Coliseo - Sin colas"])
def test_r1_expressoes_completas_de_operador_continuam_bloqueando(candidato):
    from app.mapas.identificacao import nome_confere

    assert not nome_confere(candidato, "Coliseu", (), 0.8, ("Roma",))


@pytest.mark.parametrize("candidato", ["Virada's do Largo - Office Bar", "Virada's do Largo - Line Lounge", "Virada's do Largo - Skip Café"])
def test_r1_line_office_skip_soltos_sao_parte_do_nome_e_nao_cauda_de_operador(candidato):
    from app.mapas.identificacao import nome_confere

    assert nome_confere(candidato, "Viradas do Largo", (), 0.8, ("Tiradentes",))


@pytest.mark.parametrize(
    "candidato",
    ["Colosseo - Biglietti", "Coliseo - Entradas", "Colisée - Billets", "Colosseum - Skip the Line Tickets", "Colosseo Tour"],
)
def test_r1_operador_de_passeio_tambem_nao_passa_pela_passada_branda(monkeypatch, candidato):
    """Candidato ÚNICO com `tourist_attraction` e nome de operador: a branda (pedido_inteiro_no_candidato) recusava
    só pela palavra "Coliseu"≈"Colosseo"; agora a cauda de operador também a barra."""

    from app.mapas.texto import pedido_inteiro_no_candidato

    assert pedido_inteiro_no_candidato("Coliseu", candidato, ("Roma",), ["tourist_attraction"]) is False
    operador = _r("ChIJ-op", candidato, "Roma", "41.8902", "12.4922", ["tourist_attraction", "point_of_interest"], pais="Itália", endereco="Via X, 1, Roma RM")
    resultado, _g, parada, lugares = _resolver(monkeypatch, "Roma", _parada("Coliseu", "Roma"), {"Coliseu": [operador]})
    assert resultado.nao_confirmadas == [parada]
    lugares.adicionar.assert_not_awaited()


def test_r1_nome_proprio_com_a_palavra_do_pedido_continua_valendo_na_branda():
    from app.mapas.texto import pedido_inteiro_no_candidato

    titulo = "Nossa Senhora do Rosário dos Homens Pretos"
    assert pedido_inteiro_no_candidato("Igreja do Rosário", titulo, (), ["church"]) is True


# --------------------------------------------------------------------------------------------------------------
# Correções 5 (z1, z2)
# --------------------------------------------------------------------------------------------------------------
_SUCURI = dict(codigo="ChIJ-sucuri", nome="Rio Sucuri", lat="-21.144495", lon="-56.591384")


def _sucuri_e_gruta():
    sucuri = _r(_SUCURI["codigo"], "Rio Sucuri", "Bonito", _SUCURI["lat"], _SUCURI["lon"], ["tourist_attraction"], endereco="Bonito - MS, 79290-000")
    gruta = _r(
        "ChIJ-gruta", "Gruta do Lago Azul", "Bonito", "-21.144546", "-56.591384", ["tourist_attraction"],
        endereco="Rodovia Frida Garzella dos Santos, KM 20 Rural - Bonito, MS, 79290-000",
    )
    return sucuri, gruta


def test_z1_o_calculo_de_deslocamento_tambem_desliga_o_pino_repetido(monkeypatch):
    """`locais()`/`pontos()` (cálculo de rota) não passam por `associar()`: o desligamento também vale ali."""

    sucuri, gruta = _sucuri_e_gruta()
    primeira, segunda = _parada("Rio Sucuri", "Bonito"), _parada("Gruta do Lago Azul", "Bonito")
    google = _GoogleDeFixtures({"Rio Sucuri": [sucuri], "Gruta do Lago Azul": [gruta]})
    contexto = _CIDADES["Bonito"]

    async def viewport(*_a, **_k):
        return contexto.retangulo

    async def sem_autocomplete(*_a, **_k):
        return []

    modulo = "app.servicos.identificacao_de_parada"
    monkeypatch.setattr(f"{modulo}.retangulo_da_cidade", viewport)
    monkeypatch.setattr(f"{modulo}.obter_cliente", lambda _c: object())
    monkeypatch.setattr(f"{modulo}.contexto_em_cache", lambda _c: contexto)
    monkeypatch.setattr(f"{modulo}.pesquisar_no_google", google.pesquisar)
    monkeypatch.setattr(f"{modulo}.autocompletar_lugar", sem_autocomplete)
    servico, _lugares = _servico("Bonito")
    pontos = asyncio.run(servico.locais(_VIAGEM, [primeira, segunda]))
    assert pontos[0] is None and primeira.id_lugar is None  # o genérico (pino da Gruta) ficou sem ponto
    assert pontos[1] is not None and segunda.id_lugar is not None  # a Gruta, com endereço de rua, fica


def test_z2_o_ponto_escolhido_pela_pessoa_nunca_e_desligado_como_pino(monkeypatch):
    """Mesmo endereço genérico e mesma coordenada de outro lugar: a escolha explícita da pessoa vale."""

    from app.esquemas.lugar import CadastroDeLugar
    from app.modelos.ponto_destino import PontoDestino

    sucuri, gruta = _sucuri_e_gruta()
    cadastro = CadastroDeLugar(
        id_google=_SUCURI["codigo"], nome_do_lugar="Rio Sucuri", endereco_completo="Bonito - MS, 79290-000", cidade="Bonito",
        pais="Brasil", sigla_do_pais="BR", latitude=Decimal(_SUCURI["lat"]), longitude=Decimal(_SUCURI["lon"]),
        tipo_busca="busca_de_texto_no_google",
    )
    cadastro._tipos = ["tourist_attraction"]
    cadastro._tipo_principal = "tourist_attraction"

    async def detalhe(*_a, **_k):
        return cadastro

    primeira, segunda = _parada("Rio Sucuri", "Bonito"), _parada("Gruta do Lago Azul", "Bonito")
    google = _GoogleDeFixtures({"Gruta do Lago Azul": [gruta]})
    contexto = _CIDADES["Bonito"]

    async def viewport(*_a, **_k):
        return contexto.retangulo

    async def sem_autocomplete(*_a, **_k):
        return []

    modulo = "app.servicos.identificacao_de_parada"
    monkeypatch.setattr(f"{modulo}.retangulo_da_cidade", viewport)
    monkeypatch.setattr(f"{modulo}.obter_cliente", lambda _c: object())
    monkeypatch.setattr(f"{modulo}.contexto_em_cache", lambda _c: contexto)
    monkeypatch.setattr(f"{modulo}.pesquisar_no_google", google.pesquisar)
    monkeypatch.setattr(f"{modulo}.autocompletar_lugar", sem_autocomplete)
    monkeypatch.setattr(f"{modulo}.detalhar_lugar", detalhe)
    servico, _lugares = _servico("Bonito")
    destino = servico._destinos.listar.return_value[0]
    servico._pontos.listar_dos_destinos.return_value = [
        PontoDestino(id=uuid.uuid4(), id_do_destino=destino.id, ordem=1, nome="Rio Sucuri", id_google=_SUCURI["codigo"], cidade="Bonito", pais="Brasil")
    ]
    resultado = asyncio.run(servico.associar(_VIAGEM, [primeira, segunda]))
    assert set(resultado.confirmadas) == {primeira.id, segunda.id}  # a escolha da pessoa não é desfeita
    assert primeira.id_lugar is not None
    assert primeira.id not in servico._ligadas_agora and segunda.id in servico._ligadas_agora


def test_script_incluir_rascunho_mais_recente_so_vale_sem_proposta_atual_e_no_mais_recente():
    """Escopo do U4: o rascunho de MAIOR número, só de viagem sem nenhuma proposta atual; padrão segue só a atual."""

    from sqlalchemy.dialects import postgresql

    modulo = _carregar_script()

    def sql(condicao) -> str:
        return " ".join(str(condicao.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})).split())

    padrao = sql(modulo.proposta_elegivel(False))
    assert "atual" in padrao and "rascunho" not in padrao and "NOT (EXISTS" not in padrao  # B2 intacto
    ampliado = sql(modulo.proposta_elegivel(True))
    assert "propostas.atual" in ampliado  # a atual continua valendo
    assert "status_exibicao = 'rascunho'" in ampliado
    assert "NOT (EXISTS" in ampliado  # só quando a viagem não tem nenhuma proposta atual
    assert "max(propostas_1.numero_da_proposta)" in ampliado  # e só o rascunho de maior número
    # a flag existe, vale para propor/executar/simular e o padrão é desligado
    assert modulo.ler_argumentos(["--simular"]).incluir_rascunho_mais_recente is False
    assert modulo.ler_argumentos(["--simular", "--incluir-rascunho-mais-recente"]).incluir_rascunho_mais_recente is True


def test_script_gravar_usa_a_mesma_regra_de_proposta_elegivel_com_nome_e_tipo():
    modulo = _carregar_script()
    consultas = []

    class Resultado:
        def first(self):
            return None

        def scalar_one_or_none(self):
            return None

    class Sessao:
        async def execute(self, instrucao):
            from sqlalchemy.dialects import postgresql

            consultas.append(" ".join(str(instrucao.compile(dialect=postgresql.dialect())).split()))
            return Resultado()

        async def commit(self):
            return None

        async def rollback(self):
            return None

    proposta = {
        "situacao": "proposto", "id_da_parada": str(uuid.uuid4()), "nome_da_parada": "Gruta do Lago Azul", "tipo_da_parada": "atracao",
        "lugar": {"id_google": "ChIJ-x", "nome_do_lugar": "X", "endereco_completo": None, "cidade": None, "pais": None,
                  "sigla_do_pais": None, "latitude": "1.0", "longitude": "1.0"},
    }
    assert asyncio.run(modulo.gravar(Sessao(), [proposta], True)) == (0, 1)
    consulta = consultas[0]
    assert "NOT (EXISTS" in consulta and "paradas.id_lugar IS NULL" in consulta
    assert "paradas.nome_da_parada =" in consulta and "paradas.tipo_da_parada =" in consulta and "FOR UPDATE" in consulta
    consultas.clear()
    assert asyncio.run(modulo.gravar(Sessao(), [proposta], False)) == (0, 1)
    assert "NOT (EXISTS" not in consultas[0]  # sem a flag, só a proposta atual


def test_script_propor_para_no_teto_de_custo_e_restaura_as_funcoes():
    from app.mapas.erros import CotaDoGoogleExcedida
    from app.servicos import identificacao_de_parada as modulo_da_identificacao

    modulo = _carregar_script()
    original = modulo_da_identificacao.pesquisar_no_google
    orcamento = modulo.Orcamento(0.07)  # cabem 2 buscas de US$ 0,032 e a 3ª ultrapassaria

    async def chamar():
        await modulo_da_identificacao.pesquisar_no_google(None, None)

    async def fluxo():
        resultados = []
        for _ in range(3):
            try:
                await chamar()
                resultados.append("ok")
            except CotaDoGoogleExcedida:
                resultados.append("teto")
        return resultados

    async def falsa(*_a, **_k):
        return []

    modulo_da_identificacao.pesquisar_no_google = falsa
    try:
        with orcamento.vigiando():
            assert asyncio.run(fluxo()) == ["ok", "ok", "teto"]
        assert modulo_da_identificacao.pesquisar_no_google is falsa  # restaurada ao sair
    finally:
        modulo_da_identificacao.pesquisar_no_google = original
    resumo = orcamento.resumo()
    assert resumo["parou_no_teto"] is True and resumo["chamadas"]["busca"] == 2 and resumo["custo_usd"] <= 0.07
    with pytest.raises(SystemExit):
        modulo.ler_argumentos(["--propor", "--propostas", "p.json", "--confirmo-custo", "--teto-de-paradas", "20"])  # sem --teto-de-custo
