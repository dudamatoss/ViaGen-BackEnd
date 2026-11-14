-- Remove o valor de orçamento por pessoa e volta a lista antiga de faixas.
-- Recusa a reversão se alguma linha perderia faixa nova ou valor gravado.
-- Não recria a tabela e não mexe em outras tabelas.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-14-viagens-orcamento-por-pessoa-reverter.sql

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM viagens
        WHERE orcamento_por_pessoa IS NOT NULL
           OR faixa_de_orcamento NOT IN (
                'nao_definido',
                'ate_3000',
                'de_3000_a_5000',
                'de_5000_a_8000',
                'de_8000_a_12000',
                'acima_12000'
           )
    ) THEN
        RAISE EXCEPTION
            'ha faixa nova ou valor por pessoa; a reversao apagaria esse dado';
    END IF;
END $$;

ALTER TABLE viagens DROP CONSTRAINT IF EXISTS viagens_orcamento;
ALTER TABLE viagens DROP CONSTRAINT IF EXISTS viagens_faixa;
ALTER TABLE viagens ADD CONSTRAINT viagens_faixa CHECK (
    faixa_de_orcamento IN (
        'nao_definido',
        'ate_3000',
        'de_3000_a_5000',
        'de_5000_a_8000',
        'de_8000_a_12000',
        'acima_12000'
    )
);
ALTER TABLE viagens DROP COLUMN IF EXISTS orcamento_por_pessoa;
