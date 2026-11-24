"""Contexto de uma viagem para uso futuro da IA. Não chama modelo nem grava."""

import uuid
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from decimal import Decimal

from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import RecursoNaoEncontrado
from app.esquemas.base import EsquemaSaida
from app.modelos.aviso_roteiro import AvisoRoteiro
from app.modelos.destino import Destino
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.ponto_destino import PontoDestino
from app.modelos.preferencia import Preferencia
from app.modelos.proposta import Proposta
from app.modelos.trajeto import Trajeto
from app.modelos.viagem import Viagem
from app.repositorios.aviso_roteiro import AvisoRoteiroRepository
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.ponto_destino import PontoDestinoRepository
from app.repositorios.preferencia import PreferenciaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.trajeto import TrajetoRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico

PREFERENCIAS_AUSENTES = "preferencias_ausentes"
LUGAR_DE_PARTIDA_AUSENTE = "lugar_de_partida_ausente"
DESTINOS_AUSENTES = "destinos_ausentes"
LUGAR_DO_DESTINO_AUSENTE = "lugar_do_destino_ausente"
PROPOSTA_VIGENTE_AUSENTE = "proposta_vigente_ausente"
DIAS_AUSENTES = "dias_ausentes"
PARADAS_AUSENTES = "paradas_ausentes"
LUGAR_DA_PARADA_AUSENTE = "lugar_da_parada_ausente"
HORARIO_INVERTIDO = "horario_invertido"
DESLOCAMENTO_FORA_DAS_PARADAS = "deslocamento_fora_das_paradas"

_STATUS_VIGENTE = frozenset({"aprovado", "aprovado_com_ressalvas"})


class Ausencia(EsquemaSaida):
    """Dado opcional que não está na viagem. Não é erro de autorização."""

    codigo: str
    id_referencia: uuid.UUID | None = None


class PreferenciasDoContexto(EsquemaSaida):
    """Recorte do perfil que muda o roteiro. Sem e-mail, telefone nem senha."""

    estilo_de_viagem: str | None
    tipo_de_acomodacao: str | None
    interesses: str | None
    destinos_que_quer_evitar: str | None


class LugarDoContexto(EsquemaSaida):
    """Lugar já gravado no catálogo. Sem o código do provedor nem a data da consulta."""

    id: uuid.UUID
    nome_do_lugar: str
    endereco_completo: str | None
    cidade: str | None
    pais: str | None
    sigla_do_pais: str | None
    latitude: Decimal | None
    longitude: Decimal | None


class PontoDoContexto(EsquemaSaida):
    """Ponto escolhido no questionário. O Place ID não é UUID de `lugares`."""

    ordem: int
    nome: str
    place_id: str
    texto: str | None = None
    local: str | None = None
    cidade: str | None = None
    pais: str | None = None
    lugar: LugarDoContexto | None = None


class DestinoDoContexto(EsquemaSaida):
    """Destino da viagem, na ordem gravada. País e cidade vêm da linha ou do lugar."""

    id: uuid.UUID
    ordem_do_destino: int
    nome_destino: str
    pais: str | None = None
    sigla_do_pais: str | None = None
    cidade: str | None = None
    place_id_da_cidade: str | None = None
    quantidade_de_dias: int | None = None
    pontos: list[PontoDoContexto] = Field(default_factory=list)
    lugar: LugarDoContexto | None = None


class DeslocamentoDoContexto(EsquemaSaida):
    """Trecho entre duas paradas desta proposta. Sem serviço nem data do cálculo."""

    id: uuid.UUID
    id_chegada: uuid.UUID
    transporte: str | None
    distancia_em_metros: int | None
    tempo_em_segundos: int | None


