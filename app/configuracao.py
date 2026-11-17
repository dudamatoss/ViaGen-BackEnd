"""Configuração lida do ambiente. Não há credencial neste arquivo."""

from urllib.parse import urlsplit

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ALGORITMO_JWT = "HS256"
MINUTOS_JWT = 30
TAMANHO_MINIMO_DO_SEGREDO_JWT = 32
PRAZO_PADRAO_OPENAI = 30.0
PRAZO_MINIMO_OPENAI = 1.0
PRAZO_MAXIMO_OPENAI = 600.0
PRAZO_MINIMO_DA_GERACAO = 180.0
PRAZO_PADRAO_MAPAS = 10.0
PRAZO_MINIMO_MAPAS = 1.0
PRAZO_MAXIMO_MAPAS = 60.0


class Configuracao(BaseSettings):
    """Parâmetros da conexão, do token e da OpenAI. Cada ambiente define os seus."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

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
    viagen_confirmacao_minutos: int = 30
    openai_api_key: str = Field(default="", repr=False)
    openai_model: str = ""
    openai_timeout: float = PRAZO_PADRAO_OPENAI
    google_maps_api_key: str = Field(default="", repr=False)
    google_maps_timeout: float = PRAZO_PADRAO_MAPAS
    viagen_cors_origens: list[str] = Field(default_factory=list)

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

    @field_validator("viagen_jwt_minutos")
    @classmethod
    def minutos_validos(cls, valor: int) -> int:
        if not 1 <= valor <= 1440:
            raise ValueError("expiração jwt fora do limite")
        return valor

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


def _origens_cors(valor: object) -> list[str]:
    """Aceita uma lista ou origens separadas por vírgula. Vazio não libera navegador."""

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
