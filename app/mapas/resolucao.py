"""Resolução geográfica de paradas: contexto da região, variantes de busca e aceite por distância.

Lógica pura (sem rede, sem banco). Quem faz as chamadas é `IdentificacaoDeParada`, que usa este módulo para
montar as tentativas progressivas e para decidir se um lugar fora do município ainda vale (M4/M7/M9).

Ordem das tentativas (cada uma só roda se a anterior não confirmou, e nenhuma roda depois de um resultado
ambíguo): 1) nome + cidade/estado/país com viés geográfico; 2) variante limpa do nome (sem prefixo de atividade,
sem acento); 3) `nome_local` da IA (ou o nome original) no idioma do país do destino; 4) autocomplete com viés.
No máximo `TETO_DE_TENTATIVAS` consultas ao Google por parada.
"""

import math
import re
from dataclasses import dataclass

from app.mapas.texto import nome_generico, normalizar, similaridade_de_nome, variantes_do_nome
from app.mapas.tipos import NATURAIS, PALAVRAS_DE_NATUREZA, URBANOS

Retangulo = tuple[float, float, float, float]

RAIO_REGIONAL_KM = 60.0
RAIO_DO_VIES_EM_METROS = 30000
TETO_DE_TENTATIVAS = 4
LIMIAR_DE_NOME = 0.8
LIMIAR_DE_NOME_BRANDO = 0.7

# Idioma do país do destino (sigla ISO) para a busca com nome local. Sem entrada: o idioma da pessoa (pt-BR).
IDIOMA_DO_PAIS = {
    "BR": "pt-BR", "PT": "pt-PT", "IT": "it", "ES": "es", "FR": "fr", "DE": "de", "AR": "es", "MX": "es",
    "CL": "es", "CO": "es", "PE": "es", "UY": "es", "PY": "es", "BO": "es", "EC": "es", "VE": "es",
    "US": "en", "GB": "en", "IE": "en", "CA": "en", "AU": "en", "NZ": "en", "NL": "nl", "BE": "fr", "CH": "de",
    "AT": "de", "GR": "el", "TR": "tr", "JP": "ja", "CN": "zh-CN", "KR": "ko", "TH": "th", "EG": "ar",
    "MA": "fr", "ZA": "en", "CZ": "cs", "PL": "pl", "HU": "hu", "HR": "hr", "SE": "sv", "NO": "no", "DK": "da",
    "FI": "fi", "RU": "ru", "IN": "en",
}
IDIOMA_DA_PESSOA = "pt-BR"


@dataclass(frozen=True)
class Regiao:
    """Contexto geográfico do destino. Tudo vem da leitura do Place ID da cidade (sem coluna nova)."""

    centro: tuple[float, float] | None = None
    retangulo: Retangulo | None = None
    estado: str | None = None
    estado_sigla: str | None = None  # "MS": o endereço do Google traz a sigla, não o nome do estado
    sigla_do_pais: str | None = None
    raio_km: float = RAIO_REGIONAL_KM

    @property
    def idioma_local(self) -> str:
        return IDIOMA_DO_PAIS.get((self.sigla_do_pais or "").upper(), IDIOMA_DA_PESSOA)

    @property
    def centro_efetivo(self) -> tuple[float, float] | None:
        if self.centro is not None:
            return self.centro
        return centro_do_retangulo(self.retangulo) if self.retangulo is not None else None


def centro_do_retangulo(retangulo: Retangulo) -> tuple[float, float]:
    sul, oeste, norte, leste = retangulo
    longitude = (oeste + leste) / 2 if oeste <= leste else ((oeste + leste + 360) / 2 + 180) % 360 - 180
    return (sul + norte) / 2, longitude


def distancia_em_km(origem: tuple[float, float], destino: tuple[float, float]) -> float:
    """Distância em linha reta (haversine). Só decide aceite regional; não é distância de rota."""

    lat1, lon1, lat2, lon2 = map(math.radians, (*origem, *destino))
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(a))


