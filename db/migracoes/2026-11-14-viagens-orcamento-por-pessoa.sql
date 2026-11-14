-- Acrescenta o valor de orçamento por pessoa em viagens.
-- Não recria a tabela, não apaga linhas e não mexe em outras tabelas.
-- Faixas já gravadas continuam válidas e ficam com o valor nulo.
-- Pode rodar de novo: a coluna nova é conservada e as restrições são recriadas iguais.
-- A ferramenta de migração continua em aberto na questão 25.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-14-viagens-orcamento-por-pessoa.sql
--
-- Reverter, só quando nenhuma linha usa faixa nova nem valor personalizado:
--   psql -d viagen -f db/migracoes/2026-11-14-viagens-orcamento-por-pessoa-reverter.sql

ALTER TABLE viagens ADD COLUMN IF NOT EXISTS orcamento_por_pessoa numeric(12, 2);

ALTER TABLE viagens DROP CONSTRAINT IF EXISTS viagens_faixa;
ALTER TABLE viagens ADD CONSTRAINT viagens_faixa CHECK (
    faixa_de_orcamento IN (
        'nao_definido',
        'ate_3000',
        'de_3000_a_5000',
        'de_5000_a_8000',
        'de_8000_a_12000',
        'acima_12000',
        'ate_1000',
        'de_1000_a_2500',
        'de_2500_a_5000',
        'de_5000_a_10000',
        'acima_10000',
        'personalizado'
    )
);

ALTER TABLE viagens DROP CONSTRAINT IF EXISTS viagens_orcamento;
ALTER TABLE viagens ADD CONSTRAINT viagens_orcamento CHECK (
    (
        faixa_de_orcamento = 'personalizado'
        AND orcamento_por_pessoa IS NOT NULL
        AND orcamento_por_pessoa > 0
    )
    OR (
        faixa_de_orcamento <> 'personalizado'
        AND orcamento_por_pessoa IS NULL
    )
);
