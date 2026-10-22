# Banco físico

O esquema confirmado em 21 de outubro de 2026 está em [esquema.sql](esquema.sql). A fonte normativa das colunas continua sendo [docs/database/data-dictionary.md](../docs/database/data-dictionary.md).

O banco local se chama `viagen`. O servidor desta máquina é um cluster do PostgreSQL 18, no usuário do sistema, em `~/Library/Application Support/ViaGen/pgdata`. A conexão local usa o soquete, sem senha gravada neste repositório.

Para aplicar de novo em um banco vazio já criado:

```bash
export PATH="$HOME/Documents/bin:$PATH"
createdb viagen
psql -d viagen -f db/esquema.sql
```

Para subir o servidor depois de reiniciar o computador:

```bash
"$HOME/Documents/bin/pg_ctl" -D "$HOME/Library/Application Support/ViaGen/pgdata" -l "$HOME/Library/Application Support/ViaGen/postgres.log" start
```