def e_natureza(tipos: list[str] | None, nomes: tuple[str, ...] = ()) -> bool:
    """Natureza/ecoturismo (M7): tipo natural do Google OU `tourist_attraction` com nome de natureza, e nunca um
    tipo urbano (igreja, museu, monumento...). "Gruta do Lago Azul" só vem com `tourist_attraction`."""

    conjunto = set(tipos or [])
    if not conjunto or conjunto & URBANOS:
        return False
    if conjunto & NATURAIS:
        return True
    palavras = {palavra for nome in nomes for palavra in normalizar(nome).replace("-", " ").split()}
    return "tourist_attraction" in conjunto and bool(palavras & PALAVRAS_DE_NATUREZA)


def aceito_na_regiao(
    regiao: Regiao | None,
    latitude: float,
    longitude: float,
    tipo_da_parada: str | None,
    tipos: list[str] | None,
    *,
    ponto_da_pessoa: bool = False,
    nomes: tuple[str, ...] = (),
) -> bool:
    """O lugar está fora da malha urbana ou em município vizinho, mas dentro do raio regional (M4/M7)?

    Só atração NATURAL ou de ecoturismo (`e_natureza`): igreja, museu, monumento e atração urbana ficam presos à
    cidade pedida (a Catedral do Pilar de São João del-Rei não é a de Tiradentes). Restaurante e hospedagem não
    usam o raio: valem pelo endereço do município (`endereco_no_municipio`). O ponto que a PESSOA escolheu não
    exige tipo (a escolha explícita vale), mas continua preso ao raio.
    """

    if regiao is None:
        return False
    centro = regiao.centro_efetivo
    if centro is None:
        return False
    if not ponto_da_pessoa:
        if tipo_da_parada != "atracao" or not e_natureza(tipos, nomes):
            return False
    elif tipo_da_parada not in (None, "atracao"):
        return False
    return distancia_em_km(centro, (latitude, longitude)) <= regiao.raio_km


_PAIS_NO_FIM = re.compile(r"[\s,\-–]*(?:brazil|brasil)\s*$")
_CEP_NO_FIM = re.compile(r"[\s,\-–]*\b\d{5}-?\d{3}\s*$")


def endereco_no_municipio(endereco: str | None, cidade: str | None, uf: str | None) -> bool:
    """M9: o ÚLTIMO trecho do endereço do Google (depois de tirar país e CEP) é "Município - UF" ou "Município, UF".

    N1: só o fim vale. Antes o município podia estar em qualquer ponto e "MS-178"/"MG-383" (código de rodovia,
    UF seguida de hífen e número) casavam: "Estrada Jardim-Bonito, MS-178, Km 30 - Jardim, MS" era de Bonito.
    Exige a UF quando ela é conhecida: "Jardim - MS" não vale para Bonito e "Bonito - PE" não vale para Bonito-MS.
    """

    base, alvo = normalizar(endereco), normalizar(cidade)
    if not base or not alvo:
        return False
    base = _CEP_NO_FIM.sub("", _PAIS_NO_FIM.sub("", base)).strip(" ,-–")
    sigla = normalizar(uf)
    if sigla:
        return bool(re.search(r"(?:^|[,\s\-–])" + re.escape(alvo) + r"\s*[-–,]\s*" + re.escape(sigla) + r"\s*$", base))
    return base.replace(" - ", ",").split(",")[-1].strip() == alvo


@dataclass(frozen=True)
class Consulta:
    """Uma tentativa de busca: o texto, o idioma da resposta e se é a tentativa de autocomplete."""

    texto: str
    idioma: str
    origem: str  # "original" | "variante" | "nome_local" | "autocomplete"
    autocomplete: bool = False


