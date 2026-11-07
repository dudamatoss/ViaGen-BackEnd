"""Falhas da integração com mapas. O texto não leva chave nem corpo da resposta."""


class ErroDoGoogleMaps(Exception):
    """Falha segura para quem chama a integração. A mensagem pode ir ao log operacional."""

    def __init__(self, mensagem: str) -> None:
        super().__init__(mensagem)


class ChaveDoGoogleMapsAusente(ErroDoGoogleMaps):
    """A variável da chave está vazia. A aplicação continua no ar."""

    def __init__(self) -> None:
        super().__init__("A chave da integração com mapas não está configurada.")


class CredenciaisDoGoogleMapsRecusadas(ErroDoGoogleMaps):
    """O provedor recusou a chave ou a permissão dela."""

    def __init__(self) -> None:
        super().__init__("As credenciais da integração com mapas foram recusadas.")


class PrazoDoGoogleMapsEsgotado(ErroDoGoogleMaps):
    """A tentativa estourou o prazo configurado."""

    def __init__(self) -> None:
        super().__init__("A integração com mapas não respondeu no prazo.")


class LimiteDoGoogleMapsExcedido(ErroDoGoogleMaps):
    """O provedor devolveu limite de uso."""

    def __init__(self) -> None:
        super().__init__("A integração com mapas recusou a solicitação por limite de uso.")


class GoogleMapsIndisponivel(ErroDoGoogleMaps):
    """Não houve conexão ou o provedor respondeu com falha própria."""

    def __init__(self) -> None:
        super().__init__("A integração com mapas está indisponível.")


class RotaDoGoogleNaoEncontrada(ErroDoGoogleMaps):
    """O provedor não devolveu distância e tempo utilizáveis."""

    def __init__(self) -> None:
        super().__init__("O Google não encontrou um deslocamento para esses pontos.")


class RespostaDoGoogleMapsInesperada(ErroDoGoogleMaps):
    """O status não entra nas falhas conhecidas. A mensagem não repete o corpo."""

    def __init__(self) -> None:
        super().__init__("A integração com mapas devolveu uma resposta inesperada.")
