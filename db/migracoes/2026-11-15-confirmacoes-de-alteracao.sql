-- Acrescenta a confirmação de uso único de uma alteração do assistente.
-- Não recria tabelas, não apaga roteiro e não grava parada.
-- Pode rodar de novo. A questão 25 continua aberta: isto não instala ferramenta de migração.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-15-confirmacoes-de-alteracao.sql
--
-- Reverter:
--   psql -d viagen -f db/migracoes/2026-11-15-confirmacoes-de-alteracao-reverter.sql

CREATE TABLE IF NOT EXISTS confirmacoes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_do_usuario uuid NOT NULL
        REFERENCES usuarios (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    id_da_viagem uuid NOT NULL
        REFERENCES viagens (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    id_proposta uuid NOT NULL
        REFERENCES propostas (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    id_geracao uuid
        REFERENCES geracoes (id) ON UPDATE NO ACTION ON DELETE SET NULL,
    situacao text NOT NULL DEFAULT 'pendente',
    tipo text NOT NULL,
    entidade text NOT NULL,
    referencia text NOT NULL,
    id_do_dia uuid,
    id_da_parada uuid,
    id_do_lugar uuid,
    numero_do_dia integer,
    numero_do_dia_destino integer,
    ordem_no_dia integer,
    ordem_no_dia_destino integer,
    nome_da_parada text,
    nome_novo text,
    cidade text,
    pais text,
    hora_de_inicio time,
    hora_de_fim time,
    duracao_em_minutos integer,
    nova_ordem text,
    explicacao text NOT NULL,
    justificativa text NOT NULL DEFAULT '',
    estado text NOT NULL,
    data_criacao timestamptz NOT NULL DEFAULT now(),
    data_execucao timestamptz,
    data_cancelamento timestamptz,
    CONSTRAINT confirmacoes_situacao CHECK (
        situacao IN ('pendente', 'executada', 'cancelada')
    ),
    CONSTRAINT confirmacoes_tipo CHECK (
        tipo IN (
            'adicionar_parada',
            'remover_atividade',
            'substituir_lugar',
            'alterar_horarios',
            'reorganizar_sequencia',
            'transferir_entre_dias'
        )
    ),
    CONSTRAINT confirmacoes_entidade CHECK (entidade IN ('parada', 'dia')),
    CONSTRAINT confirmacoes_ordem CHECK (
        (ordem_no_dia IS NULL OR ordem_no_dia > 0)
        AND (ordem_no_dia_destino IS NULL OR ordem_no_dia_destino > 0)
        AND (numero_do_dia IS NULL OR numero_do_dia > 0)
        AND (numero_do_dia_destino IS NULL OR numero_do_dia_destino > 0)
    ),
    CONSTRAINT confirmacoes_duracao CHECK (
        duracao_em_minutos IS NULL OR duracao_em_minutos >= 0
    ),
    CONSTRAINT confirmacoes_nova_ordem CHECK (
        nova_ordem IS NULL OR nova_ordem ~ '^[1-9][0-9]*(,[1-9][0-9]*)*$'
    ),
    CONSTRAINT confirmacoes_datas CHECK (
        (
            situacao = 'pendente'
            AND data_execucao IS NULL
            AND data_cancelamento IS NULL
        )
        OR (
            situacao = 'executada'
            AND data_execucao IS NOT NULL
            AND data_cancelamento IS NULL
        )
        OR (
            situacao = 'cancelada'
            AND data_cancelamento IS NOT NULL
            AND data_execucao IS NULL
        )
    )
);

CREATE INDEX IF NOT EXISTS indice_confirmacoes_pendentes
    ON confirmacoes (id_da_viagem, data_criacao)
    WHERE situacao = 'pendente';
