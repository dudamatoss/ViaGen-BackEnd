"""Regressão OFFLINE com os candidatos BRUTOS capturados pela bateria real de 24/11/2026 (Tester). Custo zero.

`tests/fixtures/geo_real/` guarda o que o Google devolveu de verdade (candidatos com tipos, endereço e coordenada):
- `diagnostico-lote1.jsonl`: os 23 itens problemáticos (19 "não encontrados" + 4 falsos positivos), com as respostas
  de cada tentativa (busca de texto e autocomplete);
- `resultado-lote1.jsonl`: o lugar que o Google trouxe nos itens confirmados do lote (regressão dos acertos);
- `contextos.json`: viewport, centro e estado de cada cidade.
O replay executa o `IdentificacaoDeParada` real (tentativas, aceite, agrupamento) sobre essas respostas. Não mede a
taxa de acerto do Google (isso é da bateria real), mede que o código decide como se espera sobre dados reais.
"""

import asyncio
import json
import uuid
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.configuracao import Configuracao
from app.esquemas.lugar import CadastroDeLugar
from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.mapas.pesquisa import SugestaoDeLugar
from app.mapas.identificacao import chave_da_coordenada
from app.mapas.pontos import ContextoDaCidade
from app.mapas.texto import normalizar
from app.modelos.destino import Destino
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.servicos.identificacao_de_parada import IdentificacaoDeParada

pytestmark = pytest.mark.google_simulado_no_teste

_PASTA = Path(__file__).parent / "fixtures" / "geo_real"
_VIAGEM = uuid.uuid4()
_DIA = uuid.uuid4()
_CONTEXTOS = json.loads((_PASTA / "contextos.json").read_text(encoding="utf-8"))
_DIAGNOSTICO = {linha["id"]: linha for linha in map(json.loads, (_PASTA / "diagnostico-lote1.jsonl").read_text(encoding="utf-8").splitlines())}
_LOTE = [json.loads(linha) for linha in (_PASTA / "resultado-lote1.jsonl").read_text(encoding="utf-8").splitlines()]
_PAISES = {"Roma": "Itália"}


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None, viagen_ambiente="local", viagen_banco_host="localhost", viagen_banco_porta=5432,
        viagen_banco_nome="viagen", viagen_banco_usuario="usuario_de_teste", viagen_banco_senha="segredo-de-teste",
        viagen_jwt_segredo="d" * 32, google_maps_api_key="cole-aqui-a-chave-privada",
    )


def _contexto(registro: dict) -> ContextoDaCidade:
    chave = f"{registro['cidade']}|{registro.get('uf') or ''}"
    if chave not in _CONTEXTOS:  # variante "sem UF" (G054): o destino da viagem é o Bonito-MS
        chave = next(k for k in _CONTEXTOS if k.split("|")[0] == registro["cidade"])
    bruto = _CONTEXTOS[chave]
    return ContextoDaCidade(tuple(bruto["retangulo"]), tuple(bruto["centro"]), bruto["estado"], bruto["sigla"], chave.split("|")[1] or None)


def _endereco(candidato: dict) -> str | None:
    """O runner do Tester cortou o endereço em 70 caracteres ("…Vila Machado, Bonito - M"); restaura a UF cortada."""

    endereco = candidato.get("endereco")
    if endereco and endereco.endswith("Bonito - M"):
        return endereco + "S"
    return endereco


def _resultado(candidato: dict) -> ResultadoDePesquisa:
    resultado = ResultadoDePesquisa(
        id_google=candidato["id_google"],
        nome_do_lugar=candidato["nome"],
        endereco_completo=_endereco(candidato),
        cidade=candidato.get("cidade"),
        pais=None,
        latitude=Decimal(str(candidato["lat"])),
        longitude=Decimal(str(candidato["lon"])),
    )
    resultado._tipos = list(candidato.get("tipos") or [])
    resultado._tipo_principal = candidato.get("tipo_principal")
    return resultado