class ParadaDoContexto(EsquemaSaida):
    """Atividade de um dia. A duração só existe quando os dois horários cabem no dia."""

    id: uuid.UUID
    ordem_no_dia: int
    nome_da_parada: str
    cidade: str
    pais: str
    hora_de_inicio: time | None
    hora_de_fim: time | None
    duracao_em_minutos: int | None
    horario_visita: str
    comentario: str | None
    lugar: LugarDoContexto | None
    deslocamento: DeslocamentoDoContexto | None
    # Tarefa 9: tipo e conteúdo da atividade. Nulos nas paradas anteriores à migration.
    tipo_da_parada: str | None = None
    atividade_principal: str | None = None
    descricao: str | None = None
    destaques: list[str] | None = None
    dicas: list[str] | None = None


class DiaDoContexto(EsquemaSaida):
    """Dia da proposta lida, com as paradas na ordem do dia."""

    id: uuid.UUID
    numero_do_dia: int
    data_dia: date
    titulo_do_dia: str | None
    paradas: list[ParadaDoContexto]


class AvisoDoContexto(EsquemaSaida):
    """Achado já gravado na proposta. Sem o identificador da chamada à IA."""

    id: uuid.UUID
    id_parada: uuid.UUID | None
    conferencia: str
    decisao: str
    problema: str
    mensagem: str


class PropostaDoContexto(EsquemaSaida):
    """Proposta lida para o contexto. O término é a data de início mais a duração, menos um dia."""

    id: uuid.UUID
    numero_da_proposta: int
    status_exibicao: str
    atual: bool
    data_inicio: date
    data_de_termino: date
    quantidade_de_dias: int
    dias: list[DiaDoContexto]
    avisos: list[AvisoDoContexto]


class ViagemDoContexto(EsquemaSaida):
    """Pedido de planejamento. Não há coluna de título nem de data de término."""

    id: uuid.UUID
    local_de_partida: str
    lugar_de_partida: LugarDoContexto | None
    quantidade_de_dias: int
    quantidade_de_viajantes: int
    data_de_inicio: date
    data_de_termino: date
    faixa_de_orcamento: str
    orcamento_por_pessoa: Decimal | None = None
    moeda: str
    atracoes: str | None
    observacoes: str | None
    resumo_do_roteiro: str | None
    # Tarefa 12: aeroportos e horas dos voos (nulos até a pessoa informar). A hora nunca é presumida.
    aeroporto_de_chegada: LugarDoContexto | None = None
    hora_de_chegada: time | None = None
    aeroporto_de_saida: LugarDoContexto | None = None
    hora_de_saida: time | None = None
    antecedencia_da_saida_em_minutos: int | None = None


class ContextoDaViagem(EsquemaSaida):
    """Recorte consolidado. Os grupos vazios ficam nulos ou em lista vazia."""

    preferencias: PreferenciasDoContexto | None
    viagem: ViagemDoContexto
    destinos: list[DestinoDoContexto]
    proposta: PropostaDoContexto | None
    ausencias: list[Ausencia]


@dataclass
class Recorte:
    """Linhas já filtradas pela viagem autorizada. A montagem não consulta de novo."""

    viagem: Viagem
    preferencia: Preferencia | None
    destinos: list[Destino]
    proposta: Proposta | None
    dias: list[DiaRoteiro]
    paradas: list[Parada]
    lugares: list[Lugar]
    trajetos: list[Trajeto]
    avisos: list[AvisoRoteiro]
    pontos: list[PontoDestino] = field(default_factory=list)
    lugares_dos_pontos: list[Lugar] = field(default_factory=list)


def _termino(inicio: date, quantidade_de_dias: int) -> date:
    """Último dia. Estouro de data devolve `date.max`: `viagem_fora_dos_limites` barra antes da IA."""

    try:
        return inicio + timedelta(days=quantidade_de_dias - 1)
    except OverflowError:
        return date.max


def _minutos(inicio: time | None, fim: time | None) -> int | None:
    if inicio is None or fim is None or fim < inicio:
        return None
    return (fim.hour * 60 + fim.minute) - (inicio.hour * 60 + inicio.minute)


def _sigla(valor: str | None) -> str | None:
    if valor is None:
        return None
    texto = valor.strip()
    return texto or None


