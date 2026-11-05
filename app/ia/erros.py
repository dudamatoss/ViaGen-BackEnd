"""Falhas da integração com a OpenAI. O texto não leva chave nem corpo da resposta."""


class ErroDaOpenAI(Exception):
    """Falha segura para quem chama a integração. A mensagem pode ir ao log operacional."""

    def __init__(self, mensagem: str) -> None:
        super().__init__(mensagem)


class ChaveDaOpenAIAusente(ErroDaOpenAI):
    """A variável da chave está vazia. A aplicação continua no ar."""

    def __init__(self) -> None:
        super().__init__("A chave da integração com a IA não está configurada.")


class ModeloDaOpenAIAusente(ErroDaOpenAI):
    """O identificador do modelo não foi definido no ambiente."""

    def __init__(self) -> None:
        super().__init__("O modelo da integração com a IA não está configurado.")


class CredenciaisDaOpenAIInvalidas(ErroDaOpenAI):
    """O provedor recusou a chave ou a permissão dela."""

    def __init__(self) -> None:
        super().__init__("As credenciais da integração com a IA foram recusadas.")


class PrazoDaOpenAIEsgotado(ErroDaOpenAI):
    """A tentativa estourou o prazo configurado."""

    def __init__(self) -> None:
        super().__init__("A integração com a IA não respondeu no prazo.")


class LimiteDaOpenAIExcedido(ErroDaOpenAI):
    """O provedor devolveu limite de uso."""

    def __init__(self) -> None:
        super().__init__("A integração com a IA recusou a solicitação por limite de uso.")


class OpenAIIndisponivel(ErroDaOpenAI):
    """Não houve conexão ou o provedor respondeu com falha própria."""

    def __init__(self) -> None:
        super().__init__("A integração com a IA está indisponível.")


class RespostaDaOpenAIInesperada(ErroDaOpenAI):
    """O retorno não é um texto utilizável ou o provedor recusou a forma do pedido."""

    def __init__(self) -> None:
        super().__init__("A integração com a IA devolveu uma resposta inesperada.")


class RespostaDaOpenAIIncompleta(ErroDaOpenAI):
    """A resposta veio truncada ou sem o objeto esperado. A mensagem é fixa."""

    def __init__(self) -> None:
        super().__init__("A integração com a IA devolveu uma resposta incompleta.")
        self.modelo = ""
        self.texto_enviado: int | None = None
        self.texto_reusado: int | None = None
        self.texto_resposta: int | None = None
