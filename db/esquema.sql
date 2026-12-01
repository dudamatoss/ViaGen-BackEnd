-- Esquema físico do ViaGen.
-- Fonte normativa: docs/database/data-dictionary.md
-- Banco: viagen
-- Confirmado em 21 de outubro de 2026.
-- Em 13 de novembro de 2026, destinos ganhou país, cidade e permanência.
--
-- Este arquivo cria as 19 tabelas. Não inclui dados de exemplo,
-- senha, prompt nem corpo de roteiro.
-- Em 15 de novembro de 2026, DB-16 acrescentou confirmacoes.
-- Em 17 de novembro de 2026 (proposta do Lote E), usuarios ganhou versao_do_token e versao_dos_termos.
-- Em 23 de novembro de 2026 (Tarefa 12, proposta; migration 2026-11-23-hospedagem-aeroportos-trechos.sql),
-- viagens ganhou aeroportos e horas de voo, paradas ganhou origem_da_hospedagem, nasceu trechos_da_hospedagem
-- e confirmacoes aceita o tipo ajustar_saida.
-- Em 25 de novembro de 2026 (Tarefa 14; migration 2026-11-25-confirmacoes-indices.sql), confirmacoes ganhou 3 índices.
-- Em 30 de novembro de 2026 (Tarefa 17; migration 2026-11-30-t17-chegada-assinatura-fontes.sql), trechos_da_hospedagem aceita o papel
-- 'chegada', trajetos e trechos_da_hospedagem ganharam assinatura e mensagens ganhou fontes e fontes_consultadas_em.

BEGIN;

CREATE TABLE usuarios (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    nome_completo text NOT NULL,
    email text NOT NULL,
    telefone text,
    pais_onde_mora text,
    caminho_da_foto text,
    senha_protegida text NOT NULL,
    data_aceite_termos timestamptz NOT NULL,
    data_criacao timestamptz NOT NULL DEFAULT now(),
    data_atualizacao timestamptz NOT NULL DEFAULT now(),
    versao_do_token integer NOT NULL DEFAULT 0,
    versao_dos_termos text NOT NULL DEFAULT 'legado',
    CONSTRAINT usuarios_versao_do_token CHECK (versao_do_token >= 0),
    CONSTRAINT usuarios_versao_dos_termos CHECK (
        versao_dos_termos ~ '^[0-9A-Za-z._-]{1,40}$'
    )
);

CREATE UNIQUE INDEX indice_unico_email_do_usuario
    ON usuarios (lower(email));

