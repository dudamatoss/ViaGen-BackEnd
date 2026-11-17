"""Turno do assistente. A espera externa fica fora da sessão e o roteiro não muda.

Uma consulta geográfica pedida na resposta é lida fora do banco e substitui
o texto livre. Lugar, trajeto e ordem não são gravados.
"""

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.assistente import TurnoDoAssistenteSaida
from app.esquemas.chamada_ia import ChamadaIASaida
from app.esquemas.conversa import ConversaSaida
from app.esquemas.geracao import GeracaoSaida
from app.esquemas.mensagem import MensagemSaida
from app.esquemas.alteracao import PlanoDeAlteracao
from app.ia.alteracao import (
    confirmacao_solta,
    planejar_alteracao,
    plano_de_confirmacao_solta,
    plano_de_conversa,
    plano_de_falha_na_leitura,
    plano_de_resposta_invalida,
    plano_sem_proposta,
)
from app.ia.cliente import UsoDaAlteracao, UsoDoAssistente, solicitar_alteracao, solicitar_assistente
from app.ia.consulta import aplicar_consulta
from app.ia.contexto import ContextoServico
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
from app.ia.prompts.alteracao import montar_alteracao
from app.ia.prompts.assistente import montar_assistente
from app.ia.prompts.comum import Fala, PedidoPreparado, texto_de_usuario
from app.ia.prompts.saida import OPERACOES, RespostaEstruturadaInvalida
from app.modelos.chamada_ia import ChamadaIA
from app.modelos.conversa import Conversa
from app.modelos.geracao import Geracao
from app.modelos.mensagem import Mensagem
from app.repositorios.chamada_ia import ChamadaIARepository
from app.repositorios.conversa import ConversaRepository
from app.repositorios.geracao import GeracaoRepository
from app.repositorios.mensagem import MensagemRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.confirmacao_de_alteracao import gravar_plano

_registro = logging.getLogger("viagen.ia")
JANELA_DE_MENSAGENS = 20


@dataclass
class _Leitura:
    """Resultado da interpretação, ainda sem gravação de roteiro."""

    plano: PlanoDeAlteracao
    origem: UsoDaAlteracao | ErroDaOpenAI | None = None
    resultado: str | None = None
    codigo: str | None = None


_FORNECEDOR = "openai"
_MOTIVO = "extrair_dados"
_ORIGEM = "ajuste_do_assistente"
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
_NOMES_INTERNOS = re.compile(
    r"\b(?:" + "|".join([*OPERACOES, "pesquisar_lugares", "medir_deslocamento", "propor_ordem"]) + r")\b"
)
_SEM_TEXTO_SEGURO = "Não consegui montar uma resposta clara para este pedido. Reformule o que deseja alterar."
AVISO_DE_ROTA_NAO_CALCULADA = (
    "A sugestão de rota pedida junto não foi calculada. "
    "Peça a otimização do dia separadamente, depois desta alteração."
)
_travas: dict[uuid.UUID, asyncio.Lock] = {}
_cadastro_de_travas = asyncio.Lock()


