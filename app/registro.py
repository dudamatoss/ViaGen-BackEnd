"""Registro básico de log. Não grava configuração nem senha."""

import logging


def configurar_registro() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
