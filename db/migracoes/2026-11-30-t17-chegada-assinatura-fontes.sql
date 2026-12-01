-- Tarefa 17: papel 'chegada' nos trechos da hospedagem, assinatura dos trechos medidos e fontes por mensagem.
-- Só acrescenta: colunas novas nulas e um CHECK ampliado. Não recria tabela, não apaga nem reescreve linha e não relaxa
-- nenhum UNIQUE. Linha antiga fica com assinatura/fontes nulas (valem pelos ids do plano / sem fonte).
--
-- 1) trechos_da_hospedagem.papel aceita 'chegada' (aeroporto de chegada -> hotel do dia 1; `id_lugar` = aeroporto,
--    `tipo_do_ponto` = 'aeroporto_de_chegada', `id_parada` = parada do hotel). O UNIQUE (id_do_dia, papel) já cobre o valor novo.
-- 2) assinatura (16 hex) em trajetos e trechos_da_hospedagem: hash do que foi enviado ao Routes (modo, preferência e, de cada
--    ponta, lugar + coordenada com 6 casas). Nula = medida anterior à Tarefa 17.
-- 3) mensagens.fontes (jsonb, 1 a 3 itens [{titulo, url, origem}]) e fontes_consultadas_em: links que acompanham a fala do
--    assistente, para sobreviverem a sair e voltar da conversa.
--
-- Pode rodar de novo (IF NOT EXISTS; restrições recriadas iguais).
--
-- ORDEM (obrigatória em banco com o servidor rodando):
--   1) aplicar esta migration; 2) conferir as colunas (SELECT abaixo); 3) SÓ ENTÃO copiar o código novo para o repositório que o
--   servidor recarrega. O código novo lê estas colunas: sem a migration o ORM falha. O código antigo continua funcionando com a
--   migration aplicada (colunas nulas, CHECK ampliado).
--   Conferência:
--     SELECT table_name, column_name FROM information_schema.columns
--      WHERE (table_name IN ('trajetos', 'trechos_da_hospedagem') AND column_name = 'assinatura')
--         OR (table_name = 'mensagens' AND column_name IN ('fontes', 'fontes_consultadas_em'));   -- 4 linhas
--
-- Os ALTER pedem trava exclusiva por instantes: o lock_timeout abaixo faz a migration falhar sem esperar indefinidamente se o
-- servidor estiver no meio de uma transação longa (basta rodar de novo).
--
-- Registro (Tarefa 17): aplicada em viagen_auditoria; a aplicação no banco de desenvolvimento (viagen) espera backup (pg_dump)
-- e confirmação da responsável.
--
-- Aplicar:
--   psql -d viagen_auditoria -f db/migracoes/2026-11-30-t17-chegada-assinatura-fontes.sql
--
-- Reverter (VOLTAR O CÓDIGO ANTES, depois reverter):
--   psql -d viagen_auditoria -f db/migracoes/2026-11-30-t17-chegada-assinatura-fontes-reverter.sql

BEGIN;

SET LOCAL lock_timeout = '5s';

-- 1) trechos_da_hospedagem: 3º papel -----------------------------------------------------------------

ALTER TABLE trechos_da_hospedagem DROP CONSTRAINT IF EXISTS trechos_da_hospedagem_papel;
ALTER TABLE trechos_da_hospedagem ADD CONSTRAINT trechos_da_hospedagem_papel
    CHECK (papel IN ('chegada', 'ida', 'retorno'));

-- 2) assinatura do trecho medido ----------------------------------------------------------------------

ALTER TABLE trajetos ADD COLUMN IF NOT EXISTS assinatura text;
ALTER TABLE trajetos DROP CONSTRAINT IF EXISTS trajetos_assinatura;
ALTER TABLE trajetos ADD CONSTRAINT trajetos_assinatura
    CHECK (assinatura IS NULL OR assinatura ~ '^[0-9a-f]{16}$');

ALTER TABLE trechos_da_hospedagem ADD COLUMN IF NOT EXISTS assinatura text;
ALTER TABLE trechos_da_hospedagem DROP CONSTRAINT IF EXISTS trechos_da_hospedagem_assinatura;
ALTER TABLE trechos_da_hospedagem ADD CONSTRAINT trechos_da_hospedagem_assinatura
    CHECK (assinatura IS NULL OR assinatura ~ '^[0-9a-f]{16}$');

-- 3) fontes por mensagem do assistente ------------------------------------------------------------------

ALTER TABLE mensagens ADD COLUMN IF NOT EXISTS fontes jsonb;
ALTER TABLE mensagens ADD COLUMN IF NOT EXISTS fontes_consultadas_em date;
ALTER TABLE mensagens DROP CONSTRAINT IF EXISTS mensagens_fontes;
ALTER TABLE mensagens ADD CONSTRAINT mensagens_fontes CHECK (
    (fontes IS NULL AND fontes_consultadas_em IS NULL)
    OR (
        fontes IS NOT NULL
        AND jsonb_typeof(fontes) = 'array'
        AND jsonb_array_length(fontes) BETWEEN 1 AND 3
        AND quem_escreveu = 'assistente'
    )
);

COMMIT;
