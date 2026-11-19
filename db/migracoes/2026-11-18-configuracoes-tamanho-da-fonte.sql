-- Acrescenta a configuracoes o tamanho da fonte da conta (Tarefa 10, acessibilidade).
-- Só uma coluna nova, NOT NULL com DEFAULT 'padrao'. Não recria tabela nem apaga dado: linha antiga fica
-- 'padrao'. No PostgreSQL 11+ ADD COLUMN com DEFAULT constante não reescreve a tabela (só catálogo).
-- Pode rodar de novo: coluna com IF NOT EXISTS e restrição recriada igual.
--
-- Registro: ainda NÃO aplicada. O Maestro aplica em viagen_auditoria e viagen_validacao. Em qualquer
-- banco, aplicar ANTES de subir o código que mapeia a coluna (o ORM consulta todas as colunas de
-- configuracoes: sem a coluna, a leitura e a escrita da configuração da conta falham).
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-18-configuracoes-tamanho-da-fonte.sql

ALTER TABLE configuracoes ADD COLUMN IF NOT EXISTS tamanho_da_fonte text NOT NULL DEFAULT 'padrao';

ALTER TABLE configuracoes DROP CONSTRAINT IF EXISTS configuracoes_tamanho_da_fonte;
ALTER TABLE configuracoes ADD CONSTRAINT configuracoes_tamanho_da_fonte CHECK (
    tamanho_da_fonte IN ('pequeno', 'padrao', 'grande', 'muito_grande')
);
