"""Mede os trajetos consecutivos de um dia. Não muda a ordem das paradas."""

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.configuracao import Configuracao
from app.erros import AcaoIndisponivel, CalculoDeRotaRecusado, Conflito, CoordenadasAusentes, ExecucaoRecusada, RecursoNaoEncontrado
from app.esquemas.deslocamento import (
    CalculoDoDia,
    DisponibilidadeDaProposta,
    DisponibilidadeDoDia,
    PedidoDoDia,
    TrechoCalculado,
)
from app.mapas.deslocamento import Ponto, TrechoMedido, calcular_no_google, ponto_de
from app.esquemas.parada import TIPOS_SEM_LUGAR
from app.mapas.identificacao import dispensa_lugar, mensagem_de_paradas_sem_lugar
from app.modelos.parada import Parada
from app.modelos.trajeto import Trajeto
from app.modelos.trecho_da_hospedagem import TrechoDaHospedagem
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.ponto_destino import PontoDestinoRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.trajeto import TrajetoRepository
from app.repositorios.trecho_da_hospedagem import TrechoDaHospedagemRepository
from app.repositorios.viagem import ViagemRepository
from app.repositorios.paginacao import listar_todas
from app.servicos.acesso import bloquear_proposta
from app.servicos.base import Servico
from app.servicos.disponibilidade_de_deslocamento import (
    avaliar_dia,
    aviso_de_horarios_sobrepostos,
    limpar_falha_de_identificacao,
    mensagem_da_recusa,
    registrar_falha_de_identificacao,
)
from app.servicos.identificacao_de_parada import TETO_DA_ASSOCIACAO_EM_SEGUNDOS, IdentificacaoDeParada
from app.servicos.locomocao_da_viagem import TRANSPORTE_PADRAO
from app.servicos.hospedagem_do_dia import (
    DiaDoPlano,
    assinatura_do_trecho,
    chave_do_lugar,
    PlanoDoDia,
    PontoDoPlano,
    ContextoDoPlano,
    construir_contexto,
    ponto_para_esquema,
    trecho_para_esquema,
)
from app.servicos.situacao_do_roteiro import CALCULADO, SEM_DADOS, SituacaoDoTrecho, alvo_do_extra, resumo_do_dia
from app.servicos.trajeto import _saida

# T14-05: a identificação feita no clique tem o mesmo teto de tempo da associação da geração e da confirmação
# (depois dele não há consulta nova ao Google; as paradas restantes ficam sem local e o cálculo segue com o que há).
_TETO_DA_IDENTIFICACAO_EM_SEGUNDOS = TETO_DA_ASSOCIACAO_EM_SEGUNDOS
MENSAGEM_ROTEIRO_MUDOU_NO_CALCULO = "O roteiro deste dia mudou enquanto os deslocamentos eram calculados. Nada foi gravado; calcule de novo."
_INTERMEDIARIOS_NO_MAXIMO = 25  # limite da Routes API por chamada (waypoints intermediários)


