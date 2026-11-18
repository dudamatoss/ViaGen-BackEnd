"""Geração de um rascunho de roteiro. A espera externa fica fora da sessão."""

import logging
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.configuracao import Configuracao, janela_de_geracao_em_curso
from app.erros import RecursoNaoEncontrado
from app.esquemas.chamada_ia import ChamadaIAResumo
from app.esquemas.geracao import GeracaoSaida
from app.esquemas.geracao_roteiro import DiaGerado, GeracaoDeRoteiroSaida, ParadaGerada
from app.esquemas.proposta import PropostaSaida
from app.ia.cliente import UsoDaGeracao, solicitar_geracao
from app.ia.contexto import ContextoDaViagem, ContextoServico
from app.ia.erros import (
    ChaveDaOpenAIAusente,
    CredenciaisDaOpenAIInvalidas,
    ErroDaOpenAI,
    LimiteDaOpenAIExcedido,
    ModeloDaOpenAIAusente,
    OpenAIIndisponivel,
    PrazoDaOpenAIEsgotado,
    RespostaDaOpenAIIncompleta,
    RespostaDaOpenAIInesperada,
)
from app.ia.prompts.comum import PedidoPreparado
from app.ia.prompts.roteiro import montar_geracao
from app.ia.prompts.saida import RespostaEstruturadaInvalida, SaidaDeGeracao
from app.ia.validacao import (
    CandidatoRejeitado,
    lugar_da_parada,
    permanencia_incoerente,
    validar_candidato,
    viagem_fora_dos_limites,
)
from app.mapas.erros import (
    ChaveDoGoogleMapsAusente,
    CredenciaisDoGoogleMapsRecusadas,
    ErroDoGoogleMaps,
)
from app.modelos.chamada_ia import ChamadaIA
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.geracao import Geracao
from app.modelos.parada import Parada
from app.modelos.proposta import Proposta
from app.repositorios.chamada_ia import ChamadaIARepository
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.geracao import GeracaoRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.ponto_destino import PontoDestinoRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.identificacao_de_parada import IdentificacaoDeParada

_registro = logging.getLogger("viagen.ia")
_ABERTAS = ("pendente", "em_andamento")
_FORNECEDOR = "openai"
_MOTIVO = "gerar_roteiro"
_PAPEIS = {"usuario": "user", "assistente": "assistant"}
_CODIGOS = {
    ChaveDaOpenAIAusente: "chave_ausente",
    ModeloDaOpenAIAusente: "modelo_ausente",
    CredenciaisDaOpenAIInvalidas: "credenciais_recusadas",
    PrazoDaOpenAIEsgotado: "prazo_esgotado",
    LimiteDaOpenAIExcedido: "limite_excedido",
    OpenAIIndisponivel: "provedor_indisponivel",
    RespostaDaOpenAIInesperada: "resposta_inesperada",
    RespostaDaOpenAIIncompleta: "resposta_incompleta",
}


