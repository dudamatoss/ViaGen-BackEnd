"""Direção das dependências entre camadas (Tarefa 14, Etapa 2, passo 4).

`app.servicos` não importa `app.ia`: a IA usa os serviços, nunca o contrário. Os nomes antigos em `app.ia`
continuam importáveis e devolvem o mesmo módulo.
"""

import ast
import importlib
from pathlib import Path

import pytest

_RAIZ = Path(__file__).resolve().parents[1] / "app"


def _importa(caminho: Path, pacote: str) -> list[str]:
    arvore = ast.parse(caminho.read_text(encoding="utf-8"))
    encontrados: list[str] = []
    for no in ast.walk(arvore):
        if isinstance(no, ast.ImportFrom) and no.level == 0 and no.module:
            if no.module == pacote or no.module.startswith(pacote + "."):
                encontrados.append(no.module)
        elif isinstance(no, ast.Import):
            encontrados += [a.name for a in no.names if a.name == pacote or a.name.startswith(pacote + ".")]
    return encontrados


def test_servicos_nao_importam_a_camada_de_ia():
    violacoes = {
        str(arquivo.relative_to(_RAIZ)): achados
        for arquivo in sorted((_RAIZ / "servicos").glob("*.py"))
        if (achados := _importa(arquivo, "app.ia"))
    }
    assert violacoes == {}


@pytest.mark.parametrize(
    ("antigo", "novo"),
    [
        ("app.ia.contexto", "app.servicos.contexto_da_viagem"),
        ("app.ia.recomendacoes", "app.servicos.recomendacoes"),
        ("app.ia.resumo", "app.servicos.resumo_da_alteracao"),
    ],
)
def test_nome_antigo_devolve_o_mesmo_modulo(antigo, novo):
    assert importlib.import_module(antigo) is importlib.import_module(novo)
