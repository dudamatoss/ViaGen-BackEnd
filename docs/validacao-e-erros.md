# Validação e erros da API

Os contratos de cadastro, viagem e roteiro ainda não existem. Esta página fixa o padrão que eles vão usar.

## Validação

Todo corpo de requisição futuro herda `ModeloApi`, em `app/validacao.py`.

- Texto chega sem espaços nas pontas.
- Campo que a API não conhece é recusado.
- Tipo, obrigatoriedade, tamanho, limite numérico e lista de valores ficam no campo, com `Field` e `Literal`.
- A mensagem de erro não devolve o valor recebido. Uma senha ou um e-mail inválido não volta no JSON.

Uma falha de validação responde `422` com o código `dados_invalidos`. Um erro interno responde `500`. Os dois não se misturam.

## Corpo do erro

```json
{
  "codigo": "dados_invalidos",
  "mensagem": "Os dados enviados não são válidos.",
  "campos": [
    {"campo": "quantidade", "mensagem": "valor fora do limite"}
  ]
}
```

`campos` só aparece na validação.

| Situação | HTTP | Código |
| --- | --- | --- |
| Dados incompatíveis com o contrato | 422 | `dados_invalidos` |
| Rota ou recurso inexistente | 404 | `nao_encontrado` |
| Regra do banco, como valor duplicado | 409 | `conflito` |
| Banco indisponível | 503 | `dependencia_indisponivel` |
| Falha inesperada | 500 | `erro_interno` |

O `409` e o `500` não incluem o SQL nem o texto da exceção. O `503` da conexão usa a mensagem de `ConexaoIndisponivel`, que não leva usuário nem senha. As outras falhas de banco usam a mensagem fixa `Um serviço necessário está indisponível.`

Os tratadores estão em `app/erros.py` e são registrados por `registrar_tratadores` na criação da aplicação. Isso usa o `exception_handler` do FastAPI. O `409` também recebe `sqlalchemy.exc.IntegrityError`, que é a exceção do `flush` e do `commit` da sessão, e `Conflito`, quando o serviço recusa um e-mail já usado. O `503` também recebe `sqlalchemy.exc.OperationalError`. O serviço não converte a exceção do banco. A mensagem de `Conflito` é a frase fixa do `409` e não repete o e-mail.
