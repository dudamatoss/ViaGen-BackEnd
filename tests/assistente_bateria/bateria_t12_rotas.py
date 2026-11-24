"""S7 (Tarefa 12, E1) — OPT-IN: calcula os deslocamentos de UM dia com hotel pelo serviço REAL (Routes real) e conta as chamadas.
Não é coletado pelo pytest. Ativação: VIAGEN_BATERIA_B=sim VIAGEN_BATERIA_B_BANCO=viagen_auditoria. Dados t12-, NÃO apagados.
Uso: python -m tests.assistente_bateria.bateria_t12_rotas
"""
from __future__ import annotations

import asyncio
import json
import os
import sys

from tests.assistente_bateria import apoio as a
from tests.assistente_bateria import apoio_c as ac
from tests.assistente_bateria import cenarios_t12 as cen

ac.PREFIXO = cen.PREFIXO
CUSTO_POR_REQUISICAO_ROUTES_USD = 0.015       # estimativa conservadora (Compute Routes com waypoints intermediários, TRAFFIC_UNAWARE)


async def main() -> dict:
    assert os.environ.get("VIAGEN_BATERIA_B") == "sim" and os.environ.get("VIAGEN_BATERIA_B_BANCO") == a.BANCO == "viagen_auditoria"
    from app.esquemas.deslocamento import PedidoDoDia
    from app.mapas import deslocamento as mapa
    import app.servicos.deslocamento as servico
    from app.persistencia import criar_fabrica_de_sessoes, criar_motor
    from tests.assistente_bateria.bateria_b import _configuracao_real

    config = _configuracao_real()
    chamadas: list[dict] = []
    original = servico.calcular_no_google

    async def contado(configuracao, origem, destino, intermediarios, transporte, **k):
        chamadas.append({"origem": (str(origem.latitude), str(origem.longitude)), "destino": (str(destino.latitude), str(destino.longitude)),
                         "intermediarios": len(intermediarios), "origem_igual_destino": (origem.latitude, origem.longitude) == (destino.latitude, destino.longitude)})
        return await original(configuracao, origem, destino, intermediarios, transporte, **k)

    servico.calcular_no_google = contado
    mundo = ac.semear(ac.RIO)
    motor = criar_motor(config)
    fabrica = criar_fabrica_de_sessoes(motor)
    resultado: dict = {"viagem": str(mundo.viagem), "chamadas_ao_routes": 0}
    try:
        async with fabrica() as sessao:
            svc = servico.DeslocamentoServico(sessao)
            try:
                calculo = await svc.calcular_dia(mundo.dona, mundo.viagem, mundo.proposta, mundo.dias[2], PedidoDoDia(), config)
                await sessao.commit()
                resultado["resposta"] = {
                    "trechos": [(t.trajeto is not None, t.distancia_em_metros, t.tempo_em_segundos) for t in calculo.trechos],
                    "origem_do_dia": (calculo.origem_do_dia.tipo, calculo.origem_do_dia.nome) if calculo.origem_do_dia else None,
                    "destino_do_dia": (calculo.destino_do_dia.tipo, calculo.destino_do_dia.nome) if calculo.destino_do_dia else None,
                    "motivos": (calculo.inicio_do_dia_motivo, calculo.fim_do_dia_motivo),
                    "ida": None if calculo.trecho_de_ida is None else (calculo.trecho_de_ida.distancia_em_metros, calculo.trecho_de_ida.tempo_em_segundos, bool(calculo.trecho_de_ida.polilinha)),
                    "retorno": None if calculo.trecho_de_retorno is None else (calculo.trecho_de_retorno.distancia_em_metros, calculo.trecho_de_retorno.tempo_em_segundos, bool(calculo.trecho_de_retorno.polilinha)),
                    "avisos": list(calculo.avisos or []),
                }
            except Exception as erro:                       # falha registrada, nunca "aprovada"
                resultado["erro"] = f"{type(erro).__name__}: {str(erro)[:200]}"
    finally:
        servico.calcular_no_google = original
        await motor.dispose()
    with ac.conectar() as con:
        resultado["trajetos_gravados"] = con.execute("SELECT count(*) FROM trajetos t JOIN paradas p ON p.id=t.id_saida WHERE p.id_do_dia=%s", (mundo.dias[2],)).fetchone()[0]
        resultado["trechos_da_hospedagem"] = [tuple(r) for r in con.execute("SELECT papel, tipo_do_ponto, distancia_em_metros, tempo_em_segundos FROM trechos_da_hospedagem WHERE id_do_dia=%s ORDER BY papel", (mundo.dias[2],)).fetchall()]
    resultado["chamadas_ao_routes"] = len(chamadas)
    resultado["detalhe_das_chamadas"] = chamadas
    resultado["custo_estimado_usd"] = round(len(chamadas) * CUSTO_POR_REQUISICAO_ROUTES_USD, 4)
    return resultado


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main()), ensure_ascii=False, indent=1, default=str))
    sys.exit(0)
