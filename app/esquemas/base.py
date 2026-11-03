"""Papéis dos contratos da API.

Cadastro, atualização e saída são classes distintas. Nenhuma delas consulta
o banco nem aplica regra que pertence ao serviço.
"""

from typing import Any

from app.validacao import ModeloApi


class EsquemaCadastro(ModeloApi):
    """Corpo para criar um registro.

    A chave e as datas preenchidas pelo banco ficam fora deste corpo.
    O identificador de quem pede também fica fora: a autenticação futura
    entrega esse valor ao serviço.
    """


class EsquemaAtualizacao(ModeloApi):
    """Corpo parcial.

    Campo ausente conserva o valor já gravado. Nulo enviado no JSON apaga
    o valor, quando a coluna aceita nulo. A leitura dessa diferença está
    em `campos_informados`.
    """

    def campos_informados(self) -> dict[str, Any]:
        """Devolve só o que veio no pedido, com os tipos Python do contrato."""

        return self.model_dump(exclude_unset=True)

    def foi_informado(self, campo: str) -> bool:
        return campo in self.model_fields_set


class EsquemaSaida(ModeloApi):
    """Corpo devolvido ao cliente.

    O serviço monta este objeto com valores já lidos. O schema não percorre
    relacionamento do ORM. `para_json` converte os tipos do PostgreSQL para
    valores aceitos em JSON.
    """

    def para_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json")
