# Persistência com SQLAlchemy

A infraestrutura está em `app/persistencia.py`. Os modelos mapeados são `Usuario` e `Preferencia`. Viagem e roteiro ainda não têm modelo. A decisão da infraestrutura é a E3, de 24 de outubro de 2026.

## Onde os modelos vão ficar

A classe `Base` é a base declarativa compartilhada. Cada entidade futura será uma subclasse dela, com o nome da tabela e das colunas iguais aos do banco `viagen`.

`registrar_modelos()` é o único lugar que importa esses módulos. O ciclo de vida da aplicação chama essa função ao subir. Hoje o registro contém `usuarios` e `preferencias`.

## Sessão

`criar_aplicacao` guarda a configuração já carregada. No ciclo de vida, a aplicação cria um motor e uma fábrica de sessões e os coloca em `app.state`. No desligamento, descarta o motor.

`obter_sessao` é a dependência do FastAPI para um pedido futuro. Ela abre uma `AsyncSession` e a fecha ao terminar, mesmo quando o pedido falha. A sessão não grava sozinha: o código de negócio chama `commit` quando a operação estiver completa. Sem esse chamado, o fechamento desfaz a transação aberta.

## A mesma conexão

O motor usa `Configuracao`, as variáveis `VIAGEN_BANCO_*` e o dialeto `postgresql+psycopg`. É o psycopg 3 já aceito em E2, na API assíncrona. Não há `create_engine` síncrono e não há uma segunda leitura de ambiente.

O pool do SQLAlchemy fica desligado, com `NullPool`. Cada uso abre uma conexão e a fecha, como `app/banco.py` já faz na verificação. O tempo limite continua sendo os 5 segundos de `TEMPO_LIMITE_SEGUNDOS`. Senha vazia não é enviada.

`app/banco.py` segue responsável por `SELECT 1` na verificação. `GET /health` não consulta o banco.

## Modelo `preferencias`

`Preferencia` está em `app/modelos/preferencia.py`. A tabela já existe. O modelo não a cria.

| Coluna | No modelo |
| --- | --- |
| `id_do_usuario` | `uuid`, chave primária e chave estrangeira de `usuarios.id`. Sem `gen_random_uuid()`: o valor é o id da conta |
| `estilo_de_viagem` | `text`, opcional. `CHECK` `preferencias_estilo`: `relaxante`, `equilibrado`, `aventureiro`, `cultural`, `luxo`, `economico`, ou nulo |
| `tipo_de_acomodacao` | `text`, opcional. `CHECK` `preferencias_acomodacao`: `hotel`, `hostel`, `apartamento`, `pousada`, `resort`, ou nulo |
| `interesses` | `text`, opcional, livre |
| `destinos_que_quer_evitar` | `text`, opcional, livre |
| `data_atualizacao` | `timestamptz`, obrigatório, padrão `now()` só na inserção |

O relacionamento é um par: `Usuario.preferencia` e `Preferencia.usuario`. Uma conta tem zero ou uma preferência. A exclusão em cascata é a regra do PostgreSQL, `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. O lado da conta usa `passive_deletes`, para o ORM deixar essa exclusão com o banco. Não há segundo relacionamento.

O `CHECK` vale no PostgreSQL. O modelo registra o mesmo contrato e não converte rótulos da tela, como Relaxante ou Econômico. Não há gatilho: uma alteração da linha não muda `data_atualizacao` sozinha. Não há índice além de `preferencias_pkey`.

## Por que o ORM não cria as tabelas

O banco foi criado por `db/esquema.sql`. Esse script tem restrições, índices parciais e regras que `Base.metadata.create_all()` não reproduz. A aplicação não chama `create_all` nem `drop_all`. Também não gera migração. A ferramenta de migração continua em aberto na questão 25.

## Testes

Na raiz do repositório, com o ambiente ativo:

```bash
source .venv/bin/activate
python -m pytest
```

Os testes de `tests/test_persistencia.py` não precisam do PostgreSQL. Eles conferem a base, a fábrica de sessões, o fechamento da sessão, o descarte do motor e o uso do psycopg sem abrir conexão.

`tests/test_persistencia_integracao.py` executa `SELECT 1` pela sessão no banco local `viagen`. `tests/test_usuario_integracao.py` e `tests/test_preferencia_integracao.py` comparam o mapeamento com o catálogo. Nenhum deles grava registros. Precisam do PostgreSQL no ar.
