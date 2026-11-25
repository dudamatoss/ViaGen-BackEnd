"""Re-resolução de lugares das paradas que ficaram sem `id_lugar` (Tarefa 13, E1). Idempotente, sem migration.

Preenche SÓ onde não há lugar, SÓ na proposta atual de cada viagem (ou, com `--incluir-rascunho-mais-recente`, no rascunho mais recente de viagem sem proposta atual), e só paradas de atração/restaurante/hospedagem
com `id_lugar IS NULL`. Nunca apaga, nunca troca um lugar já ligado. A gravação é um UPDATE condicionado a
`id_lugar IS NULL` (uma parada que a pessoa ou o assistente ligou no meio do caminho é respeitada).

Três modos, em ordem de custo:

  --simular   só lê o banco: lista as paradas pendentes e estima o custo. NÃO chama o Google, NÃO grava.
              Com `--propostas arquivo.json`, mostra também parada -> lugar proposto (nome, endereço, distância,
              por qual tentativa foi achado). É o que a responsável aprova antes de qualquer gravação.
  --propor    CHAMA o Google (custo) e escreve as propostas em `--propostas arquivo.json`. Não grava no banco
              (a transação é desfeita). Exige `--confirmo-custo --teto-de-paradas N --teto-de-custo USD`.
  --executar  grava SOMENTE o que está em `--propostas arquivo.json`, sem chamar o Google (custo zero). Exige
              `--confirmo-gravacao`. Parada que deixou de estar pendente ou de pertencer à proposta atual é pulada.

Uso (a partir da pasta do repositório):

    PYTHONPATH=. .venv/bin/python scripts/re_resolver_lugares.py --simular [--banco viagen_auditoria] [--viagem UUID]
    PYTHONPATH=. .venv/bin/python scripts/re_resolver_lugares.py --propor --propostas p.json --confirmo-custo --teto-de-paradas 20 --teto-de-custo 1.00
    PYTHONPATH=. .venv/bin/python scripts/re_resolver_lugares.py --simular --propostas p.json
    PYTHONPATH=. .venv/bin/python scripts/re_resolver_lugares.py --executar --propostas p.json --confirmo-gravacao

Contra o banco `viagen` (desenvolvimento), `--propor` e `--executar` só com a aprovação da responsável (U4).
"""

import argparse
import asyncio
import contextlib
import json
import sys
import uuid
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.orm import aliased

from app.configuracao import Configuracao
from app.esquemas.parada import TIPOS_COM_LUGAR
from app.mapas.erros import CotaDoGoogleExcedida
from app.mapas.identificacao import exige_lugar
from app.mapas.resolucao import distancia_em_km
from app.servicos import identificacao_de_parada as _identificacao
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.proposta import Proposta
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.servicos.identificacao_de_parada import IdentificacaoDeParada

# Preços de lista (US$ por requisição), só para estimar. Conferir a tabela oficial do Google antes de aprovar gasto.
CUSTO_DA_BUSCA = 0.032
CUSTO_DO_CONTEXTO_DA_CIDADE = 0.005
REQUISICOES_POR_PARADA_TIPICO = 1.5
REQUISICOES_POR_PARADA_MAXIMO = 4


PRECOS = {"busca": 0.032, "autocomplete": 0.00283, "detalhe": 0.017, "contexto_da_cidade": 0.005}  # lista, US$/req


