"""Propõe a ordem de um dia. Não grava parada, trajeto nem confirmação."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.configuracao import Configuracao
from app.erros import AcaoIndisponivel, CalculoDeRotaRecusado, RecursoNaoEncontrado
from app.esquemas.deslocamento import PedidoDoDia
from app.esquemas.otimizacao import ParadaNaOrdem, PropostaDeOrdem
from app.mapas.deslocamento import Ponto
from app.mapas.matriz import calcular_matriz_no_google
from app.esquemas.parada import TIPOS_SEM_LUGAR
from app.mapas.identificacao import dispensa_lugar, mensagem_de_paradas_sem_lugar
from app.mapas.ordem import Atividade, OrdemEscolhida, escolher_ordem, horarios_se_cruzam
from app.modelos.parada import Parada
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.ponto_destino import PontoDestinoRepository
from app.repositorios.preferencia import PreferenciaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico
from app.servicos.disponibilidade_de_deslocamento import (
    PONTOS_NO_MAXIMO_DE_UM_SEGMENTO,
    avaliar_dia,
    estado_com_ponto,
    limpar_falha_de_identificacao,
    mensagem_da_recusa,
    registrar_falha_de_identificacao,
    segmentos,
)
from app.servicos.identificacao_de_parada import IdentificacaoDeParada
from app.servicos.locomocao_da_viagem import TRANSPORTE_PADRAO


class OtimizacaoServico(Servico):
    """Lê um dia e devolve a comparação. A ordem e os trajetos não são gravados.

    A identificação de um lugar pode gravar coordenada e o vínculo da parada.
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
        self._preferencias = self.na_sessao(PreferenciaRepository)
        self._nao_consultadas: set[uuid.UUID] = set()

    async def propor(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        pedido: PedidoDoDia,
        configuracao: Configuracao,
    ) -> PropostaDeOrdem:
        dia = await self._dia_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        preferencia = await self._preferencias.buscar_por_usuario(id_do_solicitante)
        paradas = await self._paradas_do_dia(id_do_dia)
        if len(paradas) < 2:
            return _resposta_curta(paradas)
        # Função única de disponibilidade (sem rede), a mesma do GET: recusa antes de qualquer chamada ao
        # Google. Parada a identificar (D9) conta como localizável e é identificada logo abaixo.
        lugares = {
            lugar.id: lugar
            for lugar in await self._lugares.buscar_por_ids(
                [parada.id_lugar for parada in paradas if parada.id_lugar is not None]
            )
        }
        avaliacao = avaliar_dia(id_do_dia, getattr(dia, "numero_do_dia", 0), paradas, lugares)
        if avaliacao.disponibilidade.codigo_propor is not None:
            raise _recusa(avaliacao)
        transporte = TRANSPORTE_PADRAO
        locais = await self._locais(id_da_viagem, paradas, configuracao)
        estados = [estado_com_ponto(p, ponto is not None) for p, ponto in zip(paradas, locais, strict=True)]
        _registrar_falhas(paradas, estados, self._nao_consultadas)
        blocos = segmentos(estados)  # type: ignore[arg-type]
        if not blocos or any(len(bloco) > PONTOS_NO_MAXIMO_DE_UM_SEGMENTO for bloco in blocos):
            faltantes = [p.nome_da_parada for p, ponto in zip(paradas, locais, strict=True) if ponto is None and not dispensa_lugar(p.tipo_da_parada, p.nome_da_parada)]
            raise AcaoIndisponivel(
                mensagem_de_paradas_sem_lugar(faltantes),
                "sem_segmento_localizavel",
                [
                    {"id": p.id, "nome": p.nome_da_parada, "ordem_no_dia": p.ordem_no_dia, "motivo": "sem_local_confirmado"}
                    for p, ponto in zip(paradas, locais, strict=True)
                    if ponto is None and not dispensa_lugar(p.tipo_da_parada, p.nome_da_parada)
                ],
            )
        atividades = [_atividade(parada) for parada in paradas]
        if horarios_se_cruzam(atividades):
            raise CalculoDeRotaRecusado("Os horários definidos não cabem numa sequência.")
        # Segmento = bloco de paradas consecutivas com local; as demais (sem local ou sem estabelecimento)
        # são âncoras: ficam na posição. Um dia todo localizado é um único segmento (como antes).
        indices = list(range(len(paradas)))
        distancia_atual = distancia_sugerida = tempo_atual = tempo_sugerido = 0
        todas_adequadas = True
        justificativas: list[str] = []
        for bloco in blocos:
            matriz = await calcular_matriz_no_google(
                configuracao,
                [locais[i] for i in bloco],  # type: ignore[misc]
                transporte,
            )
            escolha = escolher_ordem([atividades[i] for i in bloco], matriz, preferencia)
            novos = {posicao: bloco[escolhido] for posicao, escolhido in zip(bloco, escolha.indices, strict=True)}
            if not _horarios_fixos_respeitados(paradas, {**dict(enumerate(indices)), **novos}):
                # Uma parada sem estabelecimento com horário (chegada, livre) ficaria fora de ordem: mantém o bloco.
                justificativas.append("Os horários fixos das paradas sem local impedem reordenar este bloco; ele fica como está.")
                todas_adequadas = False
                continue
            for posicao, destino in novos.items():
                indices[posicao] = destino
            distancia_atual += escolha.distancia_atual
            distancia_sugerida += escolha.distancia_sugerida
            tempo_atual += escolha.tempo_atual
            tempo_sugerido += escolha.tempo_sugerido
            todas_adequadas = todas_adequadas and escolha.adequada
            justificativas.append(escolha.justificativa)
        fixas = [paradas[i] for i in range(len(paradas)) if not any(i in bloco for bloco in blocos)]
        # M4: `parcial` como no GET: só quando falta o local de parada que exige estabelecimento (as transparentes e
        # as genéricas antigas ficam fixas sem tornar a resposta "parcial").
        parcial = any(e == "sem_local" for e in estados)
        return _resposta_por_segmentos(
            paradas, indices, fixas, parcial, todas_adequadas, justificativas,
            (distancia_atual, distancia_sugerida, tempo_atual, tempo_sugerido),
        )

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
        paradas: list[Parada] = []
        deslocamento = 0
        limite = ParadaRepository.LIMITE_MAXIMO
        while True:
            pagina = await self._paradas.listar(id_do_dia, limite=limite, deslocamento=deslocamento)
            paradas.extend(pagina)
            if len(pagina) < limite:
                paradas.sort(key=lambda parada: (parada.ordem_no_dia, str(parada.id)))
                return paradas
            deslocamento += limite

    async def _locais(
        self,
        id_da_viagem: uuid.UUID,
        paradas: list[Parada],
        configuracao: Configuracao,
    ) -> list[Ponto | None]:
        """Um ponto por parada, ou nulo. Identifica no Google as que nunca tiveram identificação tentada (D9)."""

        identificacao = IdentificacaoDeParada(
            self._sessao,
            self._lugares,
            self._paradas,
            self._destinos,
            self._pontos_destino,
            configuracao,
        )
        locais = await identificacao.locais(id_da_viagem, paradas)
        self._nao_consultadas = identificacao.nao_consultadas
        return locais

    async def _pontos(
        self,
        id_da_viagem: uuid.UUID,
        paradas: list[Parada],
        configuracao: Configuracao,
    ) -> list[Ponto]:
        return await IdentificacaoDeParada(
            self._sessao,
            self._lugares,
            self._paradas,
            self._destinos,
            self._pontos_destino,
            configuracao,
        ).pontos(id_da_viagem, paradas)