class AssistenteServico:
    """Responde um turno da viagem de quem pede.

    A fábrica de sessões é a da aplicação. A mesma viagem passa por uma
    trava neste processo e pela conversa travada no banco, para duas
    mensagens simultâneas não ocuparem a mesma ordem. A fala do usuário é
    gravada antes da consulta. A fala do assistente só entra quando a
    resposta passou na forma. Uma alteração validada grava a confirmação
    pendente. O roteiro só muda quando essa confirmação é aprovada.
    """

    def __init__(
        self,
        fabrica: async_sessionmaker[AsyncSession],
        configuracao: Configuracao,
        solicitar=solicitar_assistente,
        solicitar_alteracao=solicitar_alteracao,
        consultar=aplicar_consulta,
    ) -> None:
        self._fabrica = fabrica
        self._configuracao = configuracao
        self._solicitar = solicitar
        self._solicitar_alteracao = solicitar_alteracao
        self._consultar = consultar

    async def conversar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        texto: str,
    ) -> TurnoDoAssistenteSaida:
        mensagem = texto_de_usuario(texto)
        async with await _trava_da_viagem(id_da_viagem):
            contexto = await self._contexto(id_do_solicitante, id_da_viagem)
            _exigir_configuracao(self._configuracao)
            conversa, historico, geracao, fala_do_usuario = await self._registrar(
                id_do_solicitante,
                id_da_viagem,
                mensagem,
            )
            try:
                pedido = montar_assistente(contexto, mensagem, historico)
                try:
                    uso = await self._solicitar(
                        self._configuracao,
                        instrucoes=pedido.instrucoes,
                        entrada=_entrada(pedido),
                    )
                except ErroDaOpenAI as erro:
                    return await self._encerrar_provedor(id_da_viagem, conversa, geracao, fala_do_usuario, erro)
                except RespostaEstruturadaInvalida:
                    return await self._encerrar(
                        id_da_viagem,
                        conversa,
                        geracao,
                        fala_do_usuario,
                        "bloqueada",
                        "resposta_invalida",
                        "recusada",
                        None,
                        "resposta_invalida",
                    )
                leitura = None
                if uso.saida.intencao == "alteracao":
                    leitura = await self._ler_pedido(contexto, mensagem, historico)
                texto_verificado = None
                rota_suprimida = (
                    leitura is not None and uso.saida.consulta.operacao == "propor_ordem"
                )
                # Pedido de mudança vira plano com confirmação; a sugestão de rota não o substitui.
                if uso.saida.consulta.operacao != "nenhuma" and not rota_suprimida:
                    fato = await self._consultar(self._configuracao, contexto, uso.saida.consulta)
                    texto_verificado = fato.texto
                try:
                    turno = await self._responder(
                        id_do_solicitante,
                        id_da_viagem,
                        conversa,
                        geracao,
                        fala_do_usuario,
                        uso,
                        contexto,
                        leitura,
                        texto_verificado,
                        rota_suprimida,
                    )
                except RecursoNaoEncontrado:
                    await self._encerrar(
                        id_da_viagem,
                        conversa,
                        geracao,
                        fala_do_usuario,
                        "falhou",
                        "viagem_indisponivel",
                        "falhou",
                        uso,
                        "viagem_indisponivel",
                    )
                    raise
                except (IntegrityError, OperationalError):
                    _registro.warning("falha ao gravar a resposta do assistente")
                    turno = await self._encerrar(
                        id_da_viagem,
                        conversa,
                        geracao,
                        fala_do_usuario,
                        "falhou",
                        "falha_de_gravacao",
                        "concluida",
                        uso,
                        None,
                    )
                    if leitura is not None and leitura.resultado is not None:
                        await self._gravar_complemento(id_da_viagem, geracao, leitura)
                    if leitura is None:
                        return turno
                    return turno.model_copy(update={"plano": leitura.plano})
                if leitura is None:
                    return turno.model_copy(update={"plano": plano_de_conversa(uso.saida.intencao)})
                return turno
            except Exception:
                # Nenhuma exceção inesperada deixa a geração em andamento para sempre.
                await self._encerrar_orfa(id_da_viagem, geracao)
                raise

    async def _contexto(self, id_do_solicitante: uuid.UUID, id_da_viagem: uuid.UUID):
        async with self._fabrica() as sessao:
            return await ContextoServico(sessao).montar_para_conversa(
                id_do_solicitante,
                id_da_viagem,
            )

    async def _registrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        texto: str,
    ):
        try:
            return await self._gravar_pedido(id_do_solicitante, id_da_viagem, texto)
        except IntegrityError:
            return await self._gravar_pedido(id_do_solicitante, id_da_viagem, texto)

    async def _gravar_pedido(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        texto: str,
    ):
        async with self._fabrica() as sessao:
            if not await ViagemRepository(sessao).pertence_ao_usuario(
                id_da_viagem,
                id_do_solicitante,
            ):
                raise RecursoNaoEncontrado()
            conversas = ConversaRepository(sessao)
            conversa = await conversas.bloquear_da_viagem(id_da_viagem)
            agora = _agora()
            if conversa is None:
                conversa = Conversa(
                    id_da_viagem=id_da_viagem,
                    data_criacao=agora,
                    data_atualizacao=agora,
                )
                await conversas.adicionar(conversa)
            mensagens = MensagemRepository(sessao)
            anteriores = await mensagens.listar_recentes(
                conversa.id,
                limite=JANELA_DE_MENSAGENS,
            )
            ordem = 1 + await mensagens.maior_ordem(conversa.id)
            fala = Mensagem(
                id_da_conversa=conversa.id,
                ordem_da_mensagem=ordem,
                quem_escreveu="usuario",
                texto_da_mensagem=texto,
                data_envio=agora,
            )
            await mensagens.adicionar(fala)
            geracao = Geracao(
                id_da_viagem=id_da_viagem,
                origem=_ORIGEM,
                id_mensagem=fala.id,
                status_geracao="em_andamento",
                id_proposta_gerada=None,
                codigo_erro=None,
                data_pedido=agora,
                data_inicio=agora,
                data_fim=None,
            )
            await GeracaoRepository(sessao).adicionar(geracao)
            conversa.data_atualizacao = agora
            await conversas.atualizar(conversa)
            await sessao.commit()
            historico = [
                Fala(quem_escreveu=item.quem_escreveu, texto=item.texto_da_mensagem)
                for item in anteriores
            ]
            return conversa, historico, geracao, fala

    async def _ler_pedido(self, contexto, mensagem: str, historico: list[Fala]) -> _Leitura:
        if confirmacao_solta(mensagem):
            return _Leitura(plano=plano_de_confirmacao_solta())
        if contexto.proposta is None:
            return _Leitura(plano=plano_sem_proposta())
        pedido = montar_alteracao(contexto, mensagem, historico)
        try:
            uso = await self._solicitar_alteracao(
                self._configuracao,
                instrucoes=pedido.instrucoes,
                entrada=_entrada(pedido),
            )
        except ErroDaOpenAI as erro:
            codigo = _CODIGOS.get(type(erro), "resposta_inesperada")
            resultado = "recusada" if isinstance(
                erro,
                (RespostaDaOpenAIInesperada, RespostaDaOpenAIIncompleta),
            ) else "falhou"
            _registro.warning("leitura da alteracao codigo=%s", codigo)
            return _Leitura(
                plano=plano_de_falha_na_leitura(codigo),
                origem=erro,
                resultado=resultado,
                codigo=codigo,
            )
        except RespostaEstruturadaInvalida:
            return _Leitura(
                plano=plano_de_resposta_invalida(),
                resultado="recusada",
                codigo="resposta_invalida",
            )
        plano = planejar_alteracao(contexto, uso.saida)
        if plano.situacao == "validada":
            return _Leitura(plano=plano, origem=uso, resultado="concluida")
        return _Leitura(
            plano=plano,
            origem=uso,
            resultado="recusada",
            codigo=plano.codigo or "esclarecimento",
        )

    async def _gravar_complemento(
        self,
        id_da_viagem: uuid.UUID,
        geracao: Geracao,
        leitura: _Leitura,
    ) -> None:
        try:
            async with self._fabrica() as sessao:
                gravada = await GeracaoRepository(sessao).buscar_da_viagem(geracao.id, id_da_viagem)
                if gravada is None or leitura.resultado is None:
                    return
                await ChamadaIARepository(sessao).adicionar(
                    _chamada(gravada.id, leitura.resultado, leitura.codigo, leitura.origem, 2)
                )
                await sessao.commit()
        except (IntegrityError, OperationalError):
            _registro.warning("falha ao gravar a leitura da alteracao")

    async def _responder(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        conversa: Conversa,
        geracao: Geracao,
        fala_do_usuario: Mensagem,
        uso: UsoDoAssistente,
        contexto,
        leitura: _Leitura | None = None,
        texto_verificado: str | None = None,
        rota_suprimida: bool = False,
    ) -> TurnoDoAssistenteSaida:
        async with self._fabrica() as sessao:
            if not await ViagemRepository(sessao).pertence_ao_usuario(
                id_da_viagem,
                id_do_solicitante,
            ):
                raise RecursoNaoEncontrado()
            gravada = await GeracaoRepository(sessao).buscar_da_viagem(geracao.id, id_da_viagem)
            conversa_gravada = await ConversaRepository(sessao).bloquear_da_viagem(id_da_viagem)
            if gravada is None or conversa_gravada is None or conversa_gravada.id != conversa.id:
                raise RecursoNaoEncontrado()
            agora = _agora()
            mensagens = MensagemRepository(sessao)
            texto = texto_verificado if texto_verificado is not None else uso.saida.texto
            if _NOMES_INTERNOS.search(texto):
                # Nome de operação ou de consulta é interno: o texto livre não chega à pessoa.
                texto = ""
            if rota_suprimida:
                # Sem consulta, o texto livre do modelo poderia afirmar rota não verificada.
                texto = AVISO_DE_ROTA_NAO_CALCULADA
                if leitura is not None and leitura.plano.resumo:
                    texto = f"{leitura.plano.resumo}\n\n{texto}"
            elif leitura is not None and leitura.plano.codigo == "horarios_conflitam_com_a_ordem":
                # O texto livre poderia prometer horários que a reordenação não grava.
                texto = leitura.plano.resumo
            elif leitura is not None and leitura.plano.resumo:
                texto = f"{texto}\n\n{leitura.plano.resumo}" if texto else leitura.plano.resumo
            texto = texto.strip() or _SEM_TEXTO_SEGURO
            avisos = list(uso.saida.avisos)
            if texto_verificado is not None:
                avisos.append("A consulta externa não foi gravada no roteiro.")
            resposta = Mensagem(
                id_da_conversa=conversa_gravada.id,
                ordem_da_mensagem=1 + await mensagens.maior_ordem(conversa_gravada.id),
                quem_escreveu="assistente",
                texto_da_mensagem=texto,
                data_envio=agora,
            )
            await mensagens.adicionar(resposta)
            chamada = _chamada(gravada.id, "concluida", None, uso)
            await ChamadaIARepository(sessao).adicionar(chamada)
            if leitura is not None and leitura.resultado is not None:
                await ChamadaIARepository(sessao).adicionar(
                    _chamada(gravada.id, leitura.resultado, leitura.codigo, leitura.origem, 2)
                )
            gravada.status_geracao = "concluida"
            gravada.id_proposta_gerada = None
            gravada.codigo_erro = None
            gravada.data_fim = agora
            await GeracaoRepository(sessao).atualizar(gravada)
            conversa_gravada.data_atualizacao = agora
            await ConversaRepository(sessao).atualizar(conversa_gravada)
            plano = None if leitura is None else leitura.plano
            if plano is not None:
                plano = await gravar_plano(
                    sessao,
                    id_do_solicitante,
                    id_da_viagem,
                    gravada.id,
                    contexto,
                    plano,
                )
            await sessao.commit()
            return _turno(
                conversa_gravada,
                fala_do_usuario,
                resposta,
                gravada,
                chamada,
                list(uso.saida.sugestoes),
                list(uso.saida.informacoes_ausentes),
                avisos,
                plano,
            )

    async def _encerrar_provedor(
        self,
        id_da_viagem: uuid.UUID,
        conversa: Conversa,
        geracao: Geracao,
        fala_do_usuario: Mensagem,
        erro: ErroDaOpenAI,
    ) -> TurnoDoAssistenteSaida:
        codigo = _CODIGOS.get(type(erro), "resposta_inesperada")
        resultado = "recusada" if isinstance(
            erro,
            (RespostaDaOpenAIInesperada, RespostaDaOpenAIIncompleta),
        ) else "falhou"
        _registro.warning("chamada do assistente codigo=%s", codigo)
        return await self._encerrar(
            id_da_viagem,
            conversa,
            geracao,
            fala_do_usuario,
            "bloqueada" if resultado == "recusada" else "falhou",
            codigo,
            resultado,
            erro,
            codigo,
        )

    async def _encerrar_orfa(self, id_da_viagem: uuid.UUID, geracao: Geracao) -> None:
        """Fecha como falhou a geração que ficou aberta por uma exceção inesperada."""

        try:
            async with self._fabrica() as sessao:
                gravada = await GeracaoRepository(sessao).buscar_da_viagem(geracao.id, id_da_viagem)
                if gravada is None or gravada.status_geracao not in ("pendente", "em_andamento"):
                    return
                gravada.status_geracao = "falhou"
                gravada.codigo_erro = "erro_interno"
                gravada.id_proposta_gerada = None
                gravada.data_fim = _agora()
                await GeracaoRepository(sessao).atualizar(gravada)
                await ChamadaIARepository(sessao).adicionar(
                    _chamada(gravada.id, "falhou", "erro_interno", None)
                )
                await sessao.commit()
        except Exception:
            _registro.warning("falha ao encerrar a geracao do assistente")

    async def _encerrar(
        self,
        id_da_viagem: uuid.UUID,
        conversa: Conversa,
        geracao: Geracao,
        fala_do_usuario: Mensagem,
        status: str,
        codigo: str,
        resultado: str,
        origem: UsoDoAssistente | ErroDaOpenAI | None,
        codigo_da_chamada: str | None,
    ) -> TurnoDoAssistenteSaida:
        async with self._fabrica() as sessao:
            gravada = await GeracaoRepository(sessao).buscar_da_viagem(geracao.id, id_da_viagem)
            if gravada is None:
                raise RecursoNaoEncontrado()
            gravada.status_geracao = status
            gravada.codigo_erro = codigo
            gravada.id_proposta_gerada = None
            gravada.data_fim = _agora()
            await GeracaoRepository(sessao).atualizar(gravada)
            chamada = _chamada(gravada.id, resultado, codigo_da_chamada, origem)
            await ChamadaIARepository(sessao).adicionar(chamada)
            await sessao.commit()
            return _turno(conversa, fala_do_usuario, None, gravada, chamada, [], [], [])


