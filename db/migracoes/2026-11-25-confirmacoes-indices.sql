-- Tarefa 14, pós-entrega, item 4: índices de `confirmacoes` (adotada em 25/11/2026; aplicada só nos bancos de teste `viagen_auditoria` e `viagen_validacao`).
-- Só acrescenta índices B-tree. Não recria tabela, não apaga nem reescreve linha, não muda restrição.
-- Mantém `indice_confirmacoes_pendentes` (parcial, já serve listar/cancelar pendentes).
--
-- 1) indice_confirmacoes_da_proposta (id_proposta):
--      - `ConfirmacaoRepository.bloquear_da_proposta` (FOR UPDATE ordenado por id; trava da exclusão de
--        proposta, T14-86), hoje varredura da tabela inteira;
--      - ON DELETE CASCADE de `propostas` (exclusão de proposta, de viagem e de conta).
-- 2) indice_confirmacoes_da_geracao (id_geracao):
--      - ON DELETE SET NULL de `geracoes`: cada geração apagada (só em cascata da viagem/conta) varre
--        `confirmacoes`; uma viagem com G gerações fazia G varreduras.
-- 3) indice_confirmacoes_da_viagem_por_data (id_da_viagem, data_criacao DESC):
--      - `listar_recentes` (estado da conversa, a cada turno do assistente), hoje varredura;
--      - ON DELETE CASCADE de `viagens` (o índice parcial de pendentes não serve à cascata).
-- `id_do_usuario` fica sem índice de propósito: só a exclusão de conta o usa (uma varredura por conta).
--
-- Pode rodar de novo (IF NOT EXISTS). Em tabela grande, `CREATE INDEX` bloqueia escrita em
-- `confirmacoes` enquanto constrói; para produção com volume, use a variante
-- 2026-11-25-confirmacoes-indices-concorrente.sql (fora de transação).
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-25-confirmacoes-indices.sql
--
-- Reverter:
--   psql -d viagen -f db/migracoes/2026-11-25-confirmacoes-indices-reverter.sql
--
-- Já refletida em db/esquema.sql, em `Confirmacao.__table_args__` (app/modelos/confirmacao.py), em db/README.md e na
-- lista de tests/test_auditoria_persistencia.py::_garantir_banco.

BEGIN;

CREATE INDEX IF NOT EXISTS indice_confirmacoes_da_proposta
    ON confirmacoes (id_proposta);

CREATE INDEX IF NOT EXISTS indice_confirmacoes_da_geracao
    ON confirmacoes (id_geracao);

CREATE INDEX IF NOT EXISTS indice_confirmacoes_da_viagem_por_data
    ON confirmacoes (id_da_viagem, data_criacao DESC);

COMMIT;
