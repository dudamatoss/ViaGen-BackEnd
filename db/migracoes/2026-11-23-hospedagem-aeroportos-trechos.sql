-- Tarefa 12, etapa 1: hospedagem diária e aeroportos de chegada e saída.
-- Só acrescenta: colunas novas nulas, uma tabela nova e a lista de tipos de `confirmacoes` ampliada.
-- Não recria tabela, não apaga nem reescreve linha, não relaxa nenhuma restrição UNIQUE (`trajetos`
-- continua com uma saída e uma chegada por parada).
-- Viagem e parada antigas ficam com tudo nulo: `paradas.origem_da_hospedagem` nulo vale `sugerida`.
--
-- 1) viagens: aeroporto de chegada e de saída (lugar real de `lugares`, com place_id e coordenada),
--    hora do voo e antecedência pedida pela pessoa. Tudo nulo por padrão.
--      - hora_de_chegada e hora_de_saida são relógios sem fuso (como `paradas.hora_de_inicio`). O banco
--        não guarda data de voo: o dia 1 é `data_de_inicio` e o último dia é o último de `dias_roteiro`.
--      - antecedencia_da_saida_em_minutos nulo = padrão do sistema (180 min, decisão R2). Só vale
--        quando a pessoa pediu outra.
--    O aeroporto só entra por operação do assistente (sem campo no formulário de planejamento).
-- 2) paradas.origem_da_hospedagem: `sugerida` (escolha do ViaGen) ou `informada` (a pessoa pediu o
--    hotel). Só faz sentido em parada de tipo `hospedagem`; o backend limpa o campo quando o tipo muda.
-- 3) trechos_da_hospedagem: o trecho do início do dia (`ida`: sai de hospedagem ou aeroporto até a
--    primeira parada) e o do fim do dia (`retorno`: da última parada até hospedagem ou aeroporto).
--    Um por dia e por papel. Não cabe em `trajetos`, que liga duas paradas e tem chaves únicas.
--    A polilinha não é gravada (igual a `trajetos`): volta só na resposta do cálculo do dia.
-- 4) confirmacoes: novo tipo de plano `ajustar_saida` (instrução, como `ajustar_chegada`). As
--    operações `definir_hospedagem`, `definir_aeroporto_chegada` e `definir_aeroporto_saida` viajam
--    dentro de `operacoes` (JSONB) de um `plano_composto`; o CHECK não confere o conteúdo.
--
-- Pode rodar de novo: colunas e tabela com IF NOT EXISTS, restrições recriadas iguais.
-- Aplicar ANTES de subir o código que mapeia as colunas (o ORM consulta todas as colunas de `viagens`
-- e de `paradas`).
--
-- Registro (Tarefa 12): aplicada em 23 de novembro de 2026, pelo Maestro, em viagen_auditoria, viagen_validacao e viagen
-- (desenvolvimento), esta última com autorização da responsável.
--
-- Aplicar:
--   psql -d viagen_auditoria -f db/migracoes/2026-11-23-hospedagem-aeroportos-trechos.sql
--
-- Reverter:
--   psql -d viagen_auditoria -f db/migracoes/2026-11-23-hospedagem-aeroportos-trechos-reverter.sql

BEGIN;

-- 1) viagens ---------------------------------------------------------------------------------------

ALTER TABLE viagens
    ADD COLUMN IF NOT EXISTS id_lugar_aeroporto_chegada uuid
        REFERENCES lugares (id) ON UPDATE NO ACTION ON DELETE RESTRICT;
ALTER TABLE viagens ADD COLUMN IF NOT EXISTS hora_de_chegada time;
ALTER TABLE viagens
    ADD COLUMN IF NOT EXISTS id_lugar_aeroporto_saida uuid
        REFERENCES lugares (id) ON UPDATE NO ACTION ON DELETE RESTRICT;
ALTER TABLE viagens ADD COLUMN IF NOT EXISTS hora_de_saida time;
ALTER TABLE viagens ADD COLUMN IF NOT EXISTS antecedencia_da_saida_em_minutos integer;

ALTER TABLE viagens DROP CONSTRAINT IF EXISTS viagens_antecedencia_da_saida;
ALTER TABLE viagens ADD CONSTRAINT viagens_antecedencia_da_saida CHECK (
    antecedencia_da_saida_em_minutos IS NULL
    OR (antecedencia_da_saida_em_minutos >= 0 AND antecedencia_da_saida_em_minutos <= 1440)
);

CREATE INDEX IF NOT EXISTS indice_aeroporto_de_chegada ON viagens (id_lugar_aeroporto_chegada);
CREATE INDEX IF NOT EXISTS indice_aeroporto_de_saida ON viagens (id_lugar_aeroporto_saida);

-- 2) paradas ---------------------------------------------------------------------------------------

ALTER TABLE paradas ADD COLUMN IF NOT EXISTS origem_da_hospedagem text;

ALTER TABLE paradas DROP CONSTRAINT IF EXISTS paradas_origem_da_hospedagem;
ALTER TABLE paradas ADD CONSTRAINT paradas_origem_da_hospedagem CHECK (
    origem_da_hospedagem IS NULL OR origem_da_hospedagem IN ('sugerida', 'informada')
);

-- 3) trechos_da_hospedagem -------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS trechos_da_hospedagem (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_do_dia uuid NOT NULL
        REFERENCES dias_roteiro (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    papel text NOT NULL,
    id_parada uuid NOT NULL
        REFERENCES paradas (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    id_lugar uuid NOT NULL
        REFERENCES lugares (id) ON UPDATE NO ACTION ON DELETE RESTRICT,
    tipo_do_ponto text NOT NULL,
    transporte text,
    distancia_em_metros integer,
    tempo_em_segundos integer,
    servico text NOT NULL DEFAULT 'rotas_do_google',
    data_calculo timestamptz,
    CONSTRAINT trechos_da_hospedagem_papel CHECK (papel IN ('ida', 'retorno')),
    CONSTRAINT trechos_da_hospedagem_ponto CHECK (
        tipo_do_ponto IN ('hospedagem', 'aeroporto_de_chegada', 'aeroporto_de_saida')
    ),
    CONSTRAINT trechos_da_hospedagem_distancia CHECK (
        distancia_em_metros IS NULL OR distancia_em_metros >= 0
    ),
    CONSTRAINT trechos_da_hospedagem_tempo CHECK (
        tempo_em_segundos IS NULL OR tempo_em_segundos >= 0
    ),
    CONSTRAINT indice_unico_trecho_do_dia UNIQUE (id_do_dia, papel)
);

CREATE INDEX IF NOT EXISTS indice_trecho_da_hospedagem_parada ON trechos_da_hospedagem (id_parada);
CREATE INDEX IF NOT EXISTS indice_trecho_da_hospedagem_lugar ON trechos_da_hospedagem (id_lugar);

-- 4) confirmacoes ----------------------------------------------------------------------------------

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
        'ajustar_saida',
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
        AND tipo IN (
            'plano_composto',
            'ajustar_chegada',
            'ajustar_saida',
            'deslocar_a_partir_de',
            'ajustar_ritmo'
        )
    )
);

COMMIT;
