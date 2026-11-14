-- Acrescenta país, cidade e permanência em destinos.
-- Não recria a tabela, não apaga linhas e não mexe em outras tabelas.
-- Pode rodar de novo: coluna e restrição que já existem são conservadas.
-- A ferramenta de migração continua em aberto na questão 25.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-13-destinos-pais-cidade-permanencia.sql
--
-- Reverter, apagando só estes campos:
--   psql -d viagen -f db/migracoes/2026-11-13-destinos-pais-cidade-permanencia-reverter.sql

ALTER TABLE destinos ADD COLUMN IF NOT EXISTS pais text;
ALTER TABLE destinos ADD COLUMN IF NOT EXISTS sigla_do_pais char(2);
ALTER TABLE destinos ADD COLUMN IF NOT EXISTS cidade text;
ALTER TABLE destinos ADD COLUMN IF NOT EXISTS id_google_cidade text;
ALTER TABLE destinos ADD COLUMN IF NOT EXISTS quantidade_de_dias integer;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'destinos_sigla'
          AND conrelid = 'destinos'::regclass
    ) THEN
        ALTER TABLE destinos
            ADD CONSTRAINT destinos_sigla CHECK (
                sigla_do_pais IS NULL OR sigla_do_pais ~ '^[A-Z]{2}$'
            );
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'destinos_dias'
          AND conrelid = 'destinos'::regclass
    ) THEN
        ALTER TABLE destinos
            ADD CONSTRAINT destinos_dias CHECK (
                quantidade_de_dias IS NULL OR quantidade_de_dias > 0
            );
    END IF;
END $$;
