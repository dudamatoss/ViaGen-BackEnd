# Banco físico

O esquema confirmado em 21 de outubro de 2026 está em [esquema.sql](esquema.sql). A fonte normativa das colunas continua sendo [docs/database/data-dictionary.md](../docs/database/data-dictionary.md).

O banco local se chama `viagen`. O servidor desta máquina é um cluster do PostgreSQL 18, no usuário do sistema, em `~/Library/Application Support/ViaGen/pgdata`. A conexão local usa o soquete, sem senha gravada neste repositório.

Para um banco que já tem as 16 tabelas, o acréscimo de país, cidade e permanência em `destinos` entra pelo script incremental. Ele não apaga linhas e pode ser aplicado de novo. A reversão apaga somente essas colunas novas. A questão 25 continua aberta: isto não instala ferramenta de migração.

```bash
export PATH="$HOME/Documents/bin:$PATH"
psql -d viagen -f db/migracoes/2026-11-13-destinos-pais-cidade-permanencia.sql
```

Para desfazer esse acréscimo:

```bash
psql -d viagen -f db/migracoes/2026-11-13-destinos-pais-cidade-permanencia-reverter.sql
```

O orçamento por pessoa entra pelo script de 14 de novembro de 2026. Ele acrescenta `orcamento_por_pessoa`, amplia a lista de faixas e não apaga linhas. Pode ser aplicado de novo. A reversão recusa o comando se alguma linha tiver faixa nova ou valor gravado.

```bash
psql -d viagen -f db/migracoes/2026-11-14-viagens-orcamento-por-pessoa.sql
```

Para desfazer esse acréscimo, só quando não houver valor personalizado nem faixa nova:

```bash
psql -d viagen -f db/migracoes/2026-11-14-viagens-orcamento-por-pessoa-reverter.sql
```

O meio de locomoção e os pontos escolhidos entram pelo script de 15 de novembro de 2026. Ele acrescenta `viagens.meio_de_locomocao` e a tabela `pontos_destino`. Não apaga viagens, destinos nem lugares. Pode ser aplicado de novo. A reversão apaga a coluna e a tabela de seleções.

```bash
psql -d viagen -f db/migracoes/2026-11-15-questionario-locomocao-e-pontos.sql
```

Para desfazer esse acréscimo:

```bash
psql -d viagen -f db/migracoes/2026-11-15-questionario-locomocao-e-pontos-reverter.sql
```

A preferência de evitar pedágio entra por outro script do mesmo dia. Ela acrescenta `viagens.evitar_pedagios`, obrigatória e falsa por padrão. Não apaga viagem nem roteiro. Pode ser aplicada de novo.

**Obsoletas desde 18 de novembro de 2026 (Tarefa 9):** `viagens.meio_de_locomocao` e `viagens.evitar_pedagios` não têm mais uso. O backend não as lê, não as grava e não as devolve; o deslocamento é sempre de carro. As colunas ficam no banco, sem migration, para preservar o histórico.

```bash
psql -d viagen -f db/migracoes/2026-11-15-evitar-pedagios.sql
```

Para desfazer esse acréscimo:

```bash
psql -d viagen -f db/migracoes/2026-11-15-evitar-pedagios-reverter.sql
```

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
