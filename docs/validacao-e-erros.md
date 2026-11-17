# Validação e erros da API

Os papéis de cadastro, atualização e saída estão em [architecture/schemas.md](architecture/schemas.md). Esta página fixa a validação e o corpo de erro que esses contratos usam.

## Validação

Todo corpo de requisição herda `ModeloApi`, em `app/validacao.py`. `EsquemaCadastro`, `EsquemaAtualizacao` e `EsquemaSaida` também herdam essa classe.

- Texto chega sem espaços nas pontas.
- Campo que a API não conhece é recusado.
- Texto com o caractere NUL (`\u0000`) é recusado em qualquer campo.
- Texto de entrada tem teto de tamanho e número tem faixa (Lote D). Os valores estão em [limites.md](limites.md).
- Tipo, obrigatoriedade, tamanho, limite numérico e lista de valores ficam no campo, com `Field` e `Literal`.
- A mensagem de erro não devolve o valor recebido. Uma senha ou um e-mail inválido não volta no JSON.
- Texto ilegível de UUID, data, hora, instante ou decimal responde `formato inválido`. Tipo incompatível responde `tipo inválido`. Instante sem fuso, ou hora com fuso, responde `valor inválido`. Escala ou quantidade de dígitos do decimal responde `valor fora do limite`. O catálogo desses códigos está em `app/erros.py`.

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
| Falha da OpenAI que alcance o FastAPI | 503 | `integracao_indisponivel` |
| Falha inesperada | 500 | `erro_interno` |
| Token ausente, inválido, expirado ou conta do token inexistente | 401 | `nao_autenticado` |
| E-mail ou senha de login não conferem | 401 | `credenciais_invalidas` |
| Limite de uso ou de tentativas (login, cadastro, cotas diárias, geração simultânea). Traz `Retry-After` em segundos | 429 | `limite_excedido` |
| Corpo da requisição maior que `VIAGEN_LIMITE_CORPO_BYTES` (padrão 64 KiB) | 413 | `corpo_grande` |
| Pedido que passa de um limite de negócio, como o 11º destino da viagem | 422 | `limite_de_negocio` |
| Texto com NUL, ou número que o banco recusa (fora de `integer`) | 422 | `dados_invalidos` |

Tipos de campo novos em `campos[].mensagem` (422 `dados_invalidos`): `caractere inválido` (NUL), `senha muito comum ou previsível` (cadastro), `data fora da faixa permitida` (criação de viagem: de hoje a hoje + 2 anos) e `endereço inválido` (`link_da_imagem_de_capa`, `caminho_da_foto`). Limites, variáveis e limitações dos contadores: [limites.md](limites.md).

O `409` e o `500` não incluem o SQL nem o texto da exceção. O `503` da conexão usa a mensagem de `ConexaoIndisponivel`, que não leva usuário nem senha. As outras falhas de banco usam a mensagem fixa `Um serviço necessário está indisponível.`

Os tratadores estão em `app/erros.py` e são registrados por `registrar_tratadores` na criação da aplicação. Isso usa o `exception_handler` do FastAPI. O `409` também recebe `sqlalchemy.exc.IntegrityError`, que é a exceção do `flush` e do `commit` da sessão, e `Conflito`, quando o serviço recusa um e-mail já usado. O `503` também recebe `sqlalchemy.exc.OperationalError`. O serviço não converte a exceção do banco. A mensagem de `Conflito` é a frase fixa do `409` e não repete o e-mail. O login com e-mail desconhecido ou senha incorreta usa `CredenciaisInvalidas`. O tratador responde a frase fixa do `401` e ignora o texto da exceção, então e-mail e senha não voltam no JSON. Token recusado ou conta ausente em `GET /auth/me`, nas rotas da própria conta, nas rotas de planejamento, no catálogo de lugares e nas rotas de conversa, mensagem, geração, chamada à IA e aviso de roteiro usa `NaoAutenticado`. A resposta leva o cabeçalho `WWW-Authenticate: Bearer` e a frase fixa `Autenticação necessária.` O corpo não descreve a falha interna da assinatura. Uma falha de `app/ia/erros.py` que alcance a aplicação usa `ErroDaOpenAI`. O tratador responde `503` com `integracao_indisponivel` e a frase fixa da classe. Essa frase não inclui chave, pedido enviado nem corpo recebido. Nenhuma rota publicada levanta essa falha. A verificação fica em `python -m app.ia.verificar`.