def _cadastro(candidato: dict) -> CadastroDeLugar:
    cadastro = CadastroDeLugar(
        id_google=candidato["id_google"],
        nome_do_lugar=candidato["nome"],
        endereco_completo=_endereco(candidato),
        cidade=candidato.get("cidade"),
        pais=None,
        latitude=Decimal(str(candidato["lat"])),
        longitude=Decimal(str(candidato["lon"])),
        tipo_busca="busca_de_texto_no_google",
    )
    cadastro._tipos = list(candidato.get("tipos") or [])
    cadastro._tipo_principal = candidato.get("tipo_principal")
    return cadastro


def _servico(registro: dict, contexto: ContextoDaCidade):
    destino = Destino(
        id=uuid.uuid4(), id_da_viagem=_VIAGEM, ordem_do_destino=1, nome_destino=registro["cidade"],
        cidade=registro["cidade"], pais=_PAISES.get(registro["cidade"], "Brasil"),
        sigla_do_pais=contexto.sigla_do_pais, id_google_cidade=f"ChIJ-{registro['cidade']}",
    )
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


def _replay(
    monkeypatch, registro: dict, respostas: dict, autocomplete: list[dict], *, nome_local: str | None = None, coordenadas: dict | None = None
):
    """Executa a identificação real sobre respostas gravadas. Devolve (confirmada?, lugar gravado, consultas)."""

    contexto = _contexto(registro)
    consultas: list[tuple[str, str]] = []
    autocompletes: list[str] = []

    async def viewport(*_a, **_k):
        return contexto.retangulo

    async def buscar(_configuracao, pedido, para_identificacao=False):
        consultas.append((pedido.texto, pedido.idioma))
        encontrado = respostas.get((normalizar(pedido.texto), pedido.idioma)) or respostas.get((normalizar(pedido.texto), None)) or []
        return [_resultado(c) for c in encontrado]

    async def autocompletar(*_a, **_k):
        autocompletes.append("chamado")
        return [SugestaoDeLugar(c["id_google"], c["nome"], list(c.get("tipos") or [])) for c in autocomplete]

    async def detalhar(_configuracao, id_google):
        return _cadastro(next(c for c in autocomplete if c["id_google"] == id_google))

    modulo = "app.servicos.identificacao_de_parada"
    monkeypatch.setattr(f"{modulo}.retangulo_da_cidade", viewport)
    monkeypatch.setattr(f"{modulo}.obter_cliente", lambda _c: object())  # nenhum cliente HTTP real (nem laço de eventos preso)
    monkeypatch.setattr(f"{modulo}.contexto_em_cache", lambda _codigo: contexto)
    monkeypatch.setattr(f"{modulo}.pesquisar_no_google", buscar)
    monkeypatch.setattr(f"{modulo}.autocompletar_lugar", autocompletar)
    monkeypatch.setattr(f"{modulo}.detalhar_lugar", detalhar)
    servico, lugares = _servico(registro, contexto)
    parada = Parada(
        id=uuid.uuid4(), id_do_dia=_DIA, ordem_no_dia=1, nome_da_parada=registro["nome"], cidade=registro["cidade"],
        pais=_PAISES.get(registro["cidade"], "Brasil"), tipo_da_parada=registro["tipo_enviado"],
    )
    parada.nome_local = nome_local
    servico._coordenadas.update(coordenadas or {})
    resultado = asyncio.run(servico.associar(_VIAGEM, [parada]))
    gravado = lugares.adicionar.await_args.args[0] if lugares.adicionar.await_args else None
    return parada.id in resultado.confirmadas, gravado, consultas, autocompletes


def _respostas_do_diagnostico(registro: dict) -> tuple[dict, list[dict]]:
    respostas: dict = {}
    autocomplete: list[dict] = []
    for evento in registro["diagnostico"]:
        if evento["evento"] != "consulta":
            continue
        if evento["tentativa"] == "autocomplete":
            autocomplete = evento["candidatos"]
        else:
            respostas[(normalizar(evento["texto"]), evento["idioma"])] = evento["candidatos"]
    return respostas, autocomplete


