-- Desfaz 2026-11-18-paradas-tipo-e-conteudo.sql.
-- Recusa a reversão se alguma linha perderia dado gravado nas colunas novas.
-- Se for preciso reverter mesmo assim, faça antes um backup (pg_dump -t paradas) e exporte
-- as colunas novas; esta reversão não tenta preservá-las.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-18-paradas-tipo-e-conteudo-reverter.sql

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM paradas
        WHERE tipo_da_parada IS NOT NULL
           OR atividade_principal IS NOT NULL
           OR descricao IS NOT NULL
           OR destaques IS NOT NULL
           OR dicas IS NOT NULL
    ) THEN
        RAISE EXCEPTION
            'ha parada com tipo ou conteudo novo; a reversao apagaria esse dado';
    END IF;
END $$;

ALTER TABLE paradas DROP CONSTRAINT IF EXISTS paradas_dicas;
ALTER TABLE paradas DROP CONSTRAINT IF EXISTS paradas_destaques;
ALTER TABLE paradas DROP CONSTRAINT IF EXISTS paradas_tipo;
ALTER TABLE paradas DROP COLUMN IF EXISTS dicas;
ALTER TABLE paradas DROP COLUMN IF EXISTS destaques;
ALTER TABLE paradas DROP COLUMN IF EXISTS descricao;
ALTER TABLE paradas DROP COLUMN IF EXISTS atividade_principal;
ALTER TABLE paradas DROP COLUMN IF EXISTS tipo_da_parada;
