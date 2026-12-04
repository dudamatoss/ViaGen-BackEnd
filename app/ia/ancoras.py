"""Lugares reais que a geração oferece à IA (T18, BE-A2): a IA ESCOLHE de uma lista, em vez de inventar o nome.

Antes da chamada à OpenAI o servidor faz uma busca de texto por (cidade do destino × categoria) no Google Places, filtra pelo
mesmo critério da identificação (cidade, tipo, residencial: `motivo_da_recusa`) e dá a cada lugar uma **ref** (`a1…` atração,
`r1…` restaurante, `h1…` hospedagem). A IA devolve a ref na parada (`ref_do_lugar`); o servidor liga o resultado já validado à
parada, sem nova busca. Nada daqui é exposto no contrato HTTP. Falha de uma busca nunca derruba a geração: a cidade/categoria
fica sem âncora e a IA nomeia por conta própria (segue pela identificação normal).
"""

import asyncio
import logging
from dataclasses import dataclass, field

from app.configuracao import Configuracao
from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.mapas import medicao
from app.mapas.cache import cache_de_coordenadas, cache_de_horarios
from app.mapas.erros import ErroDoGoogleMaps
from app.mapas.texto import normalizar
from app.servicos.alternativas_reais import _buscar, _regiao_do_destino
from app.servicos.contexto_da_viagem import ContextoDaViagem

_registro = logging.getLogger("viagen.ia")

# (tipo da parada, categoria do mapa, prefixo da ref, máximo oferecido à IA por cidade)
_CATEGORIAS = (
    ("atracao", "ponto_turistico", "a", 16),
    ("restaurante", "restaurante", "r", 16),
    ("hospedagem", "hospedagem", "h", 8),
)
_BUSCA_NO_MAXIMO = 20
_ENDERECO_NO_MAXIMO = 70


@dataclass(frozen=True)
class Ancora:
    ref: str
    tipo_da_parada: str  # atracao | restaurante | hospedagem
    cidade: str
    resultado: ResultadoDePesquisa


@dataclass
class Ancoras:
    por_ref: dict[str, Ancora] = field(default_factory=dict)
    buscas: int = 0
    falhas: int = 0

    def obter(self, ref: str | None) -> Ancora | None:
        return self.por_ref.get((ref or "").strip().lower())

    def bloco_do_prompt(self) -> list[dict[str, object]]:
        """Lista por cidade, no formato que o prompt descreve. Só o que ajuda a escolher: ref, nome e um trecho do endereço."""

        por_cidade: dict[str, dict[str, object]] = {}
        for ancora in self.por_ref.values():
            item = por_cidade.setdefault(
                ancora.cidade, {"cidade": ancora.cidade, "atracoes": [], "restaurantes": [], "hospedagens": []}
            )
            chave = {"atracao": "atracoes", "restaurante": "restaurantes", "hospedagem": "hospedagens"}[ancora.tipo_da_parada]
            entrada: dict[str, str] = {"ref": ancora.ref, "nome": ancora.resultado.nome_do_lugar}
            endereco = (ancora.resultado.endereco_completo or "").strip()
            if endereco:
                entrada["local"] = endereco[:_ENDERECO_NO_MAXIMO]
            item[chave].append(entrada)  # type: ignore[union-attr]
        return list(por_cidade.values())


