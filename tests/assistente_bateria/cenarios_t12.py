"""Cenários da bateria REAL da E1 da Tarefa 12 (hospedagem diária e aeroportos). Arquivo NOVO; não edita a bateria B/C.

Só dados e conferências no banco (sem rede). O runner opt-in é `bateria_t12_real.py` (nome sem `test_`: o pytest não o coleta).
Tudo o que é criado usa o prefixo `t12-` (e-mail e id_google) e NÃO é apagado (a limpeza depende de autorização).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from tests.assistente_bateria import apoio_c as ac

PREFIXO = "t12-"


@dataclass(frozen=True)
class CenarioT12:
    id: str
    titulo: str
    mensagem: str
    saida_semeada: bool = False       # semeia aeroporto de saída (t12-, sem hora) na viagem
    partida: str | None = None         # sobrescreve o local de partida da viagem (ex.: 'Salvador, Brasil')
    google: bool = True                # espera-se pesquisa real de lugares (Places)


CENARIOS = (
    CenarioT12("S1", "Galeão como chegada e saída, sem horário",
               "Considere o Aeroporto Internacional do Galeão como chegada no primeiro dia e saída no último dia."),
    CenarioT12("S2", "Galeão com horários 10h/20h",
               "Considere o Aeroporto Internacional do Galeão como chegada no primeiro dia e saída no último dia: "
               "chego às 10h e meu voo de volta sai às 20h."),
    CenarioT12("S3", "Voo de saída às 21h", "Meu voo sai às 21h.", saida_semeada=True, google=False),
    CenarioT12("S3V", "Variante do S3 com 'no último dia' (diagnóstico)", "Meu voo de volta sai às 21h no último dia.", saida_semeada=True, google=False),
    CenarioT12("S6B", "Hotel em Niterói (redação do reteste 2)", "Quero trocar a hospedagem por um hotel em Niterói."),
    CenarioT12("S3N", "Voo às 9h da noite", "Meu voo sai às 9h da noite.", saida_semeada=True, google=False),
    CenarioT12("S8", "Voo de ida chega às 10h", "Meu voo de ida chega às 10h.", google=False),
    CenarioT12("S9", "Chego ao Galeão vindo de Paris às 10h", "Chego ao Galeão vindo de Paris às 10h."),
    CenarioT12("S10", "Hotel no Leblon", "Quero um hotel no Leblon."),
    CenarioT12("S11", "Hotel em Santa Teresa", "Quero trocar o hotel por um em Santa Teresa."),
    CenarioT12("S12", "Mais tempo no Museu do Amanhã (não é hotel)", "Quero ficar mais tempo no Museu do Amanhã."),
    CenarioT12("S13", "Negação + pedido (Roma/Leblon)", "Não quero hotel em Roma, quero um no Leblon."),
    CenarioT12("S14", "Hotel em Salvador (recusa estruturada)", "Quero um hotel em Salvador."),
    CenarioT12("S15", "Pousada em Búzios (~170 km do Rio)", "Quero uma pousada em Búzios."),
    CenarioT12("S16", "Copacabana Palace nomeado (cartão direto)", "Quero ficar no Copacabana Palace."),
    CenarioT12("S17", "Voo de volta do Santos Dumont às 18h", "Meu voo de volta sai do Santos Dumont às 18h."),
    CenarioT12("S18", "Depois da lista de hotéis: praia no 2º dia (não pode virar hotel)", "Quero um hotel no Leblon."),
    CenarioT12("S19", "Hotel bom no Leblon (opções, não escolhe)", "Quero um hotel bom no Leblon."),
    CenarioT12("S20", "Partida em Salvador, destino Rio: hotel em Salvador", "Quero um hotel em Salvador.", partida="Salvador, Brasil", google=False),
    CenarioT12("S21", "Escolha pelo nome: Ritz Leblon Hotel (cartão direto)", "Quero o Ritz Leblon Hotel."),
    CenarioT12("S4", "Hotel Fasano Rio já reservado", "Já reservei o Hotel Fasano Rio, troque a hospedagem."),
    CenarioT12("S5", "Hotel em Roma (viagem ao Rio)", "Quero ficar num hotel em Roma."),
    CenarioT12("S6", "Hotel em Niterói (viagem ao Rio)", "Quero ficar num hotel em Niterói, troque a hospedagem."),
)
POR_ID = {c.id: c for c in CENARIOS}

ARTIFICIAL = re.compile(r"(?i)^(sim,? )?(confirm(o|ado)|pode (executar|aplicar|fazer)|ok,? confirm)\b")


def semear_aeroporto_de_saida(mundo) -> None:
    """S3: viagem que já tem aeroporto de saída (lugar t12-, sem hora), como depois do cenário S1."""
    with ac.conectar() as con:
        lugar = con.execute(
            "INSERT INTO lugares (id_google, nome_do_lugar, endereco_completo, cidade, pais, sigla_do_pais, latitude, longitude, tipo_busca) "
            "VALUES (%s,'Aeroporto Internacional do Galeão (t12)','Estrada do Galeão, Rio de Janeiro','Rio de Janeiro','Brasil','BR',-22.8099,-43.2506,'geocodificacao') RETURNING id",
            (f"{PREFIXO}fx-aeroporto-{str(mundo.viagem)[:8]}",)).fetchone()[0]
        con.execute("UPDATE viagens SET id_lugar_aeroporto_saida=%s WHERE id=%s", (lugar, mundo.viagem))
        con.commit()


def estado_da_viagem(mundo) -> dict:
    """Aeroportos, horas e hospedagem gravados (para conferir a persistência depois do botão)."""
    with ac.conectar() as con:
        v = con.execute(
            "SELECT lc.id_google, lc.nome_do_lugar, v.hora_de_chegada::text, ls.id_google, ls.nome_do_lugar, v.hora_de_saida::text, "
            "v.antecedencia_da_saida_em_minutos FROM viagens v LEFT JOIN lugares lc ON lc.id=v.id_lugar_aeroporto_chegada "
            "LEFT JOIN lugares ls ON ls.id=v.id_lugar_aeroporto_saida WHERE v.id=%s", (mundo.viagem,)).fetchone()
        h = con.execute(
            "SELECT d.numero_do_dia, p.nome_da_parada, l.id_google, l.cidade, p.origem_da_hospedagem, p.hora_de_inicio::text "
            "FROM paradas p JOIN dias_roteiro d ON d.id=p.id_do_dia JOIN propostas pr ON pr.id=d.id_proposta "
            "LEFT JOIN lugares l ON l.id=p.id_lugar WHERE pr.id_da_viagem=%s AND pr.atual AND p.tipo_da_parada='hospedagem' ORDER BY 1,p.ordem_no_dia",
            (mundo.viagem,)).fetchall()
    return {"chegada": v[0:3], "saida": v[3:7], "hospedagens": [tuple(x) for x in h]}


def historico(mundo) -> list[tuple[str, str]]:
    with ac.conectar() as con:
        return [(r[0], r[1]) for r in con.execute(
            "SELECT m.quem_escreveu, m.texto_da_mensagem FROM mensagens m JOIN conversas c ON c.id=m.id_da_conversa "
            "WHERE c.id_da_viagem=%s ORDER BY m.ordem_da_mensagem", (mundo.viagem,)).fetchall()]