def _lugar(lugar: Lugar) -> LugarDoContexto:
    return LugarDoContexto(
        id=lugar.id,
        nome_do_lugar=lugar.nome_do_lugar,
        endereco_completo=lugar.endereco_completo,
        cidade=lugar.cidade,
        pais=lugar.pais,
        sigla_do_pais=_sigla(lugar.sigla_do_pais),
        latitude=lugar.latitude,
        longitude=lugar.longitude,
    )


def _vigente(proposta: Proposta | None, id_da_viagem: uuid.UUID) -> Proposta | None:
    if proposta is None or proposta.id_da_viagem != id_da_viagem:
        return None
    if not proposta.atual or proposta.status_exibicao not in _STATUS_VIGENTE:
        return None
    return proposta


def organizar_contexto(
    recorte: Recorte,
    *,
    incluir_rascunho: bool = False,
) -> ContextoDaViagem:
    """Copia os campos úteis para o contrato. Não devolve modelo do ORM.

    `incluir_rascunho` vale só para a conversa. A geração continua com o
    padrão, que deixa o rascunho de fora.
    """

    viagem = recorte.viagem
    lugares = {lugar.id: _lugar(lugar) for lugar in recorte.lugares}
    ausencias: list[Ausencia] = []
    preferencias = _preferencias(recorte.preferencia, viagem.id_do_usuario, ausencias)
    partida = _lugar_ligado(
        viagem.id_lugar_partida,
        lugares,
        ausencias,
        LUGAR_DE_PARTIDA_AUSENTE,
        None,
    )
    destinos = _destinos(recorte, lugares, ausencias)
    proposta = _proposta(
        recorte,
        lugares,
        ausencias,
        incluir_rascunho=incluir_rascunho,
    )
    return ContextoDaViagem(
        preferencias=preferencias,
        viagem=ViagemDoContexto(
            id=viagem.id,
            local_de_partida=viagem.local_de_partida,
            lugar_de_partida=partida,
            quantidade_de_dias=viagem.quantidade_de_dias,
            quantidade_de_viajantes=viagem.quantidade_de_viajantes,
            data_de_inicio=viagem.data_de_inicio,
            data_de_termino=_termino(viagem.data_de_inicio, viagem.quantidade_de_dias),
            faixa_de_orcamento=viagem.faixa_de_orcamento,
            orcamento_por_pessoa=viagem.orcamento_por_pessoa,
            moeda=viagem.moeda,
            atracoes=viagem.atracoes,
            observacoes=viagem.observacoes,
            resumo_do_roteiro=viagem.resumo_do_roteiro,
            aeroporto_de_chegada=lugares.get(getattr(viagem, "id_lugar_aeroporto_chegada", None)),
            hora_de_chegada=getattr(viagem, "hora_de_chegada", None),
            aeroporto_de_saida=lugares.get(getattr(viagem, "id_lugar_aeroporto_saida", None)),
            hora_de_saida=getattr(viagem, "hora_de_saida", None),
            antecedencia_da_saida_em_minutos=getattr(viagem, "antecedencia_da_saida_em_minutos", None),
        ),
        destinos=destinos,
        proposta=proposta,
        ausencias=ausencias,
    )


def _preferencias(
    preferencia: Preferencia | None,
    id_do_usuario: uuid.UUID,
    ausencias: list[Ausencia],
) -> PreferenciasDoContexto | None:
    if preferencia is None or preferencia.id_do_usuario != id_do_usuario:
        ausencias.append(Ausencia(codigo=PREFERENCIAS_AUSENTES))
        return None
    return PreferenciasDoContexto(
        estilo_de_viagem=preferencia.estilo_de_viagem,
        tipo_de_acomodacao=preferencia.tipo_de_acomodacao,
        interesses=preferencia.interesses,
        destinos_que_quer_evitar=preferencia.destinos_que_quer_evitar,
    )