async def buscar_ancoras(configuracao: Configuracao, contexto: ContextoDaViagem) -> Ancoras:
    """Busca as âncoras de cada destino em paralelo (limite `viagen_google_concorrencia`), com refs em ordem estável."""

    ancoras = Ancoras()
    semaforo = asyncio.Semaphore(max(1, int(getattr(configuracao, "viagen_google_concorrencia", 5))))
    destinos = sorted(contexto.destinos, key=lambda destino: (destino.ordem_do_destino, str(destino.id)))
    pendentes = []
    chaves = []
    regioes: dict[str, object] = {}
    for destino in destinos:
        cidade = destino.cidade or destino.nome_destino
        if not destino.place_id_da_cidade or normalizar(cidade) in {c for c, _t in chaves}:
            continue
        for tipo, categoria, prefixo, maximo in _CATEGORIAS:
            chaves.append((normalizar(cidade), tipo))
            pendentes.append(
                _uma_busca(semaforo, configuracao, regioes, destino.place_id_da_cidade, destino.sigla_do_pais, cidade,
                           destino.pais or "", tipo, categoria)
            )
    resultados = await asyncio.gather(*pendentes, return_exceptions=True)
    contadores = {prefixo: 0 for _t, _c, prefixo, _m in _CATEGORIAS}
    usados: set[str] = set()
    cidades_exibidas = {normalizar(d.cidade or d.nome_destino): d.cidade or d.nome_destino for d in destinos}
    for (cidade_normal, tipo), resultado in zip(chaves, resultados):
        ancoras.buscas += 1
        if isinstance(resultado, BaseException):
            ancoras.falhas += 1
            _registro.warning("ancoras indisponiveis tipo=%s", type(resultado).__name__)
            continue
        prefixo, maximo = next((p, m) for t, _c, p, m in _CATEGORIAS if t == tipo)
        for lugar in resultado[:maximo]:
            if normalizar(lugar.nome_do_lugar) in usados or "airport" in {t.lower() for t in lugar.tipos}:
                continue  # aeroporto nunca é âncora (M8) e o mesmo nome não entra duas vezes
            usados.add(normalizar(lugar.nome_do_lugar))
            contadores[prefixo] += 1
            ref = f"{prefixo}{contadores[prefixo]}"
            ancoras.por_ref[ref] = Ancora(
                ref=ref, tipo_da_parada=tipo, cidade=cidades_exibidas[cidade_normal], resultado=lugar
            )
    return ancoras


async def _uma_busca(semaforo, configuracao, regioes, place_id, sigla, cidade, pais, tipo, categoria):
    async with semaforo:
        if place_id not in regioes:
            regioes[place_id] = await _regiao_do_destino(configuracao, place_id, sigla)
        regiao = regioes[place_id]
        if regiao is None:
            return []
        vaga = {"cidade": cidade, "pais": pais}
        return await _buscar(configuracao, regiao, vaga, tipo, categoria, set(), limite=_BUSCA_NO_MAXIMO)  # type: ignore[arg-type]


async def horarios_dos_pontos(configuracao: Configuracao, ids_google: list[str]) -> dict[str, list[str]]:
    """Horário de funcionamento de cada ponto escolhido (uma leitura por ponto, em paralelo). Falha = sem horário (nunca inventa)."""

    from app.mapas.pesquisa import horarios_do_lugar

    semaforo = asyncio.Semaphore(max(1, int(getattr(configuracao, "viagen_google_concorrencia", 5))))

    validade = float(getattr(configuracao, "viagen_google_cache_segundos", 21600))

    async def uma(id_google: str) -> tuple[str, list[str] | None]:
        guardado = cache_de_horarios.obter(id_google)
        if guardado is not None and cache_de_coordenadas.obter(id_google) is None:
            guardado = None  # expiram JUNTOS: sem a coordenada em cache, lê de novo (mesma requisição) e repõe as duas
        if guardado is not None:
            medicao.contar_cache()  # BE-10: o horário de um ponto já lido há pouco não é pedido de novo
            return id_google, list(guardado)
        async with semaforo:
            try:
                linhas = await horarios_do_lugar(configuracao, id_google)
            except ErroDoGoogleMaps as erro:
                _registro.warning("horario do ponto indisponivel tipo=%s", type(erro).__name__)
                return id_google, None
            if linhas:
                cache_de_horarios.guardar(id_google, tuple(linhas), validade)
                if cache_de_coordenadas.obter(id_google) is None:
                    cache_de_coordenadas.guardar(id_google, (), validade)  # "sem coordenada": a entrada existe e vence JUNTO com o horário
            return id_google, linhas

    pares = await asyncio.gather(*(uma(i) for i in dict.fromkeys(ids_google)))
    medicao.contar("places_detalhe", 0)
    return {id_google: linhas for id_google, linhas in pares if linhas}
