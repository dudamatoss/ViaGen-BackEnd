"""Lugares reais para a 2ª rodada da IA (M3, opção A): nomes que o Google confirma na cidade da vaga.

Só leitura: não grava lugar e não muda a API. A IA recebe a lista como `candidatos_reais` e, quando houver,
escolhe um deles em vez de inventar outro nome que o Google possa não confirmar de novo.

I2: a busca usa o contexto do destino (estado no texto, `regionCode`, viés de 30 km no centro) e cada resultado passa
pela MESMA validação da identificação (cidade/raio, tipo, residencial). Sem contexto da cidade, não há lista (uma
lista sem validação geográfica traria "Bonito-PE" para Bonito-MS). O resultado completo do Google volta junto, para
a parada escolhida ser ligada sem nova busca (Place ID reaproveitado).
"""

import logging
from decimal import Decimal
from types import SimpleNamespace

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.mapas.cliente import obter_cliente
from app.mapas.erros import ChaveDoGoogleMapsAusente, CredenciaisDoGoogleMapsRecusadas, ErroDoGoogleMaps
from app.mapas.identificacao import motivo_da_recusa
from app.mapas.pesquisa import PedidoDeIdentificacao, filtrar_por_categoria, pesquisar_no_google
from app.mapas.pontos import contexto_em_cache, retangulo_da_cidade
from app.mapas.resolucao import RAIO_DO_VIES_EM_METROS, Regiao, parece_bar_ou_balada
from app.mapas.texto import normalizar

_registro = logging.getLogger("viagen.identificacao")
_CATEGORIA_DA_PARADA = {"atracao": "ponto_turistico", "restaurante": "restaurante", "hospedagem": "hospedagem"}
CANDIDATOS_NO_MAXIMO = 5


async def _regiao_do_destino(
    configuracao: Configuracao, place_id: str | None, sigla: str | None
) -> Regiao | None:
    if not place_id:
        return None
    contexto = contexto_em_cache(place_id)  # T18: viewport lido há pouco (6 h) não é pedido de novo
    if contexto is not None:
        return Regiao(
            centro=contexto.centro,
            retangulo=contexto.retangulo,
            estado=contexto.estado,
            estado_sigla=contexto.estado_sigla,
            sigla_do_pais=contexto.sigla_do_pais or sigla,
        )
    try:
        retangulo = await retangulo_da_cidade(obter_cliente(configuracao), place_id)
    except RecursoNaoEncontrado:
        return None
    contexto = contexto_em_cache(place_id)
    return Regiao(
        centro=contexto.centro if contexto else None,
        retangulo=retangulo,
        estado=contexto.estado if contexto else None,
        estado_sigla=contexto.estado_sigla if contexto else None,
        sigla_do_pais=(contexto.sigla_do_pais if contexto else None) or sigla,
    )


async def candidatos_reais(
    configuracao: Configuracao,
    vagas: list[dict[str, object]],
    nomes_ja_usados: list[str],
    destinos: list[tuple[str, str | None, str | None]] | None = None,
) -> dict[tuple[int, int], list[ResultadoDePesquisa]]:
    """Por vaga (numero_do_dia, ordem_no_dia), até 5 lugares reais, da cidade e do tipo, já validados.

    `destinos`: (cidade, place_id_da_cidade, sigla_do_pais) do contexto da viagem. Uma busca por (cidade, tipo).
    Falha do Google (cota, indisponível) devolve o que já tem: a 2ª rodada segue como antes, sem lista. Chave
    ausente ou recusada sobe (configuração quebrada não se esconde). Vaga de bar/balada não recebe lista: o tipo
    de restaurante traria um restaurante no lugar do que a pessoa pediu (I1).
    """

    usados = {normalizar(nome) for nome in nomes_ja_usados}
    por_cidade = {normalizar(cidade): (place, sigla) for cidade, place, sigla in (destinos or [])}
    regioes: dict[str, Regiao | None] = {}
    por_grupo: dict[tuple[str, str], list[ResultadoDePesquisa]] = {}
    saida: dict[tuple[int, int], list[ResultadoDePesquisa]] = {}
    for vaga in vagas:
        tipo = str(vaga.get("tipo_da_parada") or "")
        categoria = _CATEGORIA_DA_PARADA.get(tipo)
        cidade = str(vaga.get("cidade") or "")
        if categoria is None or not cidade or parece_bar_ou_balada(str(vaga.get("nome_recusado") or "")):
            continue
        chave_da_cidade = normalizar(cidade)
        chave = (chave_da_cidade, categoria)
        if chave not in por_grupo:
            por_grupo[chave] = []
            place, sigla = por_cidade.get(chave_da_cidade, (None, None))
            try:
                if chave_da_cidade not in regioes:
                    regioes[chave_da_cidade] = await _regiao_do_destino(configuracao, place, sigla)
                regiao = regioes[chave_da_cidade]
                if regiao is not None:
                    por_grupo[chave] = await _buscar(configuracao, regiao, vaga, tipo, categoria, usados)
            except (ChaveDoGoogleMapsAusente, CredenciaisDoGoogleMapsRecusadas):
                raise
            except ErroDoGoogleMaps as erro:
                _registro.warning("alternativas reais indisponiveis tipo=%s", type(erro).__name__)
        lugares = por_grupo[chave][:CANDIDATOS_NO_MAXIMO]
        if lugares:
            saida[(int(vaga["numero_do_dia"]), int(vaga["ordem_no_dia"]))] = lugares  # type: ignore[arg-type]
    return saida


async def _buscar(
    configuracao: Configuracao,
    regiao: Regiao,
    vaga: dict[str, object],
    tipo: str,
    categoria: str,
    usados: set[str],
    limite: int = 8,
) -> list[ResultadoDePesquisa]:
    cidade, pais = str(vaga.get("cidade") or ""), str(vaga.get("pais") or "")
    centro = regiao.centro_efetivo
    pedido = PedidoDeIdentificacao(
        destino=", ".join(parte for parte in (cidade, regiao.estado, pais) if parte)[:120],
        categoria=categoria,
        limite=limite,
        idioma="pt-BR",
        codigo_de_regiao=regiao.sigla_do_pais,
        latitude=Decimal(str(round(centro[0], 6))) if centro else None,
        longitude=Decimal(str(round(centro[1], 6))) if centro else None,
        raio_metros=RAIO_DO_VIES_EM_METROS if centro else None,
        com_horario=True,  # T18/R2: só a rodada de recuperação da GERAÇÃO usa esta lista
    )
    resultados = await pesquisar_no_google(configuracao, pedido, para_identificacao=True)
    referencia = SimpleNamespace(tipo_da_parada=tipo, cidade=cidade, pais=pais, nome_da_parada="")
    aprovados: list[ResultadoDePesquisa] = []
    for resultado in filtrar_por_categoria(resultados, pedido):
        if normalizar(resultado.nome_do_lugar) in usados:
            continue
        recusa = motivo_da_recusa(
            nome=resultado.nome_do_lugar,
            endereco=resultado.endereco_completo,
            cidade=resultado.cidade,
            pais=resultado.pais,
            latitude=resultado.latitude,
            longitude=resultado.longitude,
            parada=referencia,  # type: ignore[arg-type]
            retangulo=regiao.retangulo,
            exigir_nome=False,
            tipos=resultado.tipos,
            tipo_principal=resultado.tipo_principal,
            regiao=regiao,
        )
        if recusa is None:
            aprovados.append(resultado)
    return aprovados
