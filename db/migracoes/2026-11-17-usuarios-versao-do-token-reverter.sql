-- Remove `usuarios.versao_do_token` (Lote E, AUD-06). Não apaga conta nem outra coluna.
-- Perde-se só a contagem de revogações: depois da reversão, nenhum token é revogado por versão.
-- Só rode depois de publicar o código sem a leitura da coluna; do contrário, todo login falha.
-- Pode rodar de novo.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-17-usuarios-versao-do-token-reverter.sql

BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE usuarios DROP CONSTRAINT IF EXISTS usuarios_versao_do_token;
ALTER TABLE usuarios DROP COLUMN IF EXISTS versao_do_token;

COMMIT;
