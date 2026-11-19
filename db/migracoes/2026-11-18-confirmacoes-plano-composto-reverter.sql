-- Desfaz 2026-11-18-confirmacoes-plano-composto.sql.
-- Recusa a reversão se existir confirmação composta (com `operacoes`): a reversão apagaria as operações.
-- Para reverter mesmo assim, faça antes um backup (pg_dump -t confirmacoes) e exporte a coluna. Pode rodar
-- de novo.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-18-confirmacoes-plano-composto-reverter.sql

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'confirmacoes' AND column_name = 'operacoes'
    ) AND EXISTS (
        SELECT 1 FROM confirmacoes WHERE operacoes IS NOT NULL
    ) THEN
        RAISE EXCEPTION
            'ha confirmacao composta; a reversao apagaria as operacoes';
    END IF;
END $$;

ALTER TABLE confirmacoes DROP CONSTRAINT IF EXISTS confirmacoes_operacoes;
ALTER TABLE confirmacoes DROP CONSTRAINT IF EXISTS confirmacoes_tipo;
ALTER TABLE confirmacoes ADD CONSTRAINT confirmacoes_tipo CHECK (
    tipo IN (
        'adicionar_parada',
        'remover_atividade',
        'substituir_lugar',
        'alterar_horarios',
        'reorganizar_sequencia',
        'transferir_entre_dias'
    )
);
ALTER TABLE confirmacoes DROP COLUMN IF EXISTS operacoes;