class Orcamento:
    """Conta as requisições ao Google por tipo e PARA no teto de custo: antes de cada chamada que o ultrapassaria
    levanta `CotaDoGoogleExcedida`, que a identificação já trata (as demais paradas ficam "não consultadas" e o que já
    foi resolvido é mantido). Preços de lista; cotas gratuitas não descontadas."""

    def __init__(self, teto_usd: float) -> None:
        self.teto = teto_usd
        self.gasto = 0.0
        self.chamadas = {chave: 0 for chave in PRECOS}
        self.parou_no_teto = False

    def _cobrar(self, tipo: str) -> None:
        if self.gasto + PRECOS[tipo] > self.teto:
            self.parou_no_teto = True
            raise CotaDoGoogleExcedida()
        self.gasto += PRECOS[tipo]
        self.chamadas[tipo] += 1

    @contextlib.contextmanager
    def vigiando(self):
        """Embrulha as 4 chamadas ao Google que a identificação faz (busca, autocomplete, detalhe, contexto da cidade)."""

        originais = {nome: getattr(_identificacao, nome) for nome in ("pesquisar_no_google", "autocompletar_lugar", "detalhar_lugar", "retangulo_da_cidade")}
        tipos = {"pesquisar_no_google": "busca", "autocompletar_lugar": "autocomplete", "detalhar_lugar": "detalhe", "retangulo_da_cidade": "contexto_da_cidade"}

        def embrulhar(nome):
            async def chamada(*args, **kwargs):
                self._cobrar(tipos[nome])
                return await originais[nome](*args, **kwargs)

            return chamada

        for nome in originais:
            setattr(_identificacao, nome, embrulhar(nome))
        try:
            yield self
        finally:
            for nome, funcao in originais.items():
                setattr(_identificacao, nome, funcao)

    def resumo(self) -> dict:
        return {"custo_usd": round(self.gasto, 4), "teto_usd": self.teto, "parou_no_teto": self.parou_no_teto, "chamadas": self.chamadas}


def estimar(pendentes: dict[uuid.UUID, list[Parada]]) -> dict[str, float]:
    """Requisições e custo esperados (típico e máximo) para as paradas pendentes de cada viagem."""

    paradas = sum(len(lista) for lista in pendentes.values())
    contextos = len(pendentes)  # no máximo 1 leitura de cidade por viagem
    return {
        "paradas": float(paradas),
        "requisicoes_tipico": paradas * REQUISICOES_POR_PARADA_TIPICO + contextos,
        "requisicoes_maximo": float(paradas * REQUISICOES_POR_PARADA_MAXIMO + contextos),
        "custo_tipico_usd": round(paradas * REQUISICOES_POR_PARADA_TIPICO * CUSTO_DA_BUSCA + contextos * CUSTO_DO_CONTEXTO_DA_CIDADE, 3),
        "custo_maximo_usd": round(paradas * REQUISICOES_POR_PARADA_MAXIMO * CUSTO_DA_BUSCA + contextos * CUSTO_DO_CONTEXTO_DA_CIDADE, 3),
    }


def proposta_elegivel(incluir_rascunho: bool = False):
    """Condição SQL das propostas que o script pode tocar: a ATUAL (B2). Com `--incluir-rascunho-mais-recente`, também
    o rascunho de MAIOR número da viagem, mas só quando a viagem NÃO tem nenhuma proposta atual. Proposta antiga
    (histórico) nunca entra."""

    atual = Proposta.atual.is_(True)
    if not incluir_rascunho:
        return atual
    outra = aliased(Proposta)
    sem_atual = ~exists().where(outra.id_da_viagem == Proposta.id_da_viagem, outra.atual.is_(True))
    maior = (
        select(func.max(outra.numero_da_proposta)).where(outra.id_da_viagem == Proposta.id_da_viagem).scalar_subquery()
    )
    rascunho = and_(Proposta.status_exibicao == "rascunho", sem_atual, Proposta.numero_da_proposta == maior)
    return or_(atual, rascunho)


