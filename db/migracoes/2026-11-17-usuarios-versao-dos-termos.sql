-- Lote E (AUD-13): versão dos termos aceitos por cada conta, ao lado de `data_aceite_termos`.
-- Conta existente recebe 'legado': aceitou antes de os termos terem texto e versão.
-- O padrão 'legado' fica de propósito: se o código antigo ainda rodar contra o banco novo,
-- o cadastro continua funcionando. O código novo sempre informa a versão.
-- Não recria a tabela, não apaga linhas e não mexe em outras tabelas.
-- Pode rodar de novo: a coluna é conservada e a restrição é recriada igual.
-- Lock: ACCESS EXCLUSIVE em `usuarios`, por milissegundos (padrão constante, sem reescrever).
-- A ferramenta de migração continua em aberto na questão 25.
--
-- Aplicar (ANTES de publicar o código que lê a coluna):
--   psql -d viagen -f db/migracoes/2026-11-17-usuarios-versao-dos-termos.sql
--
-- Reverter, só quando nenhuma conta tem versão real gravada:
--   psql -d viagen -f db/migracoes/2026-11-17-usuarios-versao-dos-termos-reverter.sql

BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE usuarios
    ADD COLUMN IF NOT EXISTS versao_dos_termos text NOT NULL DEFAULT 'legado';

ALTER TABLE usuarios DROP CONSTRAINT IF EXISTS usuarios_versao_dos_termos;
ALTER TABLE usuarios ADD CONSTRAINT usuarios_versao_dos_termos CHECK (
    versao_dos_termos ~ '^[0-9A-Za-z._-]{1,40}$'
);

COMMIT;
