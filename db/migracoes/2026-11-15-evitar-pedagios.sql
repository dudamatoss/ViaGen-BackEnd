-- Acrescenta a preferência de evitar pedágio na viagem.
-- Não recria tabelas e não apaga roteiro.
-- Pode rodar de novo. A questão 25 continua aberta: isto não instala ferramenta de migração.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-15-evitar-pedagios.sql
--
-- Reverter:
--   psql -d viagen -f db/migracoes/2026-11-15-evitar-pedagios-reverter.sql

ALTER TABLE viagens
    ADD COLUMN IF NOT EXISTS evitar_pedagios boolean NOT NULL DEFAULT false;