def _atividade(parada: Parada) -> Atividade:
    return Atividade(parada.hora_de_inicio, parada.hora_de_fim)


def _item(parada: Parada) -> ParadaNaOrdem:
    return ParadaNaOrdem(
        id=parada.id,
        ordem_no_dia=parada.ordem_no_dia,
        nome_da_parada=parada.nome_da_parada,
    )


def _resposta_curta(paradas: list[Parada]) -> PropostaDeOrdem:
    ordem = [_item(parada) for parada in paradas]
    return PropostaDeOrdem(
        adequada=True,
        ordem_atual=ordem,
        ordem_sugerida=list(ordem),
        justificativa="O dia tem menos de duas paradas. Não há percurso para comparar.",
    )


def _resposta(paradas: list[Parada], escolha: OrdemEscolhida) -> PropostaDeOrdem:
    return PropostaDeOrdem(
        adequada=escolha.adequada,
        ordem_atual=[_item(parada) for parada in paradas],
        ordem_sugerida=[_item(paradas[indice]) for indice in escolha.indices],
        distancia_atual_em_metros=escolha.distancia_atual,
        distancia_sugerida_em_metros=escolha.distancia_sugerida,
        tempo_atual_em_segundos=escolha.tempo_atual,
        tempo_sugerido_em_segundos=escolha.tempo_sugerido,
        diferenca_distancia_em_metros=escolha.distancia_atual - escolha.distancia_sugerida,
        diferenca_tempo_em_segundos=escolha.tempo_atual - escolha.tempo_sugerido,
        justificativa=escolha.justificativa,
    )


