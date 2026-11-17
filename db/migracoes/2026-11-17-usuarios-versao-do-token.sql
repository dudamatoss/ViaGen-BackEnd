-- Lote E (AUD-06): versão do token de acesso de cada conta. Trocar a senha, sair e excluir
-- sobem a versão; token com versão antiga deixa de valer. Conta existente começa em 0.
-- Não recria a tabela, não apaga linhas e não mexe em outras tabelas.
-- Pode rodar de novo: a coluna é conservada e a restrição é recriada igual.
-- Lock: ACCESS EXCLUSIVE em `usuarios`, por milissegundos (coluna com padrão constante não
-- reescreve a tabela). `lock_timeout` de 5 s evita ficar na fila atrás de transação longa.
-- A ferramenta de migração continua em aberto na questão 25.
--
-- Aplicar (ANTES de publicar o código que lê a coluna):
--   psql -d viagen -f db/migracoes/2026-11-17-usuarios-versao-do-token.sql
--
-- Reverter (DEPOIS de retirar o código que lê a coluna):
--   psql -d viagen -f db/migracoes/2026-11-17-usuarios-versao-do-token-reverter.sql

BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE usuarios
    ADD COLUMN IF NOT EXISTS versao_do_token integer NOT NULL DEFAULT 0;

ALTER TABLE usuarios DROP CONSTRAINT IF EXISTS usuarios_versao_do_token;
ALTER TABLE usuarios ADD CONSTRAINT usuarios_versao_do_token CHECK (versao_do_token >= 0);

COMMIT;