# --------------------------------------------------------------------------------------------------------------
# Falhas da bateria real que o produto passa a resolver
# --------------------------------------------------------------------------------------------------------------
_RESOLVIDOS = {
    "G088": "Cristo Redentor (Rio): 2 cadastros do mesmo marco a < 2 km já não são ambiguidade (C1)",
    "G125": "Largo das Forras (C1)",
    "G126": "Largo das Foras, com erro de digitação (C1)",
    "G131": "Tragaluz: 'Lagar Tragaluz' não é o mesmo nome; o restaurante é único (C3/C1)",
    "G066": "Estância Mimosa x Estância Mimosa Ecoturismo, 100 m (C1)",
    "G076": "Zagaia Eco Resort: EcoResort = Eco Resort e o município vem no endereço (C2/M9)",
    "G077": "Pousada Olho d'Água: fora do viewport urbano, endereço Bonito - MS (C2/M9)",
    "G075": "Juanita Bar x Juanita Restaurante: palavra de categoria trocada (C3)",
    "G059": "Buraco das Aras (typo) x Buraco das Araras Ecoturismo (C3)",
    "G124": "Igreja do Rosário x Nossa Senhora do Rosário dos Homens Pretos, único na cidade (C3, passada branda)",
    "G021": "Trastevere é bairro: aceito como passeio quando o nome confere (C4/M8)",
    "G121": "Mother Church of Saint Anthony = Igreja Matriz de Santo Antônio (C8, equivalência entre idiomas)",
}


@pytest.mark.parametrize("identificador", sorted(_RESOLVIDOS))
def test_falhas_reais_da_bateria_agora_confirmam(monkeypatch, identificador):
    registro = _DIAGNOSTICO[identificador]
    respostas, autocomplete = _respostas_do_diagnostico(registro)
    confirmada, gravado, _consultas, _auto = _replay(monkeypatch, registro, respostas, autocomplete)
    assert confirmada, _RESOLVIDOS[identificador]
    assert gravado is not None and gravado.latitude is not None


def test_anhumas_abyss_resolve_com_nome_local_da_ia(monkeypatch):
    """C8: o nome em inglês só resolve com a colaboração da IA (`nome_local`), validado por similaridade >= 0,5."""

    registro = _DIAGNOSTICO["G062"]
    respostas, autocomplete = _respostas_do_diagnostico(registro)
    sem, _g, _c, _a = _replay(monkeypatch, registro, respostas, autocomplete)
    com, gravado, _c, _a = _replay(
        monkeypatch, registro, {**respostas, (normalizar("Abismo Anhumas"), "pt-BR"): respostas[(normalizar("Anhumas Abyss"), "pt-BR")]},
        autocomplete, nome_local="Abismo Anhumas",
    )
    assert sem is False  # sem o nome local, "Anhumas Abyss" não casa com "Abismo Anhumas": pendente, nada inventado
    assert com is True and gravado.nome_do_lugar == "Abismo Anhumas"


def test_cristo_redentor_do_rio_fica_com_a_estatua_e_nao_com_a_estacao(monkeypatch):
    registro = _DIAGNOSTICO["G088"]
    respostas, autocomplete = _respostas_do_diagnostico(registro)
    _confirmada, gravado, consultas, _a = _replay(monkeypatch, registro, respostas, autocomplete)
    assert gravado.id_google == "ChIJP6FKmNV_mQAR3gKVAdeEyZ0"  # `cultural_landmark` no Parque da Tijuca
    assert len(consultas) == 1  # 1 requisição


# --------------------------------------------------------------------------------------------------------------
# Falsos positivos da bateria real: nunca mais
# --------------------------------------------------------------------------------------------------------------
_NUNCA = {
    "G043": "Trattoria da Zia Bellatrix -> 'Zia Restaurant' (B1/C5: falta o token distintivo 'Bellatrix')",
    "G047": "Cristo Redentor em Roma -> 'Mosaico del Cristo come redentore…' (C5)",
    "G136": "Pousada Solar da Serra Encantada -> 'Pousada Solar da Serra' (C5: o candidato é prefixo do pedido)",
    "G140": "Catedral do Pilar de Tiradentes -> a de São João del-Rei (M7: igreja é atração urbana, presa à cidade)",
}


@pytest.mark.parametrize("identificador", sorted(_NUNCA))
def test_falsos_positivos_reais_nao_confirmam_mais(monkeypatch, identificador):
    registro = _DIAGNOSTICO[identificador]
    respostas, autocomplete = _respostas_do_diagnostico(registro)
    confirmada, gravado, _c, _a = _replay(monkeypatch, registro, respostas, autocomplete)
    assert not confirmada, _NUNCA[identificador]
    assert gravado is None  # nada gravado, nenhuma coordenada


