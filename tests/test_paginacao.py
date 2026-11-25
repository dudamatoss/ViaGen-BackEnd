"""Leitura de todas as páginas: contagem de consultas e ordem (Tarefa 14, Etapa 2, passo 1)."""

import asyncio
import uuid

import pytest

from app.repositorios.paginacao import listar_todas

LIMITE = 5


class _Fonte:
    """`listar` falso que conta as chamadas e respeita limite/deslocamento como o repositório."""

    def __init__(self, total: int) -> None:
        self.itens = list(range(total))
        self.chamadas: list[tuple[uuid.UUID, int, int]] = []

    async def listar(self, identificador, *, limite, deslocamento):
        self.chamadas.append((identificador, limite, deslocamento))
        return self.itens[deslocamento : deslocamento + limite]


@pytest.mark.parametrize(
    ("total", "consultas"),
    [(0, 1), (1, 1), (LIMITE - 1, 1), (LIMITE, 2), (LIMITE + 1, 2), (2 * LIMITE, 3), (2 * LIMITE + 1, 3)],
)
def test_le_tudo_na_ordem_com_o_numero_esperado_de_consultas(total, consultas):
    fonte = _Fonte(total)
    alvo = uuid.uuid4()

    resultado = asyncio.run(listar_todas(fonte.listar, alvo, LIMITE))

    assert resultado == list(range(total))
    assert len(fonte.chamadas) == consultas
    assert [c[2] for c in fonte.chamadas] == [i * LIMITE for i in range(consultas)]
    assert all(c[0] == alvo and c[1] == LIMITE for c in fonte.chamadas)