async def _trava_da_viagem(id_da_viagem: uuid.UUID) -> asyncio.Lock:
    async with _cadastro_de_travas:
        trava = _travas.get(id_da_viagem)
        if trava is None:
            trava = asyncio.Lock()
            _travas[id_da_viagem] = trava
        return trava


def _exigir_configuracao(configuracao: Configuracao) -> None:
    if not configuracao.openai_api_key:
        raise ChaveDaOpenAIAusente()
    if not configuracao.openai_model:
        raise ModeloDaOpenAIAusente()


def _entrada(pedido: PedidoPreparado) -> list[dict[str, str]]:
    return [
        {"role": _PAPEIS[trecho.papel], "content": trecho.texto}
        for trecho in pedido.entrada
    ]


def _chamada(
    id_da_geracao: uuid.UUID,
    resultado: str,
    codigo: str | None,
    origem: UsoDoAssistente | UsoDaAlteracao | ErroDaOpenAI | None,
    ordem: int = 1,
) -> ChamadaIA:
    agora = _agora()
    return ChamadaIA(
        id_geracao=id_da_geracao,
        ordem_da_chamada=ordem,
        fornecedor=_FORNECEDOR,
        modelo=_modelo(origem),
        esforco=None,
        modo_de_raciocinio=None,
        motivo=_MOTIVO,
        resultado=resultado,
        texto_enviado_para_ia=getattr(origem, "texto_enviado", None),
        texto_reusado=getattr(origem, "texto_reusado", None),
        texto_resposta=getattr(origem, "texto_resposta", None),
        custo_dolar=None,
        codigo_erro=codigo,
        data_inicio=agora,
        data_fim=agora,
    )