@pytest.mark.parametrize("identificador", ["G122", "G071", "G072", "G073", "G133"])
def test_pendentes_corretos_da_bateria_continuam_pendentes(monkeypatch, identificador):
    """C7: o Google não tem o lugar pedido (outra cidade, só existe o Hotel, outro município): recusar é o certo."""

    registro = _DIAGNOSTICO[identificador]
    respostas, autocomplete = _respostas_do_diagnostico(registro)
    confirmada, gravado, _c, _a = _replay(monkeypatch, registro, respostas, autocomplete)
    assert not confirmada and gravado is None


# --------------------------------------------------------------------------------------------------------------
# Acertos da bateria real: nenhuma correção pode quebrá-los
# --------------------------------------------------------------------------------------------------------------
_ACERTOS = [
    r for r in _LOTE
    if r["situacao"] == "confirmado" and r["esperado"] == "confirmado"
    and r["cidade"] in ("Roma", "Bonito", "Rio de Janeiro", "Tiradentes")
]


def test_o_lote_traz_acertos_suficientes_para_a_regressao():
    assert len(_ACERTOS) >= 30


@pytest.mark.parametrize("registro", _ACERTOS, ids=[f"{r['id']}-{r['nome']}" for r in _ACERTOS])
def test_acertos_reais_do_lote_continuam_confirmados(monkeypatch, registro):
    lugar = registro["lugar"]
    candidato = {**lugar, "nome": lugar["nome"]}
    respostas = {(normalizar(registro["nome"]), None): [candidato]}
    confirmada, gravado, _c, _a = _replay(monkeypatch, registro, respostas, [candidato])
    assert confirmada, f"{registro['nome']} -> {lugar['nome']} deixou de confirmar"
    assert gravado is not None and gravado.id_google == lugar["id_google"]


# --------------------------------------------------------------------------------------------------------------
# Rio Sucuri (Tester): cadastro genérico com pino padrão x operador com endereço de rua
# --------------------------------------------------------------------------------------------------------------
_RETESTE = {linha["id"]: linha for linha in map(json.loads, (_PASTA / "diagnostico-reteste.jsonl").read_text(encoding="utf-8").splitlines())}


def test_rio_sucuri_descarta_o_pino_da_gruta_quando_a_gruta_ja_foi_aceita_na_viagem(monkeypatch):
    """Com a Gruta do Lago Azul já aceita na viagem, o cadastro genérico "Rio Sucuri" (mesmo pino) é descartado e o
    operador com endereço de rua é o lugar. A recusa vale pela coincidência de coordenada, não por "endereço pior"."""

    registro = _RETESTE["G063"]
    respostas, autocomplete = _respostas_do_diagnostico(registro)
    gruta = next(r for r in _LOTE if r["id"] == "G050")["lugar"]
    confirmada, gravado, consultas, _a = _replay(
        monkeypatch, registro, respostas, autocomplete, coordenadas={chave_da_coordenada(gruta["lat"], gruta["lon"]): gruta["id_google"]}
    )
    assert confirmada
    assert gravado.nome_do_lugar == "Rio Sucuri Ecoturismo Bonito"  # a 16 km, no lugar real; não o pino da Gruta
    assert (round(float(gravado.latitude), 3), round(float(gravado.longitude), 3)) == (-21.255, -56.570)
    assert len(consultas) == 1


def test_rio_sucuri_sozinho_sem_a_gruta_na_viagem_continua_sendo_o_cadastro_generico(monkeypatch):
    """Limite conhecido (documentado): sem nada que prove o pino padrão, o homônimo exato é aceito."""

    registro = _RETESTE["G063"]
    respostas, autocomplete = _respostas_do_diagnostico(registro)
    confirmada, gravado, _c, _a = _replay(monkeypatch, registro, respostas, autocomplete)
    assert confirmada and gravado.nome_do_lugar == "Rio Sucuri"