class DeslocamentoServico(Servico):
    """Uma chamada ao Google por sequência contínua com coordenada.

    A gravação só acontece depois da resposta válida. Trecho sem as duas
    pontas localizadas não entra no resultado e não recebe medida inventada.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._propostas = self.na_sessao(PropostaRepository)
        self._dias = self.na_sessao(DiaRoteiroRepository)
        self._paradas = self.na_sessao(ParadaRepository)
        self._lugares = self.na_sessao(LugarRepository)
        self._destinos = self.na_sessao(DestinoRepository)
        self._pontos_destino = self.na_sessao(PontoDestinoRepository)
        self._trajetos = self.na_sessao(TrajetoRepository)
        self._trechos_da_hospedagem = self.na_sessao(TrechoDaHospedagemRepository)
        self._nao_consultadas: set[uuid.UUID] = set()

    async def calcular_dia(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        pedido: PedidoDoDia,
        configuracao: Configuracao,
    ) -> CalculoDoDia:
        dia = await self._dia_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        with _calculando(id_do_dia):
            return await self._medir_dia(
                id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia, dia, configuracao
            )

    async def _medir_dia(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        dia,
        configuracao: Configuracao,
    ) -> CalculoDoDia:
        paradas = await self._paradas_do_dia(id_do_dia)
        # Função única de disponibilidade (sem rede): recusa com 422 `acao_indisponivel` ANTES de qualquer
        # chamada ao Google. Parada a identificar (D9) conta como localizável e é identificada abaixo.
        lugares = {lugar.id: lugar for lugar in await self._lugares.buscar_por_ids(_ids_de_lugar(paradas))}
        previa = await self._contexto_do_plano(id_do_solicitante, id_da_viagem, id_da_proposta)
        plano_previo = previa.planos.get(getattr(dia, "numero_do_dia", 0))
        avaliacao = avaliar_dia(
            id_do_dia, getattr(dia, "numero_do_dia", 0), paradas, lugares,
            trechos_extras=len(plano_previo.trechos_extras) if plano_previo else 0,
            so_chegada=_so_chegada(plano_previo),
        )
        if avaliacao.disponibilidade.codigo_calcular is not None:
            raise _recusa(avaliacao, "calcular")
        transporte = TRANSPORTE_PADRAO
        locais = await self._locais(id_da_viagem, paradas, configuracao)
        _registrar_identificacoes(paradas, locais, self._nao_consultadas)
        # Hospedagem do dia e aeroportos entram como origem/destino/waypoints da MESMA chamada de cada cadeia
        # (zero requisições a mais). A identificação acima já pode ter ligado lugares: o plano é montado depois dela.
        contexto = await self._contexto_do_plano(id_do_solicitante, id_da_viagem, id_da_proposta)
        plano = contexto.planos.get(getattr(dia, "numero_do_dia", 0))
        # A assinatura dos trechos usa lugar + coordenada: relê os lugares depois da identificação (pode ter ligado/atualizado algum).
        lugares = {lugar.id: lugar for lugar in await self._lugares.buscar_por_ids(_ids_de_lugar(paradas))}
        solo_chegada = _so_chegada(plano)  # dia 1 só com check-in: mede aeroporto → hotel
        # D10: uma atividade só também mede ida e retorno (a hospedagem ou o aeroporto fecham o trecho).
        cadeias = [
            cadeia for cadeia in _cadeias(paradas, locais, minimo=1)
            if len(cadeia) >= 2 or _extra_da_cadeia(plano, "ida", cadeia[0][0]) or _extra_da_cadeia(plano, "retorno", cadeia[-1][0])
        ]
        if not cadeias and not solo_chegada:
            faltantes = [
                parada.nome_da_parada
                for parada, ponto in zip(paradas, locais, strict=True)
                if ponto is None and not dispensa_lugar(parada.tipo_da_parada, parada.nome_da_parada)
            ]
            raise AcaoIndisponivel(
                mensagem_de_paradas_sem_lugar(faltantes),
                "sem_trecho_localizavel",
                [
                    {"id": parada.id, "nome": parada.nome_da_parada, "ordem_no_dia": parada.ordem_no_dia, "motivo": "sem_local_confirmado"}
                    for parada, ponto in zip(paradas, locais, strict=True)
                    if ponto is None and not dispensa_lugar(parada.tipo_da_parada, parada.nome_da_parada)
                ],
            )
        avisos: list[str] = list(contexto.avisos_do_dia(plano))
        sobrepostos = aviso_de_horarios_sobrepostos(sorted(paradas, key=lambda p: (p.ordem_no_dia, str(p.id))))
        if sobrepostos is not None:
            avisos.append(sobrepostos)  # D20: o cliente substitui os avisos do dia pelos do cálculo; o aviso não pode sumir
        foto = _foto_das_paradas(paradas)  # o que o cálculo vai medir; conferido de novo depois do lock (E5-R3)
        pares: list[tuple[Parada, Parada, TrechoMedido]] = []
        extras: list[tuple[str, PontoDoPlano, uuid.UUID, TrechoMedido]] = []
        for indice, cadeia in enumerate(cadeias):
            pontos = [ponto for _parada, ponto in cadeia]
            ida = _extra_da_cadeia(plano, "ida", cadeia[0][0])
            retorno = _extra_da_cadeia(plano, "retorno", cadeia[-1][0])
            # T17: aeroporto de chegada → hotel (dia 1). Só existe junto da `ida` (hotel → 1ª atividade): o hotel vira
            # waypoint da MESMA chamada, sem requisição a mais.
            chegada = _extra_da_cadeia(plano, "chegada", cadeia[0][0]) if ida else None
            if (ida or retorno) and len(pontos) + bool(chegada) + bool(ida) + bool(retorno) - 2 > _INTERMEDIARIOS_NO_MAXIMO:
                # D8: com hospedagem/aeroporto o teto é de 25 atividades por cadeia. Acima disso o dia é medido como
                # antes (sem os trechos extras) e a pessoa é avisada; nunca recusa o que já era possível.
                avisos.append("O dia tem muitas atividades; o trecho da hospedagem ou do aeroporto não foi medido.")
                chegada = ida = retorno = None
            sequencia = [*([chegada[1]] if chegada else []), *([ida[1]] if ida else []), *pontos, *([retorno[1]] if retorno else [])]
            await self._soltar_a_conexao()
            medidas = await calcular_no_google(
                configuracao,
                sequencia[0],
                sequencia[-1],
                sequencia[1:-1],
                transporte,
                incluir_linha=True,
            )
            if len(medidas) != len(sequencia) - 1:
                raise CalculoDeRotaRecusado("O Google não devolveu um trecho para cada parada seguida.")
            posicao = 0
            if chegada:
                extras.append(("chegada", chegada[0], plano.chegada_hotel.id_da_parada, medidas[0]))
                posicao = 1
            if ida:
                extras.append(("ida", ida[0], cadeia[0][0].id, medidas[posicao]))
                posicao += 1
            for passo in range(len(cadeia) - 1):
                pares.append((cadeia[passo][0], cadeia[passo + 1][0], medidas[posicao + passo]))
            if retorno:
                extras.append(("retorno", retorno[0], cadeia[-1][0].id, medidas[-1]))
        if solo_chegada:
            await self._soltar_a_conexao()
            ponto_de_chegada = _ponto_do_plano(plano.chegada)
            ponto_do_hotel = _ponto_do_plano(plano.chegada_hotel)
            if ponto_de_chegada is not None and ponto_do_hotel is not None:
                (medida_da_chegada,) = await calcular_no_google(
                    configuracao, ponto_de_chegada, ponto_do_hotel, [], transporte, incluir_linha=True
                )
                extras.append(("chegada", plano.chegada, plano.chegada_hotel.id_da_parada, medida_da_chegada))
        if plano is not None and plano.ida is not None and not any(papel == "ida" for papel, *_ in extras) and not any("muitas atividades" in a for a in avisos):
            avisos.append("A primeira atividade do dia não tem local confirmado; o trecho de saída da hospedagem não foi medido.")
        if plano is not None and plano.retorno is not None and not any(papel == "retorno" for papel, *_ in extras) and not any("muitas atividades" in a for a in avisos):
            avisos.append("A última atividade do dia não tem local confirmado; o trecho de retorno não foi medido.")
        await bloquear_proposta(self._propostas, id_da_proposta)  # T14-71: só depois do Google, nunca durante
        # A sessão não expira os objetos no commit (`expire_on_commit=False`): sem isto as releituras abaixo devolveriam do mapa
        # de identidade a viagem (aeroporto), as paradas de OUTROS dias (hotel) e os lugares como estavam antes do Google. Depois
        # do expire_all, `_exigir_roteiro_igual` e a leitura do plano recarregam tudo o que este método usa em seguida.
        self._sessao.expire_all()
        await self._exigir_roteiro_igual(id_do_dia, foto, paradas)  # E5-R3
        # T17: hotel ou aeroporto trocados durante a chamada ao Google não passam despercebidos: o plano depois do lock
        # precisa ter a mesma assinatura do plano medido, senão nada é gravado (409 `roteiro_mudou`).
        depois = (await self._contexto_do_plano(id_do_solicitante, id_da_viagem, id_da_proposta)).planos.get(
            getattr(dia, "numero_do_dia", 0)
        )
        if (depois.assinatura if depois else None) != (plano.assinatura if plano else None):
            raise ExecucaoRecusada(MENSAGEM_ROTEIRO_MUDOU_NO_CALCULO, "roteiro_mudou")
        gravados = await self._substituir_dia(paradas, pares, transporte, lugares)
        trechos_extras = await self._gravar_extras(id_do_dia, extras, transporte, plano)
        await self.concluir()
        return CalculoDoDia(
            trechos=[
                _resposta(transporte, medida, trajeto)
                for (_saida, _chegada, medida), trajeto in zip(pares, gravados, strict=True)
            ],
            origem_do_dia=ponto_para_esquema(plano.origem) if plano else None,
            destino_do_dia=ponto_para_esquema(plano.destino) if plano else None,
            inicio_do_dia_motivo=plano.inicio_motivo if plano else None,
            fim_do_dia_motivo=plano.fim_motivo if plano else None,
            trecho_de_chegada=_extra_para_resposta("chegada", plano, extras, trechos_extras),
            trecho_de_ida=_extra_para_resposta("ida", plano, extras, trechos_extras),
            trecho_de_retorno=_extra_para_resposta("retorno", plano, extras, trechos_extras),
            situacao_dos_deslocamentos=_situacao_do_calculo(plano, extras, avisos),
            assinatura_da_rota=plano.assinatura if plano else None,
            avisos=list(dict.fromkeys(avisos)),
        )

    async def assinaturas_dos_dias(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> dict[uuid.UUID, str | None]:
        """`assinatura_da_rota` de cada dia (na ordem dos dias), pelo que está no banco agora. Só leitura, sem Google.

        A execução do assistente compara a de antes com a de depois (e depois da identificação) para recalcular só os dias
        cujo plano mudou.
        """

        contexto = await self._contexto_do_plano(id_do_solicitante, id_da_viagem, id_da_proposta)
        dias = await listar_todas(self._dias.listar, id_da_proposta, DiaRoteiroRepository.LIMITE_MAXIMO)
        return {
            dia.id: (contexto.planos[dia.numero_do_dia].assinatura if dia.numero_do_dia in contexto.planos else None)
            for dia in sorted(dias, key=lambda item: item.numero_do_dia)
        }

    async def disponibilidade_do_dia(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
    ) -> DisponibilidadeDoDia:
        """O que as ações de deslocamento podem fazer no dia. Só leitura do banco: nenhuma chamada ao Google."""

        dia = await self._dia_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        contexto = await self._contexto_do_plano(id_do_solicitante, id_da_viagem, id_da_proposta)
        return await self._disponibilidade(id_do_dia, dia, contexto)

    async def disponibilidade_da_proposta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> DisponibilidadeDaProposta:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            raise RecursoNaoEncontrado()
        if not await self._propostas.pertence_a_viagem(id_da_proposta, id_da_viagem):
            raise RecursoNaoEncontrado()
        dias = await listar_todas(self._dias.listar, id_da_proposta, DiaRoteiroRepository.LIMITE_MAXIMO)
        contexto = await self._contexto_do_plano(id_do_solicitante, id_da_viagem, id_da_proposta)
        return DisponibilidadeDaProposta(
            dias=[await self._disponibilidade(dia.id, dia, contexto) for dia in dias]
        )

    async def _disponibilidade(
        self, id_do_dia: uuid.UUID, dia, contexto: ContextoDoPlano | None = None
    ) -> DisponibilidadeDoDia:
        paradas = await self._paradas_do_dia(id_do_dia)
        lugares = {lugar.id: lugar for lugar in await self._lugares.buscar_por_ids(_ids_de_lugar(paradas))}
        plano = contexto.planos.get(dia.numero_do_dia) if contexto is not None else None
        disponibilidade = avaliar_dia(
            id_do_dia, dia.numero_do_dia, paradas, lugares, trechos_extras=len(plano.trechos_extras) if plano else 0,
            so_chegada=_so_chegada(plano),
        ).disponibilidade
        if plano is not None and disponibilidade.pode_calcular:
            disponibilidade = disponibilidade.model_copy(update={"trechos_extras_previstos": plano.trechos_extras})
        return disponibilidade

    async def _substituir_dia(
        self,
        paradas: list[Parada],
        pares: list[tuple[Parada, Parada, TrechoMedido]],
        transporte: str,
        lugares: dict | None = None,
    ) -> list[Trajeto]:
        atuais = await self._trajetos.listar_por_saidas([parada.id for parada in paradas])
        for trajeto in atuais:
            await self._trajetos.excluir(trajeto.id)
        gravados = []
        for saida, chegada, medida in pares:
            linha = Trajeto(id_saida=saida.id, id_chegada=chegada.id, assinatura=_assinatura_do_par(saida, chegada, lugares))
            _medir(linha, medida, transporte)
            await self._trajetos.adicionar(linha)
            gravados.append(linha)
        return gravados

    async def _contexto_do_plano(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> ContextoDoPlano:
        """Planos de todos os dias (R2). Só leitura do banco: nenhuma chamada ao Google."""

        viagem = await self._viagens.buscar_do_usuario(id_da_viagem, id_do_solicitante)
        if viagem is None:
            raise RecursoNaoEncontrado()
        # T14-46: defesa em profundidade; os chamadores já conferem, mas um reuso sem a checagem seria um IDOR.
        if not await self._propostas.pertence_a_viagem(id_da_proposta, id_da_viagem):
            raise RecursoNaoEncontrado()
        dias = await listar_todas(self._dias.listar, id_da_proposta, DiaRoteiroRepository.LIMITE_MAXIMO)
        paradas_por_dia = [DiaDoPlano(dia.numero_do_dia, await self._paradas_do_dia(dia.id)) for dia in dias]
        ids = [p.id_lugar for dia in paradas_por_dia for p in dia.paradas if p.id_lugar is not None]
        ids += [i for i in (viagem.id_lugar_aeroporto_chegada, viagem.id_lugar_aeroporto_saida) if i is not None]
        lugares = {lugar.id: lugar for lugar in await self._lugares.buscar_por_ids(ids)}
        destinos = await listar_todas(self._destinos.listar, id_da_viagem, DestinoRepository.LIMITE_MAXIMO)
        return construir_contexto(paradas_por_dia, lugares, viagem, destinos)

    async def _gravar_extras(
        self,
        id_do_dia: uuid.UUID,
        extras: list[tuple[str, PontoDoPlano, uuid.UUID, TrechoMedido]],
        transporte: str,
        plano: PlanoDoDia | None = None,
    ) -> dict[str, TrechoDaHospedagem]:
        """Substitui os trechos extras do dia (apaga o que ficou antigo, mesmo sem trecho novo)."""

        agora = datetime.now(timezone.utc)
        novos = [
            TrechoDaHospedagem(
                id_do_dia=id_do_dia,
                papel=papel,
                id_parada=id_da_parada,
                id_lugar=ponto.id_lugar,
                tipo_do_ponto=ponto.tipo,
                assinatura=(alvo_do_extra(papel, plano) or (None, None, None))[2] if plano is not None else None,
                transporte=transporte,
                distancia_em_metros=medida.distancia_em_metros,
                tempo_em_segundos=medida.tempo_em_segundos,
                servico="rotas_do_google",
                data_calculo=agora,
            )
            for papel, ponto, id_da_parada, medida in extras
        ]
        await self._trechos_da_hospedagem.substituir_do_dia(id_do_dia, novos)
        return {trecho.papel: trecho for trecho in novos}

    async def _dia_da_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
    ):
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            raise RecursoNaoEncontrado()
        if not await self._propostas.pertence_a_viagem(id_da_proposta, id_da_viagem):
            raise RecursoNaoEncontrado()
        dia = await self._dias.buscar_da_proposta(id_do_dia, id_da_proposta)
        if dia is None:
            raise RecursoNaoEncontrado()
        return dia

    async def _paradas_do_dia(self, id_do_dia: uuid.UUID) -> list[Parada]:
        return await listar_todas(self._paradas.listar, id_do_dia, ParadaRepository.LIMITE_MAXIMO)

    def _identificacao(self, configuracao: Configuracao) -> IdentificacaoDeParada:
        return IdentificacaoDeParada(
            self._sessao,
            self._lugares,
            self._paradas,
            self._destinos,
            self._pontos_destino,
            configuracao,
            sem_transacao_no_google=True,  # T14-06
        )

    async def _exigir_roteiro_igual(self, id_do_dia: uuid.UUID, foto: dict, lidas: list[Parada]) -> None:
        """E5-R3: depois do lock, relê as paradas e compara com o que foi lido antes do Google (id, ordem, lugar).
        Mudou (reordenada, excluída, lugar trocado): 409 `roteiro_mudou`, nada é gravado."""

        for parada in lidas:
            self._sessao.expire(parada)  # a releitura abaixo tem de vir do banco, não do mapa de identidade
        atuais = _foto_das_paradas(await self._paradas_do_dia(id_do_dia))
        if {identificador: atuais.get(identificador) for identificador in foto} != foto or (
            len(foto) > 2 and set(atuais) != set(foto)
        ):
            raise ExecucaoRecusada(MENSAGEM_ROTEIRO_MUDOU_NO_CALCULO, "roteiro_mudou")

    async def _soltar_a_conexao(self) -> None:
        """T14-06: nada de transação aberta durante a espera do Routes. Aqui só há leituras (e a identificação, que já
        confirmou o que gravou); os trajetos são gravados depois, numa transação curta."""

        if self._sessao.in_transaction():
            await self._sessao.commit()

    async def _locais(
        self,
        id_da_viagem: uuid.UUID,
        paradas: list[Parada],
        configuracao: Configuracao,
    ) -> list[Ponto | None]:
        identificacao = self._identificacao(configuracao)
        locais = await identificacao.locais(id_da_viagem, paradas, ate=_prazo_da_identificacao())
        self._nao_consultadas = identificacao.nao_consultadas
        return locais


# T14-73: um cálculo por dia por vez (premissa de um processo, como o limitador). Um segundo pedido para o mesmo
# dia enquanto o primeiro mede responde 409 na hora, sem gastar chamadas ao Google; antes ele chegava até o fim,
# gastava as chamadas e caía na unicidade do banco (também 409, mas depois do custo).
_DIAS_EM_CALCULO: set[uuid.UUID] = set()


@contextmanager
def _calculando(id_do_dia: uuid.UUID) -> Iterator[None]:
    if id_do_dia in _DIAS_EM_CALCULO:
        raise Conflito()
    _DIAS_EM_CALCULO.add(id_do_dia)
    try:
        yield
    finally:
        _DIAS_EM_CALCULO.discard(id_do_dia)


def _foto_das_paradas(paradas: list[Parada]) -> dict[uuid.UUID, tuple[int, uuid.UUID | None]]:
    return {parada.id: (parada.ordem_no_dia, parada.id_lugar) for parada in paradas}


def _prazo_da_identificacao() -> float:
    return time.monotonic() + _TETO_DA_IDENTIFICACAO_EM_SEGUNDOS


def _extra_da_cadeia(plano: PlanoDoDia | None, papel: str, parada: Parada) -> tuple[PontoDoPlano, Ponto] | None:
    """Ponto de fora (hospedagem ou aeroporto) do trecho extra, se ele liga a ponta certa da cadeia."""

    if plano is None:
        return None
    if papel in ("ida", "chegada"):
        ponto, alvo = (plano.ida if papel == "ida" else plano.chegada), plano.primeira
    else:
        ponto, alvo = plano.retorno, plano.ultima
    if ponto is None or alvo is None or alvo.id != parada.id:
        return None
    try:
        return ponto, ponto_de(ponto.latitude, ponto.longitude)
    except CoordenadasAusentes:
        return None


def _extra_para_resposta(papel, plano, extras, gravados):
    medido = next((item for item in extras if item[0] == papel), None)
    if medido is None or plano is None:
        return None
    _papel, _ponto, _id_da_parada, medida = medido
    linha = gravados.get(papel)
    return trecho_para_esquema(
        papel,
        plano,
        transporte=linha.transporte if linha else None,
        distancia_em_metros=medida.distancia_em_metros,
        tempo_em_segundos=medida.tempo_em_segundos,
        calculado_em=linha.data_calculo if linha else None,
        polilinha=medida.polilinha,
    )


def _ids_de_lugar(paradas: list[Parada]) -> list[uuid.UUID]:
    return [parada.id_lugar for parada in paradas if parada.id_lugar is not None]


def _recusa(avaliacao, acao: str = "calcular") -> AcaoIndisponivel:
    disponibilidade = avaliacao.disponibilidade
    codigo = disponibilidade.codigo_calcular
    return AcaoIndisponivel(
        mensagem_da_recusa(avaliacao),
        codigo or "acao_indisponivel",
        [item.model_dump(mode="json") for item in disponibilidade.paradas_sem_localizacao],
    )


def _registrar_identificacoes(
    paradas: list[Parada], locais: list[Ponto | None], nao_consultadas: set[uuid.UUID] | None = None
) -> None:
    """A identificação feita no clique alimenta a disponibilidade: o que falhou deixa de ser "a identificar".

    Só falha definitiva conta (A5): parada sem resposta válida do Google (cota, timeout, 5xx, prazo) não entra.
    """

    ignorar = nao_consultadas or set()
    falharam = [
        parada.id
        for parada, ponto in zip(paradas, locais, strict=True)
        if ponto is None and parada.id not in ignorar and not dispensa_lugar(parada.tipo_da_parada, parada.nome_da_parada)
    ]
    deram_certo = [
        parada.id for parada, ponto in zip(paradas, locais, strict=True) if ponto is not None
    ]
    registrar_falha_de_identificacao(falharam)
    limpar_falha_de_identificacao(deram_certo)


def _cadeias(
    paradas: list[Parada],
    pontos: list[Ponto | None],
    minimo: int = 2,
) -> list[list[tuple[Parada, Ponto]]]:
    """Sequências em que as duas pontas de cada trecho têm coordenada. Chegada, livre e deslocamento são transparentes."""

    grupos: list[list[tuple[Parada, Ponto]]] = []
    atual: list[tuple[Parada, Ponto]] = []
    for parada, ponto in zip(paradas, pontos, strict=True):
        if ponto is None and parada.tipo_da_parada in TIPOS_SEM_LUGAR:
            continue  # chegada, livre, deslocamento: transparente, não quebra o trecho (M06)
        if parada.tipo_da_parada == "hospedagem":
            continue  # D2: o hotel são as pontas do dia (trechos ida/retorno), nunca um waypoint intermediário
        if ponto is None:
            if len(atual) >= minimo:
                grupos.append(atual)
            atual = []
            continue
        atual.append((parada, ponto))
    if len(atual) >= minimo:
        grupos.append(atual)
    return grupos


def _medir(linha: Trajeto, medida: TrechoMedido, transporte: str) -> None:
    linha.transporte = transporte
    linha.distancia_em_metros = medida.distancia_em_metros
    linha.tempo_em_segundos = medida.tempo_em_segundos
    linha.servico = "rotas_do_google"
    linha.data_calculo = datetime.now(timezone.utc)


def _resposta(transporte: str, medida: TrechoMedido, trajeto: Trajeto) -> TrechoCalculado:
    return TrechoCalculado(
        transporte=transporte,
        distancia_em_metros=medida.distancia_em_metros,
        tempo_em_segundos=medida.tempo_em_segundos,
        polilinha=medida.polilinha,
        trajeto=_saida(trajeto),
    )


def _situacao_do_calculo(plano: PlanoDoDia | None, extras: list, avisos: list[str]) -> str | None:
    """`calculado` quando todo trecho previsto foi medido; `sem_dados` quando algum não pôde ser (o aviso diz qual)."""

    if plano is None or plano.assinatura is None:
        return None
    medidos = {item[0] for item in extras}
    faltou = [papel for papel in plano.trechos_extras if papel not in medidos]
    return resumo_do_dia([SituacaoDoTrecho(SEM_DADOS if faltou else CALCULADO)])


def _so_chegada(plano: PlanoDoDia | None) -> bool:
    """Dia 1 com aeroporto de chegada e hotel, sem atividade localizada: só há o trecho aeroporto → hotel."""

    return plano is not None and plano.chegada is not None and not plano.sequencia


def _ponto_do_plano(ponto: PontoDoPlano | None) -> Ponto | None:
    if ponto is None:
        return None
    try:
        return ponto_de(ponto.latitude, ponto.longitude)
    except CoordenadasAusentes:
        return None


def _assinatura_do_par(saida: Parada, chegada: Parada, lugares: dict | None) -> str | None:
    """Assinatura do trecho entre duas paradas (lugar + coordenada de cada uma). Sem o lugar, nada a assinar."""

    lugares = lugares or {}
    lugar_saida, lugar_chegada = lugares.get(saida.id_lugar), lugares.get(chegada.id_lugar)
    if lugar_saida is None or lugar_chegada is None:
        return None
    return assinatura_do_trecho(chave_do_lugar(lugar_saida), chave_do_lugar(lugar_chegada))
