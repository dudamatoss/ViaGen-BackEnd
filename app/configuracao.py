"""Configuração lida do ambiente. Não há credencial neste arquivo."""

import ipaddress
import json
import re
from functools import lru_cache
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ALGORITMO_JWT = "HS256"
MINUTOS_JWT = 30
VERSAO_DOS_TERMOS_PADRAO = "2026-11-17.1"
TAMANHO_MINIMO_DO_SEGREDO_JWT = 32
PRAZO_PADRAO_OPENAI = 30.0
PRAZO_MINIMO_OPENAI = 1.0
PRAZO_MAXIMO_OPENAI = 600.0
PRAZO_MINIMO_DA_GERACAO = 180.0
# Folga depois da OpenAI para validar, associar lugares (Google, em sequência) e gravar.
MARGEM_DA_GERACAO = 300.0
PRAZO_PADRAO_MAPAS = 10.0
PRAZO_MINIMO_MAPAS = 1.0
PRAZO_MAXIMO_MAPAS = 60.0


class Limites(BaseSettings):
    """Limites de negócio, de tamanho e de uso (Lote D). Todos têm padrão seguro.

    Cada campo se sobrescreve pela variável de ambiente de mesmo nome em
    maiúsculas (ex.: `VIAGEN_LIMITE_DIAS_MAXIMO`). Os contratos em
    `app/esquemas/` leem estes valores uma vez, quando o módulo é importado:
    mudar a variável exige reiniciar o processo. `Configuracao` herda esta
    classe, então a aplicação os enxerga em `configuracao.viagen_limite_*`.
    O contador de uso fica na memória de cada processo (ver `docs/limites.md`).
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    # Negócio (AUD-10)
    viagen_limite_dias_maximo: int = Field(default=30, ge=1, le=366)
    viagen_limite_viajantes_maximo: int = Field(default=50, ge=1, le=10000)
    viagen_limite_destinos_por_viagem: int = Field(default=10, ge=1, le=100)
    viagen_limite_pontos_por_destino: int = Field(default=20, ge=1, le=200)
    viagen_limite_data_anos_a_frente: int = Field(default=2, ge=1, le=10)
    # Tamanho (AUD-09)
    viagen_limite_corpo_bytes: int = Field(default=65536, ge=1024, le=10_485_760)
    viagen_limite_historico_mensagens: int = Field(default=20, ge=1, le=200)
    viagen_limite_historico_caracteres: int = Field(default=12000, ge=500, le=200000)
    # Login (AUD-02): atraso progressivo, sem bloqueio permanente
    viagen_limite_login_falhas: int = Field(default=5, ge=1, le=100)
    viagen_limite_login_janela_minutos: int = Field(default=15, ge=1, le=1440)
    viagen_limite_login_atraso_inicial_segundos: int = Field(default=30, ge=1, le=3600)
    viagen_limite_login_atraso_maximo_segundos: int = Field(default=900, ge=1, le=86400)
    # Teto por e-mail, qualquer que seja o IP: contém ataque distribuído (R1 do Lote D)
    viagen_limite_login_falhas_por_email: int = Field(default=20, ge=1, le=10000)
    # Proxies (o BFF) de quem a API aceita o IP do cliente enviado em `X-Viagen-IP-Cliente`.
    # Lista de IPs ou redes (CIDR) separados por vírgula. Fora dela, o cabeçalho é ignorado.
    viagen_proxies_confiaveis: str = "127.0.0.1,::1"
    # Cadastro
    viagen_limite_cadastro_por_ip_hora: int = Field(default=20, ge=1, le=100000)
    viagen_limite_cadastro_por_email_hora: int = Field(default=5, ge=1, le=1000)
    viagen_limite_cadastro_global_hora: int = Field(default=120, ge=1, le=100000)
    # Cotas por usuário e por dia (24 h)
    viagen_limite_assistente_turnos_dia: int = Field(default=30, ge=1, le=100000)
    viagen_limite_geracoes_dia: int = Field(default=5, ge=1, le=100000)
    viagen_limite_geracoes_simultaneas: int = Field(default=1, ge=1, le=100)
    # T18 (M9): retomadas de um mesmo rascunho em 24 h. Contador em MEMÓRIA do processo: zera no restart e, com mais de um
    # worker, vale POR worker (documentado em docs/limites.md e no contrato).
    viagen_limite_retomadas_dia: int = Field(default=3, ge=1, le=100)
    viagen_limite_google_chamadas_dia: int = Field(default=100, ge=1, le=100000)
    # T18 (BE-A1): geração. O tráfego do Google da geração tem orçamento PRÓPRIO por geração (por parada que exige lugar +
    # base) e teto diário próprio; não gasta a cota de 100/dia da pessoa, que continua valendo para pesquisa, rota e assistente.
    viagen_orcamento_google_por_parada: int = Field(default=4, ge=1, le=20)
    viagen_limite_google_geracao_dia: int = Field(default=1500, ge=1, le=100000)
    # Consultas simultâneas ao Google por associação de lugares (4 a 6 recomendado), repetições de falha transitória
    # (timeout, 5xx, 429 do Google; 0 desliga) e validade em memória das resoluções (0 desliga o cache).
    viagen_google_concorrencia: int = Field(default=5, ge=1, le=10)
    viagen_google_tentativas_extras: int = Field(default=2, ge=0, le=3)
    viagen_google_cache_segundos: int = Field(default=21600, ge=0, le=86400)
    # T18 (disjuntor): depois de K falhas transitórias CONSECUTIVAS ao Google, sem nenhum sucesso no meio, a geração para de
    # consultar (as paradas restantes ficam "não consultadas" e a geração termina bloqueada, retomável). 0 desliga.
    viagen_google_falhas_para_abrir: int = Field(default=8, ge=0, le=100)
    # T18 (acréscimo do Maestro): ponto obrigatório a mais que isto, EM LINHA RETA, dos demais locais do dia gera o conflito
    # `distancia` (informativo; nunca é tempo de viagem). Sem Routes e sem custo.
    viagen_distancia_em_linha_reta_km: int = Field(default=80, ge=5, le=1000)
    # Tarefa 16 (D1): busca web do assistente. Desligada por padrão; custo e limites em docs/ai/14-busca-web-do-assistente.md.
    viagen_busca_web_ativa: bool = False
    viagen_limite_busca_web_dia: int = Field(default=15, ge=1, le=100000)
    viagen_busca_web_contexto: str = Field(default="low", pattern="^(low|medium|high)$")
    # Tarefa 20 (F1): preencher destinos sem hotel (usa Google Places e grava no roteiro). Desligado por padrão.
    viagen_preencher_hospedagem_ativa: bool = False


    @field_validator("viagen_proxies_confiaveis")
    @classmethod
    def proxies_validos(cls, valor: str) -> str:
        redes_confiaveis(valor)
        return valor


def redes_confiaveis(valor: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """Converte `VIAGEN_PROXIES_CONFIAVEIS` em redes. Item inválido impede a subida. Vazio = nenhum proxy."""

    redes = []
    for parte in valor.split(","):
        texto = parte.strip()
        if not texto:
            continue
        try:
            redes.append(ipaddress.ip_network(texto, strict=False))
        except ValueError:
            raise ValueError("proxy confiável inválido") from None
    return tuple(redes)


@lru_cache
def limites() -> Limites:
    """Limites lidos do ambiente e do `.env`, uma vez por processo."""

    return Limites()


class Configuracao(Limites):
    """Parâmetros da conexão, do token e da OpenAI. Cada ambiente define os seus."""

    # Padrão seguro (AUD-19): sem a variável, o ambiente não é local, a documentação
    # interativa fica desligada e o segredo JWT é obrigatório. `local` precisa ser explícito.
    viagen_ambiente: str = "producao"
    viagen_banco_host: str
    viagen_banco_porta: int
    viagen_banco_nome: str
    viagen_banco_usuario: str
    viagen_banco_senha: str = Field(default="", repr=False)
    viagen_jwt_segredo: str = Field(default="", repr=False)
    viagen_jwt_algoritmo: str = ALGORITMO_JWT
    viagen_jwt_minutos: int = MINUTOS_JWT
    viagen_jwt_emissor: str = "viagen-api"
    viagen_jwt_audiencia: str = "viagen-bff"
    # Versão vigente dos termos de uso; precisa coincidir com a constante da página que o FE exibe.
    viagen_versao_dos_termos: str = VERSAO_DOS_TERMOS_PADRAO
    viagen_confirmacao_minutos: int = 30
    # Assistente: "ferramentas" (turno único com function tools, padrão) ou "legado" (classificação prévia
    # em 2 chamadas, mantida só como chave de retorno até a bateria B com o modelo real).
    viagen_assistente_modo: str = "ferramentas"
    # Com `store=false`, modelos de raciocínio só aceitam os itens de raciocínio de volta se vierem cifrados:
    # o turno com ferramentas pede `reasoning.encrypted_content`. Desligue só com um modelo que não raciocina
    # (a API recusa o parâmetro nesses modelos).
    openai_raciocinio_cifrado: bool = True
    openai_api_key: str = Field(default="", repr=False)
    openai_model: str = ""
    openai_timeout: float = PRAZO_PADRAO_OPENAI
    google_maps_api_key: str = Field(default="", repr=False)
    google_maps_timeout: float = PRAZO_PADRAO_MAPAS
    # `NoDecode`: o texto cru da variável chega ao validador. Sem ele, o pydantic-settings tenta ler
    # o valor como JSON antes, e o formato documentado (separado por vírgula) derruba a subida.
    viagen_cors_origens: Annotated[list[str], NoDecode] = Field(default_factory=list)

    @field_validator("viagen_banco_host", "viagen_banco_nome", "viagen_banco_usuario")
    @classmethod
    def texto_obrigatorio(cls, valor: str) -> str:
        texto = valor.strip()
        if not texto:
            raise ValueError("não pode ficar vazio")
        return texto

    @field_validator("viagen_banco_porta")
    @classmethod
    def porta_valida(cls, valor: int) -> int:
        if not 1 <= valor <= 65535:
            raise ValueError("precisa estar entre 1 e 65535")
        return valor

    @field_validator("viagen_jwt_algoritmo")
    @classmethod
    def algoritmo_permitido(cls, valor: str) -> str:
        if valor != ALGORITMO_JWT:
            raise ValueError("algoritmo jwt não permitido")
        return valor

    @field_validator("viagen_jwt_emissor", "viagen_jwt_audiencia")
    @classmethod
    def identificador_do_token_valido(cls, valor: str) -> str:
        texto = valor.strip()
        if not texto or len(texto) > 80:
            raise ValueError("emissor ou audiência do token inválido")
        return texto

    @field_validator("viagen_versao_dos_termos")
    @classmethod
    def versao_dos_termos_valida(cls, valor: str) -> str:
        if re.fullmatch(r"[0-9A-Za-z._-]{1,40}", valor) is None:
            raise ValueError("versão dos termos inválida")
        return valor

    @field_validator("viagen_jwt_minutos")
    @classmethod
    def minutos_validos(cls, valor: int) -> int:
        if not 1 <= valor <= 1440:
            raise ValueError("expiração jwt fora do limite")
        return valor

    @field_validator("viagen_assistente_modo")
    @classmethod
    def modo_do_assistente_valido(cls, valor: str) -> str:
        texto = valor.strip().casefold()
        if texto not in {"ferramentas", "legado"}:
            raise ValueError("modo do assistente fora da lista")
        return texto

    @field_validator("viagen_confirmacao_minutos")
    @classmethod
    def validade_da_confirmacao_valida(cls, valor: int) -> int:
        if not 1 <= valor <= 1440:
            raise ValueError("validade da confirmação fora do limite")
        return valor

    @field_validator("openai_api_key", "openai_model", "google_maps_api_key")
    @classmethod
    def texto_opcional(cls, valor: str) -> str:
        return valor.strip()

    @field_validator("openai_timeout")
    @classmethod
    def prazo_da_openai_valido(cls, valor: float) -> float:
        if not PRAZO_MINIMO_OPENAI <= valor <= PRAZO_MAXIMO_OPENAI:
            raise ValueError("prazo da openai fora do limite")
        return float(valor)

    @field_validator("viagen_cors_origens", mode="before")
    @classmethod
    def origens_cors(cls, valor: object) -> list[str]:
        return _origens_cors(valor)

    @field_validator("google_maps_timeout")
    @classmethod
    def prazo_dos_mapas_valido(cls, valor: float) -> float:
        if not PRAZO_MINIMO_MAPAS <= valor <= PRAZO_MAXIMO_MAPAS:
            raise ValueError("prazo dos mapas fora do limite")
        return float(valor)

    @model_validator(mode="after")
    def segredo_jwt_aceitavel(self) -> "Configuracao":
        segredo = self.viagen_jwt_segredo
        fora_do_local = self.viagen_ambiente != "local"
        if fora_do_local or segredo:
            if segredo != segredo.strip() or len(segredo) < TAMANHO_MINIMO_DO_SEGREDO_JWT:
                raise ValueError("segredo jwt ausente ou curto")
        return self


MENSAGEM_BANCO_INVALIDO = (
    "Configuração do banco inválida. Confira VIAGEN_BANCO_HOST, "
    "VIAGEN_BANCO_PORTA, VIAGEN_BANCO_NOME e VIAGEN_BANCO_USUARIO."
)
MENSAGEM_SEGREDO_JWT_INVALIDO = (
    "Segredo JWT ausente ou curto. Sem VIAGEN_AMBIENTE=local (o padrão é producao), "
    "defina VIAGEN_JWT_SEGREDO com pelo menos 32 caracteres. "
    "Use VIAGEN_AMBIENTE=local só em desenvolvimento."
)


def descrever_configuracao_invalida(erro: ValidationError) -> list[str]:
    """Mensagens fixas para o terminal. Não repete valor nenhum da configuração."""

    segredo = False
    outros = False
    for detalhe in erro.errors():
        if "segredo jwt" in str(detalhe.get("msg", "")):
            segredo = True
        else:
            outros = True
    mensagens: list[str] = []
    if outros or not segredo:
        mensagens.append(MENSAGEM_BANCO_INVALIDO)
    if segredo:
        mensagens.append(MENSAGEM_SEGREDO_JWT_INVALIDO)
    return mensagens


def carregar_configuracao() -> Configuracao:
    return Configuracao()


def prazo_da_geracao(configuracao: Configuracao) -> float:
    """Prazo da geração e da leitura de alteração.

    O padrão de 30 segundos vale para a verificação curta e para a conversa
    do assistente. A geração de vários dias e a leitura da alteração pedida
    passam desse prazo antes de devolver o objeto. Essas duas chamadas usam
    o maior entre o prazo configurado e 180 segundos, sem ultrapassar o teto
    de 600.
    """

    return min(
        PRAZO_MAXIMO_OPENAI,
        max(float(configuracao.openai_timeout), PRAZO_MINIMO_DA_GERACAO),
    )


def janela_de_geracao_em_curso(configuracao: Configuracao) -> float:
    """Quanto tempo uma geração aberta ainda conta como "em curso".

    É o prazo da OpenAI mais uma folga para validação, associação de lugares
    e gravação. Antes era só o prazo da OpenAI, e uma segunda POST depois
    disso iniciava outra geração paga com a primeira ainda rodando.
    """

    return prazo_da_geracao(configuracao) + MARGEM_DA_GERACAO


def _origens_cors(valor: object) -> list[str]:
    """Aceita uma lista, origens separadas por vírgula ou uma lista JSON de textos.

    Vazio não libera navegador. A lista JSON (`["https://a.com"]`) é o formato que o
    pydantic-settings aceitava antes do `NoDecode`; segue aceita por compatibilidade.
    """

    if isinstance(valor, str):
        valor = valor.strip()
        if valor.startswith("["):
            try:
                valor = json.loads(valor)
            except ValueError:
                raise ValueError("origem cors inválida") from None
            if not all(isinstance(item, str) for item in valor):
                raise ValueError("origem cors inválida")
    if valor is None or valor == "":
        return []
    if isinstance(valor, list):
        texto = ",".join(str(item) for item in valor)
    elif isinstance(valor, str):
        texto = valor
    else:
        raise ValueError("origem cors inválida")
    origens: list[str] = []
    for parte in texto.split(","):
        origem = parte.strip().rstrip("/")
        if not origem or origem in origens:
            continue
        if origem == "*":
            raise ValueError("origem cors não pode ser curinga")
        endereco = urlsplit(origem)
        if (
            endereco.scheme not in {"http", "https"}
            or not endereco.hostname
            or endereco.path not in {"", "/"}
            or endereco.query
            or endereco.fragment
            or endereco.username
        ):
            raise ValueError("origem cors inválida")
        origens.append(origem)
    return origens