CREATE TABLE preferencias (
    id_do_usuario uuid PRIMARY KEY
        REFERENCES usuarios (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    estilo_de_viagem text,
    tipo_de_acomodacao text,
    interesses text,
    destinos_que_quer_evitar text,
    data_atualizacao timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT preferencias_estilo CHECK (
        estilo_de_viagem IS NULL
        OR estilo_de_viagem IN (
            'relaxante', 'equilibrado', 'aventureiro', 'cultural', 'luxo', 'economico'
        )
    ),
    CONSTRAINT preferencias_acomodacao CHECK (
        tipo_de_acomodacao IS NULL
        OR tipo_de_acomodacao IN (
            'hotel', 'hostel', 'apartamento', 'pousada', 'resort'
        )
    )
);

CREATE TABLE notificacoes (
    id_do_usuario uuid PRIMARY KEY
        REFERENCES usuarios (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    avisa_roteiro boolean NOT NULL DEFAULT true,
    avisa_viagem boolean NOT NULL DEFAULT true,
    avisa_novidades boolean NOT NULL DEFAULT false,
    data_atualizacao timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE configuracoes (
    id_do_usuario uuid PRIMARY KEY
        REFERENCES usuarios (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    idioma text NOT NULL DEFAULT 'pt-BR',
    aparencia_da_tela text NOT NULL DEFAULT 'sistema',
    data_atualizacao timestamptz NOT NULL DEFAULT now(),
    tamanho_da_fonte text NOT NULL DEFAULT 'padrao',
    CONSTRAINT configuracoes_idioma CHECK (idioma = 'pt-BR'),
    CONSTRAINT configuracoes_aparencia CHECK (
        aparencia_da_tela IN ('claro', 'escuro', 'sistema')
    ),
    CONSTRAINT configuracoes_tamanho_da_fonte CHECK (
        tamanho_da_fonte IN ('pequeno', 'padrao', 'grande', 'muito_grande')
    )
);

CREATE TABLE lugares (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_google text NOT NULL,
    nome_do_lugar text NOT NULL,
    endereco_completo text,
    cidade text,
    pais text,
    sigla_do_pais char(2),
    latitude numeric(9, 6),
    longitude numeric(9, 6),
    tipo_busca text NOT NULL,
    data_consulta timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT indice_unico_id_google UNIQUE (id_google),
    CONSTRAINT lugares_latitude CHECK (
        latitude IS NULL OR (latitude >= -90 AND latitude <= 90)
    ),
    CONSTRAINT lugares_longitude CHECK (
        longitude IS NULL OR (longitude >= -180 AND longitude <= 180)
    ),
    CONSTRAINT lugares_tipo_busca CHECK (
        tipo_busca IN ('busca_de_texto_no_google', 'geocodificacao')
    )
);

CREATE TABLE viagens (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_do_usuario uuid NOT NULL
        REFERENCES usuarios (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    local_de_partida text NOT NULL,
    id_lugar_partida uuid
        REFERENCES lugares (id) ON UPDATE NO ACTION ON DELETE RESTRICT,
    quantidade_de_dias integer NOT NULL,
    quantidade_de_viajantes integer NOT NULL,
    data_de_inicio date NOT NULL,
    faixa_de_orcamento text NOT NULL,
    moeda char(3) NOT NULL DEFAULT 'BRL',
    atracoes text,
    observacoes text,
    link_da_imagem_de_capa text,
    resumo_do_roteiro text,
    data_criacao timestamptz NOT NULL DEFAULT now(),
    data_atualizacao timestamptz NOT NULL DEFAULT now(),
    orcamento_por_pessoa numeric(12, 2),
    meio_de_locomocao text,
    evitar_pedagios boolean NOT NULL DEFAULT false,
    id_lugar_aeroporto_chegada uuid
        REFERENCES lugares (id) ON UPDATE NO ACTION ON DELETE RESTRICT,
    hora_de_chegada time,
    id_lugar_aeroporto_saida uuid
        REFERENCES lugares (id) ON UPDATE NO ACTION ON DELETE RESTRICT,
    hora_de_saida time,
    antecedencia_da_saida_em_minutos integer,
    CONSTRAINT viagens_antecedencia_da_saida CHECK (
        antecedencia_da_saida_em_minutos IS NULL
        OR (antecedencia_da_saida_em_minutos >= 0 AND antecedencia_da_saida_em_minutos <= 1440)
    ),
    CONSTRAINT viagens_dias CHECK (quantidade_de_dias > 0),
    CONSTRAINT viagens_viajantes CHECK (quantidade_de_viajantes > 0),
    CONSTRAINT viagens_faixa CHECK (
        faixa_de_orcamento IN (
            'nao_definido',
            'ate_3000',
            'de_3000_a_5000',
            'de_5000_a_8000',
            'de_8000_a_12000',
            'acima_12000',
            'ate_1000',
            'de_1000_a_2500',
            'de_2500_a_5000',
            'de_5000_a_10000',
            'acima_10000',
            'personalizado'
        )
    ),
    CONSTRAINT viagens_orcamento CHECK (
        (
            faixa_de_orcamento = 'personalizado'
            AND orcamento_por_pessoa IS NOT NULL
            AND orcamento_por_pessoa > 0
        )
        OR (
            faixa_de_orcamento <> 'personalizado'
            AND orcamento_por_pessoa IS NULL
        )
    ),
    CONSTRAINT viagens_meio CHECK (
        meio_de_locomocao IS NULL OR meio_de_locomocao IN (
            'carro',
            'a_pe',
            'bicicleta',
            'transporte_publico',
            'aplicativo_ou_taxi',
            'moto',
            'indeciso'
        )
    )
);

CREATE INDEX indice_viagens_do_usuario_por_data
    ON viagens (id_do_usuario, data_criacao DESC);

CREATE INDEX indice_lugar_de_partida
    ON viagens (id_lugar_partida);

CREATE INDEX indice_aeroporto_de_chegada
    ON viagens (id_lugar_aeroporto_chegada);

CREATE INDEX indice_aeroporto_de_saida
    ON viagens (id_lugar_aeroporto_saida);

CREATE TABLE destinos (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_da_viagem uuid NOT NULL
        REFERENCES viagens (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    ordem_do_destino integer NOT NULL,
    nome_destino text NOT NULL,
    id_lugar uuid
        REFERENCES lugares (id) ON UPDATE NO ACTION ON DELETE RESTRICT,
    pais text,
    sigla_do_pais char(2),
    cidade text,
    id_google_cidade text,
    quantidade_de_dias integer,
    CONSTRAINT destinos_ordem CHECK (ordem_do_destino > 0),
    CONSTRAINT destinos_sigla CHECK (
        sigla_do_pais IS NULL OR sigla_do_pais ~ '^[A-Z]{2}$'
    ),
    CONSTRAINT destinos_dias CHECK (
        quantidade_de_dias IS NULL OR quantidade_de_dias > 0
    ),
    CONSTRAINT indice_unico_destino_na_viagem UNIQUE (id_da_viagem, ordem_do_destino)
);

CREATE INDEX indice_lugar_do_destino
    ON destinos (id_lugar);

CREATE TABLE pontos_destino (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_do_destino uuid NOT NULL
        REFERENCES destinos (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    ordem integer NOT NULL,
    nome text NOT NULL,
    id_google text NOT NULL,
    texto text,
    local text,
    cidade text,
    pais text,
    CONSTRAINT pontos_destino_ordem CHECK (ordem > 0),
    CONSTRAINT indice_unico_ordem_do_ponto UNIQUE (id_do_destino, ordem),
    CONSTRAINT indice_unico_ponto_no_destino UNIQUE (id_do_destino, id_google)
);

CREATE TABLE propostas (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_da_viagem uuid NOT NULL
        REFERENCES viagens (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    numero_da_proposta integer NOT NULL,
    status_exibicao text NOT NULL DEFAULT 'rascunho',
    atual boolean NOT NULL DEFAULT false,
    data_inicio date NOT NULL,
    quantidade_de_dias integer NOT NULL,
    data_criacao timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT propostas_numero CHECK (numero_da_proposta > 0),
    CONSTRAINT propostas_status CHECK (
        status_exibicao IN (
            'rascunho', 'aprovado', 'aprovado_com_ressalvas', 'bloqueado'
        )
    ),
    CONSTRAINT propostas_dias CHECK (quantidade_de_dias > 0),
    CONSTRAINT propostas_atual_so_se_aprovada CHECK (
        atual = false
        OR status_exibicao IN ('aprovado', 'aprovado_com_ressalvas')
    ),
    CONSTRAINT indice_unico_numero_da_proposta UNIQUE (id_da_viagem, numero_da_proposta)
);

CREATE UNIQUE INDEX indice_uma_proposta_atual_por_viagem
    ON propostas (id_da_viagem)
    WHERE atual;

CREATE TABLE dias_roteiro (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_proposta uuid NOT NULL
        REFERENCES propostas (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    numero_do_dia integer NOT NULL,
    data_dia date NOT NULL,
    titulo_do_dia text,
    CONSTRAINT dias_numero CHECK (numero_do_dia > 0),
    CONSTRAINT indice_unico_numero_do_dia UNIQUE (id_proposta, numero_do_dia),
    CONSTRAINT indice_unico_data_do_dia UNIQUE (id_proposta, data_dia)
);

CREATE TABLE paradas (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_do_dia uuid NOT NULL
        REFERENCES dias_roteiro (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    ordem_no_dia integer NOT NULL,
    id_lugar uuid
        REFERENCES lugares (id) ON UPDATE NO ACTION ON DELETE RESTRICT,
    nome_da_parada text NOT NULL,
    cidade text NOT NULL,
    pais text NOT NULL,
    hora_de_inicio time,
    hora_de_fim time,
    horario_visita text NOT NULL DEFAULT 'ainda_nao_verificado',
    comentario text,
    tipo_da_parada text,
    atividade_principal text,
    descricao text,
    destaques jsonb,
    dicas jsonb,
    origem_da_hospedagem text,
    CONSTRAINT paradas_origem_da_hospedagem CHECK (
        origem_da_hospedagem IS NULL OR origem_da_hospedagem IN ('sugerida', 'informada')
    ),
    CONSTRAINT paradas_ordem CHECK (ordem_no_dia > 0),
    CONSTRAINT paradas_horario CHECK (
        horario_visita IN (
            'ainda_nao_verificado',
            'horario_desconhecido',
            'dentro_do_horario',
            'fora_do_horario'
        )
    ),
    CONSTRAINT paradas_tipo CHECK (
        tipo_da_parada IS NULL OR tipo_da_parada IN (
            'atracao',
            'restaurante',
            'hospedagem',
            'deslocamento',
            'chegada',
            'livre'
        )
    ),
    CONSTRAINT paradas_destaques CHECK (
        destaques IS NULL
        OR (jsonb_typeof(destaques) = 'array' AND jsonb_array_length(destaques) <= 8)
    ),
    CONSTRAINT paradas_dicas CHECK (
        dicas IS NULL
        OR (jsonb_typeof(dicas) = 'array' AND jsonb_array_length(dicas) <= 6)
    ),
    CONSTRAINT indice_unico_ordem_no_dia UNIQUE (id_do_dia, ordem_no_dia)
);

CREATE INDEX indice_lugar_da_parada
    ON paradas (id_lugar);

CREATE TABLE trajetos (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_saida uuid NOT NULL
        REFERENCES paradas (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    id_chegada uuid NOT NULL
        REFERENCES paradas (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    transporte text,
    distancia_em_metros integer,
    tempo_em_segundos integer,
    servico text NOT NULL DEFAULT 'rotas_do_google',
    data_calculo timestamptz,
    assinatura text,
    CONSTRAINT trajetos_assinatura CHECK (assinatura IS NULL OR assinatura ~ '^[0-9a-f]{16}$'),
    CONSTRAINT trajetos_pontas_diferentes CHECK (id_saida <> id_chegada),
    CONSTRAINT trajetos_distancia CHECK (
        distancia_em_metros IS NULL OR distancia_em_metros >= 0
    ),
    CONSTRAINT trajetos_tempo CHECK (
        tempo_em_segundos IS NULL OR tempo_em_segundos >= 0
    ),
    CONSTRAINT indice_unico_saida_do_trajeto UNIQUE (id_saida),
    CONSTRAINT indice_unico_chegada_do_trajeto UNIQUE (id_chegada)
);

CREATE TABLE trechos_da_hospedagem (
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
    assinatura text,
    CONSTRAINT trechos_da_hospedagem_papel CHECK (papel IN ('chegada', 'ida', 'retorno')),
    CONSTRAINT trechos_da_hospedagem_assinatura CHECK (assinatura IS NULL OR assinatura ~ '^[0-9a-f]{16}$'),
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

CREATE INDEX indice_trecho_da_hospedagem_parada
    ON trechos_da_hospedagem (id_parada);

CREATE INDEX indice_trecho_da_hospedagem_lugar
    ON trechos_da_hospedagem (id_lugar);

CREATE TABLE conversas (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_da_viagem uuid NOT NULL
        REFERENCES viagens (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    data_criacao timestamptz NOT NULL DEFAULT now(),
    data_atualizacao timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT indice_unica_conversa_da_viagem UNIQUE (id_da_viagem)
);

CREATE TABLE mensagens (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_da_conversa uuid NOT NULL
        REFERENCES conversas (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    ordem_da_mensagem integer NOT NULL,
    quem_escreveu text NOT NULL,
    texto_da_mensagem text NOT NULL,
    data_envio timestamptz NOT NULL DEFAULT now(),
    fontes jsonb,
    fontes_consultadas_em date,
    CONSTRAINT mensagens_fontes CHECK (
        (fontes IS NULL AND fontes_consultadas_em IS NULL)
        OR (
            fontes IS NOT NULL
            AND jsonb_typeof(fontes) = 'array'
            AND jsonb_array_length(fontes) BETWEEN 1 AND 3
            AND quem_escreveu = 'assistente'
        )
    ),
    CONSTRAINT mensagens_ordem CHECK (ordem_da_mensagem > 0),
    CONSTRAINT mensagens_quem CHECK (quem_escreveu IN ('usuario', 'assistente')),
    CONSTRAINT indice_unico_ordem_da_mensagem UNIQUE (id_da_conversa, ordem_da_mensagem)
);

CREATE TABLE geracoes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_da_viagem uuid NOT NULL
        REFERENCES viagens (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    origem text NOT NULL,
    id_mensagem uuid
        REFERENCES mensagens (id) ON UPDATE NO ACTION ON DELETE SET NULL,
    status_geracao text NOT NULL DEFAULT 'pendente',
    id_proposta_gerada uuid
        REFERENCES propostas (id) ON UPDATE NO ACTION ON DELETE SET NULL,
    codigo_erro text,
    data_pedido timestamptz NOT NULL DEFAULT now(),
    data_inicio timestamptz,
    data_fim timestamptz,
    CONSTRAINT geracoes_origem CHECK (
        origem IN ('planejamento_inicial', 'ajuste_do_assistente')
    ),
    CONSTRAINT geracoes_status CHECK (
        status_geracao IN (
            'pendente', 'em_andamento', 'concluida', 'bloqueada', 'falhou'
        )
    ),
    CONSTRAINT indice_unica_proposta_gerada UNIQUE (id_proposta_gerada)
);

CREATE INDEX indice_geracoes_da_viagem_por_data
    ON geracoes (id_da_viagem, data_pedido DESC);

CREATE INDEX indice_geracoes_em_aberto
    ON geracoes (status_geracao)
    WHERE status_geracao IN ('pendente', 'em_andamento');

CREATE INDEX indice_mensagem_da_geracao
    ON geracoes (id_mensagem);

CREATE TABLE chamadas_ia (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_geracao uuid NOT NULL
        REFERENCES geracoes (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    ordem_da_chamada integer NOT NULL,
    fornecedor text NOT NULL,
    modelo text NOT NULL,
    esforco text,
    modo_de_raciocinio text,
    motivo text NOT NULL,
    resultado text NOT NULL,
    texto_enviado_para_ia integer,
    texto_reusado integer,
    texto_resposta integer,
    custo_dolar numeric(12, 6),
    codigo_erro text,
    data_inicio timestamptz NOT NULL,
    data_fim timestamptz,
    CONSTRAINT chamadas_ordem CHECK (ordem_da_chamada > 0),
    CONSTRAINT chamadas_motivo CHECK (
        motivo IN ('extrair_dados', 'gerar_roteiro', 'corrigir_roteiro')
    ),
    CONSTRAINT chamadas_resultado CHECK (
        resultado IN ('concluida', 'falhou', 'recusada')
    ),
    CONSTRAINT chamadas_texto_enviado_para_ia CHECK (
        texto_enviado_para_ia IS NULL OR texto_enviado_para_ia >= 0
    ),
    CONSTRAINT chamadas_texto_reusado CHECK (
        texto_reusado IS NULL OR texto_reusado >= 0
    ),
    CONSTRAINT chamadas_texto_resposta CHECK (
        texto_resposta IS NULL OR texto_resposta >= 0
    ),
    CONSTRAINT chamadas_custo CHECK (
        custo_dolar IS NULL OR custo_dolar >= 0
    ),
    CONSTRAINT indice_unico_ordem_da_chamada UNIQUE (id_geracao, ordem_da_chamada)
);

CREATE INDEX indice_chamadas_por_data_inicio
    ON chamadas_ia (data_inicio);

CREATE TABLE avisos_roteiro (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_proposta uuid NOT NULL
        REFERENCES propostas (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    id_chamada uuid
        REFERENCES chamadas_ia (id) ON UPDATE NO ACTION ON DELETE SET NULL,
    id_parada uuid
        REFERENCES paradas (id) ON UPDATE NO ACTION ON DELETE CASCADE,
    conferencia text NOT NULL,
    decisao text NOT NULL,
    problema text NOT NULL,
    mensagem text NOT NULL,
    data_criacao timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT avisos_conferencia CHECK (
        conferencia IN (
            'formato', 'coerencia_com_o_pedido', 'lugar', 'horario', 'trajeto'
        )
    ),
    CONSTRAINT avisos_decisao CHECK (
        decisao IN ('nao_mostrar', 'mostrar_com_aviso')
    )
);

CREATE INDEX indice_avisos_da_proposta
    ON avisos_roteiro (id_proposta);

CREATE INDEX indice_avisos_da_chamada
    ON avisos_roteiro (id_chamada);

CREATE INDEX indice_avisos_da_parada
    ON avisos_roteiro (id_parada);

CREATE TABLE confirmacoes (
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
    operacoes jsonb,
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
            'transferir_entre_dias',
            'plano_composto',
            'ajustar_chegada',
            'ajustar_saida',
            'deslocar_a_partir_de',
            'ajustar_ritmo'
        )
    ),
    CONSTRAINT confirmacoes_operacoes CHECK (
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

CREATE INDEX indice_confirmacoes_pendentes
    ON confirmacoes (id_da_viagem, data_criacao)
    WHERE situacao = 'pendente';

CREATE INDEX indice_confirmacoes_da_proposta
    ON confirmacoes (id_proposta);

CREATE INDEX indice_confirmacoes_da_geracao
    ON confirmacoes (id_geracao);

CREATE INDEX indice_confirmacoes_da_viagem_por_data
    ON confirmacoes (id_da_viagem, data_criacao DESC);

COMMIT;
