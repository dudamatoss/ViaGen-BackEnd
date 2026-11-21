"""Mede os trajetos consecutivos de um dia. Não muda a ordem das paradas."""

import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.configuracao import Configuracao
from app.erros import AcaoIndisponivel, CalculoDeRotaRecusado, Conflito, RecursoNaoEncontrado
from app.esquemas.deslocamento import (
    CalculoDoDia,
    DisponibilidadeDaProposta,
    DisponibilidadeDoDia,
    PedidoDeTrecho,
    PedidoDoDia,
    TrechoCalculado,
)
from app.mapas.deslocamento import Ponto, TrechoMedido, calcular_no_google
from app.esquemas.parada import TIPOS_SEM_LUGAR
from app.mapas.identificacao import dispensa_lugar, mensagem_de_paradas_sem_lugar
from app.modelos.parada import Parada
from app.modelos.trajeto import Trajeto
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.ponto_destino import PontoDestinoRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.trajeto import TrajetoRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico
from app.servicos.disponibilidade_de_deslocamento import (
    avaliar_dia,
    limpar_falha_de_identificacao,
    mensagem_da_recusa,
    registrar_falha_de_identificacao,
)
from app.servicos.identificacao_de_parada import IdentificacaoDeParada
from app.servicos.locomocao_da_viagem import TRANSPORTE_PADRAO
from app.servicos.trajeto import _saida