class GeracaoDeRoteiroServico:
    """Pede um candidato e, se a forma e o pedido conferirem, grava um rascunho.

    A fábrica de sessões é a da aplicação. A chamada ao modelo ocorre com a
    sessão fechada. A proposta nova nasce `rascunho` e `atual` falso. A
    proposta vigente não é alterada. O modelo não escolhe lugar fora do
    recorte já autorizado.
    """

    def __init__(
        self,
        fabrica: async_sessionmaker[AsyncSession],
        configuracao: Configuracao,
        solicitar=solicitar_geracao,
    ) -> None:
        self._fabrica = fabrica
        self._configuracao = configuracao
        self._solicitar = solicitar

    async def gerar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        *,
        ao_devolver_a_aberta: Callable[[], None] | None = None,
    ) -> GeracaoDeRoteiroSaida:
        """`ao_devolver_a_aberta` roda quando o pedido só devolve a geração já em curso.

        Nesse caso nada foi chamado nem gravado, então a rota devolve o uso da cota (O6).
        """

        contexto, geracao_id, bloqueio = await self._abrir(id_do_solicitante, id_da_viagem)
        if bloqueio is not None:
            if ao_devolver_a_aberta is not None and bloqueio.geracao.status_geracao in _ABERTAS:
                ao_devolver_a_aberta()
            return bloqueio
        if geracao_id is None or contexto is None:
            raise RecursoNaoEncontrado()
        pedido = montar_geracao(contexto)
        inicio = _agora()
        relogio = time.perf_counter()
        try:
            uso = await self._solicitar(
                self._configuracao,
                instrucoes=pedido.instrucoes,
                entrada=_entrada(pedido),
            )
        except ErroDaOpenAI as erro:
            _registro.warning(
                "chamada de geracao segundos=%.1f",
                time.perf_counter() - relogio,
            )
            return await self._encerrar_provedor(id_da_viagem, geracao_id, erro, inicio)
        except RespostaEstruturadaInvalida:
            return await self._encerrar(
                id_da_viagem,
                geracao_id,
                "bloqueada",
                "resposta_invalida",
                "recusada",
                None,
                "resposta_invalida",
                inicio,
            )
        try:
            validar_candidato(contexto, uso.saida)
        except CandidatoRejeitado as erro:
            _registro.warning(
                "candidato recusado codigo=%s dias=%s paradas=%s ausencias=%s",
                erro.codigo,
                len(uso.saida.candidato.dias),
                sum(len(dia.paradas) for dia in uso.saida.candidato.dias),
                len(uso.saida.informacoes_ausentes),
            )
            return await self._encerrar(
                id_da_viagem,
                geracao_id,
                "bloqueada",
                erro.codigo,
                "recusada",
                uso,
                erro.codigo,
                inicio,
            )
        _registro.info(
            "chamada de geracao segundos=%.1f",
            time.perf_counter() - relogio,
        )
        try:
            return await self._gravar(
                id_do_solicitante,
                id_da_viagem,
                geracao_id,
                contexto,
                uso,
                inicio,
            )
        except RecursoNaoEncontrado:
            await self._encerrar(
                id_da_viagem,
                geracao_id,
                "falhou",
                "viagem_indisponivel",
                "falhou",
                uso,
                "viagem_indisponivel",
                inicio,
            )
            raise
        except (IntegrityError, OperationalError):
            _registro.warning("falha ao gravar o rascunho")
            return await self._encerrar(
                id_da_viagem,
                geracao_id,
                "falhou",
                "falha_de_gravacao",
                "concluida",
                uso,
                None,
                inicio,
            )

    async def _abrir(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> tuple[ContextoDaViagem | None, uuid.UUID | None, GeracaoDeRoteiroSaida | None]:
        async with self._fabrica() as sessao:
            contexto = await ContextoServico(sessao).montar(id_do_solicitante, id_da_viagem)
            agora = _agora()
            if viagem_fora_dos_limites(contexto):
                # Antes de qualquer chamada paga: viagem antiga fora dos limites atuais (AUD-10).
                return None, None, await _bloquear(sessao, id_da_viagem, agora, "viagem_fora_dos_limites")
            if not contexto.destinos:
                return None, None, await _bloquear(sessao, id_da_viagem, agora, "contexto_insuficiente")
            if permanencia_incoerente(contexto):
                return (
                    None,
                    None,
                    await _bloquear(sessao, id_da_viagem, agora, "permanencia_incoerente"),
                )
            viagem = ViagemRepository(sessao)
            if await viagem.bloquear(id_da_viagem) is None:
                raise RecursoNaoEncontrado()
            prazo = timedelta(seconds=janela_de_geracao_em_curso(self._configuracao))
            aberta = await GeracaoRepository(sessao).planejamento_em_curso(
                id_da_viagem,
                desde=agora - prazo,
                agora=agora,
            )
            if aberta is not None:
                await sessao.commit()
                return None, None, _resultado(aberta, None, None, [])
            geracao = _geracao(id_da_viagem, "em_andamento", agora)
            await GeracaoRepository(sessao).adicionar(geracao)
            await sessao.commit()
            return contexto, geracao.id, None

    async def _gravar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        contexto: ContextoDaViagem,
        uso: UsoDaGeracao,
        inicio: datetime,
    ) -> GeracaoDeRoteiroSaida:
        async with self._fabrica() as sessao:
            if not await ViagemRepository(sessao).pertence_ao_usuario(
                id_da_viagem,
                id_do_solicitante,
            ):
                raise RecursoNaoEncontrado()
            geracao = await GeracaoRepository(sessao).buscar_da_viagem(
                id_da_geracao,
                id_da_viagem,
            )
            if geracao is None:
                raise RecursoNaoEncontrado()
            propostas = PropostaRepository(sessao)
            numero = 1 + max(
                (proposta.numero_da_proposta for proposta in await _todas(propostas, id_da_viagem)),
                default=0,
            )
            proposta = Proposta(
                id_da_viagem=id_da_viagem,
                numero_da_proposta=numero,
                status_exibicao="rascunho",
                atual=False,
                data_inicio=contexto.viagem.data_de_inicio,
                quantidade_de_dias=contexto.viagem.quantidade_de_dias,
                data_criacao=_agora(),
            )
            await propostas.adicionar(proposta)
            dias, paradas = await _dias_e_paradas(sessao, proposta, contexto, uso.saida)
            chamada = _chamada(geracao.id, "concluida", None, uso, inicio)
            await ChamadaIARepository(sessao).adicionar(chamada)
            geracao.status_geracao = "concluida"
            geracao.id_proposta_gerada = proposta.id
            geracao.codigo_erro = None
            geracao.data_fim = _agora()
            await GeracaoRepository(sessao).atualizar(geracao)
            await _associar_lugares(sessao, self._configuracao, id_da_viagem, paradas)
            await sessao.commit()
            avisos = list(uso.saida.avisos)
            avisos.extend(aviso.mensagem for aviso in uso.saida.candidato.avisos)
            avisos.extend(uso.saida.informacoes_ausentes)
            return _resultado(
                geracao,
                chamada,
                proposta,
                _dias_saida(dias, paradas),
                uso.saida.texto,
                avisos,
            )

    async def _encerrar_provedor(
        self,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        erro: ErroDaOpenAI,
        inicio: datetime,
    ) -> GeracaoDeRoteiroSaida:
        codigo = _CODIGOS.get(type(erro), "resposta_inesperada")
        resultado = "recusada" if isinstance(
            erro,
            (RespostaDaOpenAIInesperada, RespostaDaOpenAIIncompleta),
        ) else "falhou"
        _registro.warning("chamada de geracao codigo=%s", codigo)
        return await self._encerrar(
            id_da_viagem,
            id_da_geracao,
            "falhou" if resultado == "falhou" else "bloqueada",
            codigo,
            resultado,
            erro,
            codigo,
            inicio,
        )

    async def _encerrar(
        self,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        status: str,
        codigo: str,
        resultado: str,
        origem: UsoDaGeracao | ErroDaOpenAI | None,
        codigo_da_chamada: str | None,
        inicio: datetime,
    ) -> GeracaoDeRoteiroSaida:
        async with self._fabrica() as sessao:
            geracao = await GeracaoRepository(sessao).buscar_da_viagem(
                id_da_geracao,
                id_da_viagem,
            )
            if geracao is None:
                raise RecursoNaoEncontrado()
            geracao.status_geracao = status
            geracao.codigo_erro = codigo
            geracao.id_proposta_gerada = None
            geracao.data_fim = _agora()
            await GeracaoRepository(sessao).atualizar(geracao)
            chamada = _chamada(geracao.id, resultado, codigo_da_chamada, origem, inicio)
            await ChamadaIARepository(sessao).adicionar(chamada)
            await sessao.commit()
            return _resultado(geracao, chamada, None, [])


