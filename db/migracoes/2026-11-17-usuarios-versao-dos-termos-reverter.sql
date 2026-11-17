-- Remove `usuarios.versao_dos_termos` (Lote E, AUD-13).
-- Recusa a reversão se alguma conta tem versão real (diferente de 'legado'): apagaria a prova
-- de qual texto a pessoa aceitou. `data_aceite_termos` não é tocada.
-- Só rode depois de publicar o código sem a leitura da coluna.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-17-usuarios-versao-dos-termos-reverter.sql

-- A conferência roda DENTRO da transação, depois do lock exclusivo: nenhum cadastro em curso
-- consegue gravar uma versão entre a conferência e o DROP COLUMN. Se a coluna já não existe,
-- não há o que conferir e o script segue sem efeito.

BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE usuarios IN ACCESS EXCLUSIVE MODE;

DO $$
DECLARE
    com_versao_real boolean := false;
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'usuarios'
          AND column_name = 'versao_dos_termos'
    ) THEN
        EXECUTE 'SELECT EXISTS (SELECT 1 FROM usuarios WHERE versao_dos_termos <> ''legado'')'
            INTO com_versao_real;
    END IF;
    IF com_versao_real THEN
        RAISE EXCEPTION
            'ha conta com versao dos termos gravada; a reversao apagaria essa prova de aceite';
    END IF;
END $$;

ALTER TABLE usuarios DROP CONSTRAINT IF EXISTS usuarios_versao_dos_termos;
ALTER TABLE usuarios DROP COLUMN IF EXISTS versao_dos_termos;

COMMIT;
