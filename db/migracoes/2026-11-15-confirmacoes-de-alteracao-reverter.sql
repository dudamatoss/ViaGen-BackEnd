-- Remove somente a tabela de confirmação acrescentada em 15 de novembro de 2026.
-- Não apaga viagem, proposta, dia, parada nem mensagem.

DROP INDEX IF EXISTS indice_confirmacoes_pendentes;
DROP TABLE IF EXISTS confirmacoes;