def _modelo(origem: UsoDoAssistente | UsoDaAlteracao | ErroDaOpenAI | None) -> str:
    nome = getattr(origem, "modelo", None)
    if isinstance(nome, str) and nome.strip():
        return nome.strip()
    return "nao_configurado"


def _turno(
    conversa: Conversa,
    fala_do_usuario: Mensagem,
    resposta: Mensagem | None,
    geracao: Geracao,
    chamada: ChamadaIA | None,
    sugestoes: list[str],
    ausencias: list[str],
    avisos: list[str],
    plano: PlanoDeAlteracao | None = None,
) -> TurnoDoAssistenteSaida:
    return TurnoDoAssistenteSaida(
        conversa=ConversaSaida(
            id=conversa.id,
            id_da_viagem=conversa.id_da_viagem,
            data_criacao=conversa.data_criacao,
            data_atualizacao=conversa.data_atualizacao,
        ),
        mensagem_do_usuario=_mensagem_saida(fala_do_usuario),
        mensagem_do_assistente=_mensagem_saida(resposta) if resposta is not None else None,
        geracao=GeracaoSaida(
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
        ),
        chamada=None
        if chamada is None
        else ChamadaIASaida(
            id=chamada.id,
            id_geracao=chamada.id_geracao,
            ordem_da_chamada=chamada.ordem_da_chamada,
            fornecedor=chamada.fornecedor,
            modelo=chamada.modelo,
            esforco=chamada.esforco,
            modo_de_raciocinio=chamada.modo_de_raciocinio,
            motivo=chamada.motivo,
            resultado=chamada.resultado,
            texto_enviado_para_ia=chamada.texto_enviado_para_ia,
            texto_reusado=chamada.texto_reusado,
            texto_resposta=chamada.texto_resposta,
            custo_dolar=chamada.custo_dolar,
            codigo_erro=chamada.codigo_erro,
            data_inicio=chamada.data_inicio,
            data_fim=chamada.data_fim,
        ),
        sugestoes=sugestoes,
        informacoes_ausentes=ausencias,
        avisos=avisos,
        plano=plano,
    )


def _mensagem_saida(mensagem: Mensagem) -> MensagemSaida:
    return MensagemSaida(
        id=mensagem.id,
        id_da_conversa=mensagem.id_da_conversa,
        ordem_da_mensagem=mensagem.ordem_da_mensagem,
        quem_escreveu=mensagem.quem_escreveu,
        texto_da_mensagem=mensagem.texto_da_mensagem,
        data_envio=mensagem.data_envio,
    )


def _agora() -> datetime:
    return datetime.now(timezone.utc)
