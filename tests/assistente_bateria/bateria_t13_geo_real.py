"""BATERIA REAL DE IDENTIFICAÇÃO GEOGRÁFICA (Tarefa 13 / E1) — OPT-IN, não coletada pelo pytest.

Chama a busca do resolvedor (`IdentificacaoDeParada._busca` + a mesma aceitação final de `_por_busca`) SEM banco:
nada é lido nem gravado em tabela alguma. Sem OpenAI, sem rota, sem cota diária (a cobrança por usuário não é definida).
O contexto da cidade (Place ID, viewport, centro, estado) é obtido uma vez por cidade (autocomplete + Details Essentials)
e guardado em `contextos.json` para as rodadas seguintes não pagarem de novo.

Ativação (todas obrigatórias, senão nada roda):
  VIAGEN_T13_REAL=sim  VIAGEN_T13_TETO_USD=<gasto ADICIONAL máximo>  (a guarda para em 100% desse valor)
Uso (de dentro de ViaGen-BackEnd):
  python -m tests.assistente_bateria.bateria_t13_geo_real --simular
  python -m tests.assistente_bateria.bateria_t13_geo_real --fumaca            # 3 itens reais
  python -m tests.assistente_bateria.bateria_t13_geo_real --lote 1 [--retomar] [--cenarios roma,bonito]
  python -m tests.assistente_bateria.bateria_t13_geo_real --falso --lote 1     # transporte HTTP falso, custo zero
Saída: tarefa13-.../etapas/bateria-geo-real/resultado-<lote>.jsonl (append por item, sem segredos).
Preços de lista (US$/req), sobrescrevíveis por VIAGEN_T13_PRECO_<SKU>; cotas gratuitas NÃO descontadas.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import httpx

RAIZ = Path(__file__).resolve().parents[3]
PASTA = RAIZ / "tarefa13-geo-hospedagem-menu-2026-11-24" / "etapas" / "bateria-geo-real"
CENARIOS = RAIZ / "tarefa13-geo-hospedagem-menu-2026-11-24" / "etapas" / "e1-bateria-cenarios.json"
BANCO = "viagen_auditoria"

PRECOS = {"text_search_pro": 0.032, "details_essentials": 0.005, "details_pro": 0.017, "autocomplete": 0.00283}
FUMACA = ("Coliseo", "Gruta do Lago Azul", "Pousada Gira Sol")
UF_NOME = {"MS": "Mato Grosso do Sul", "PE": "Pernambuco", "BA": "Bahia", "PA": "Pará", "RJ": "Rio de Janeiro", "MG": "Minas Gerais"}
TIPO_DA_CATEGORIA = {"atracao": "atracao", "natureza": "atracao", "restaurante": "restaurante", "bar": "restaurante", "hospedagem": "hospedagem"}


NOME_LOCAL: dict[str, str] = {}   # id -> nome_local injetado (simula o que a IA devolve em produção; sem OpenAI)


class Desativada(RuntimeError):
    pass


class OrcamentoEsgotado(RuntimeError):
    pass


def preco(sku: str) -> float:
    return float(os.environ.get(f"VIAGEN_T13_PRECO_{sku.upper()}", PRECOS[sku]))


@dataclass
class Medidor:
    teto: float
    gasto: float = 0.0
    por_sku: dict[str, int] = field(default_factory=dict)
    item_atual: list[str] = field(default_factory=list)
    esgotado: bool = False

    def classificar(self, req: httpx.Request) -> str:
        url = str(req.url)
        if req.method == "POST" and url.endswith(":searchText"):
            return "text_search_pro"
        if req.method == "POST" and url.endswith(":autocomplete"):
            return "autocomplete"
        mascara = req.headers.get("X-Goog-FieldMask", "")
        return "details_essentials" if mascara == "viewport,location,addressComponents" else "details_pro"

    async def gancho(self, req: httpx.Request) -> None:
        sku = self.classificar(req)
        custo = preco(sku)
        if self.gasto + custo > self.teto:
            self.esgotado = True
            raise OrcamentoEsgotado()          # a requisição NÃO sai
        self.gasto += custo
        self.por_sku[sku] = self.por_sku.get(sku, 0) + 1
        self.item_atual.append(sku)


def exigir_ativacao() -> float:
    if os.environ.get("VIAGEN_T13_REAL") != "sim":
        raise Desativada("Bateria T13 desativada (opt-in). Defina VIAGEN_T13_REAL=sim e VIAGEN_T13_TETO_USD=<usd>.")
    try:
        teto = float(os.environ["VIAGEN_T13_TETO_USD"])
    except (KeyError, ValueError):
        raise Desativada("Defina VIAGEN_T13_TETO_USD (gasto adicional máximo, em US$).") from None
    if not 0 < teto <= 6.0:
        raise Desativada("VIAGEN_T13_TETO_USD deve estar entre 0 e 6.")
    return teto


def carregar_itens(lote: int, cenarios: set[str] | None) -> list[dict]:
    itens = [x for x in json.loads(CENARIOS.read_text(encoding="utf-8"))["itens"] if x["prioridade"] <= lote]
    if lote == 2:
        itens = [x for x in itens if x["prioridade"] == 2]
    if cenarios:
        itens = [x for x in itens if x["cenario"] in cenarios]
    por: dict[str, list[dict]] = {}
    for x in itens:
        por.setdefault(x["cenario"], []).append(x)
    intercalado = []
    while any(por.values()):                       # round-robin: um corte por orçamento não elimina um cenário inteiro
        for chave in list(por):
            if por[chave]:
                intercalado.append(por[chave].pop(0))
    return intercalado


def chave_da_cidade(entrada: dict, cenario: str) -> str:
    return f"{entrada['cidade']}|{entrada['uf'] or ''}" if entrada["uf"] or cenario != "bonito" else "Bonito|MS"


# ---------------------------------------------------------------------------------------------------------------
# Contexto da cidade (Regiao) — mesmo caminho do produto (`IdentificacaoDeParada._regiao`), guardado em disco
# ---------------------------------------------------------------------------------------------------------------

async def obter_regiao(chave: str, entrada: dict, config, cliente, ident, armazem: dict):
    from app.mapas.resolucao import Regiao

    if chave in armazem:
        d = armazem[chave]
        return Regiao(centro=tuple(d["centro"]) if d["centro"] else None, retangulo=tuple(d["retangulo"]),
                      estado=d["estado"], estado_sigla=d.get("estado_sigla") or (chave.split("|")[1] or None), sigla_do_pais=d["sigla"])
    sigla = entrada["sigla_pais"]
    texto = ", ".join(p for p in (entrada["cidade"], entrada["uf"], entrada["pais"]) if p)
    corpo = {"input": texto, "languageCode": "pt-BR", "includedPrimaryTypes": ["(cities)"], "includedRegionCodes": [sigla.lower()]}
    resposta = await cliente.post("https://places.googleapis.com/v1/places:autocomplete",
                                  headers={"X-Goog-FieldMask": "suggestions.placePrediction.placeId,suggestions.placePrediction.text.text"}, json=corpo)
    resposta.raise_for_status()
    sugestoes = resposta.json().get("suggestions") or []
    if not sugestoes:
        raise RuntimeError(f"contexto: autocomplete sem cidade para {texto}")
    pid = sugestoes[0]["placePrediction"]["placeId"]
    regiao = await ident._regiao(SimpleNamespace(id_google_cidade=pid, sigla_do_pais=sigla))
    if regiao is None:
        raise RuntimeError(f"contexto: Place ID sem viewport para {texto}")
    esperado = UF_NOME.get(entrada["uf"] or "")
    if esperado and (regiao.estado or "").lower() != esperado.lower():
        raise RuntimeError(f"contexto: {texto} resolveu para estado {regiao.estado!r}, esperado {esperado!r}; abortado (nada mais gasto)")
    armazem[chave] = {"place_id": pid, "centro": list(regiao.centro) if regiao.centro else None, "retangulo": list(regiao.retangulo),
                      "estado": regiao.estado, "estado_sigla": getattr(regiao, "estado_sigla", None), "sigla": regiao.sigla_do_pais, "texto": texto, "sugestao": sugestoes[0]["placePrediction"]["text"]["text"]}
    return regiao


# ---------------------------------------------------------------------------------------------------------------
# Um item
# ---------------------------------------------------------------------------------------------------------------

def _km(a, b) -> float:
    from app.mapas.resolucao import distancia_em_km
    return distancia_em_km(a, b)


async def medir_item(item: dict, regiao, config, medidor: Medidor) -> dict:
    from app.mapas.identificacao import cadastro_aceito
    from app.mapas.resolucao import tipo_corrigido
    from app.modelos.parada import Parada
    from app.servicos.identificacao_de_parada import IdentificacaoDeParada, _cadastro_da_busca
    from app.mapas.erros import ErroDoGoogleMaps

    e = item["entrada"]
    registro = {"id": item["id"], "cenario": item["cenario"], "variante": item["variante"], "nome": e["nome"], "categoria": e["categoria"],
                "cidade": e["cidade"], "uf": e["uf"], "esperado": item["esperado"]["resultado"], "criterio": item["criterio"], "prioridade": item["prioridade"]}
    if e["categoria"] not in TIPO_DA_CATEGORIA:
        return {**registro, "situacao": "nao_aplicavel", "motivo": "categoria sem lugar no resolvedor de paradas (aeroporto é tratado em outro fluxo)", "requisicoes": {}, "custo": 0.0}
    tipo = tipo_corrigido(TIPO_DA_CATEGORIA[e["categoria"]], e["nome"]) or TIPO_DA_CATEGORIA[e["categoria"]]
    parada = Parada(nome_da_parada=e["nome"], cidade=e["cidade"], pais=e["pais"], tipo_da_parada=tipo)
    parada.nome_local = NOME_LOCAL.get(item["id"]) or e["nome_local"]
    ident = IdentificacaoDeParada(None, None, None, None, None, config)   # sem sessão: nenhuma tabela é tocada
    ident._fundo_de_extras = 3                                            # tentativas 2–4 liberadas (igual a 2 por parada)
    medidor.item_atual = []
    antes = medidor.gasto
    registro["tipo_enviado"] = tipo
    try:
        resultado = await ident._busca(parada, regiao)
        aceito = False
        if resultado is not None and resultado.latitude is not None and resultado.longitude is not None:
            aceito = cadastro_aceito(_cadastro_da_busca(resultado), parada, regiao.retangulo, regiao=regiao)
    except OrcamentoEsgotado:
        return {**registro, "situacao": "erro_infra", "motivo": "orcamento", "requisicoes": _contar(medidor.item_atual), "custo": round(medidor.gasto - antes, 4)}
    except ErroDoGoogleMaps as erro:
        if isinstance(erro.__cause__, OrcamentoEsgotado) or medidor.esgotado:
            return {**registro, "situacao": "erro_infra", "motivo": "orcamento", "requisicoes": _contar(medidor.item_atual), "custo": round(medidor.gasto - antes, 4)}
        return {**registro, "situacao": "erro_infra", "motivo": type(erro).__name__, "requisicoes": _contar(medidor.item_atual), "custo": round(medidor.gasto - antes, 4)}
    saida = {**registro, "requisicoes": _contar(medidor.item_atual), "custo": round(medidor.gasto - antes, 4)}
    if resultado is None or not aceito:
        return {**saida, "situacao": "pendente", "motivo": "sem_resultado" if resultado is None else "recusado_na_aceitacao_final"}
    lat, lon = float(resultado.latitude), float(resultado.longitude)
    centro = regiao.centro_efetivo
    ret = regiao.retangulo
    return {**saida, "situacao": "confirmado", "lugar": {"nome": resultado.nome_do_lugar, "endereco": resultado.endereco_completo, "cidade": resultado.cidade,
            "lat": lat, "lon": lon, "tipos": list(resultado.tipos)[:6], "tipo_principal": resultado.tipo_principal, "id_google": resultado.id_google},
            "dentro_do_viewport": ret[0] <= lat <= ret[2] and ret[1] <= lon <= ret[3], "km_do_centro": round(_km(centro, (lat, lon)), 1) if centro else None}


def _contar(lista: list[str]) -> dict:
    out: dict[str, int] = {}
    for s in lista:
        out[s] = out.get(s, 0) + 1
    return out


# ---------------------------------------------------------------------------------------------------------------
# Transporte falso (custo zero): valida o runner, não o resolvedor
# ---------------------------------------------------------------------------------------------------------------

def instalar_transporte_falso(config, medidor: Medidor, atual: dict):
    import app.mapas.cliente as cl

    def manipulador(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url.endswith(":autocomplete"):
            return httpx.Response(200, json={"suggestions": [{"placePrediction": {"placeId": "FALSO-" + json.loads(req.content)["input"], "text": {"text": "Cidade Falsa"}}}]})
        if "/places/" in url and req.method == "GET":
            c = atual.get("centro", [0.0, 0.0])
            return httpx.Response(200, json={"viewport": {"low": {"latitude": c[0] - .02, "longitude": c[1] - .02}, "high": {"latitude": c[0] + .02, "longitude": c[1] + .02}},
                                             "location": {"latitude": c[0], "longitude": c[1]},
                                             "addressComponents": [{"types": ["administrative_area_level_1"], "longText": UF_NOME.get(atual.get("uf") or "", "X")}, {"types": ["country"], "shortText": "BR"}]})
        item = atual.get("item")
        if item and item["esperado"]["resultado"] == "confirmado" and item["esperado"]["canonico"]:
            ref = item["esperado"]["ref"] or item["entrada"]["centro_destino"]
            return httpx.Response(200, json={"places": [{"id": "ID-" + item["id"], "displayName": {"text": item["esperado"]["canonico"][0], "languageCode": "pt"},
                                                         "formattedAddress": f"Rua Falsa 1, {item['entrada']['cidade']}", "location": {"latitude": ref[0], "longitude": ref[1]},
                                                         "types": ["tourist_attraction", "restaurant", "point_of_interest"], "primaryType": "tourist_attraction",
                                                         "addressComponents": [{"types": ["locality"], "longText": item["entrada"]["cidade"], "shortText": item["entrada"]["cidade"]}]}]})
        return httpx.Response(200, json={})
    chave = config.google_maps_api_key or "falsa"
    cliente = httpx.AsyncClient(transport=httpx.MockTransport(manipulador), headers={"X-Goog-Api-Key": chave},
                                event_hooks={"request": [cl._contar_chamada, medidor.gancho]})
    cl._cliente = cliente
    cl._marca = (cl._resumo(chave), config.google_maps_timeout)
    return cliente


# ---------------------------------------------------------------------------------------------------------------
# Diagnóstico: reexecuta itens com captura dos candidatos brutos, motivos de recusa por candidato e tentativas
# ---------------------------------------------------------------------------------------------------------------

def instalar_captura(log: list):
    import app.servicos.identificacao_de_parada as ip
    from app.mapas.identificacao import motivo_da_recusa

    original_consultar = ip.IdentificacaoDeParada._consultar
    original_unico = ip.resultado_unico

    async def consultar(self, parada, consulta, regiao, alvos):
        res = await original_consultar(self, parada, consulta, regiao, alvos)
        ret = regiao.retangulo
        log.append({"evento": "consulta", "tentativa": consulta.origem, "texto": consulta.texto, "idioma": consulta.idioma, "retornou": len(res),
                    "candidatos": [{"nome": r.nome_do_lugar, "endereco": (r.endereco_completo or "")[:70], "tipos": list(r.tipos)[:4], "tipo_principal": r.tipo_principal,
                                    "lat": float(r.latitude) if r.latitude is not None else None, "lon": float(r.longitude) if r.longitude is not None else None,
                                    "dentro_do_viewport": bool(r.latitude is not None and ret[0] <= r.latitude <= ret[2] and ret[1] <= r.longitude <= ret[3]),
                                    "km_do_centro": round(_km(regiao.centro_efetivo, (float(r.latitude), float(r.longitude))), 1) if r.latitude is not None and regiao.centro_efetivo else None,
                                    "id_google": r.id_google} for r in res[:5]]})
        return res

    def unico(resultados, parada, retangulo, **k):
        motivos = k.get("motivos") if k.get("motivos") is not None else []
        k["motivos"] = motivos
        saida = original_unico(resultados, parada, retangulo, **k)
        por_candidato = []
        for r in resultados:
            try:
                m = motivo_da_recusa(nome=r.nome_do_lugar, endereco=r.endereco_completo, cidade=r.cidade, pais=r.pais, latitude=r.latitude, longitude=r.longitude,
                                     parada=parada, retangulo=retangulo, exigir_nome=True, tipos=r.tipos, tipo_principal=r.tipo_principal, checar_tipo=True,
                                     regiao=k.get("regiao"), alvos=k.get("alvos", ()), limiar_nome=k.get("limiar_nome", 0.8))
            except Exception as erro:  # diagnóstico nunca derruba a medição
                m = f"erro:{type(erro).__name__}"
            por_candidato.append({"nome": r.nome_do_lugar, "recusa": m})
        log.append({"evento": "avaliacao", "passada": "branda" if k.get("limiar_nome") not in (None, 0.8) else "estrita", "escolhido": getattr(saida, "nome_do_lugar", None),
                    "motivos": list(motivos), "por_candidato": por_candidato})
        return saida

    ip.IdentificacaoDeParada._consultar = consultar
    ip.resultado_unico = unico


# ---------------------------------------------------------------------------------------------------------------

async def principal(args) -> int:
    from tests.assistente_bateria import apoio as a  # noqa: F401  (garante o mesmo BANCO das outras baterias)
    from app.configuracao import Configuracao
    from app.mapas.cliente import obter_cliente
    from app.servicos.identificacao_de_parada import IdentificacaoDeParada

    itens = carregar_itens(2 if args.lote == 2 else 1, set(args.cenarios.split(",")) if args.cenarios else None)
    if args.diagnostico:
        alvo = set(args.diagnostico.split(","))
        itens = [x for x in carregar_itens(2, None) + carregar_itens(1, None) if x["id"] in alvo]
        itens = list({x["id"]: x for x in itens}.values())
    if args.fumaca:
        itens = [next(x for x in itens if x["entrada"]["nome"] == n) for n in FUMACA]
    PASTA.mkdir(parents=True, exist_ok=True)
    arquivo = Path(args.arquivo) if args.arquivo else PASTA / ("diagnostico-reteste.jsonl" if args.diagnostico else "fumaca.jsonl" if args.fumaca else f"resultado-lote{args.lote}{'-falso' if args.falso else ''}.jsonl")
    feitos = set()
    if args.retomar and arquivo.exists():
        feitos = {json.loads(l)["id"] for l in arquivo.read_text(encoding="utf-8").splitlines() if l.strip() and json.loads(l)["situacao"] != "erro_infra"}
    pendentes = [x for x in itens if x["id"] not in feitos]
    aplicaveis = [x for x in pendentes if x["entrada"]["categoria"] in TIPO_DA_CATEGORIA]
    neg = sum(1 for x in aplicaveis if x["esperado"]["resultado"] != "confirmado")
    estimativa = (len(aplicaveis) - neg) * 1.4 * preco("text_search_pro") + neg * 3.2 * preco("text_search_pro") + 7 * (preco("autocomplete") + preco("details_essentials"))
    print(f"itens do lote: {len(itens)} · a medir: {len(aplicaveis)} (+{len(pendentes)-len(aplicaveis)} não aplicáveis) · estimativa ≈ US${estimativa:.2f}")
    if args.simular:
        return 0
    if not args.falso:
        teto = exigir_ativacao()
    else:
        teto = 6.0
    config = Configuracao(viagen_banco_nome=BANCO)
    medidor = Medidor(teto=teto)
    atual: dict = {}
    if args.falso:
        cliente = instalar_transporte_falso(config, medidor, atual)
    else:
        cliente = obter_cliente(config)
        cliente.event_hooks["request"].append(medidor.gancho)
    arq_ctx = PASTA / "contextos.json"
    armazem = json.loads(arq_ctx.read_text(encoding="utf-8")) if arq_ctx.exists() and not args.falso else {}
    ident_ctx = IdentificacaoDeParada(None, None, None, None, None, config)
    total = 0
    log_item: list = []
    if args.diagnostico:
        instalar_captura(log_item)
    with arquivo.open("a", encoding="utf-8") as saida:
        for item in pendentes:
            e = item["entrada"]
            if e["categoria"] in TIPO_DA_CATEGORIA and medidor.gasto + 4 * preco("text_search_pro") + preco("details_pro") > medidor.teto:
                print(f"PAROU por orçamento antes de {item['id']} (gasto adicional US${medidor.gasto:.3f}/{medidor.teto:.2f})")
                break
            try:
                chave = chave_da_cidade(e, item["cenario"])
                e_ctx = {**e, "uf": e["uf"] or ("MS" if item["cenario"] == "bonito" else e["uf"])}   # 'sem UF' = o Bonito do destino (MS)
                atual.update(item=item, centro=e["centro_destino"], uf=e_ctx["uf"])
                regiao = None
                if e["categoria"] in TIPO_DA_CATEGORIA:
                    regiao = await obter_regiao(chave, e_ctx, config, cliente, ident_ctx, armazem)
                    if not args.falso:
                        arq_ctx.write_text(json.dumps(armazem, ensure_ascii=False, indent=1), encoding="utf-8")
                log_item.clear()
                registro = await medir_item(item, regiao, config, medidor)
                if args.diagnostico:
                    registro["diagnostico"] = list(log_item)
            except OrcamentoEsgotado:
                print("PAROU: orçamento esgotado no meio do contexto da cidade"); break
            except Exception as erro:  # contexto inválido etc.: para tudo, não gasta mais
                print(f"ABORTADO em {item['id']}: {type(erro).__name__}: {str(erro)[:200]}")
                return 2
            registro["gasto_acumulado"] = round(medidor.gasto, 4)
            saida.write(json.dumps(registro, ensure_ascii=False) + "\n"); saida.flush(); os.fsync(saida.fileno())
            total += 1
            print(f"{item['id']} {e['nome'][:32]:32} esp={item['esperado']['resultado']:10} -> {registro['situacao']:11} req={sum(registro['requisicoes'].values())} US${registro['custo']:.3f} acum={medidor.gasto:.3f}")
            if registro["situacao"] == "erro_infra" and registro.get("motivo") == "orcamento":
                break
    print(f"FIM: {total} itens · requisições {medidor.por_sku} · gasto adicional estimado US${medidor.gasto:.3f} · arquivo {arquivo}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--simular", action="store_true"); p.add_argument("--fumaca", action="store_true"); p.add_argument("--falso", action="store_true")
    p.add_argument("--lote", type=int, default=1); p.add_argument("--retomar", action="store_true")
    p.add_argument("--diagnostico", help="ids separados por vírgula: reexecuta com captura de candidatos e motivos")
    p.add_argument("--gasto-previo", type=float, default=0.0, help="gasto já feito (informativo; some ao teto adicional)")
    p.add_argument("--nome-local", help='ID=texto;ID=texto: injeta nome_local (simula a IA)')
    p.add_argument("--cenarios"); p.add_argument("--arquivo")
    args = p.parse_args()
    for par in (args.nome_local or "").split(";"):
        if "=" in par:
            k, v = par.split("=", 1); NOME_LOCAL[k.strip()] = v.strip()
    try:
        return asyncio.run(principal(args))
    except Desativada as erro:
        print(erro); return 3


if __name__ == "__main__":
    sys.exit(main())
