-- Variante de 2026-11-25-confirmacoes-indices.sql para banco com volume (adotada; para produção com volume).
-- CREATE INDEX CONCURRENTLY não bloqueia escrita em `confirmacoes`, mas:
--   - não roda dentro de transação: aplique SÓ com `psql -f` (cada comando vai sozinho). Não use em
--     `cursor.execute(script)` com o arquivo inteiro (psycopg manda tudo num bloco e o PostgreSQL recusa);
--   - se for interrompido, o índice fica INVÁLIDO: rode o -reverter.sql e aplique de novo.
-- Mesmos índices, mesmos nomes; o -reverter.sql serve às duas versões.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-25-confirmacoes-indices-concorrente.sql

CREATE INDEX CONCURRENTLY IF NOT EXISTS indice_confirmacoes_da_proposta
    ON confirmacoes (id_proposta);

CREATE INDEX CONCURRENTLY IF NOT EXISTS indice_confirmacoes_da_geracao
    ON confirmacoes (id_geracao);

CREATE INDEX CONCURRENTLY IF NOT EXISTS indice_confirmacoes_da_viagem_por_data
    ON confirmacoes (id_da_viagem, data_criacao DESC);
