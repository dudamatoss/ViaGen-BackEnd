-- Desfaz 2026-11-18-configuracoes-tamanho-da-fonte.sql.
-- Recusa a reversão se alguma conta escolheu um tamanho diferente de 'padrao' (a reversão apagaria a
-- escolha). Para reverter mesmo assim, faça antes um backup (pg_dump -t configuracoes) e exporte a coluna.
-- Pode rodar de novo.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-18-configuracoes-tamanho-da-fonte-reverter.sql

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'configuracoes' AND column_name = 'tamanho_da_fonte'
    ) AND EXISTS (
        SELECT 1 FROM configuracoes WHERE tamanho_da_fonte <> 'padrao'
    ) THEN
        RAISE EXCEPTION
            'ha conta com tamanho de fonte escolhido; a reversao apagaria essa escolha';
    END IF;
END $$;

ALTER TABLE configuracoes DROP CONSTRAINT IF EXISTS configuracoes_tamanho_da_fonte;
ALTER TABLE configuracoes DROP COLUMN IF EXISTS tamanho_da_fonte;