async def pendentes_do_banco(
    sessao, id_da_viagem: uuid.UUID | None, incluir_rascunho: bool = False
) -> dict[uuid.UUID, list[Parada]]:
    """Paradas sem lugar da proposta elegível (ver `proposta_elegivel`)."""

    consulta = (
        select(Parada, Proposta.id_da_viagem)
        .join(DiaRoteiro, Parada.id_do_dia == DiaRoteiro.id)
        .join(Proposta, DiaRoteiro.id_proposta == Proposta.id)
        .where(
            proposta_elegivel(incluir_rascunho),
            Parada.id_lugar.is_(None),
            Parada.tipo_da_parada.in_(sorted(TIPOS_COM_LUGAR)),
        )
        .order_by(Proposta.id_da_viagem, DiaRoteiro.numero_do_dia, Parada.ordem_no_dia)
    )
    if id_da_viagem is not None:
        consulta = consulta.where(Proposta.id_da_viagem == id_da_viagem)
    por_viagem: dict[uuid.UUID, list[Parada]] = defaultdict(list)
    for parada, viagem in (await sessao.execute(consulta)).all():
        if exige_lugar(parada.tipo_da_parada, parada.nome_da_parada):
            por_viagem[viagem].append(parada)
    return dict(por_viagem)


def _salvar(arquivo: str | None, propostas: list[dict]) -> None:
    if arquivo:
        with open(arquivo, "w", encoding="utf-8") as saida:
            json.dump(propostas, saida, ensure_ascii=False, indent=1)


async def propor(
    sessao, configuracao: Configuracao, pendentes: dict[uuid.UUID, list[Parada]], arquivo: str | None = None
) -> list[dict]:
    """Consulta o Google e devolve uma proposta por parada. Nada fica no banco: a transação é desfeita.

    n5: o arquivo é regravado a CADA viagem; se o Google falhar no meio, o que já foi pago não se perde."""

    propostas: list[dict] = []
    for viagem, lista in pendentes.items():
        servico = IdentificacaoDeParada.da_sessao(sessao, configuracao)
        resultado = await servico.associar(viagem, lista)
        centro = next((r.centro_efetivo for r in servico._regioes.values() if r is not None and r.centro_efetivo), None)
        confirmadas = set(resultado.confirmadas)
        for parada in lista:
            base = {
                "id_da_viagem": str(viagem),
                "id_da_parada": str(parada.id),
                "parada": parada.nome_da_parada,
                "tipo": parada.tipo_da_parada,
                "nome_da_parada": parada.nome_da_parada,
                "tipo_da_parada": parada.tipo_da_parada,
                "cidade": parada.cidade,
            }
            if parada.id not in confirmadas or parada.id_lugar is None:
                propostas.append({**base, "situacao": "pendente"})
                continue
            lugar = await sessao.get(Lugar, parada.id_lugar)
            origem = servico.origens.get((parada.nome_da_parada, parada.cidade, parada.pais), "place_id_da_pessoa")
            km = None
            if centro and lugar.latitude is not None and lugar.longitude is not None:
                km = round(distancia_em_km(centro, (float(lugar.latitude), float(lugar.longitude))), 1)
            propostas.append(
                {
                    **base,
                    "situacao": "proposto",
                    "lugar": {
                        "id_google": lugar.id_google,
                        "nome_do_lugar": lugar.nome_do_lugar,
                        "endereco_completo": lugar.endereco_completo,
                        "cidade": lugar.cidade,
                        "pais": lugar.pais,
                        "sigla_do_pais": lugar.sigla_do_pais,
                        "latitude": str(lugar.latitude),
                        "longitude": str(lugar.longitude),
                    },
                    "km_do_centro": km,
                    "tentativa": origem,
                }
            )
        _salvar(arquivo, propostas)  # n5: progresso a cada viagem (objetos da próxima seguem carregados)
    await sessao.rollback()  # nenhuma gravação: a proposta só vai para o arquivo. Só no FIM: o rollback expira os objetos
    return propostas


def mostrar(propostas: list[dict]) -> None:
    for item in propostas:
        if item["situacao"] != "proposto":
            print(f"  [{item['tipo']}] {item['parada']} ({item['cidade']}) -> PENDENTE (nada será gravado)")
            continue
        lugar = item["lugar"]
        print(
            f"  [{item['tipo']}] {item['parada']} ({item['cidade']}) -> {lugar['nome_do_lugar']} | {lugar['endereco_completo']} | "
            f"{item['km_do_centro']} km do centro | achado por: {item['tentativa']}"
        )


