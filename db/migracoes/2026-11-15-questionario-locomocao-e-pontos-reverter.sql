-- Remove a tabela de pontos escolhidos e a coluna de meio de locomoção.
-- Apaga as seleções gravadas. Não apaga viagens, destinos nem lugares.
--
-- Aplicar só para desfazer db/migracoes/2026-11-15-questionario-locomocao-e-pontos.sql:
--   psql -d viagen -f db/migracoes/2026-11-15-questionario-locomocao-e-pontos-reverter.sql

DROP TABLE IF EXISTS pontos_destino;

ALTER TABLE viagens DROP CONSTRAINT IF EXISTS viagens_meio;
ALTER TABLE viagens DROP COLUMN IF EXISTS meio_de_locomocao;