def _lugar_ligado(
    identificador: uuid.UUID | None,
    lugares: dict[uuid.UUID, LugarDoContexto],
    ausencias: list[Ausencia],
    codigo: str,
    referencia: uuid.UUID | None,
) -> LugarDoContexto | None:
    if identificador is not None and identificador in lugares:
        return lugares[identificador]
    ausencias.append(Ausencia(codigo=codigo, id_referencia=referencia))
    return None


def _destinos(
    recorte: Recorte,
    lugares: dict[uuid.UUID, LugarDoContexto],
    ausencias: list[Ausencia],
) -> list[DestinoDoContexto]:
    proprios = [
        destino for destino in recorte.destinos if destino.id_da_viagem == recorte.viagem.id
    ]
    proprios.sort(key=lambda destino: (destino.ordem_do_destino, destino.id))
    if not proprios:
        ausencias.append(Ausencia(codigo=DESTINOS_AUSENTES))
        return []
    ids = {destino.id for destino in proprios}
    por_destino: dict[uuid.UUID, list[PontoDestino]] = {destino.id: [] for destino in proprios}
    for ponto in recorte.pontos:
        if ponto.id_do_destino in ids:
            por_destino[ponto.id_do_destino].append(ponto)
    por_place = {
        lugar.id_google: _lugar(lugar)
        for lugar in recorte.lugares_dos_pontos
        if lugar.id_google
    }
    saida = []
    for destino in proprios:
        selecionados = sorted(
            por_destino[destino.id],
            key=lambda ponto: (ponto.ordem, ponto.id),
        )
        saida.append(
            DestinoDoContexto(
                id=destino.id,
                ordem_do_destino=destino.ordem_do_destino,
                nome_destino=destino.nome_destino,
                pais=destino.pais,
                sigla_do_pais=_sigla(destino.sigla_do_pais),
                cidade=destino.cidade,
                place_id_da_cidade=destino.id_google_cidade,
                quantidade_de_dias=destino.quantidade_de_dias,
                pontos=[_ponto(ponto, por_place) for ponto in selecionados],
                lugar=_lugar_ligado(
                    destino.id_lugar,
                    lugares,
                    ausencias,
                    LUGAR_DO_DESTINO_AUSENTE,
                    destino.id,
                ),
            )
        )
    return saida


def _ponto(
    ponto: PontoDestino,
    por_place: dict[str, LugarDoContexto],
) -> PontoDoContexto:
    return PontoDoContexto(
        ordem=ponto.ordem,
        nome=ponto.nome,
        place_id=ponto.id_google,
        texto=ponto.texto,
        local=ponto.local,
        cidade=ponto.cidade,
        pais=ponto.pais,
        lugar=por_place.get(ponto.id_google),
    )


def _rascunho(proposta: Proposta | None, id_da_viagem: uuid.UUID) -> Proposta | None:
    if proposta is None or proposta.id_da_viagem != id_da_viagem:
        return None
    if proposta.atual or proposta.status_exibicao != "rascunho":
        return None
    return proposta


def _proposta(
    recorte: Recorte,
    lugares: dict[uuid.UUID, LugarDoContexto],
    ausencias: list[Ausencia],
    *,
    incluir_rascunho: bool = False,
) -> PropostaDoContexto | None:
    proposta = _vigente(recorte.proposta, recorte.viagem.id)
    if proposta is None and incluir_rascunho:
        proposta = _rascunho(recorte.proposta, recorte.viagem.id)
    if proposta is None:
        ausencias.append(Ausencia(codigo=PROPOSTA_VIGENTE_AUSENTE))
        return None
    dias = _dias(recorte, proposta.id, lugares, ausencias)
    return PropostaDoContexto(
        id=proposta.id,
        numero_da_proposta=proposta.numero_da_proposta,
        status_exibicao=proposta.status_exibicao,
        atual=proposta.atual,
        data_inicio=proposta.data_inicio,
        data_de_termino=_termino(proposta.data_inicio, proposta.quantidade_de_dias),
        quantidade_de_dias=proposta.quantidade_de_dias,
        dias=dias,
        avisos=_avisos(recorte.avisos, proposta.id, {parada.id for dia in dias for parada in dia.paradas}),
    )