async def gravar(sessao, propostas: list[dict], incluir_rascunho: bool = False) -> tuple[int, int]:
    """Grava só o que foi aprovado no arquivo, tudo numa transação (rollback se algo falhar).

    N3: a parada precisa ser AINDA a da proposta (mesmo nome e tipo; o assistente e a 2ª rodada trocam a parada
    mantendo o id), continuar sem lugar e ser da proposta atual. A linha é travada (FOR UPDATE) e só então o `Lugar`
    é criado e ligado: nenhum `Lugar` órfão sobra quando a parada é pulada."""

    gravadas = puladas = 0
    try:
        for item in propostas:
            if item.get("situacao") != "proposto":
                continue
            id_da_parada = uuid.UUID(item["id_da_parada"])
            atual = (
                await sessao.execute(
                    select(Parada.id)
                    .join(DiaRoteiro, Parada.id_do_dia == DiaRoteiro.id)
                    .join(Proposta, DiaRoteiro.id_proposta == Proposta.id)
                    .where(
                        Parada.id == id_da_parada,
                        Parada.id_lugar.is_(None),
                        Parada.nome_da_parada == item.get("nome_da_parada", item.get("parada")),
                        Parada.tipo_da_parada == item.get("tipo_da_parada", item.get("tipo")),
                        proposta_elegivel(incluir_rascunho),
                    )
                    .with_for_update(of=Parada)
                )
            ).first()
            if atual is None:  # já ligada, trocada, apagada ou de proposta que deixou de ser a atual
                puladas += 1
                continue
            dados = item["lugar"]
            lugar = (await sessao.execute(select(Lugar).where(Lugar.id_google == dados["id_google"]))).scalar_one_or_none()
            if lugar is None:
                lugar = Lugar(
                    id_google=dados["id_google"],
                    nome_do_lugar=dados["nome_do_lugar"],
                    endereco_completo=dados["endereco_completo"],
                    cidade=dados["cidade"],
                    pais=dados["pais"],
                    sigla_do_pais=dados["sigla_do_pais"],
                    latitude=Decimal(dados["latitude"]),
                    longitude=Decimal(dados["longitude"]),
                    tipo_busca="busca_de_texto_no_google",
                )
                sessao.add(lugar)
                await sessao.flush()
            resultado = await sessao.execute(
                update(Parada).where(Parada.id == id_da_parada, Parada.id_lugar.is_(None)).values(id_lugar=lugar.id)
            )
            gravadas += resultado.rowcount or 0
            puladas += 0 if resultado.rowcount else 1
        await sessao.commit()
    except BaseException:
        await sessao.rollback()
        raise
    return gravadas, puladas