def test_operador_de_ecoturismo_com_lodging_secundario_nao_e_vetado_como_hospedagem():
    from app.mapas.identificacao import tipo_residencial_ou_hospedagem

    assert tipo_residencial_ou_hospedagem(["tourist_attraction", "lodging", "point_of_interest"], "tourist_attraction") is None
    assert tipo_residencial_ou_hospedagem(["lodging", "point_of_interest"], "lodging") == "hospedagem"
    assert tipo_residencial_ou_hospedagem(["hotel", "lodging"], "hotel") == "hospedagem"
    assert tipo_residencial_ou_hospedagem(["inn", "lodging"], None) == "hospedagem"  # sem tipo principal: qualquer um vale


def test_cadastro_generico_na_coordenada_de_outro_lugar_ja_aceito_e_recusado(monkeypatch):
    """Sem alternativa com endereço de rua, o pino padrão repetido de outro lugar da viagem não vira marcador."""

    gruta = _RETESTE["G063"]["diagnostico"][0]["candidatos"][2]  # o cadastro genérico "Rio Sucuri" (pino da Gruta)
    registro = {**_RETESTE["G063"], "nome": "Rio Sucuri"}
    contexto = _contexto(registro)

    async def viewport(*_a, **_k):
        return contexto.retangulo

    async def buscar(_c, pedido, para_identificacao=False):
        return [_resultado(gruta)]

    modulo = "app.servicos.identificacao_de_parada"
    monkeypatch.setattr(f"{modulo}.retangulo_da_cidade", viewport)
    monkeypatch.setattr(f"{modulo}.obter_cliente", lambda _c: object())  # nenhum cliente HTTP real (nem laço de eventos preso)
    monkeypatch.setattr(f"{modulo}.contexto_em_cache", lambda _c: contexto)
    monkeypatch.setattr(f"{modulo}.pesquisar_no_google", buscar)

    async def sem_autocomplete(*_a, **_k):
        return []  # o marcador do módulo desliga o stub do conftest: este teste não pode ir à rede

    monkeypatch.setattr(f"{modulo}.autocompletar_lugar", sem_autocomplete)
    servico, lugares = _servico(registro, contexto)
    from app.servicos.identificacao_de_parada import _chave_da_coordenada

    servico._coordenadas[_chave_da_coordenada(gruta["lat"], gruta["lon"])] = "ChIJ-gruta-do-lago-azul"  # a Gruta já foi aceita nesta viagem
    parada = Parada(id=uuid.uuid4(), id_do_dia=_DIA, ordem_no_dia=1, nome_da_parada="Rio Sucuri", cidade="Bonito", pais="Brasil", tipo_da_parada="atracao")
    resultado = asyncio.run(servico.associar(_VIAGEM, [parada]))
    assert resultado.nao_confirmadas == [parada] and parada.id_lugar is None
    lugares.adicionar.assert_not_awaited()


# --------------------------------------------------------------------------------------------------------------
# Placar da regressão offline: 52 de 58 e nenhum falso positivo
# --------------------------------------------------------------------------------------------------------------
def test_placar_da_regressao_offline_52_acertos_e_zero_falso_positivo(monkeypatch):
    acertos = 0
    for registro in _ACERTOS:
        lugar = registro["lugar"]
        confirmada, _g, _c, _a = _replay(monkeypatch, registro, {(normalizar(registro["nome"]), None): [lugar]}, [lugar])
        acertos += confirmada
    for identificador in sorted(_RESOLVIDOS):
        registro = _DIAGNOSTICO[identificador]
        respostas, autocomplete = _respostas_do_diagnostico(registro)
        acertos += _replay(monkeypatch, registro, respostas, autocomplete)[0]
    registro = _DIAGNOSTICO["G062"]
    respostas, autocomplete = _respostas_do_diagnostico(registro)
    acertos += _replay(
        monkeypatch, registro, {**respostas, (normalizar("Abismo Anhumas"), "pt-BR"): respostas[(normalizar("Anhumas Abyss"), "pt-BR")]},
        autocomplete, nome_local="Abismo Anhumas",
    )[0]
    falsos_positivos = 0
    for identificador in sorted(_NUNCA):
        registro = _DIAGNOSTICO[identificador]
        respostas, autocomplete = _respostas_do_diagnostico(registro)
        falsos_positivos += _replay(monkeypatch, registro, respostas, autocomplete)[0]
    assert acertos == 52  # 39 acertos do lote + 13 recuperados (Tester: 52/58 = 89,7%)
    assert falsos_positivos == 0
