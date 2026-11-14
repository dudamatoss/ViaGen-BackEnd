-- Remove país, cidade e permanência de destinos.
-- Apaga os valores dessas colunas. Não recria a tabela e não mexe nas
-- colunas anteriores nem em outras tabelas.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-13-destinos-pais-cidade-permanencia-reverter.sql

ALTER TABLE destinos DROP CONSTRAINT IF EXISTS destinos_sigla;
ALTER TABLE destinos DROP CONSTRAINT IF EXISTS destinos_dias;
ALTER TABLE destinos DROP COLUMN IF EXISTS pais;
ALTER TABLE destinos DROP COLUMN IF EXISTS sigla_do_pais;
ALTER TABLE destinos DROP COLUMN IF EXISTS cidade;
ALTER TABLE destinos DROP COLUMN IF EXISTS id_google_cidade;
ALTER TABLE destinos DROP COLUMN IF EXISTS quantidade_de_dias;
