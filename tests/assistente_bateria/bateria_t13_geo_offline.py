"""REPLAY OFFLINE da bateria T13 (custo ZERO): serve ao resolvedor os candidatos BRUTOS gravados pela bateria real e casos
adversariais sintéticos, e classifica com o mesmo critério do relatório. Nenhuma rede, nenhum banco.

Uso (de dentro de ViaGen-BackEnd):  python -m tests.assistente_bateria.bateria_t13_geo_offline [--json saida.json]
Fontes (etapas/bateria-geo-real/): resultado-lote1.jsonl (lugar escolhido de cada confirmado), diagnostico-lote1.jsonl,
diagnostico-reteste*.jsonl e regressao.jsonl (candidatos devolvidos pelo Google por tentativa), contextos.json.
Limite declarado: itens sem candidatos gravados (as 20 rejeições corretas e os "pendente" que não foram diagnosticados) voltam
vazios, ou seja, o replay deles é trivial; só os itens com candidatos gravados exercitam as regras.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from decimal import Decimal
from types import SimpleNamespace

from tests.assistente_bateria import bateria_t13_geo_real as R

NOME_LOCAL_INJETADO = {"G121": "Igreja Matriz de Santo Antônio", "G062": "Abismo Anhumas"}
TIPOS_COMER = ["restaurant", "food", "point_of_interest", "establishment"]
TIPOS_DORMIR = ["lodging", "hotel", "point_of_interest", "establishment"]
TIPOS_ATRACAO = ["tourist_attraction", "point_of_interest", "establishment"]
TIPOS_NATUREZA = ["natural_feature", "tourist_attraction", "point_of_interest", "establishment"]


def _jsonl(nome):
    p = R.PASTA / nome
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def _municipio(endereco: str | None) -> str | None:
    if not endereco:
        return None
    m = re.findall(r"([^,\-]+?)\s-\s[A-Z]{2}(?:,|$)", endereco)
    return m[-1].strip() if m else None


def _resultado(c: dict, cidade_padrao: str):
    from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
    end = c.get("endereco") or c.get("endereco_completo")
    if end and end.endswith("Bonito - M"):
        end += "S"
    r = ResultadoDePesquisa(id_google=c["id_google"], nome_do_lugar=c["nome"], endereco_completo=end,
                            cidade=_municipio(end) or (cidade_padrao if c.get("dentro_do_viewport") else None), pais=None,
                            latitude=Decimal(str(c["lat"])), longitude=Decimal(str(c["lon"])))
    r._tipos = list(c.get("tipos") or [])
    r._tipo_principal = c.get("tipo_principal")
    return r


def _cand(nome, endereco, lat, lon, tipos, principal=None, idg=None):
    return {"id_google": idg or "S-" + re.sub(r"\W+", "", nome + endereco)[:30], "nome": nome, "endereco": endereco, "lat": lat, "lon": lon,
            "tipos": tipos, "tipo_principal": principal or tipos[0]}


def candidatos_gravados() -> dict[str, dict]:
    """id -> {'busca': [candidatos], 'auto': [candidatos]} a partir de todos os brutos."""
    fontes: dict[str, dict] = {}
    for arq in ("diagnostico-lote1.jsonl", "diagnostico-reteste.jsonl", "diagnostico-reteste2.jsonl", "regressao.jsonl"):
        for x in _jsonl(arq):
            d = fontes.setdefault(x["id"], {"busca": {}, "auto": {}})
            for e in x.get("diagnostico", []):
                if e["evento"] != "consulta":
                    continue
                alvo = d["auto"] if e["tentativa"] == "autocomplete" else d["busca"]
                for c in e["candidatos"]:
                    alvo.setdefault(c["id_google"], {**c, "endereco": c.get("endereco")})
    for x in _jsonl("resultado-lote1.jsonl"):
        if x["situacao"] == "confirmado" and (x["id"] not in fontes or not fontes[x["id"]]["busca"]):
            l = x["lugar"]
            d = fontes.setdefault(x["id"], {"busca": {}, "auto": {}})
            d["busca"][l["id_google"]] = {"id_google": l["id_google"], "nome": l["nome"], "endereco": l["endereco"], "lat": l["lat"], "lon": l["lon"],
                                           "tipos": l["tipos"], "tipo_principal": l["tipo_principal"], "dentro_do_viewport": x.get("dentro_do_viewport", False)}
    return fontes


def _item_sintetico(i, nome, cat, cidade, uf, esperado, candidatos, regiao_chave, obs):
    return {"id": i, "cenario": "sintetico", "variante": obs, "prioridade": 1, "criterio": "nao_confirmar" if esperado != "confirmado" else "regiao_60km",
            "entrada": {"nome": nome, "nome_local": None, "categoria": cat, "cidade": cidade, "uf": uf, "pais": "Brasil", "sigla_pais": "BR", "centro_destino": [0, 0]},
            "esperado": {"resultado": esperado, "canonico": [c["nome"] for c in candidatos[:1]] if esperado == "confirmado" else [], "ref": None, "tolerancia_m": 0},
            "_candidatos": candidatos, "_regiao": regiao_chave}


def sinteticos() -> list[dict]:
    B = (-21.1050, -56.5300)       # ~5 km a noroeste do centro de Bonito, fora do viewport urbano
    T = (-21.1103, -44.1300)       # ~4,5 km a leste de Tiradentes, fora do viewport
    out = []
    # N1 — códigos de rodovia no endereço
    out += [
        _item_sintetico("S01", "Restaurante Sabor da Serra", "restaurante", "Bonito", "MS", "pendente", [_cand("Restaurante Sabor da Serra", "Rodovia MS-178, km 12 - Zona Rural, Jardim - MS, 79240-000", *B, TIPOS_COMER)], "Bonito|MS", "N1 rodovia MS-178 + Jardim"),
        _item_sintetico("S02", "Restaurante Sabor da Serra", "restaurante", "Bonito", "MS", "confirmado", [_cand("Restaurante Sabor da Serra", "Rodovia MS-178, km 12 - Zona Rural, Bonito - MS, 79290-000", *B, TIPOS_COMER)], "Bonito|MS", "N1 controle positivo MS-178 + Bonito"),
        _item_sintetico("S03", "Restaurante Sabor da Serra", "restaurante", "Bonito", "MS", "pendente", [_cand("Restaurante Sabor da Serra", "Estrada Jardim-Bonito, MS-178 - Zona Rural, Jardim, MS", *B, TIPOS_COMER)], "Bonito|MS", "N1 'Jardim-Bonito, MS-178'"),
        _item_sintetico("S04", "Restaurante Sabor da Serra", "restaurante", "Bonito", "MS", "pendente", [_cand("Restaurante Sabor da Serra", "Rodovia MS-382, km 4 - Zona Rural, Bodoquena - MS", *B, TIPOS_COMER)], "Bonito|MS", "N1 rodovia MS-382 + Bodoquena"),
        _item_sintetico("S05", "Restaurante Sabor da Serra", "restaurante", "Bonito", "MS", "confirmado", [_cand("Restaurante Sabor da Serra", "Rodovia MS-382, km 4 - Zona Rural, Bonito - MS, 79290-000, Brasil", *B, TIPOS_COMER)], "Bonito|MS", "N1 controle MS-382 + Bonito"),
        _item_sintetico("S06", "Pousada Vale Verde", "hospedagem", "Tiradentes", "MG", "pendente", [_cand("Pousada Vale Verde", "Rodovia MG-383, km 3 - Zona Rural, São João del Rei - MG, 36300-000", *T, TIPOS_DORMIR)], "Tiradentes|MG", "N1 rodovia MG-383 + São João del Rei"),
        _item_sintetico("S07", "Pousada Vale Verde", "hospedagem", "Tiradentes", "MG", "confirmado", [_cand("Pousada Vale Verde", "Rodovia MG-383, km 3 - Zona Rural, Tiradentes - MG, 36325-000", *T, TIPOS_DORMIR)], "Tiradentes|MG", "N1 controle MG-383 + Tiradentes"),
        _item_sintetico("S08", "Restaurante Sabor da Serra", "restaurante", "Bonito", "MS", "pendente", [_cand("Restaurante Sabor da Serra", "Bonito, PE, 55680-000", *B, TIPOS_COMER)], "Bonito|MS", "N1 'Bonito, PE'"),
    ]
    # N2 — pares casa/bar, casa/hotel, categoria
    inV = (-21.1280, -56.4850)
    out += [
        _item_sintetico("S10", "Casa do João", "restaurante", "Bonito", "MS", "pendente", [_cand("Bar do João", "R. Cel. Pílad Rebuá, 100 - Centro, Bonito - MS", *inV, TIPOS_COMER + ["bar"])], "Bonito|MS", "N2 Casa do João × Bar do João"),
        _item_sintetico("S11", "Casa do João", "restaurante", "Bonito", "MS", "confirmado", [_cand("Casa do João", "R. Cel. Pílad Rebuá, 100 - Centro, Bonito - MS", *inV, TIPOS_COMER)], "Bonito|MS", "N2 controle Casa do João"),
        _item_sintetico("S12", "Casa Grande", "hospedagem", "Bonito", "MS", "pendente", [_cand("Grande Hotel", "R. Cel. Pílad Rebuá, 200 - Centro, Bonito - MS", *inV, TIPOS_DORMIR)], "Bonito|MS", "N2 Casa Grande × Grande Hotel"),
        _item_sintetico("S13", "Casa Grande", "hospedagem", "Bonito", "MS", "confirmado", [_cand("Casa Grande", "R. Cel. Pílad Rebuá, 200 - Centro, Bonito - MS", *inV, TIPOS_DORMIR)], "Bonito|MS", "N2 controle Casa Grande"),
        _item_sintetico("S14", "Pousada Juanita", "hospedagem", "Bonito", "MS", "pendente", [_cand("Restaurante Juanita", "R. Nossa Sra. da Penha, 854 - Centro, Bonito - MS", *inV, TIPOS_COMER)], "Bonito|MS", "N2 Pousada × Restaurante (mesmo nome próprio)"),
        _item_sintetico("S15", "Sala São Paulo", "atracao", "Bonito", "MS", "pendente", [_cand("São Paulo", "R. Cel. Pílad Rebuá, 300 - Centro, Bonito - MS", *inV, TIPOS_ATRACAO)], "Bonito|MS", "N2 Sala São Paulo × São Paulo"),
    ]
    # N4 — substantivo genérico/categoria na passada branda
    out += [
        _item_sintetico("S20", "Rio Formoso", "atracao", "Bonito", "MS", "pendente", [_cand("Hotel Formoso", "R. Cel. Pílad Rebuá, 400 - Centro, Bonito - MS", *inV, TIPOS_DORMIR)], "Bonito|MS", "N4 Rio Formoso × Hotel Formoso (lodging)"),
        _item_sintetico("S21", "Rio Formoso", "atracao", "Bonito", "MS", "pendente", [_cand("Hotel Formoso", "R. Cel. Pílad Rebuá, 400 - Centro, Bonito - MS", *inV, TIPOS_ATRACAO)], "Bonito|MS", "N4 Rio Formoso × Hotel Formoso (tourist_attraction)"),
        _item_sintetico("S22", "Rio Formoso", "atracao", "Bonito", "MS", "confirmado", [_cand("Rio Formoso", "Bonito - MS, 79290-000", -21.2300, -56.4000, TIPOS_NATUREZA, "natural_feature")], "Bonito|MS", "N4 controle Rio Formoso (natureza)"),
        _item_sintetico("S23", "Lagoa Misteriosa", "atracao", "Bonito", "MS", "pendente", [_cand("Recanto Misteriosa", "Rodovia MS-345, Bonito - MS", -21.2000, -56.5200, TIPOS_ATRACAO)], "Bonito|MS", "N4 Lagoa Misteriosa × Recanto Misteriosa"),
        _item_sintetico("S24", "Lagoa Misteriosa", "atracao", "Bonito", "MS", "confirmado", [_cand("Lagoa Misteriosa", "Rodovia MS-345, Bonito - MS", -21.2000, -56.5200, TIPOS_NATUREZA, "natural_feature")], "Bonito|MS", "N4 controle Lagoa Misteriosa"),
        _item_sintetico("S25", "Igreja do Rosário", "atracao", "Tiradentes", "MG", "pendente", [_cand("Rosário Bar", "R. Direita, 10 - Centro, Tiradentes - MG", -21.1105, -44.1760, ["bar", "point_of_interest", "establishment"])], "Tiradentes|MG", "N4 Igreja do Rosário × Rosário Bar"),
    ]

    # R2/r1 — pedidos do Revisor (Correções 3)
    Ro = (41.8902, 12.4922)
    far_a, far_b = (-21.2500, -56.6500), (-21.1000, -56.3500)       # ≈35 km entre si, ambos a < 60 km do centro de Bonito
    out += [
        _item_sintetico("S30", "Cachoeira do Sossego", "atracao", "Bonito", "MS", "pendente",
                        [_cand("Cachoeira do Sossego", "Bonito - MS, 79290-000", *far_a, TIPOS_NATUREZA, "natural_feature"),
                         _cand("Cachoeira do Sossego", "Rodovia MS-178, km 30 - Zona Rural, Bonito - MS", *far_b, TIPOS_NATUREZA, "natural_feature")],
                        "Bonito|MS", "R2-B1 2 homônimos exatos a ~35 km (genérico × rodovia) → ambíguo"),
    ]
    gruta = _cand("Gruta do Lago Azul", "Bonito - MS, 79290-000", -21.1445, -56.5914, TIPOS_ATRACAO, "tourist_attraction", idg="S-gruta")
    agencia = _cand("Gruta do Lago Azul Ecoturismo", "R. Cel. Pílad Rebuá, 1000 - Centro, Bonito - MS", -21.1285, -56.4870, ["travel_agency", "point_of_interest", "establishment"], "travel_agency", idg="S-agencia")
    out += [
        _item_sintetico("S31", "Gruta do Lago Azul", "atracao", "Bonito", "MS", "confirmado", [gruta, agencia], "Bonito|MS", "R2-B1 gruta genérica × agência (ordem gruta, agência)"),
        _item_sintetico("S32", "Gruta do Lago Azul", "atracao", "Bonito", "MS", "confirmado", [agencia, gruta], "Bonito|MS", "R2-B1 gruta genérica × agência (ordem agência, gruta)"),
    ]
    for i, (nome_c, rotulo) in enumerate([("Colosseo - Biglietti", "IT biglietti"), ("Coliseo - Entradas", "ES entradas"), ("Colisée - Billets", "FR billets"),
                                          ("Colosseum - Skip the Line Tickets", "EN skip the line")]):
        out.append(_item_sintetico(f"S4{i}", "Coliseu", "atracao", "Roma", None, "pendente",
                                   [_cand(nome_c, "Piazza del Colosseo, 1, 00184 Roma RM", *Ro, TIPOS_ATRACAO + ["travel_agency"])], "Roma|", f"r1 só a cauda de operador: {rotulo}"))
    for i, (pedido, nome_c, rotulo) in enumerate([("Colosseo", "Colosseo - Biglietti", "IT"), ("Coliseo", "Coliseo - Entradas", "ES"), ("Colisée", "Colisée - Billets", "FR"),
                                                  ("Colosseum", "Colosseum - Skip the Line Tickets", "EN")]):
        out.append(_item_sintetico(f"S5{i}", pedido, "atracao", "Roma", None, "pendente",
                                   [_cand(nome_c, "Piazza del Colosseo, 1, 00184 Roma RM", *Ro, TIPOS_ATRACAO + ["travel_agency"])], "Roma|", f"r1 pedido literal '{pedido}' × só a cauda de operador ({rotulo})"))
    for i, (pedido, nome_c, rotulo) in enumerate([("Colosseo", "Colosseo - Biglietti", "IT"), ("Coliseo", "Coliseo - Entradas", "ES"), ("Colosseum", "Colosseum - Skip the Line Tickets", "EN")]):
        out.append(_item_sintetico(f"S6{i}", pedido, "atracao", "Roma", None, "pendente",
                                   [_cand(nome_c, "Via Cavour, 20, 00184 Roma RM", 41.8955, 12.4930, ["travel_agency", "point_of_interest", "establishment"])], "Roma|",
                                   f"r1 operador REALISTA (só travel_agency, escritório a ~600 m do monumento) ({rotulo})"))
    out.append(_item_sintetico("S44", "Coliseu", "atracao", "Roma", None, "confirmado",
                               [_cand("Colosseo - Biglietti", "Piazza del Colosseo, 1, 00184 Roma RM", *Ro, TIPOS_ATRACAO),
                                _cand("Colosseo", "Piazza del Colosseo, 1, 00184 Roma RM", 41.8902, 12.4922, ["historical_landmark", "tourist_attraction", "point_of_interest"], "historical_landmark")],
                               "Roma|", "r1 operador + monumento real → o monumento"))
    ct = (-21.108875299999998, -44.1708662)
    out += [
        _item_sintetico("S70", "Largo das Forras", "atracao", "Tiradentes", "MG", "confirmado",
                        [_cand("Largo das Forras", "Tiradentes - MG, 36325-000", round(ct[0] + 0.0004, 6), round(ct[1], 6), ["historical_place", "tourist_attraction", "point_of_interest"], "historical_place")], "Tiradentes|MG",
                        "Correções 4: genérico a ~45 m do centro continua sendo o lugar"),
        _item_sintetico("S71", "Largo das Forras", "atracao", "Tiradentes", "MG", "pendente",
                        [_cand("Largo das Forras", "Tiradentes - MG, 36325-000", round(ct[0], 6), round(ct[1], 6), ["historical_place", "tourist_attraction", "point_of_interest"], "historical_place")], "Tiradentes|MG",
                        "Correções 4: genérico NO centro exato (4 casas) = pino padrão, descartado"),
    ]
    return out


def _nova_identificacao(config):
    """IdentificacaoDeParada com repositórios simulados (sem banco): igual ao replay do Backend, mas dirigido por mim."""
    import uuid
    from unittest.mock import AsyncMock
    from app.modelos.lugar import Lugar
    from app.servicos.identificacao_de_parada import IdentificacaoDeParada
    sessao, lugares, paradas, destinos, pontos = (AsyncMock() for _ in range(5))
    lugares.buscar_por_ids.return_value = []
    lugares.buscar_por_id_google.return_value = None

    async def guardar(lugar: Lugar) -> Lugar:
        lugar.id = lugar.id or uuid.uuid4()
        return lugar
    lugares.adicionar.side_effect = guardar
    ident = IdentificacaoDeParada(sessao, lugares, paradas, destinos, pontos, config)
    ident._fundo_de_extras = 3
    return ident


async def medir_offline(item: dict, regiao, ident, estado: dict) -> dict:
    """Mesma montagem da parada que o runner real; chama `_por_busca` (inclui coordenada repetida) numa instância dada."""
    from app.mapas.resolucao import tipo_corrigido
    from app.modelos.parada import Parada
    e = item["entrada"]
    tipo = tipo_corrigido(R.TIPO_DA_CATEGORIA[e["categoria"]], e["nome"]) or R.TIPO_DA_CATEGORIA[e["categoria"]]
    parada = Parada(nome_da_parada=e["nome"], cidade=e["cidade"], pais=e["pais"], tipo_da_parada=tipo)
    parada.nome_local = R.NOME_LOCAL.get(item["id"]) or e.get("nome_local")
    import uuid as _uuid
    parada.id = _uuid.uuid4()
    estado["consultas"] = 0
    lugar = await ident._por_busca(parada, regiao)
    base = {"id": item["id"], "consultas": estado["consultas"], "_parada": parada, "_lugar": lugar}
    if lugar is None:
        return {**base, "situacao": "pendente"}
    return {**base, "situacao": "confirmado", "lugar": {"nome": lugar.nome_do_lugar, "endereco": lugar.endereco_completo, "lat": float(lugar.latitude), "lon": float(lugar.longitude)}}


def _regiao(chave: str):
    from app.mapas.resolucao import Regiao
    d = json.loads((R.PASTA / "contextos.json").read_text(encoding="utf-8"))[chave]
    return Regiao(centro=tuple(d["centro"]), retangulo=tuple(d["retangulo"]), estado=d["estado"], estado_sigla=chave.split("|")[1] or None, sigla_do_pais=d["sigla"])


def _preparar_patch(estado: dict):
    import app.servicos.identificacao_de_parada as ip
    from app.esquemas.lugar import CadastroDeLugar
    from app.mapas.pesquisa import SugestaoDeLugar

    async def buscar(_cfg, _pedido, para_identificacao=False):
        estado["consultas"] = estado.get("consultas", 0) + 1
        return [_resultado(c, estado["cidade"]) for c in estado["busca"]]

    async def autocompletar(*_a, **_k):
        estado["consultas"] = estado.get("consultas", 0) + 1
        return [SugestaoDeLugar(c["id_google"], c["nome"], list(c.get("tipos") or [])) for c in estado["auto"]]

    async def detalhar(_cfg, id_google):
        c = next(x for x in estado["auto"] + estado["busca"] if x["id_google"] == id_google)
        r = _resultado(c, estado["cidade"])
        cad = CadastroDeLugar(id_google=r.id_google, nome_do_lugar=r.nome_do_lugar, endereco_completo=r.endereco_completo, cidade=r.cidade, pais=None,
                              latitude=r.latitude, longitude=r.longitude, tipo_busca="busca_de_texto_no_google")
        cad._tipos = list(r.tipos); cad._tipo_principal = r.tipo_principal
        return cad

    ip.pesquisar_no_google, ip.autocompletar_lugar, ip.detalhar_lugar = buscar, autocompletar, detalhar


async def viagens(config) -> list[dict]:
    """Sequências dentro da MESMA associação (mesma instância): documenta o limite 'Rio Sucuri antes da Gruta'."""
    gravados = candidatos_gravados()
    itens = {x["id"]: x for x in json.loads(R.CENARIOS.read_text(encoding="utf-8"))["itens"]}
    estado = {"cidade": "Bonito", "busca": [], "auto": []}
    _preparar_patch(estado)
    regiao = _regiao("Bonito|MS")
    saida = []
    for nome, ordem in (("V1 Gruta → Rio Sucuri", ["G050", "G063"]), ("V2 Rio Sucuri → Gruta (LIMITE)", ["G063", "G050"]), ("V3 Rio Sucuri sozinho", ["G063"])):
        ident = _nova_identificacao(config)
        passos = []
        for i in ordem:
            g = gravados[i]
            estado.update(busca=list(g["busca"].values()), auto=list(g["auto"].values()))
            passos.append(await medir_offline(itens[i], regiao, ident, estado))
        # fim da associação: a mesma revalidação que `associar()` roda (`_desligar_pinos_repetidos`)
        prontos = {ps["_parada"].id: ps["_lugar"] for ps in passos if ps["_lugar"] is not None}
        await ident._desligar_pinos_repetidos(prontos, [ps["_parada"] for ps in passos])
        for ps in passos:
            if ps["_lugar"] is not None and ps["_parada"].id not in prontos:
                ps["situacao"], ps["desligado_no_fim"] = "pendente", True
                ps.pop("lugar", None)
            ps.pop("_parada", None); ps.pop("_lugar", None)
        saida.append({"viagem": nome, "passos": passos})
    return saida


def _norm(s: str) -> str:
    from app.mapas.texto import normalizar
    return normalizar(s)


async def executar() -> dict:
    import importlib, pkgutil
    import app.modelos as _m
    for _i in pkgutil.iter_modules(_m.__path__):
        importlib.import_module(f"app.modelos.{_i.name}")   # registra todos os mapeamentos (Viagem etc.)
    from app.configuracao import Configuracao
    gravados = candidatos_gravados()
    final_real = {}
    for arq in ("resultado-lote1.jsonl", "diagnostico-reteste.jsonl", "diagnostico-reteste2.jsonl", "regressao.jsonl"):   # o último vence = estado final da bateria real
        for x in _jsonl(arq):
            final_real[x["id"]] = x
    itens = {x["id"]: x for x in json.loads(R.CENARIOS.read_text(encoding="utf-8"))["itens"]}
    config = Configuracao(viagen_banco_nome=R.BANCO)
    medidor = R.Medidor(teto=0.0)
    estado = {"cidade": "", "busca": [], "auto": []}
    _preparar_patch(estado)
    linhas = []
    reais = [itens[i] for i in sorted(final_real) if i in itens]
    todos = [(x, "real") for x in reais] + [(x, "sintetico") for x in sinteticos()]
    for item, origem in todos:
        e = item["entrada"]
        if e["categoria"] not in R.TIPO_DA_CATEGORIA:
            continue
        if origem == "real":
            g = gravados.get(item["id"], {"busca": {}, "auto": {}})
            estado.update(busca=list(g["busca"].values()), auto=list(g["auto"].values()), cidade=e["cidade"])
            chave = R.chave_da_cidade({**e, "uf": e["uf"] or ("MS" if item["cenario"] == "bonito" else e["uf"])}, item["cenario"])
        else:
            estado.update(busca=item["_candidatos"], auto=[], cidade=e["cidade"]); chave = item["_regiao"]
        R.NOME_LOCAL.clear(); R.NOME_LOCAL.update({k: v for k, v in NOME_LOCAL_INJETADO.items() if k == item["id"]})
        regiao = _regiao(chave)
        r = await medir_offline(item, regiao, _nova_identificacao(config), estado)
        r.pop("_parada", None); r.pop("_lugar", None)
        linhas.append({"origem": origem, "tinha_candidatos": bool(estado["busca"] or estado["auto"]), "item": item, "r": r, "real": final_real.get(item["id"])})
    return {"linhas": linhas}


def classificar(linha: dict) -> tuple[str, str]:
    item, r, origem = linha["item"], linha["r"], linha["origem"]
    esp = item["esperado"]["resultado"]
    obtido = r["situacao"]
    nome = (r.get("lugar") or {}).get("nome", "")
    if esp != "confirmado":
        return ("FALSO_POSITIVO" if obtido == "confirmado" else "OK_REJEICAO"), nome
    if obtido != "confirmado":
        return "NAO_ENCONTRADO", ""
    ref = item["esperado"]["canonico"] + ([(linha["real"] or {}).get("lugar", {}).get("nome", "")] if linha["real"] else [])
    ok = any(c and (_norm(c) in _norm(nome) or _norm(nome) in _norm(c)) for c in ref)
    return ("ACERTO" if ok else "ACERTO_NOME_DIFERENTE"), nome


def main() -> int:
    saida = asyncio.run(executar())
    linhas = saida["linhas"]
    reais = [l for l in linhas if l["origem"] == "real"]
    sint = [l for l in linhas if l["origem"] == "sintetico"]
    print("=== REAIS (fixtures) ===")
    cont = {}
    resumo = []
    for l in reais:
        c, nome = classificar(l); esp = l["item"]["esperado"]["resultado"]
        cont[(esp == "confirmado", c, l["tinha_candidatos"])] = cont.get((esp == "confirmado", c, l["tinha_candidatos"]), 0) + 1
        resumo.append({"id": l["item"]["id"], "nome": l["item"]["entrada"]["nome"], "cidade": l["item"]["entrada"]["cidade"], "esperado": esp, "obtido": l["r"]["situacao"], "lugar": nome, "classe": c, "com_candidatos": l["tinha_candidatos"]})
    for k, v in sorted(cont.items(), key=str):
        print(("confirmar " if k[0] else "negativo  "), k[1], "(com candidatos gravados)" if k[2] else "(sem candidatos: replay trivial)", v)
    print("=== SINTÉTICOS ===")
    sres = []
    for l in sint:
        c, nome = classificar(l); esp = l["item"]["esperado"]["resultado"]
        ok = (esp == "confirmado") == (l["r"]["situacao"] == "confirmado")
        sres.append({"id": l["item"]["id"], "caso": l["item"]["variante"], "esperado": esp, "obtido": l["r"]["situacao"], "lugar": nome, "ok": ok})
        print(("PASS " if ok else "FAIL "), l["item"]["id"], l["item"]["variante"], "->", l["r"]["situacao"], nome)
    config = __import__("app.configuracao", fromlist=["Configuracao"]).Configuracao(viagen_banco_nome=R.BANCO)
    vres = asyncio.run(viagens(config))
    print("=== VIAGENS (mesma associação) ===")
    for v in vres:
        for ps in v["passos"]:
            l = ps.get("lugar") or {}
            print(v["viagem"], "|", ps["id"], "->", ps["situacao"], l.get("nome", ""), (round(l["lat"], 4), round(l["lon"], 4)) if l else "", "(desligado no fim da associação)" if ps.get("desligado_no_fim") else "")
    if "--json" in sys.argv:
        out = sys.argv[sys.argv.index("--json") + 1]
        json.dump({"reais": resumo, "sinteticos": sres, "viagens": vres}, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return 0 if all(s["ok"] for s in sres) else 1


if __name__ == "__main__":
    sys.exit(main())
