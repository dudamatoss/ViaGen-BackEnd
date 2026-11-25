"""Compatibilidade: o módulo passou para `app.servicos.resumo_da_alteracao` (a camada de serviços não importa `app.ia`).

Este nome continua importável e devolve o MESMO módulo, então o estado e o monkeypatch de quem ainda importa
daqui valem para o módulo novo. Código novo deve importar de `app.servicos.resumo_da_alteracao`.
"""

import sys

from app.servicos import resumo_da_alteracao as _modulo

sys.modules[__name__] = _modulo
