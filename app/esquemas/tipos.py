"""Tipos reutilizáveis dos contratos.

Cada tipo corresponde a uma coluna do PostgreSQL e aceita o texto do JSON
sem transformar um número solto em data, horário ou identificador. A escala
e a lista de códigos de cada coluna continuam no contrato da entidade.
"""

import ipaddress
import re
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, AwareDatetime, BeforeValidator, Field
from pydantic_core import PydanticCustomError

from app.configuracao import limites

# Maior inteiro que cabe com folga em `integer` (int4) do PostgreSQL (AUD-15).
INT4_MAXIMO = 2_000_000_000
_PRIMEIRO_DIA_ACEITO = date(2000, 1, 1)
_TAMANHO_MAXIMO_DA_URL = 2048
_CAMINHO_RELATIVO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,499}$")


def _texto_ou_tipo(valor: object, tipo: type, codigo: str) -> object:
    if isinstance(valor, str):
        return valor.strip()
    if type(valor) is tipo:
        return valor
    raise PydanticCustomError(codigo, "tipo inválido")


def _identificador(valor: object) -> object:
    if isinstance(valor, str):
        return valor.strip()
    if isinstance(valor, uuid.UUID):
        return valor
    raise PydanticCustomError("uuid_type", "tipo inválido")


def _dia(valor: object) -> object:
    return _texto_ou_tipo(valor, date, "date_type")


def _instante(valor: object) -> object:
    return _texto_ou_tipo(valor, datetime, "datetime_type")


def _horario(valor: object) -> object:
    return _texto_ou_tipo(valor, time, "time_type")


def _sem_fuso(valor: object) -> object:
    if isinstance(valor, time) and valor.tzinfo is not None:
        raise PydanticCustomError("timezone_naive", "valor inválido")
    return valor


def _decimal(valor: object) -> object:
    if isinstance(valor, str):
        return valor.strip()
    if isinstance(valor, bool) or not isinstance(valor, (int, Decimal)):
        raise PydanticCustomError("decimal_type", "tipo inválido")
    return valor


def _inteiro(valor: object) -> object:
    if isinstance(valor, bool) or isinstance(valor, float):
        raise PydanticCustomError("int_type", "tipo inválido")
    if isinstance(valor, int):
        return valor
    if isinstance(valor, str):
        return valor.strip()
    raise PydanticCustomError("int_type", "tipo inválido")


def _booleano(valor: object) -> object:
    if isinstance(valor, bool):
        return valor
    raise PydanticCustomError("bool_type", "tipo inválido")


def _texto_opcional(valor: object) -> object:
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise PydanticCustomError("string_type", "tipo inválido")
    texto = valor.strip()
    return texto or None


Identificador = Annotated[
    uuid.UUID,
    BeforeValidator(_identificador),
    Field(
        description="Identificador UUID.",
        examples=["6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b"],
    ),
]
Dia = Annotated[
    date,
    BeforeValidator(_dia),
    Field(
        description="Data de calendário, no formato AAAA-MM-DD.",
        examples=["2026-11-03"],
    ),
]
Horario = Annotated[
    time,
    BeforeValidator(_horario),
    AfterValidator(_sem_fuso),
    Field(
        description="Horário sem fuso, no formato HH:MM:SS.",
        examples=["09:30:00"],
    ),
]
Instante = Annotated[
    AwareDatetime,
    BeforeValidator(_instante),
    Field(
        description="Instante com fuso, no formato ISO-8601.",
        examples=["2026-11-03T19:00:00Z"],
    ),
]
ValorDecimal = Annotated[
    Decimal,
    BeforeValidator(_decimal),
    Field(
        description="Número exato. No JSON, chega e sai como texto.",
        examples=["1.250000"],
    ),
]
InteiroPositivo = Annotated[
    int,
    BeforeValidator(_inteiro),
    Field(gt=0, description="Inteiro maior que zero.", examples=[1]),
]
LimiteDePagina = Annotated[
    int,
    BeforeValidator(_inteiro),
    Field(ge=1, le=100, description="Quantidade de linhas da página.", examples=[20]),
]
Deslocamento = Annotated[
    int,
    BeforeValidator(_inteiro),
    Field(ge=0, description="Quantidade de linhas puladas.", examples=[0]),
]
Booleano = Annotated[
    bool,
    BeforeValidator(_booleano),
    Field(description="Valor lógico.", examples=[True]),
]
TextoOpcional = Annotated[
    str | None,
    BeforeValidator(_texto_opcional),
    Field(description="Texto opcional. Vazio fica nulo."),
]
QuantidadeDeDias = Annotated[
    int,
    BeforeValidator(_inteiro),
    Field(
        gt=0,
        le=limites().viagen_limite_dias_maximo,
        description="Quantidade de dias, de 1 até o máximo configurado (padrão 30).",
        examples=[4],
    ),
]
QuantidadeDeViajantes = Annotated[
    int,
    BeforeValidator(_inteiro),
    Field(
        gt=0,
        le=limites().viagen_limite_viajantes_maximo,
        description="Quantidade de pessoas, de 1 até o máximo configurado (padrão 50).",
        examples=[2],
    ),
]