async def principal(argumentos: argparse.Namespace) -> int:
    configuracao = Configuracao()
    if argumentos.banco:
        configuracao = configuracao.model_copy(update={"viagen_banco_nome": argumentos.banco})
    registrar_modelos()
    motor = criar_motor(configuracao)
    fabrica = criar_fabrica_de_sessoes(motor)
    try:
        async with fabrica() as sessao:
            if argumentos.executar:
                propostas = json.loads(open(argumentos.propostas, encoding="utf-8").read())
                gravadas, puladas = await gravar(sessao, propostas, argumentos.incluir_rascunho_mais_recente)
                print(f"EXECUTADO em {configuracao.viagen_banco_nome}: {gravadas} parada(s) receberam lugar, {puladas} pulada(s). Nada foi apagado.")
                return 0
            pendentes = await pendentes_do_banco(sessao, argumentos.viagem, argumentos.incluir_rascunho_mais_recente)
            resumo = estimar(pendentes)
            print(f"banco={configuracao.viagen_banco_nome} viagens_com_pendencia={len(pendentes)} paradas_pendentes={int(resumo['paradas'])} ({'proposta atual + rascunho mais recente sem atual' if argumentos.incluir_rascunho_mais_recente else 'só proposta atual'})")
            for viagem, lista in pendentes.items():
                print(f"  viagem {viagem}: {len(lista)} parada(s)")
                for parada in lista:
                    print(f"    - [{parada.tipo_da_parada}] {parada.nome_da_parada} ({parada.cidade}, {parada.pais})")
            print(
                f"estimativa (preço de lista, conferir a tabela atual): ~{resumo['requisicoes_tipico']:.0f} requisições "
                f"(máx. {resumo['requisicoes_maximo']:.0f}) = US$ {resumo['custo_tipico_usd']} (máx. US$ {resumo['custo_maximo_usd']})"
            )
            if argumentos.propor:
                if int(resumo["paradas"]) > argumentos.teto_de_paradas:
                    print(f"RECUSADO: {int(resumo['paradas'])} paradas passam do --teto-de-paradas={argumentos.teto_de_paradas}.")
                    return 2
                orcamento = Orcamento(argumentos.teto_de_custo)
                try:
                    with orcamento.vigiando():
                        propostas = await propor(sessao, configuracao, pendentes, argumentos.propostas)
                finally:  # o custo é gravado mesmo que algo falhe no meio (o que foi pago não se perde nem se esconde)
                    with open(argumentos.propostas + ".custo.json", "w", encoding="utf-8") as saida:
                        json.dump(orcamento.resumo(), saida, ensure_ascii=False, indent=1)
                    print(f"CUSTO REAL (lista): {orcamento.resumo()}")
                mostrar(propostas)
                print(f"PROPOSTAS gravadas em {argumentos.propostas}. Nada foi gravado no banco.")
                return 0
            if argumentos.propostas:
                mostrar(json.loads(open(argumentos.propostas, encoding="utf-8").read()))
            print("SIMULAÇÃO: nada foi consultado no Google e nada foi gravado.")
            return 0
    finally:
        await motor.dispose()


def ler_argumentos(argv: list[str] | None = None) -> argparse.Namespace:
    analisador = argparse.ArgumentParser(description="Preenche o lugar das paradas pendentes. Idempotente.")
    modo = analisador.add_mutually_exclusive_group(required=True)
    modo.add_argument("--simular", action="store_true", help="só lê o banco e estima; não chama o Google, não grava")
    modo.add_argument("--propor", action="store_true", help="chama o Google (custo) e escreve as propostas em arquivo; não grava")
    modo.add_argument("--executar", action="store_true", help="grava só as propostas do arquivo (sem Google, custo zero)")
    analisador.add_argument("--banco", help="nome do banco (padrão: o do .env). Ex.: viagen_auditoria")
    analisador.add_argument("--viagem", type=uuid.UUID, help="limita a uma viagem")
    analisador.add_argument("--propostas", help="arquivo JSON das propostas (escrito por --propor, lido por --executar/--simular)")
    analisador.add_argument("--confirmo-custo", action="store_true", help="obrigatório com --propor")
    analisador.add_argument("--teto-de-custo", type=float, default=0.0, help="US$; obrigatório com --propor (para ao atingir)")
    analisador.add_argument("--teto-de-paradas", type=int, default=0, help="obrigatório com --propor")
    analisador.add_argument(
        "--incluir-rascunho-mais-recente", action="store_true",
        help="inclui o rascunho de maior número de cada viagem SEM proposta atual (use o mesmo valor em --propor e --executar)",
    )
    analisador.add_argument("--confirmo-gravacao", action="store_true", help="obrigatório com --executar")
    argumentos = analisador.parse_args(argv)
    if argumentos.propor and (
        not argumentos.confirmo_custo or argumentos.teto_de_paradas <= 0 or argumentos.teto_de_custo <= 0 or not argumentos.propostas
    ):
        analisador.error("--propor exige --propostas ARQUIVO, --confirmo-custo, --teto-de-paradas N e --teto-de-custo USD (> 0)")
    if argumentos.executar and (not argumentos.confirmo_gravacao or not argumentos.propostas):
        analisador.error("--executar exige --propostas ARQUIVO e --confirmo-gravacao")
    return argumentos


if __name__ == "__main__":
    sys.exit(asyncio.run(principal(ler_argumentos())))
