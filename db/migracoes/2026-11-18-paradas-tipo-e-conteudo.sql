-- Acrescenta à tabela paradas o tipo da atividade e o conteúdo detalhado.
-- Só colunas novas, todas nulas. Não recria tabela, não apaga nem reescreve linha.
-- Linha antiga fica com tudo nulo; o card cai no comentário.
-- No PostgreSQL 11+ ADD COLUMN nula, sem DEFAULT, não reescreve a tabela (só catálogo).
-- Pode rodar de novo: colunas com IF NOT EXISTS e restrições recriadas iguais.
--
-- Registro (Tarefa 9): aplicada em 18 de novembro de 2026, pelo Maestro, em viagen_auditoria,
-- viagen_validacao e viagen (desenvolvimento), esta última com autorização da responsável. Em qualquer
-- outro banco, aplicar antes de subir o código que mapeia estas colunas (o ORM consulta todas as
-- colunas de paradas).
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-18-paradas-tipo-e-conteudo.sql

ALTER TABLE paradas ADD COLUMN IF NOT EXISTS tipo_da_parada text;
ALTER TABLE paradas ADD COLUMN IF NOT EXISTS atividade_principal text;
ALTER TABLE paradas ADD COLUMN IF NOT EXISTS descricao text;
ALTER TABLE paradas ADD COLUMN IF NOT EXISTS destaques jsonb;
ALTER TABLE paradas ADD COLUMN IF NOT EXISTS dicas jsonb;

ALTER TABLE paradas DROP CONSTRAINT IF EXISTS paradas_tipo;
ALTER TABLE paradas ADD CONSTRAINT paradas_tipo CHECK (
    tipo_da_parada IS NULL OR tipo_da_parada IN (
        'atracao',
        'restaurante',
        'hospedagem',
        'deslocamento',
        'chegada',
        'livre'
    )
);

ALTER TABLE paradas DROP CONSTRAINT IF EXISTS paradas_destaques;
ALTER TABLE paradas ADD CONSTRAINT paradas_destaques CHECK (
    destaques IS NULL
    OR (jsonb_typeof(destaques) = 'array' AND jsonb_array_length(destaques) <= 8)
);

ALTER TABLE paradas DROP CONSTRAINT IF EXISTS paradas_dicas;
ALTER TABLE paradas ADD CONSTRAINT paradas_dicas CHECK (
    dicas IS NULL
    OR (jsonb_typeof(dicas) = 'array' AND jsonb_array_length(dicas) <= 6)
);

-- Sem CHECK de tamanho em atividade_principal e descricao: o limite fica no esquema Pydantic
-- (padrão de paradas.comentario), para ajustar sem nova migração.