def _dias(
    recorte: Recorte,
    id_da_proposta: uuid.UUID,
    lugares: dict[uuid.UUID, LugarDoContexto],
    ausencias: list[Ausencia],
) -> list[DiaDoContexto]:
    linhas = [dia for dia in recorte.dias if dia.id_proposta == id_da_proposta]
    linhas.sort(key=lambda dia: (dia.numero_do_dia, dia.id))
    if not linhas:
        ausencias.append(Ausencia(codigo=DIAS_AUSENTES))
        return []
    ids = {dia.id for dia in linhas}
    paradas = [parada for parada in recorte.paradas if parada.id_do_dia in ids]
    por_dia: dict[uuid.UUID, list[Parada]] = {dia.id: [] for dia in linhas}
    for parada in sorted(paradas, key=lambda item: (item.ordem_no_dia, item.id)):
        por_dia[parada.id_do_dia].append(parada)
    chegadas = {parada.id for parada in paradas}
    deslocamentos = _deslocamentos(recorte.trajetos, chegadas, ausencias)
    saida = []
    for dia in linhas:
        atividades = por_dia[dia.id]
        if not atividades:
            ausencias.append(Ausencia(codigo=PARADAS_AUSENTES, id_referencia=dia.id))
        saida.append(
            DiaDoContexto(
                id=dia.id,
                numero_do_dia=dia.numero_do_dia,
                data_dia=dia.data_dia,
                titulo_do_dia=dia.titulo_do_dia,
                paradas=[_parada(parada, lugares, deslocamentos, ausencias) for parada in atividades],
            )
        )
    return saida


def _deslocamentos(
    trajetos: list[Trajeto],
    paradas: set[uuid.UUID],
    ausencias: list[Ausencia],
) -> dict[uuid.UUID, DeslocamentoDoContexto]:
    proprios = [trajeto for trajeto in trajetos if trajeto.id_saida in paradas]
    proprios.sort(key=lambda trajeto: trajeto.id)
    ligados: dict[uuid.UUID, DeslocamentoDoContexto] = {}
    for trajeto in proprios:
        if trajeto.id_chegada not in paradas:
            ausencias.append(
                Ausencia(codigo=DESLOCAMENTO_FORA_DAS_PARADAS, id_referencia=trajeto.id_saida)
            )
            continue
        if trajeto.id_saida in ligados:
            continue
        ligados[trajeto.id_saida] = DeslocamentoDoContexto(
            id=trajeto.id,
            id_chegada=trajeto.id_chegada,
            transporte=trajeto.transporte,
            distancia_em_metros=trajeto.distancia_em_metros,
            tempo_em_segundos=trajeto.tempo_em_segundos,
        )
    return ligados


def _parada(
    parada: Parada,
    lugares: dict[uuid.UUID, LugarDoContexto],
    deslocamentos: dict[uuid.UUID, DeslocamentoDoContexto],
    ausencias: list[Ausencia],
) -> ParadaDoContexto:
    if parada.hora_de_inicio is not None and parada.hora_de_fim is not None:
        if parada.hora_de_fim < parada.hora_de_inicio:
            ausencias.append(Ausencia(codigo=HORARIO_INVERTIDO, id_referencia=parada.id))
    return ParadaDoContexto(
        id=parada.id,
        ordem_no_dia=parada.ordem_no_dia,
        nome_da_parada=parada.nome_da_parada,
        cidade=parada.cidade,
        pais=parada.pais,
        hora_de_inicio=parada.hora_de_inicio,
        hora_de_fim=parada.hora_de_fim,
        duracao_em_minutos=_minutos(parada.hora_de_inicio, parada.hora_de_fim),
        horario_visita=parada.horario_visita,
        comentario=parada.comentario,
        lugar=_lugar_ligado(
            parada.id_lugar,
            lugares,
            ausencias,
            LUGAR_DA_PARADA_AUSENTE,
            parada.id,
        ),
        deslocamento=deslocamentos.get(parada.id),
        tipo_da_parada=parada.tipo_da_parada,
        atividade_principal=parada.atividade_principal,
        descricao=parada.descricao,
        destaques=parada.destaques,
        dicas=parada.dicas,
    )


