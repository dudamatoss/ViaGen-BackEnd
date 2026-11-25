"""Compatibilidade: o módulo passou para `app.servicos.recomendacoes` (a camada de serviços não importa `app.ia`).

Este nome continua importável e devolve o MESMO módulo, então o estado e o monkeypatch de quem ainda importa
daqui valem para o módulo novo. Código novo deve importar de `app.servicos.recomendacoes`.
"""

import sys

from app.servicos import recomendacoes as _modulo

sys.modules[__name__] = _modulo
