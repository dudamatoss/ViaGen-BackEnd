-- Desfaz 2026-11-30-t17-chegada-assinatura-fontes.sql.
-- ORDEM: voltar o código para antes da Tarefa 17 ANTES de reverter (o código novo lê estas colunas).
-- Recusa a reversão se alguma mensagem tiver fontes gravadas (dado visível da pessoa). Exporte antes:
--   \copy (SELECT id, id_da_conversa, ordem_da_mensagem, fontes, fontes_consultadas_em FROM mensagens WHERE fontes IS NOT NULL) TO 'fontes-t17.csv' CSV HEADER
-- Os trechos 'chegada' e as assinaturas são cache recalculável (distância e tempo medidos): saem junto e o próximo cálculo do
-- dia refaz. É a única exclusão desta reversão (declarada).
--
-- Aplicar:
--   psql -d viagen_auditoria -f db/migracoes/2026-11-30-t17-chegada-assinatura-fontes-reverter.sql

BEGIN;

SET LOCAL lock_timeout = '5s';

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM mensagens WHERE fontes IS NOT NULL OR fontes_consultadas_em IS NOT NULL) THEN
        RAISE EXCEPTION 'ha mensagem com fontes gravadas; exporte-as (veja o cabecalho) antes de reverter';
    END IF;
END $$;

DELETE FROM trechos_da_hospedagem WHERE papel = 'chegada';

ALTER TABLE trechos_da_hospedagem DROP CONSTRAINT IF EXISTS trechos_da_hospedagem_papel;
ALTER TABLE trechos_da_hospedagem ADD CONSTRAINT trechos_da_hospedagem_papel CHECK (papel IN ('ida', 'retorno'));

ALTER TABLE trechos_da_hospedagem DROP CONSTRAINT IF EXISTS trechos_da_hospedagem_assinatura;
ALTER TABLE trechos_da_hospedagem DROP COLUMN IF EXISTS assinatura;
ALTER TABLE trajetos DROP CONSTRAINT IF EXISTS trajetos_assinatura;
ALTER TABLE trajetos DROP COLUMN IF EXISTS assinatura;

ALTER TABLE mensagens DROP CONSTRAINT IF EXISTS mensagens_fontes;
ALTER TABLE mensagens DROP COLUMN IF EXISTS fontes_consultadas_em;
ALTER TABLE mensagens DROP COLUMN IF EXISTS fontes;

COMMIT;