def _avisos(
    linhas: list[AvisoRoteiro],
    id_da_proposta: uuid.UUID,
    paradas: set[uuid.UUID],
) -> list[AvisoDoContexto]:
    proprios = []
    for aviso in linhas:
        if aviso.id_proposta != id_da_proposta:
            continue
        if aviso.id_parada is not None and aviso.id_parada not in paradas:
            continue
        proprios.append(aviso)
    proprios.sort(key=lambda aviso: (aviso.data_criacao, aviso.id))
    return [
        AvisoDoContexto(
            id=aviso.id,
            id_parada=aviso.id_parada,
            conferencia=aviso.conferencia,
            decisao=aviso.decisao,
            problema=aviso.problema,
            mensagem=aviso.mensagem,
        )
        for aviso in proprios
    ]


class ContextoServico(Servico):
    """Lê a viagem de quem pede e devolve o recorte, sem gravar e sem chamar a OpenAI.

    A sessão chega pronta. A primeira leitura é a posse da viagem. As demais
    usam só os identificadores que saíram dessa viagem. Um UUID de outra
    conta, proposta ou parada não entra como argumento.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._preferencias = self.na_sessao(PreferenciaRepository)
        self._destinos = self.na_sessao(DestinoRepository)
        self._pontos = self.na_sessao(PontoDestinoRepository)
        self._propostas = self.na_sessao(PropostaRepository)
        self._dias = self.na_sessao(DiaRoteiroRepository)
        self._paradas = self.na_sessao(ParadaRepository)
        self._lugares = self.na_sessao(LugarRepository)
        self._trajetos = self.na_sessao(TrajetoRepository)
        self._avisos = self.na_sessao(AvisoRoteiroRepository)

    async def montar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> ContextoDaViagem:
        recorte = await self._carregar(id_do_solicitante, id_da_viagem)
        return organizar_contexto(recorte)

    async def montar_para_conversa(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> ContextoDaViagem:
        """Lê a proposta que a tela mostra: a vigente ou, sem ela, a de maior número."""

        recorte = await self._carregar(id_do_solicitante, id_da_viagem)
        if recorte.proposta is None:
            recorte = await self._anexar_exibida(recorte)
        return organizar_contexto(recorte, incluir_rascunho=True)

    async def _carregar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> Recorte:
        viagem = await self._viagens.buscar_do_usuario(id_da_viagem, id_do_solicitante)
        if viagem is None or viagem.id_do_usuario != id_do_solicitante:
            raise RecursoNaoEncontrado()
        preferencia = await self._preferencias.buscar_por_usuario(id_do_solicitante)
        if preferencia is not None and preferencia.id_do_usuario != id_do_solicitante:
            preferencia = None
        destinos = [
            destino
            for destino in await self._paginar(self._destinos, id_da_viagem)
            if destino.id_da_viagem == id_da_viagem
        ]
        pontos, lugares_dos_pontos = await self._pontos_da_viagem(destinos)
        proposta = _vigente(await self._propostas.buscar_atual(id_da_viagem), id_da_viagem)
        dias: list[DiaRoteiro] = []
        paradas: list[Parada] = []
        avisos: list[AvisoRoteiro] = []
        if proposta is not None:
            dias, paradas, avisos = await self._miolo(proposta.id)
        lugares = await self._lugares.buscar_por_ids(
            _ids_de_lugar(viagem, destinos, paradas)
        )
        ids_das_paradas = {parada.id for parada in paradas}
        trajetos = [
            trajeto
            for trajeto in await self._trajetos.listar_por_saidas(list(ids_das_paradas))
            if trajeto.id_saida in ids_das_paradas
        ]
        return Recorte(
            viagem=viagem,
            preferencia=preferencia,
            destinos=destinos,
            proposta=proposta,
            dias=dias,
            paradas=paradas,
            lugares=lugares,
            trajetos=trajetos,
            avisos=avisos,
            pontos=pontos,
            lugares_dos_pontos=lugares_dos_pontos,
        )

    async def _anexar_exibida(self, recorte: Recorte) -> Recorte:
        proposta = await self._propostas.buscar_exibida(recorte.viagem.id)
        if proposta is None or proposta.id_da_viagem != recorte.viagem.id:
            return recorte
        if _vigente(proposta, recorte.viagem.id) is not None:
            return recorte
        if _rascunho(proposta, recorte.viagem.id) is None:
            return recorte
        dias, paradas, avisos = await self._miolo(proposta.id)
        lugares = await self._lugares.buscar_por_ids(
            _ids_de_lugar(recorte.viagem, recorte.destinos, paradas)
        )
        ids_das_paradas = {parada.id for parada in paradas}
        trajetos = [
            trajeto
            for trajeto in await self._trajetos.listar_por_saidas(list(ids_das_paradas))
            if trajeto.id_saida in ids_das_paradas
        ]
        return Recorte(
            viagem=recorte.viagem,
            preferencia=recorte.preferencia,
            destinos=recorte.destinos,
            proposta=proposta,
            dias=dias,
            paradas=paradas,
            lugares=lugares,
            trajetos=trajetos,
            avisos=avisos,
            pontos=recorte.pontos,
            lugares_dos_pontos=recorte.lugares_dos_pontos,
        )

    async def _pontos_da_viagem(
        self,
        destinos: list[Destino],
    ) -> tuple[list[PontoDestino], list[Lugar]]:
        ids = [destino.id for destino in destinos]
        pontos = [
            ponto
            for ponto in await self._pontos.listar_dos_destinos(ids)
            if ponto.id_do_destino in set(ids)
        ]
        lugares = await self._lugares.buscar_por_ids_google(
            [ponto.id_google for ponto in pontos]
        )
        return pontos, lugares

    async def _miolo(
        self,
        id_da_proposta: uuid.UUID,
    ) -> tuple[list[DiaRoteiro], list[Parada], list[AvisoRoteiro]]:
        dias = [
            dia
            for dia in await self._paginar(self._dias, id_da_proposta)
            if dia.id_proposta == id_da_proposta
        ]
        ids_dos_dias = [dia.id for dia in dias]
        paradas = [
            parada
            for parada in await self._paradas.listar_dos_dias(ids_dos_dias)
            if parada.id_do_dia in set(ids_dos_dias)
        ]
        ids_das_paradas = {parada.id for parada in paradas}
        avisos = [
            aviso
            for aviso in await self._paginar(self._avisos, id_da_proposta)
            if aviso.id_proposta == id_da_proposta
            and (aviso.id_parada is None or aviso.id_parada in ids_das_paradas)
        ]
        return dias, paradas, avisos

    async def _paginar(self, repositorio, identificador: uuid.UUID) -> list:
        limite = repositorio.LIMITE_MAXIMO
        deslocamento = 0
        linhas = []
        while True:
            lote = await repositorio.listar(
                identificador,
                limite=limite,
                deslocamento=deslocamento,
            )
            linhas.extend(lote)
            if len(lote) < limite:
                return linhas
            deslocamento += limite


def _ids_de_lugar(viagem: Viagem, destinos: list[Destino], paradas: list[Parada]) -> list[uuid.UUID]:
    ids = []
    if viagem.id_lugar_partida is not None:
        ids.append(viagem.id_lugar_partida)
    for atributo in ("id_lugar_aeroporto_chegada", "id_lugar_aeroporto_saida"):
        if getattr(viagem, atributo, None) is not None:
            ids.append(getattr(viagem, atributo))
    ids.extend(destino.id_lugar for destino in destinos if destino.id_lugar is not None)
    ids.extend(parada.id_lugar for parada in paradas if parada.id_lugar is not None)
    return ids