def somar_anos(dia: date, anos: int) -> date:
    """Soma anos de calendário. 29/02 vira 28/02 quando o ano de destino não é bissexto."""

    try:
        return dia.replace(year=dia.year + anos)
    except ValueError:
        return dia.replace(year=dia.year + anos, day=28)


def dia_na_faixa_de_criacao(valor: date) -> date:
    """Criação de viagem: de ontem (tolerância de fuso) até hoje mais N anos (padrão 2).

    O teto é a mesma data N anos à frente, no calendário: hoje + 2 anos é aceito e
    o dia seguinte é recusado.
    """

    hoje = date.today()
    limite = somar_anos(hoje, limites().viagen_limite_data_anos_a_frente)
    if valor < hoje - timedelta(days=1) or valor > limite:
        raise PydanticCustomError("data_fora_da_faixa", "data fora da faixa permitida")
    return valor


def dia_na_faixa_ampla(valor: date | None, *, folga_em_dias: int = 0) -> date | None:
    """Alteração e demais datas: de 2000-01-01 até hoje mais N anos (mais `folga_em_dias`).

    O piso baixo deixa editar uma viagem antiga sem exigir uma data nova. O teto é o **mesmo
    da criação** (hoje + N anos de calendário), para a IA não recusar depois o que a
    alteração aceitou (R4 da rodada 3), e impede `date.max` e o estouro de `timedelta` (AUD-10).
    A `folga_em_dias` só vale para a data de um **dia** do roteiro, que pode cair até a duração
    máxima depois do início da viagem.
    """

    if valor is None:
        return None
    anos = limites().viagen_limite_data_anos_a_frente
    teto = somar_anos(date.today(), anos) + timedelta(days=folga_em_dias)
    if valor < _PRIMEIRO_DIA_ACEITO or valor > teto:
        raise PydanticCustomError("data_fora_da_faixa", "data fora da faixa permitida")
    return valor


_SUFIXOS_INTERNOS = (".local", ".localhost", ".internal", ".intranet", ".lan", ".home", ".corp", ".localdomain")


def _host_interno(host: str) -> bool:
    """IP literal, `localhost`, nome sem ponto e sufixos de rede interna não servem de link de imagem."""

    nome = host.strip("[]").lower().rstrip(".")
    try:
        ipaddress.ip_address(nome)
        return True
    except ValueError:
        pass
    if nome == "localhost" or "." not in nome or nome.endswith(_SUFIXOS_INTERNOS):
        return True
    return nome.replace(".", "").isdigit()  # formas numéricas antigas, como 2130706433 ou 127.1


def endereco_https(valor: str | None) -> str | None:
    """Aceita só `https`, com domínio público, sem usuário e senha, sem espaço e até 2048 caracteres.

    Recusa IP literal, `localhost` e nomes internos (O6 do Lote D): hoje nenhum servidor
    busca essa URL, mas um dia o otimizador de imagens poderia.
    """

    if valor is None:
        return None
    if len(valor) > _TAMANHO_MAXIMO_DA_URL or any(c.isspace() or ord(c) < 32 for c in valor):
        raise PydanticCustomError("url_invalida", "endereço inválido")
    try:
        partes = urlsplit(valor)
        porta = partes.port
    except ValueError:
        raise PydanticCustomError("url_invalida", "endereço inválido") from None
    del porta
    if (
        partes.scheme != "https"
        or not partes.hostname
        or partes.username
        or partes.password
        or _host_interno(partes.hostname)
    ):
        raise PydanticCustomError("url_invalida", "endereço inválido")
    return valor


def caminho_da_foto_seguro(valor: str | None) -> str | None:
    """Nulo, endereço `https` válido ou caminho relativo simples (sem `..`, esquema ou barra inicial)."""

    if valor is None:
        return None
    if valor.lower().startswith("https://"):
        return endereco_https(valor)
    segmentos = valor.split("/")
    if _CAMINHO_RELATIVO.fullmatch(valor) is None or ".." in segmentos or "" in segmentos:
        raise PydanticCustomError("url_invalida", "endereço inválido")
    return valor