def _entrada(pedido: PedidoPreparado) -> list[dict[str, str]]:
    return [
        {"role": _PAPEIS[trecho.papel], "content": trecho.texto}
        for trecho in pedido.entrada
    ]


def _geracao(id_da_viagem: uuid.UUID, status: str, agora: datetime) -> Geracao:
    return Geracao(
        id_da_viagem=id_da_viagem,
        origem="planejamento_inicial",
        id_mensagem=None,
        status_geracao=status,
        id_proposta_gerada=None,
        codigo_erro=None,
        data_pedido=agora,
        data_inicio=agora,
        data_fim=None,
    )


def _chamada(
    id_da_geracao: uuid.UUID,
    resultado: str,
    codigo: str | None,
    origem: UsoDaGeracao | ErroDaOpenAI | None,
    inicio: datetime,
) -> ChamadaIA:
    modelo = _modelo(origem)
    enviado, reusado, recebido = _contagens(origem)
    return ChamadaIA(
        id_geracao=id_da_geracao,
        ordem_da_chamada=1,
        fornecedor=_FORNECEDOR,
        modelo=modelo,
        esforco=None,
        modo_de_raciocinio=None,
        motivo=_MOTIVO,
        resultado=resultado,
        texto_enviado_para_ia=enviado,
        texto_reusado=reusado,
        texto_resposta=recebido,
        custo_dolar=None,
        codigo_erro=codigo,
        data_inicio=inicio,
        data_fim=_agora(),
    )