def alvos_do_nome(
    nome: str, nome_local: str | None, *, estrangeiro: bool = False, ignorar: tuple[str, ...] = ()
) -> tuple[str, ...]:
    """Nomes com que um resultado do Google pode ser comparado além do nome da IA: o nome local e as variantes.

    Fim dos alvos genéricos (B1): variante que, sem categoria e sem cidade, é só substantivo genérico ("Praia",
    "Museu") não é alvo de aceite (continua servindo de TEXTO de busca). O `nome_local` (I3) só vale como alvo se
    se parecer com o nome da parada (>= 0,5) ou se o destino for estrangeiro (tradução legítima: "Colosseo");
    senão é só texto de busca, e um nome local alucinado não desvia o portão de nome.
    """

    vistos: set[str] = {normalizar(nome)}
    saida: list[str] = []
    if nome_local and not nome_generico(nome_local, ignorar):
        if estrangeiro or similaridade_de_nome(nome, nome_local, ignorar) >= 0.5:
            vistos.add(normalizar(nome_local))
            saida.append(nome_local)
    for variante in variantes_do_nome(nome):
        if normalizar(variante) not in vistos and not nome_generico(variante, ignorar):
            vistos.add(normalizar(variante))
            saida.append(variante)
    return tuple(saida)


def plano_de_consultas(nome: str, nome_local: str | None, regiao: Regiao | None) -> list[Consulta]:
    """Tentativas na ordem em que são feitas. Sem repetir texto+idioma já usados."""

    idioma_local = regiao.idioma_local if regiao else IDIOMA_DA_PESSOA
    plano: list[Consulta] = [Consulta(nome, IDIOMA_DA_PESSOA, "original")]
    variantes = variantes_do_nome(nome)
    if variantes:
        plano.append(Consulta(variantes[0], IDIOMA_DA_PESSOA, "variante"))
    local = nome_local if nome_local and normalizar(nome_local) != normalizar(nome) else None
    if local is not None:
        plano.append(Consulta(local, idioma_local, "nome_local"))
    elif idioma_local != IDIOMA_DA_PESSOA:
        plano.append(Consulta(variantes[-1] if variantes else nome, idioma_local, "nome_local"))
    plano.append(Consulta(local or (variantes[0] if variantes else nome), idioma_local, "autocomplete", True))
    vistas: set[tuple[str, str, bool]] = set()
    final: list[Consulta] = []
    for consulta in plano:
        chave = (normalizar(consulta.texto), consulta.idioma, consulta.autocomplete)
        if chave not in vistas:
            vistas.add(chave)
            final.append(consulta)
    return final[:TETO_DE_TENTATIVAS]


_PALAVRAS_DE_BAR = frozenset({"bar", "pub", "boteco", "balada", "boate", "cervejaria", "taverna", "enoteca", "nightclub", "speakeasy"})
_INICIOS_LIVRES = ("tempo livre", "manha livre", "tarde livre", "noite livre", "livre", "descanso", "passeio", "caminhada")


def parece_bar_ou_balada(nome: str | None) -> bool:
    """M1: o nome de uma parada `livre` cita um estabelecimento de bebida/noite ("Bar del Fico")?

    Conservador: precisa conter uma palavra de bar/balada (sem "club"/"lounge" soltos: "Club Med", "lounge do
    hotel") e não começar por "tempo livre", "passeio"... A IA deve marcar esses locais como restaurante (regra
    no prompt); isto só corrige a saída que ainda vier `livre`.
    """

    texto = normalizar(nome)
    if not texto or any(texto == inicio or texto.startswith(inicio + " ") for inicio in _INICIOS_LIVRES):
        return False
    return bool(set(texto.replace("-", " ").split()) & _PALAVRAS_DE_BAR) and len(texto.split()) >= 2


def tipo_corrigido(tipo: str | None, nome: str | None) -> str | None:
    """M1: `livre` com nome de bar/balada vira `restaurante` (tipo do contrato; o Google classifica bar/pub assim)."""

    if tipo == "livre" and parece_bar_ou_balada(nome):
        return "restaurante"
    return tipo
