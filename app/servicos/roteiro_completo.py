"""Leitura agregada da proposta para o PDF (Tarefa 11, B12). Só lê o banco: sem Google, sem cota, sem gravação.

Uma resposta com viagem, destinos, dias, paradas, o lugar de cada parada (endereço, coordenada, place_id) e o trajeto
gravado que sai dela. A posse é a das demais rotas: viagem ou proposta de outra conta ⇒ 404.
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import RecursoNaoEncontrado
from app.esquemas.hospedagem import (
    DestinoDaHospedagem,
    DestinoSemHospedagem,
    HospedagemDoRoteiro,
    LugarDoRoteiro as _Lugar,
    ParadaDaHospedagem,
    SituacaoDoDeslocamento,
    SituacaoDoTrechoSaida,
)
from app.esquemas.roteiro_completo import (
    DeslocamentoDoRoteiro,
    DestinoDoRoteiro,
    DiaDoRoteiro,
    LugarDoRoteiro,
    ParadaDoRoteiro,
    RoteiroCompleto,
    ViagemDoRoteiro,
)
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.trajeto import TrajetoRepository
from app.repositorios.trecho_da_hospedagem import TrechoDaHospedagemRepository
from app.repositorios.viagem import ViagemRepository
from app.repositorios.paginacao import listar_todas
from app.mapas.identificacao import AMBIGUO, destino_da_parada
from app.servicos.base import Servico
from app.servicos.blocos_de_destino import calcular_blocos, combina
from app.servicos.pendencias import origem_da_parada, situacao_da_proposta
from app.servicos.disponibilidade_de_deslocamento import aviso_de_horarios_sobrepostos, avaliar_dia
from app.servicos.situacao_do_roteiro import (
    SituacaoDoTrecho,
    resumo_do_dia,
    situacao_do_extra,
    situacao_dos_deslocamentos_entre_paradas,
)
from app.servicos.hospedagem_do_dia import (
    DiaDoPlano,
    aeroporto_para_esquema,
    hospedagem_para_esquema,
    origem_efetiva,
    cabe_na_faixa,
    construir_contexto,
    ponto_para_esquema,
    trecho_para_esquema,
)


class RoteiroCompletoServico(Servico):
    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._propostas = self.na_sessao(PropostaRepository)
        self._dias = self.na_sessao(DiaRoteiroRepository)
        self._paradas = self.na_sessao(ParadaRepository)
        self._lugares = self.na_sessao(LugarRepository)
        self._destinos = self.na_sessao(DestinoRepository)
        self._trajetos = self.na_sessao(TrajetoRepository)
        self._trechos = self.na_sessao(TrechoDaHospedagemRepository)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> RoteiroCompleto:
        viagem = await self._viagens.buscar_do_usuario(id_da_viagem, id_do_solicitante)
        if viagem is None:
            raise RecursoNaoEncontrado()
        proposta = await self._propostas.buscar_da_viagem(id_da_proposta, id_da_viagem)
        if proposta is None:
            raise RecursoNaoEncontrado()
        destinos = await self._todos(self._destinos.listar, id_da_viagem, DestinoRepository.LIMITE_MAXIMO)
        dias = await self._todos(self._dias.listar, id_da_proposta, DiaRoteiroRepository.LIMITE_MAXIMO)
        todas = await self._paradas.listar_dos_dias([dia.id for dia in dias])  # uma consulta, em vez de uma por dia
        paradas_por_dia: dict[uuid.UUID, list] = {dia.id: [] for dia in dias}
        for parada in todas:
            paradas_por_dia[parada.id_do_dia].append(parada)
        ids_de_lugar = [p.id_lugar for p in todas if p.id_lugar is not None]
        ids_de_lugar += [i for i in (viagem.id_lugar_aeroporto_chegada, viagem.id_lugar_aeroporto_saida) if i is not None]
        lugares = {lugar.id: lugar for lugar in await self._lugares.buscar_por_ids(ids_de_lugar)}
        # P8: trajeto antigo que sai ou chega numa parada de hospedagem (hotel como waypoint, regra anterior à D2) não é exibido;
        # o dado não é apagado: some no próximo recálculo do dia.
        hoteis = {p.id for p in todas if p.tipo_da_parada == "hospedagem"}
        trajetos = (
            {
                t.id_saida: t
                for t in await self._trajetos.listar_por_saidas([p.id for p in todas])
                if t.id_saida not in hoteis and t.id_chegada not in hoteis
            }
            if todas
            else {}
        )
        chegada = lugares.get(viagem.id_lugar_aeroporto_chegada) if viagem.id_lugar_aeroporto_chegada else None
        saida = lugares.get(viagem.id_lugar_aeroporto_saida) if viagem.id_lugar_aeroporto_saida else None
        dias_do_plano = [DiaDoPlano(d.numero_do_dia, paradas_por_dia[d.id]) for d in dias]
        contexto = construir_contexto(dias_do_plano, lugares, viagem, destinos)
        planos = contexto.planos
        gravados = {
            (t.id_do_dia, t.papel): t for t in await self._trechos.listar_dos_dias([d.id for d in dias])
        }
        aeroporto_chegada = aeroporto_para_esquema(viagem, chegada, saida=False)
        aeroporto_saida = aeroporto_para_esquema(viagem, saida, saida=True)
        viagem_saida = ViagemDoRoteiro.model_validate(viagem, from_attributes=True).model_copy(
            update={"aeroporto_de_chegada": aeroporto_chegada, "aeroporto_de_saida": aeroporto_saida}
        )
        # T18: `completa`, `quantidade_de_pendencias` e `origem`/`obrigatoria` das paradas, derivados do banco (sem Google).
        situacao = await situacao_da_proposta(
            self._sessao,
            id_da_viagem,
            id_da_proposta,
            destinos=destinos,  # BE-9: reaproveita o que já foi lido
            dias=dias,
            paradas=todas,
            lugares=lugares,
        )
        dias_saida = [
            _dia(dia, paradas_por_dia[dia.id], lugares, trajetos, planos[dia.numero_do_dia], gravados, contexto)
            for dia in sorted(dias, key=lambda item: (item.numero_do_dia, str(item.id)))
        ]
        dias_saida = [
            dia.model_copy(
                update={
                    "paradas": [
                        p.model_copy(
                            update={
                                "obrigatoria": p.id in situacao.ids_das_obrigatorias,
                                "origem": origem_da_parada(p.tipo_da_parada, p.id in situacao.ids_das_obrigatorias),
                            }
                        )
                        for p in dia.paradas
                    ]
                }
            )
            for dia in dias_saida
        ]
        return RoteiroCompleto(
            completa=situacao.completa,
            quantidade_de_pendencias=len(situacao.pendencias),
            conflitos=list(situacao.conflitos),
            id_da_viagem=viagem.id,
            id_da_proposta=proposta.id,
            numero_da_proposta=proposta.numero_da_proposta,
            status_exibicao=proposta.status_exibicao,
            atual=proposta.atual,
            data_inicio=proposta.data_inicio,
            quantidade_de_dias=proposta.quantidade_de_dias,
            viagem=viagem_saida,
            destinos=[DestinoDoRoteiro.model_validate(d, from_attributes=True) for d in destinos],
            dias=dias_saida,
            hospedagens=_hospedagens(dias_do_plano, lugares, destinos),
            destinos_sem_hospedagem=[
                DestinoSemHospedagem(
                    ordem_do_destino=bloco.destino.ordem_do_destino,
                    nome_destino=bloco.destino.nome_destino,
                    cidade=bloco.destino.cidade,
                    dias=list(bloco.dias),
                )
                for bloco in contexto.sem_hospedagem
            ],
        )

    @staticmethod
    async def _todos(listar, alvo: uuid.UUID, limite: int) -> list:
        return await listar_todas(listar, alvo, limite)


def _parada(parada, lugar, trajeto, medida=None) -> ParadaDoRoteiro:
    situacao_do_deslocamento = (
        None
        if medida is None
        else SituacaoDoDeslocamento(id_chegada=medida[0], situacao=medida[1].situacao, motivo=medida[1].motivo)
    )
    return ParadaDoRoteiro(
        id=parada.id,
        ordem_no_dia=parada.ordem_no_dia,
        nome_da_parada=parada.nome_da_parada,
        cidade=parada.cidade,
        pais=parada.pais,
        hora_de_inicio=parada.hora_de_inicio,
        hora_de_fim=parada.hora_de_fim,
        horario_visita=parada.horario_visita,
        comentario=parada.comentario,
        tipo_da_parada=parada.tipo_da_parada,
        atividade_principal=parada.atividade_principal,
        descricao=parada.descricao,
        destaques=parada.destaques,
        dicas=parada.dicas,
        origem_da_hospedagem=origem_efetiva(parada) if parada.tipo_da_parada == "hospedagem" else None,
        lugar=None if lugar is None else LugarDoRoteiro.model_validate(lugar, from_attributes=True),
        deslocamento=_deslocamento(trajeto, medida),
        situacao_do_deslocamento=situacao_do_deslocamento,
    )


def _deslocamento(trajeto, medida) -> DeslocamentoDoRoteiro | None:
    """T17: `deslocamento` só existe quando vale para o plano atual (`calculado`), como sempre significou. Os demais
    estados vão no campo paralelo `situacao_do_deslocamento`; o valor antigo nunca é devolvido."""

    if medida is None or trajeto is None:
        return None
    id_chegada, situacao = medida
    if situacao.situacao != "calculado":
        return None
    return DeslocamentoDoRoteiro(
        id_chegada=id_chegada,
        transporte=trajeto.transporte,
        distancia_em_metros=trajeto.distancia_em_metros,
        tempo_em_segundos=trajeto.tempo_em_segundos,
    )


def _avisos_do_dia(contexto, plano, paradas_ordenadas) -> list[str]:
    """Avisos do dia: os da hospedagem/aeroporto e, D20, o aviso neutro de horários sobrepostos (sem botão, sem campo novo).

    Recupera o aviso que existia só com "Propor ordem do dia" (removida na Etapa 3). Não repete nenhum aviso já presente.
    """

    avisos = list(contexto.avisos_do_dia(plano))
    sobrepostos = aviso_de_horarios_sobrepostos(paradas_ordenadas)
    if sobrepostos is not None and sobrepostos not in avisos:
        avisos.append(sobrepostos)
    return avisos


def _dia(dia, paradas, lugares, trajetos, plano, gravados, contexto) -> DiaDoRoteiro:
    ordenadas = sorted(paradas, key=lambda item: (item.ordem_no_dia, str(item.id)))
    medidas = situacao_dos_deslocamentos_entre_paradas(ordenadas, lugares, trajetos)
    situacoes: list[SituacaoDoTrecho] = [situacao for _chegada, situacao in medidas.values()]
    extras = {}
    situacoes_dos_extras: dict[str, SituacaoDoTrechoSaida] = {}
    passa_do_limite = _passa_do_limite(plano)
    pendente_de_calculo = any(item.situacao in ("desatualizado", "sem_dados") for item in situacoes)
    for papel in ("chegada", "ida", "retorno"):
        linha = gravados.get((dia.id, papel))
        situacao = situacao_do_extra(papel, linha, plano)
        if situacao is not None and passa_do_limite and situacao.situacao != "calculado":
            situacao = SituacaoDoTrecho("sem_dados", "limite_de_paradas")  # nunca sai desse estado: não conta como recalculável
        elif situacao is not None and situacao.situacao != "calculado":
            pendente_de_calculo = True
        if situacao is not None:
            situacoes.append(situacao)
            situacoes_dos_extras[papel] = SituacaoDoTrechoSaida(situacao=situacao.situacao, motivo=situacao.motivo)
        extras[papel] = _trecho_gravado(papel, linha, plano, situacao)
    avaliacao = avaliar_dia(
        dia.id, dia.numero_do_dia, paradas, lugares, trechos_extras=len(plano.trechos_extras),
        so_chegada=plano.chegada is not None and not plano.sequencia,
    )
    recalculavel = pendente_de_calculo and avaliacao.disponibilidade.pode_calcular
    return DiaDoRoteiro(
        id=dia.id,
        numero_do_dia=dia.numero_do_dia,
        data_dia=dia.data_dia,
        titulo_do_dia=dia.titulo_do_dia,
        paradas=[
            _parada(p, lugares.get(p.id_lugar) if p.id_lugar else None, trajetos.get(p.id), medidas.get(p.id))
            for p in ordenadas
        ],
        hospedagem_do_dia=hospedagem_para_esquema(plano.hospedagem),
        origem_do_dia=ponto_para_esquema(plano.origem),
        destino_do_dia=ponto_para_esquema(plano.destino),
        inicio_do_dia_motivo=plano.inicio_motivo,
        fim_do_dia_motivo=plano.fim_motivo,
        trecho_de_chegada=extras["chegada"],
        trecho_de_ida=extras["ida"],
        trecho_de_retorno=extras["retorno"],
        situacao_dos_trechos_extras=situacoes_dos_extras,
        recalculavel=recalculavel,
        situacao_dos_deslocamentos=resumo_do_dia(situacoes),
        assinatura_da_rota=plano.assinatura,
        avisos=_avisos_do_dia(contexto, plano, ordenadas),
    )


def _trecho_gravado(papel: str, linha, plano, situacao: SituacaoDoTrecho | None):
    """Trecho extra com a situação. Sem medida válida o valor não sai: o trecho previsto e ausente vem como `sem_dados`."""

    if situacao is None or situacao.situacao != "calculado" or linha is None:
        return None
    return trecho_para_esquema(
        papel,
        plano,
        transporte=linha.transporte,
        distancia_em_metros=linha.distancia_em_metros,
        tempo_em_segundos=linha.tempo_em_segundos,
        calculado_em=linha.data_calculo,
    )


def _passa_do_limite(plano) -> bool:
    """Mesma conta do cálculo (`DeslocamentoServico`): com hotel/aeroporto, no máximo 25 pontos intermediários na chamada."""

    extras = int(plano.chegada is not None and plano.chegada_hotel is not None and plano.ida is not None) + int(plano.ida is not None) + int(plano.retorno is not None)
    return bool(plano.sequencia) and (plano.ida is not None or plano.retorno is not None) and len(plano.sequencia) + extras - 2 > 25


def _hospedagens(dias, lugares, destinos) -> list[HospedagemDoRoteiro]:
    """Um item por hotel em período contíguo (Tarefa 16), inclusive o sem local confirmado (lugar nulo).

    O gerador deveria criar a parada de hotel só no 1º dia de cada cidade, mas roteiros antigos e edições repetem o mesmo
    hotel em vários dias. A identidade é `mesmo_hotel` (mesmo lugar; com um lado sem lugar, nome normalizado e cidade; nunca similaridade):
    ocorrências consecutivas do mesmo hotel viram UM item, com a 1ª parada e os `dias` em que ele vale. O mesmo hotel depois
    de outro diferente é um período novo.

    T20: o período não passa do bloco do destino, e o 1º hotel do bloco vale desde o início dele. D2: o mesmo hotel com parada
    em dois blocos contíguos é um item só, com os dias dos dois.
    """

    ordenados = sorted(dias, key=lambda item: item.numero_do_dia)
    blocos = calcular_blocos(ordenados, destinos, lugares)
    paradas = [
        (blocos.da_hospedagem(parada, dia.numero_do_dia), dia.numero_do_dia, parada.ordem_no_dia, str(parada.id), parada)
        for dia in ordenados
        for parada in dia.paradas
        if parada.tipo_da_parada == "hospedagem"
    ]
    periodos: list[dict[str, Any]] = []
    faixa: list[Any] = []
    for bloco, numero, _ordem, _id, parada in sorted(paradas, key=lambda item: item[:4]):
        if faixa and bloco - periodos[-1]["ultimo_bloco"] in (0, 1) and cabe_na_faixa(faixa, parada, faixa[-1]):
            faixa.append(parada)  # o mesmo hotel repetido em seguida: continua o período
            periodos[-1]["ultimo_bloco"] = bloco
            continue
        faixa = [parada]
        abre_o_bloco = not periodos or periodos[-1]["ultimo_bloco"] != bloco
        periodos.append(
            {
                "parada": parada,
                "numero": numero,
                "inicio": blocos.blocos[bloco].dias[0] if abre_o_bloco else numero,
                "primeiro_bloco": bloco,
                "ultimo_bloco": bloco,
            }
        )
    resultado: list[HospedagemDoRoteiro] = []
    for indice, periodo in enumerate(periodos):
        parada, inicio = periodo["parada"], periodo["inicio"]
        seguinte = periodos[indice + 1] if indice + 1 < len(periodos) else None
        if seguinte is not None and seguinte["primeiro_bloco"] == periodo["ultimo_bloco"]:
            fim = seguinte["inicio"] - 1
        else:
            fim = blocos.blocos[periodo["ultimo_bloco"]].dias[-1]
        numeros = [d.numero_do_dia for d in ordenados if inicio <= d.numero_do_dia <= max(fim, inicio)]
        lugar = lugares.get(parada.id_lugar) if parada.id_lugar else None
        alvo = destino_da_parada(parada, list(destinos)) if destinos else None
        if alvo is None:
            # Cidade vizinha, grafia local ou destino-país: vale o destino do bloco, se a cidade não for de outro destino.
            do_bloco = blocos.blocos[periodo["primeiro_bloco"]].destino
            if do_bloco is not None and not any(combina(parada.cidade, parada.pais, d) for d in destinos):
                alvo = do_bloco
        origem = origem_efetiva(parada)
        resultado.append(
            HospedagemDoRoteiro(
                destino=(
                    None
                    if alvo is None or alvo is AMBIGUO
                    else DestinoDaHospedagem(
                        ordem_do_destino=alvo.ordem_do_destino, nome_destino=alvo.nome_destino, cidade=alvo.cidade
                    )
                ),
                parada=ParadaDaHospedagem(
                    id=parada.id, numero_do_dia=periodo["numero"], ordem_no_dia=parada.ordem_no_dia, nome=parada.nome_da_parada
                ),
                lugar=None if lugar is None else _Lugar.model_validate(lugar, from_attributes=True),
                origem=origem,
                e_sugestao=origem != "informada",
                dias=numeros,
            )
        )
    return resultado
