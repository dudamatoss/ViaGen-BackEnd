-- Acrescenta o meio de locomoção da viagem e os pontos escolhidos de cada destino.
-- Não recria tabelas, não apaga viagens nem destinos e não grava lugares.
-- Viagem antiga fica com meio nulo. Destino antigo fica sem ponto.
-- Pode rodar de novo. A questão 25 continua aberta: isto não instala ferramenta de migração.
--
-- Aplicar:
--   psql -d viagen -f db/migracoes/2026-11-15-questionario-locomocao-e-pontos.sql
--
-- Reverter:
--   psql -d viagen -f db/migracoes/2026-11-15-questionario-locomocao-e-pontos-reverter.sql

ALTER TABLE viagens ADD COLUMN IF NOT EXISTS meio_de_locomocao text;

ALTER TABLE viagens DROP CONSTRAINT IF EXISTS viagens_meio;
ALTER TABLE viagens ADD CONSTRAINT viagens_meio CHECK (
    meio_de_locomocao IS NULL OR meio_de_locomocao IN (
        'carro',
        'a_pe',
        'bicicleta',
        'transporte_publico',
        'aplicativo_ou_taxi',
        'moto',
        'indeciso'
    )
);

CREATE TABLE IF NOT EXISTS pontos_destino (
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