def _modelo(origem: UsoDaGeracao | ErroDaOpenAI | None) -> str:
    if isinstance(origem, UsoDaGeracao) and origem.modelo:
        return origem.modelo
    nome = getattr(origem, "modelo", None)
    if isinstance(nome, str) and nome.strip():
        return nome.strip()
    return "nao_configurado"


def _contagens(
    origem: UsoDaGeracao | ErroDaOpenAI | None,
) -> tuple[int | None, int | None, int | None]:
    if origem is None:
        return None, None, None
    return (
        getattr(origem, "texto_enviado", None),
        getattr(origem, "texto_reusado", None),
        getattr(origem, "texto_resposta", None),
    )


async def _bloquear(sessao, id_da_viagem: uuid.UUID, agora: datetime, codigo: str):
    geracao = _geracao(id_da_viagem, "bloqueada", agora)
    geracao.codigo_erro = codigo
    geracao.data_fim = agora
    await GeracaoRepository(sessao).adicionar(geracao)
    await sessao.commit()
    return _resultado(geracao, None, None, [])


async def _associar_lugares(sessao, configuracao: Configuracao, id_da_viagem: uuid.UUID, paradas: list[Parada]) -> None:
    """Liga lugar identificável na mesma transação da gravação.

    Tolera só falha do Google (o rascunho segue). Erro de banco sobe e desfaz tudo.
    """

    try:
        await IdentificacaoDeParada(
            sessao,
            LugarRepository(sessao),
            ParadaRepository(sessao),
            DestinoRepository(sessao),
            PontoDestinoRepository(sessao),
            configuracao,
        ).associar(id_da_viagem, paradas)
    except ErroDoGoogleMaps as erro:
        # Chave ausente ou recusada é configuração quebrada: nível error, só o tipo.
        nivel = (
            logging.ERROR
            if isinstance(erro, (ChaveDoGoogleMapsAusente, CredenciaisDoGoogleMapsRecusadas))
            else logging.WARNING
        )
        _registro.log(nivel, "associacao de lugar falhou tipo=%s", type(erro).__name__)


async def _dias_e_paradas(
    sessao: AsyncSession,
    proposta: Proposta,
    contexto: ContextoDaViagem,
    saida: SaidaDeGeracao,
) -> tuple[list[DiaRoteiro], list[Parada]]:
    dias: list[DiaRoteiro] = []
    paradas: list[Parada] = []
    dias_repo = DiaRoteiroRepository(sessao)
    paradas_repo = ParadaRepository(sessao)
    for dia in sorted(saida.candidato.dias, key=lambda item: item.numero_do_dia):
        gravado = DiaRoteiro(
            id_proposta=proposta.id,
            numero_do_dia=dia.numero_do_dia,
            data_dia=dia.data_dia,
            titulo_do_dia=dia.titulo_do_dia,
        )
        await dias_repo.adicionar(gravado)
        dias.append(gravado)
        for parada in sorted(dia.paradas, key=lambda item: item.ordem_no_dia):
            atividade = Parada(
                id_do_dia=gravado.id,
                ordem_no_dia=parada.ordem_no_dia,
                id_lugar=lugar_da_parada(contexto, parada),
                nome_da_parada=parada.nome_da_parada,
                cidade=parada.cidade,
                pais=parada.pais,
                hora_de_inicio=parada.hora_de_inicio,
                hora_de_fim=parada.hora_de_fim,
                horario_visita="ainda_nao_verificado",
                comentario=parada.comentario,
            )
            await paradas_repo.adicionar(atividade)
            paradas.append(atividade)
    return dias, paradas


