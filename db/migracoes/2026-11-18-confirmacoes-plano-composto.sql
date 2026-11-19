-- Plano composto no assistente (Tarefa 10, B3): uma confirmação guarda N operações (1 a 8).
-- Aditivo: uma coluna nova, nula, e a restrição de tipos ampliada. Não recria tabela, não apaga nem
-- reescreve linha. Confirmação antiga (uma operação, nas colunas de sempre) continua válida: `operacoes`
-- fica nula e `tipo` segue um dos seis tipos originais.
--
-- Forma escolhida: coluna JSONB `operacoes` na própria linha (não tabela filha).
--   - A confirmação continua sendo UMA linha: o `FOR UPDATE`, a situação (pendente/executada/cancelada),
--     o hash do estado e a validade valem para o plano inteiro sem junção nem segunda trava.
--   - O plano é de uso único, pequeno (até 8) e sempre lido e gravado inteiro: não há consulta por
--     operação, nem chave estrangeira útil (as referências são conferidas na execução contra o estado).
--   - Tabela filha exigiria migração maior, cascata, ordenação e duas travas, sem ganho aqui.
-- Cada elemento é uma operação já resolvida (as mesmas chaves do plano devolvido ao cliente). O CHECK
-- confere só a forma (array de 1 a 8 objetos); o conteúdo é validado pelo backend.
--
-- Tipos novos: `ajustar_chegada`, `deslocar_a_partir_de` e `ajustar_ritmo` (planos montados a partir de
-- uma instrução) e `plano_composto` (várias operações pedidas juntas). Todos exigem `operacoes`; os seis
-- originais continuam sem ela.
--
-- Pode rodar de novo: coluna com IF NOT EXISTS e restrições recriadas iguais.
-- Aplicar ANTES de subir o código que mapeia a coluna (o ORM consulta todas as colunas de confirmacoes).
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-18-confirmacoes-plano-composto.sql

ALTER TABLE confirmacoes ADD COLUMN IF NOT EXISTS operacoes jsonb;

ALTER TABLE confirmacoes DROP CONSTRAINT IF EXISTS confirmacoes_tipo;
ALTER TABLE confirmacoes DROP CONSTRAINT IF EXISTS confirmacoes_operacoes;

ALTER TABLE confirmacoes ADD CONSTRAINT confirmacoes_tipo CHECK (
    tipo IN (
        'adicionar_parada',
        'remover_atividade',
        'substituir_lugar',
        'alterar_horarios',
        'reorganizar_sequencia',
        'transferir_entre_dias',
        'plano_composto',
        'ajustar_chegada',
        'deslocar_a_partir_de',
        'ajustar_ritmo'
    )
);

ALTER TABLE confirmacoes ADD CONSTRAINT confirmacoes_operacoes CHECK (
    (
        operacoes IS NULL
        AND tipo IN (
            'adicionar_parada',
            'remover_atividade',
            'substituir_lugar',
            'alterar_horarios',
            'reorganizar_sequencia',
            'transferir_entre_dias'
        )
    )
    OR (
        operacoes IS NOT NULL
        AND jsonb_typeof(operacoes) = 'array'
        AND jsonb_array_length(operacoes) BETWEEN 1 AND 8
        AND tipo IN ('plano_composto', 'ajustar_chegada', 'deslocar_a_partir_de', 'ajustar_ritmo')
    )
);
