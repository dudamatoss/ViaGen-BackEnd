-- Desfaz 2026-11-23-hospedagem-aeroportos-trechos.sql.
-- Recusa a reversão se alguma linha perderia dado de escolha da pessoa: aeroporto/hora de voo, hospedagem 'informada'
-- ('sugerida' conta como nulo) e confirmação PENDENTE com tipo/operação novos. Os trechos da hospedagem são cache
-- recalculável e saem junto; confirmações já encerradas ficam (o tipo novo vira plano_composto).
-- Se for preciso reverter mesmo assim, faça antes um backup (pg_dump -t viagens -t paradas -t confirmacoes) e exporte o que
-- for necessário; esta reversão não tenta preservar esses dados. NÃO foi executada em nenhum banco.
--
-- ATENÇÃO (runbook): depois do PRIMEIRO registro real de hora de voo ou aeroporto esta reversão fica bloqueada — e isso
-- acontece cedo, porque todo `ajustar_chegada` no dia 1 grava `viagens.hora_de_chegada`. É uma trava de proteção da escolha
-- da pessoa, não um defeito. As confirmações ENCERRADAS ficam com `definir_*` dentro do JSONB `operacoes`; o código
-- ANTERIOR à Tarefa 12 só lê as pendentes, então não as vê, mas qualquer leitura do histórico por ele falharia na
-- validação do tipo da operação. Antes de reverter em banco com uso real, exporte esse histórico.
--
-- Aplicar:
--   psql -d viagen_auditoria -f db/migracoes/2026-11-23-hospedagem-aeroportos-trechos-reverter.sql

BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM viagens
        WHERE id_lugar_aeroporto_chegada IS NOT NULL
           OR hora_de_chegada IS NOT NULL
           OR id_lugar_aeroporto_saida IS NOT NULL
           OR hora_de_saida IS NOT NULL
           OR antecedencia_da_saida_em_minutos IS NOT NULL
    ) THEN
        RAISE EXCEPTION
            'ha viagem com aeroporto ou horario de voo; a reversao apagaria esse dado';
    END IF;
    -- 'sugerida' equivale a nulo (é o que vale para toda hospedagem gerada): só 'informada' é dado que se perderia.
    IF EXISTS (SELECT 1 FROM paradas WHERE origem_da_hospedagem = 'informada') THEN
        RAISE EXCEPTION
            'ha parada com hospedagem informada pela pessoa; a reversao apagaria esse dado';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM confirmacoes
        WHERE situacao = 'pendente'
          AND (
           tipo = 'ajustar_saida'
           OR (
               operacoes IS NOT NULL
               AND jsonb_path_exists(
                   operacoes,
                   '$[*] ? (@.tipo == "definir_hospedagem" || @.tipo == "definir_aeroporto_chegada" || @.tipo == "definir_aeroporto_saida")'
               )
           )
          )
    ) THEN
        RAISE EXCEPTION
            'ha confirmacao PENDENTE com tipo ou operacao novos; confirme ou cancele antes de reverter';
    END IF;
END $$;

-- Confirmação já executada, cancelada ou expirada com o tipo novo vira plano_composto (tipo antigo válido, mesmas operações
-- no JSONB): o histórico fica e o CHECK antigo volta a valer. Só as PENDENTES bloqueiam a reversão (checadas acima).
UPDATE confirmacoes SET tipo = 'plano_composto' WHERE tipo = 'ajustar_saida';

ALTER TABLE confirmacoes DROP CONSTRAINT IF EXISTS confirmacoes_operacoes;
ALTER TABLE confirmacoes DROP CONSTRAINT IF EXISTS confirmacoes_tipo;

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

-- Os trechos são cache recalculável (distância e tempo medidos): a tabela cai com o que tiver dentro.
DROP TABLE IF EXISTS trechos_da_hospedagem;

ALTER TABLE paradas DROP CONSTRAINT IF EXISTS paradas_origem_da_hospedagem;
ALTER TABLE paradas DROP COLUMN IF EXISTS origem_da_hospedagem;

DROP INDEX IF EXISTS indice_aeroporto_de_saida;
DROP INDEX IF EXISTS indice_aeroporto_de_chegada;
ALTER TABLE viagens DROP CONSTRAINT IF EXISTS viagens_antecedencia_da_saida;
ALTER TABLE viagens DROP COLUMN IF EXISTS antecedencia_da_saida_em_minutos;
ALTER TABLE viagens DROP COLUMN IF EXISTS hora_de_saida;
ALTER TABLE viagens DROP COLUMN IF EXISTS id_lugar_aeroporto_saida;
ALTER TABLE viagens DROP COLUMN IF EXISTS hora_de_chegada;
ALTER TABLE viagens DROP COLUMN IF EXISTS id_lugar_aeroporto_chegada;

COMMIT;
