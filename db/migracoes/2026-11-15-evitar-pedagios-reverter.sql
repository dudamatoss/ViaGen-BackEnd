-- Remove a preferência de evitar pedágio acrescentada em 2026-11-15-evitar-pedagios.sql.
-- Não apaga viagem, destino nem roteiro.

ALTER TABLE viagens
    DROP COLUMN IF EXISTS evitar_pedagios;
