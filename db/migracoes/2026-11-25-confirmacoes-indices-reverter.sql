-- Desfaz 2026-11-25-confirmacoes-indices.sql (e a variante concorrente). Só remove os 3 índices;
-- não toca linha nem restrição. Mantém `indice_confirmacoes_pendentes`. Testada no banco isolado antes da adoção.
-- Também remove índice INVÁLIDO que tenha sobrado de um CREATE INDEX CONCURRENTLY interrompido.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-25-confirmacoes-indices-reverter.sql

BEGIN;

DROP INDEX IF EXISTS indice_confirmacoes_da_viagem_por_data;
DROP INDEX IF EXISTS indice_confirmacoes_da_geracao;
DROP INDEX IF EXISTS indice_confirmacoes_da_proposta;

COMMIT;