async def _todas(repositorio: PropostaRepository, id_da_viagem: uuid.UUID) -> list[Proposta]:
    acumulado: list[Proposta] = []
    deslocamento = 0
    limite = PropostaRepository.LIMITE_MAXIMO
    while True:
        pagina = await repositorio.listar(
            id_da_viagem,
            limite=limite,
            deslocamento=deslocamento,
        )
        acumulado.extend(pagina)
        if len(pagina) < limite:
            return acumulado
        deslocamento += limite


def _resultado(
    geracao: Geracao,
    chamada: ChamadaIA | None,
    proposta: Proposta | None,
    dias: list[DiaGerado],
    texto: str | None = None,
    avisos: list[str] | None = None,
) -> GeracaoDeRoteiroSaida:
    return GeracaoDeRoteiroSaida(
        geracao=_geracao_saida(geracao),
        chamada=_chamada_saida(chamada) if chamada is not None else None,
        proposta=_proposta_saida(proposta) if proposta is not None else None,
        dias=dias,
        texto=texto,
        avisos=avisos or [],
    )


def _geracao_saida(geracao: Geracao) -> GeracaoSaida:
    return GeracaoSaida(
        id=geracao.id,
        id_da_viagem=geracao.id_da_viagem,
        origem=geracao.origem,
        id_mensagem=geracao.id_mensagem,
        status_geracao=geracao.status_geracao,
        id_proposta_gerada=geracao.id_proposta_gerada,
        codigo_erro=geracao.codigo_erro,
        data_pedido=geracao.data_pedido,
        data_inicio=geracao.data_inicio,
        data_fim=geracao.data_fim,
    )


def _chamada_saida(chamada: ChamadaIA) -> ChamadaIAResumo:
    return ChamadaIAResumo(id=chamada.id, resultado=chamada.resultado, codigo_erro=chamada.codigo_erro)


def _proposta_saida(proposta: Proposta) -> PropostaSaida:
    return PropostaSaida(
        id=proposta.id,
        id_da_viagem=proposta.id_da_viagem,
        numero_da_proposta=proposta.numero_da_proposta,
        status_exibicao=proposta.status_exibicao,
        atual=proposta.atual,
        data_inicio=proposta.data_inicio,
        quantidade_de_dias=proposta.quantidade_de_dias,
        data_criacao=proposta.data_criacao,
    )


def _dias_saida(dias: list[DiaRoteiro], paradas: list[Parada]) -> list[DiaGerado]:
    por_dia: dict[uuid.UUID, list[Parada]] = {dia.id: [] for dia in dias}
    for parada in paradas:
        por_dia.setdefault(parada.id_do_dia, []).append(parada)
    return [
        DiaGerado(
            id=dia.id,
            numero_do_dia=dia.numero_do_dia,
            data_dia=dia.data_dia,
            titulo_do_dia=dia.titulo_do_dia,
            paradas=[
                ParadaGerada(
                    id=parada.id,
                    id_do_dia=parada.id_do_dia,
                    ordem_no_dia=parada.ordem_no_dia,
                    id_lugar=parada.id_lugar,
                    nome_da_parada=parada.nome_da_parada,
                    cidade=parada.cidade,
                    pais=parada.pais,
                    hora_de_inicio=parada.hora_de_inicio,
                    hora_de_fim=parada.hora_de_fim,
                    horario_visita=parada.horario_visita,
                    comentario=parada.comentario,
                )
                for parada in por_dia.get(dia.id, [])
            ],
        )
        for dia in dias
    ]


def _agora() -> datetime:
    return datetime.now(timezone.utc)