_PARADAS_NO_MAXIMO = 27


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
        self._nao_consultadas: set[uuid.UUID] = set()

    async def calcular_trecho(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        pedido: PedidoDeTrecho,
        configuracao: Configuracao,
    ) -> TrechoCalculado:
        await self._dia_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        saida, chegada = await self._seguidas(id_do_dia, pedido.id_saida, pedido.id_chegada)
        transporte = TRANSPORTE_PADRAO
        origem, destino = await self._pontos(id_da_viagem, [saida, chegada], configuracao)
        medidas = await calcular_no_google(
            configuracao,
            origem,
            destino,
            [],
            transporte,
            incluir_linha=True,
        )
        trajeto = await self._gravar_trecho(saida, chegada, medidas[0], transporte)
        await self.concluir()
        return _resposta(transporte, medidas[0], trajeto)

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
        paradas = await self._paradas_do_dia(id_do_dia)
        # Função única de disponibilidade (sem rede): recusa com 422 `acao_indisponivel` ANTES de qualquer
        # chamada ao Google. Parada a identificar (D9) conta como localizável e é identificada abaixo.
        lugares = {lugar.id: lugar for lugar in await self._lugares.buscar_por_ids(_ids_de_lugar(paradas))}
        avaliacao = avaliar_dia(id_do_dia, getattr(dia, "numero_do_dia", 0), paradas, lugares)
        if avaliacao.disponibilidade.codigo_calcular is not None:
            raise _recusa(avaliacao, "calcular")
        transporte = TRANSPORTE_PADRAO
        locais = await self._locais(id_da_viagem, paradas, configuracao)
        _registrar_identificacoes(paradas, locais, self._nao_consultadas)
        cadeias = _cadeias(paradas, locais)
        if not cadeias:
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
        pares: list[tuple[Parada, Parada, TrechoMedido]] = []
        for cadeia in cadeias:
            pontos = [ponto for _parada, ponto in cadeia]
            medidas = await calcular_no_google(
                configuracao,
                pontos[0],
                pontos[-1],
                pontos[1:-1],
                transporte,
                incluir_linha=True,
            )
            if len(medidas) != len(cadeia) - 1:
                raise CalculoDeRotaRecusado("O Google não devolveu um trecho para cada parada seguida.")
            for indice, medida in enumerate(medidas):
                pares.append((cadeia[indice][0], cadeia[indice + 1][0], medida))
        gravados = await self._substituir_dia(paradas, pares, transporte)
        await self.concluir()
        return CalculoDoDia(
            trechos=[
                _resposta(transporte, medida, trajeto)
                for (_saida, _chegada, medida), trajeto in zip(pares, gravados, strict=True)
            ]
        )

    async def disponibilidade_do_dia(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
    ) -> DisponibilidadeDoDia:
        """O que as ações de deslocamento podem fazer no dia. Só leitura do banco: nenhuma chamada ao Google."""

        dia = await self._dia_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        return await self._disponibilidade(id_do_dia, dia)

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
        dias = []
        deslocamento = 0
        limite = DiaRoteiroRepository.LIMITE_MAXIMO
        while True:
            pagina = await self._dias.listar(id_da_proposta, limite=limite, deslocamento=deslocamento)
            dias.extend(pagina)
            if len(pagina) < limite:
                break
            deslocamento += limite
        return DisponibilidadeDaProposta(
            dias=[await self._disponibilidade(dia.id, dia) for dia in dias]
        )

    async def _disponibilidade(self, id_do_dia: uuid.UUID, dia) -> DisponibilidadeDoDia:
        paradas = await self._paradas_do_dia(id_do_dia)
        lugares = {lugar.id: lugar for lugar in await self._lugares.buscar_por_ids(_ids_de_lugar(paradas))}
        return avaliar_dia(id_do_dia, dia.numero_do_dia, paradas, lugares).disponibilidade

    async def _gravar_trecho(
        self,
        saida: Parada,
        chegada: Parada,
        medida: TrechoMedido,
        transporte: str,
    ) -> Trajeto:
        por_saida = await self._trajetos.listar_por_saida(saida.id)
        por_chegada = await self._trajetos.listar_por_chegada(chegada.id)
        linha = por_saida[0] if por_saida else None
        outra = por_chegada[0] if por_chegada else None
        if linha is not None and outra is not None and linha.id != outra.id:
            raise Conflito()
        if linha is None and outra is not None:
            linha = outra
        if linha is None:
            linha = Trajeto(id_saida=saida.id, id_chegada=chegada.id)
            await self._trajetos.adicionar(linha)
        linha.id_saida = saida.id
        linha.id_chegada = chegada.id
        _medir(linha, medida, transporte)
        await self._trajetos.atualizar(linha)
        return linha

    async def _substituir_dia(
        self,
        paradas: list[Parada],
        pares: list[tuple[Parada, Parada, TrechoMedido]],
        transporte: str,
    ) -> list[Trajeto]:
        atuais = await self._trajetos.listar_por_saidas([parada.id for parada in paradas])
        for trajeto in atuais:
            await self._trajetos.excluir(trajeto.id)
        gravados = []
        for saida, chegada, medida in pares:
            linha = Trajeto(id_saida=saida.id, id_chegada=chegada.id)
            _medir(linha, medida, transporte)
            await self._trajetos.adicionar(linha)
            gravados.append(linha)
        return gravados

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

    async def _seguidas(
        self,
        id_do_dia: uuid.UUID,
        id_saida: uuid.UUID,
        id_chegada: uuid.UUID,
    ) -> tuple[Parada, Parada]:
        saida = await self._paradas.buscar_do_dia(id_saida, id_do_dia)
        chegada = await self._paradas.buscar_do_dia(id_chegada, id_do_dia)
        if saida is None or chegada is None:
            raise RecursoNaoEncontrado()
        if chegada.ordem_no_dia != saida.ordem_no_dia + 1:
            raise Conflito()
        return saida, chegada

    async def _paradas_do_dia(self, id_do_dia: uuid.UUID) -> list[Parada]:
        paradas: list[Parada] = []
        deslocamento = 0
        limite = ParadaRepository.LIMITE_MAXIMO
        while True:
            pagina = await self._paradas.listar(id_do_dia, limite=limite, deslocamento=deslocamento)
            paradas.extend(pagina)
            if len(pagina) < limite:
                return paradas
            deslocamento += limite

    def _identificacao(self, configuracao: Configuracao) -> IdentificacaoDeParada:
        return IdentificacaoDeParada(
            self._sessao,
            self._lugares,
            self._paradas,
            self._destinos,
            self._pontos_destino,
            configuracao,
        )

    async def _pontos(self, id_da_viagem: uuid.UUID, paradas: list[Parada], configuracao: Configuracao) -> list[Ponto]:
        return await self._identificacao(configuracao).pontos(id_da_viagem, paradas)

    async def _locais(
        self,
        id_da_viagem: uuid.UUID,
        paradas: list[Parada],
        configuracao: Configuracao,
    ) -> list[Ponto | None]:
        identificacao = self._identificacao(configuracao)
        locais = await identificacao.locais(id_da_viagem, paradas)
        self._nao_consultadas = identificacao.nao_consultadas
        return locais


def _ids_de_lugar(paradas: list[Parada]) -> list[uuid.UUID]:
    return [parada.id_lugar for parada in paradas if parada.id_lugar is not None]


def _recusa(avaliacao, acao: str) -> AcaoIndisponivel:
    disponibilidade = avaliacao.disponibilidade
    codigo = disponibilidade.codigo_calcular if acao == "calcular" else disponibilidade.codigo_propor
    return AcaoIndisponivel(
        mensagem_da_recusa(acao, avaliacao),  # type: ignore[arg-type]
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
) -> list[list[tuple[Parada, Ponto]]]:
    """Sequências em que as duas pontas de cada trecho têm coordenada. Chegada, livre e deslocamento são transparentes."""

    grupos: list[list[tuple[Parada, Ponto]]] = []
    atual: list[tuple[Parada, Ponto]] = []
    for parada, ponto in zip(paradas, pontos, strict=True):
        if ponto is None and parada.tipo_da_parada in TIPOS_SEM_LUGAR:
            continue  # chegada, livre, deslocamento: transparente, não quebra o trecho (M06)
        if ponto is None:
            if len(atual) >= 2:
                grupos.append(atual)
            atual = []
            continue
        atual.append((parada, ponto))
    if len(atual) >= 2:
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