def _horarios_fixos_respeitados(paradas: list[Parada], indices: dict[int, int]) -> bool:
    """Na ordem proposta, os inícios marcados continuam em ordem cronológica (inclui as paradas fixas)."""

    inicios = [
        paradas[indices[posicao]].hora_de_inicio
        for posicao in range(len(paradas))
        if paradas[indices[posicao]].hora_de_inicio is not None
    ]
    return all(a <= b for a, b in zip(inicios, inicios[1:]))


def _recusa(avaliacao) -> AcaoIndisponivel:
    disponibilidade = avaliacao.disponibilidade
    return AcaoIndisponivel(
        mensagem_da_recusa("propor", avaliacao),
        disponibilidade.codigo_propor or "acao_indisponivel",
        [item.model_dump(mode="json") for item in disponibilidade.paradas_sem_localizacao],
    )


def _resposta_por_segmentos(
    paradas: list[Parada],
    indices: list[int],
    fixas: list[Parada],
    parcial: bool,
    adequada: bool,
    justificativas: list[str],
    totais: tuple[int, int, int, int],
) -> PropostaDeOrdem:
    distancia_atual, distancia_sugerida, tempo_atual, tempo_sugerido = totais
    justificativa = justificativas[0] if len(justificativas) == 1 else " ".join(dict.fromkeys(justificativas))
    if parcial:
        nomes = ", ".join(parada.nome_da_parada for parada in fixas)
        justificativa = (
            f"{justificativa} A ordem foi comparada só entre as paradas com local confirmado; "
            f"ficam na posição atual: {nomes}."
        )
    return PropostaDeOrdem(
        adequada=adequada,
        ordem_atual=[_item(parada) for parada in paradas],
        ordem_sugerida=[_item(paradas[indice]) for indice in indices],
        distancia_atual_em_metros=distancia_atual,
        distancia_sugerida_em_metros=distancia_sugerida,
        tempo_atual_em_segundos=tempo_atual,
        tempo_sugerido_em_segundos=tempo_sugerido,
        diferenca_distancia_em_metros=distancia_atual - distancia_sugerida,
        diferenca_tempo_em_segundos=tempo_atual - tempo_sugerido,
        justificativa=justificativa,
        parcial=parcial,
        paradas_fixas=[_item(parada) for parada in fixas],
    )


def _registrar_falhas(paradas: list[Parada], estados: list, nao_consultadas: set[uuid.UUID]) -> None:
    """Falha definitiva (resposta válida sem resultado) entra no registro; erro de serviço do Google não (A5)."""

    falharam = [p.id for p, e in zip(paradas, estados, strict=True) if e == "sem_local" and p.id not in nao_consultadas]
    limpar_falha_de_identificacao([p.id for p, e in zip(paradas, estados, strict=True) if e == "localizada"])
    registrar_falha_de_identificacao(falharam)
