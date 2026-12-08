"""Turno do assistente. A espera externa fica fora da sessão e o roteiro não muda.

Uma consulta geográfica pedida na resposta é lida fora do banco e substitui
o texto livre. Lugar, trajeto e ordem não são gravados.
"""

import asyncio
import contextvars
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.assistente import (
    LIMITE_DO_TEXTO,
    AcaoEscolherOpcao,
    AcaoIncluirLugar,
    AcaoRegistrada,
    FonteDoTurno,
    TurnoDoAssistenteSaida,
)
from app.esquemas.chamada_ia import ChamadaIAResumo
from app.esquemas.conversa import ConversaSaida
from app.esquemas.geracao import GeracaoSaida
from app.esquemas.mensagem import MensagemSaida
from app.esquemas.alteracao import PlanoDeAlteracao
from app.ia.destino_citado import destino_inviavel_citado, dica_de_destino_inviavel, hospedagem_fora_da_viagem, municipio_vizinho_pedido
from app.ia.voo_citado import dica_de_voo, voo_citado
from app.ia.acao import (
    CODIGO_OPCAO_SEM_VERBO,
    OPCAO_DETALHES,
    OPCAO_INCLUIR,
    TEXTO_DE_CANCELAMENTO,
    AcaoObsoleta,
    AcaoResolvida,
    e_desistencia,
    resolver_acao,
)
from app.ia.composto.hospedagem import escolha_sem_verbo, hotel_escolhido_da_lista, lista_de_hotel_imediata
from app.ia.composto.tipos import plano_de_pergunta
from app.ia.destino_citado import dica_de_municipio_vizinho
from app.ia.alteracao import (
    NOMES_INTERNOS,
    confirmacao_solta,
    pedido_de_alteracao,
    planejar_alteracao,
    plano_de_confirmacao_pendente,
    plano_de_confirmacao_solta,
    plano_de_conversa,
    plano_de_falha_na_leitura,
    plano_de_resposta_invalida,
    plano_sem_proposta,
    saida_de_horario_inequivoco,
)
from app.ia.cliente import (
    UsoDaAlteracao,
    UsoDoAssistente,
    UsoDoTurno,
    solicitar_alteracao as _solicitar_alteracao_padrao,
    solicitar_assistente,
    solicitar_turno,
)
from app.ia.composto.hospedagem import plano_inviavel_por_cidade
from app.ia.ferramentas import ExecutorDeFerramentas, ferramentas_do_turno
from app.ia.prompts.saida import SaidaDoTurno
from app.ia.prompts.turno import montar_turno
from app.ia.turno import RespostaDoTurno
from app.ia.turno import montar_resposta as montar_resposta_do_turno
from app.ia.link_do_mapa import url_do_lugar
from app.esquemas.assistente import LugarRecomendado
from app.ia.ferramentas import preco_legivel
from app.servicos import recomendacoes
from app.servicos.recomendacoes import PedidoPendente
from app.ia.consulta import aplicar_consulta, pesquisar_do_assistente
from app.servicos.contexto_da_viagem import ContextoServico
from app.ia.validacao import viagem_fora_dos_limites
from app.ia.verificacao import (
    AVISO_NOMES_NAO_VERIFICADOS,
    RESPOSTA_SEM_NOMES,
    nomes_nao_verificados,
)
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
from app.ia.prompts.comum import EntradaDePromptInvalida, Fala, PedidoPreparado, texto_de_usuario
from app.ia.prompts.saida import RespostaEstruturadaInvalida
from app.modelos.chamada_ia import ChamadaIA
from app.modelos.conversa import Conversa
from app.modelos.geracao import Geracao
from app.modelos.mensagem import Mensagem
from app.repositorios.chamada_ia import ChamadaIARepository
from app.repositorios.confirmacao import ConfirmacaoRepository
from app.repositorios.conversa import ConversaRepository
from app.repositorios.geracao import GeracaoRepository
from app.repositorios.mensagem import MensagemRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.confirmacao_de_alteracao import gravar_plano, operacao_executavel
from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao

_registro = logging.getLogger("viagen.ia")
JANELA_DE_MENSAGENS = 20


def _normal(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto.casefold())
    return "".join(letra for letra in decomposto if not unicodedata.combining(letra))


# Objeto de um pedido de confirmar: a alteração, não um dado de passeio ("horário de funcionamento").
_OBJETO_DA_CONFIRMACAO = re.compile(
    r"\b(?:alteracao|alteracoes|mudancas?|roteiro|ordem|proposta|plano"
    r"|horarios?(?!\s+de\s+(?:funcionamento|abertura|fechamento|visita)))\b"
)
_OFERTA_DE_APLICAR = re.compile(
    r"\btem certeza\b|\b(?:pode|posso) aplicar\b"
    r"|\baplic\w*\s+(?:(?:a|as|o|os|essa|essas|esse|esses|esta|estas|este|estes)\s+)?"
    r"(?:alteracao|alteracoes|mudancas?|ordem|horarios?|proposta)\b"
)


def _pede_confirmacao(sugestao: str) -> bool:
    normal = _normal(sugestao)
    if _OFERTA_DE_APLICAR.search(normal):
        return True
    if not re.search(r"\bconfirm\w*", normal):
        return False
    palavras = [palavra for palavra in re.findall(r"\w+", normal) if palavra != "sim"]
    return len(palavras) <= 1 or _OBJETO_DA_CONFIRMACAO.search(normal) is not None


def _sem_pedido_de_confirmacao(sugestoes: list[str]) -> list[str]:
    return [item for item in sugestoes if not _pede_confirmacao(item)]


_VERBOS_DO_CHIP_POR_OPERACAO = {
    "reorganizar_sequencia": {"reordenar", "reordene", "reorganizar", "reorganize", "inverter", "inverta", "ordenar", "ordene"},
    "adicionar_parada": {"incluir", "inclua", "adicionar", "adicione", "acrescentar", "acrescente"},
    "remover_atividade": {"remover", "remova", "retirar", "retire", "excluir", "exclua", "apagar", "apague"},
    "substituir_lugar": {"substituir", "substitua", "trocar", "troque"},
    "alterar_horarios": {
        "alterar", "altere", "altera", "mudar", "mude", "muda", "ajustar", "ajuste",
        "remarcar", "remarque", "horario", "horarios",
    },
    "transferir_entre_dias": {"mover", "mova", "transferir", "transfira"},
}
_VERBOS_DE_MUDAR = {"alterar", "altere", "altera", "mudar", "mude", "muda", "ajustar", "ajuste"}
_MUDAR_DE_DIA = re.compile(r"\bde dia\b|\bpara (?:o )?dia\b|\bpara outro dia\b")
_VERBOS_DE_PEDIDO_DE_INFORMACAO = frozenset(
    {
        "indicar", "indique", "informar", "informe", "especificar", "especifique", "esclarecer",
        "esclareca", "dizer", "diga", "escolher", "escolha", "detalhar", "detalhe", "qual", "quais",
    }
)
_PEDIDO_DE_ROTA = re.compile(
    r"\botimiz\w*|\bmelhor (?:rota|caminho|trajeto|ordem)\b|\brota\b|\bcaminho\b|\btrajeto\b"
    r"|\bdeslocament\w*|\bmenor (?:distancia|tempo)\b"
)


def _pediu_rota(mensagem: str) -> bool:
    return _PEDIDO_DE_ROTA.search(_normal(mensagem)) is not None


def _sugestoes_do_turno(
    sugestoes: list[str],
    leitura: "_Leitura | None",
    executavel: bool,
    ausentes: list[str] | None = None,
) -> list[str]:
    if leitura is not None and leitura.plano.codigo in _CODIGOS_DE_CONFIRMACAO_DIGITADA:
        return []
    filtradas = [
        item
        for item in _sem_pedido_de_confirmacao(list(sugestoes))
        if not NOMES_INTERNOS.search(item)
    ]
    if leitura is None:
        return filtradas
    filtradas = [item for item in filtradas if not _OFERTA_DE_PROPOR.search(_normal(item))]
    if executavel:
        filtradas = _sem_pedido_de_informacao(filtradas, ausentes or [])
        return _sem_repeticao_da_operacao(filtradas, leitura)
    return _sem_repeticao_da_operacao(filtradas, leitura)


_OFERTA_DE_PROPOR = re.compile(r"\bpropo\w*|\bproposta\w*")


def _sem_pedido_de_informacao(sugestoes: list[str], ausentes: list[str]) -> list[str]:
    """Com o cartão pronto não falta dado: chip que pede informação ou repete lacuna do modelo sai."""

    lacunas = [_normal(item).strip() for item in ausentes if len(item.strip()) >= 6]
    mantidas = []
    for item in sugestoes:
        normal = _normal(item).strip()
        palavras = re.findall(r"\w+", normal)
        if palavras and palavras[0] in _VERBOS_DE_PEDIDO_DE_INFORMACAO:
            continue
        if any(lacuna in normal or normal in lacuna for lacuna in lacunas):
            continue
        mantidas.append(item)
    return mantidas


def _operacao_do_chip(sugestao: str) -> str | None:
    normal = _normal(sugestao)
    palavras = re.findall(r"\w+", normal)
    if not palavras:
        return None
    if palavras[0] in _VERBOS_DE_MUDAR and _MUDAR_DE_DIA.search(normal):
        return "transferir_entre_dias"
    for operacao, verbos in _VERBOS_DO_CHIP_POR_OPERACAO.items():
        if palavras[0] in verbos:
            return operacao
    return None


def _sem_repeticao_da_operacao(sugestoes: list[str], leitura: "_Leitura") -> list[str]:
    """Chip que recomeça a mesma operação (recusada ou já no cartão) só repete o pedido."""

    operacao = None
    if leitura.plano.operacoes:
        operacao = leitura.plano.operacoes[0].tipo
    elif isinstance(leitura.origem, UsoDaAlteracao):
        operacao = leitura.origem.saida.operacao
    if operacao is None:
        return sugestoes
    return [item for item in sugestoes if _operacao_do_chip(item) != operacao]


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
# E2: o que o clique significou, para `_turno` preencher `acao_registrada` sem repassar o valor por todos os caminhos de saída.
_ACAO_REGISTRADA: "contextvars.ContextVar[AcaoRegistrada | None]" = contextvars.ContextVar("acao_registrada_do_turno", default=None)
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
TEXTO_DE_PRAZO_ESGOTADO = (
    "Demorei mais do que o esperado e não consegui concluir esta resposta. "
    "Nenhuma alteração foi feita no seu roteiro. Pode tentar de novo?"
)
_SEM_TEXTO_SEGURO = (
    "Não consegui montar uma resposta clara para esta mensagem. "
    "Pode reformular ou dar mais detalhes do que você precisa?"
)
_CODIGOS_DE_CONFIRMACAO_DIGITADA = frozenset({"confirmacao_pendente", "confirmacao_insuficiente"})
# Prefixo fixo da fala de um turno com cartão. A fala persistida leva também o resumo legível do que foi
# proposto (M1): sem ele o histórico enviado ao modelo só diria "preparei uma alteração", sem dizer qual.
TEXTO_DE_ALTERACAO_PREPARADA = "Preparei esta alteração para o seu roteiro."
FECHO_DA_ALTERACAO_PREPARADA = "Nada foi aplicado ainda."
LIMITE_DE_ALTERACOES_NO_ESTADO = 5


def _pergunta_do_voo(plano) -> str:
    """Uma pergunta só, na fala, quando o aeroporto foi registrado sem a hora do voo (nunca inventada)."""

    if plano is None or "hora_do_voo" not in (plano.informacoes_ausentes or []):
        return ""
    sem_hora = {
        o.tipo for o in plano.operacoes if o.tipo.startswith("definir_aeroporto") and o.nome_novo and o.hora_do_voo is None
    }
    chegada, saida = "definir_aeroporto_chegada" in sem_hora, "definir_aeroporto_saida" in sem_hora
    if chegada and saida:
        return "A que horas são os seus voos de chegada e de saída?"
    if chegada:
        return "A que horas é o seu voo de chegada?"
    if saida:
        return "A que horas é o seu voo de saída?"
    return ""


def texto_de_alteracao_preparada(resumo: str, plano=None) -> str:
    """Fala com cartão: frase fixa, o que foi proposto, a pergunta da hora do voo (se faltar) e o aviso de que nada foi aplicado."""

    resumo = " ".join((resumo or "").split())
    meio = f" {resumo}" if resumo else ""
    pergunta = _pergunta_do_voo(plano)
    pergunta = f" {pergunta}" if pergunta else ""
    return f"{TEXTO_DE_ALTERACAO_PREPARADA}{meio}{pergunta} {FECHO_DA_ALTERACAO_PREPARADA}"
AVISO_DE_ROTA_NAO_CALCULADA = (
    "A sugestão de rota pedida junto não foi calculada. "
    "Peça a otimização do dia separadamente, depois desta alteração."
)
# Uma trava por viagem com turno em curso, com a contagem de quem a usa. A entrada some quando o último sai
# (T14-37): antes ela ficava para sempre, inclusive para ids alheios ou inexistentes.
_travas: dict[uuid.UUID, list] = {}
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
        solicitar=None,
        solicitar_alteracao=None,
        consultar=None,
        *,
        turno=None,
        pesquisar=None,
        modo: str | None = None,
        buscar_na_web=None,
    ) -> None:
        """`modo` "ferramentas" (padrão do produto): turno único com function tools. "legado": a
        classificação prévia em 2 chamadas, mantida só como chave de retorno; **explícito** (`modo="legado"`
        ou `VIAGEN_ASSISTENTE_MODO=legado`). Remoção proposta para 2026-12-18, depois da bateria B com o
        modelo real. Injetar `solicitar`, `solicitar_alteracao` ou `consultar` sem `modo="legado"` é erro."""

        self._fabrica = fabrica
        self._configuracao = configuracao
        escolhido = modo or configuracao.viagen_assistente_modo
        if escolhido not in {"ferramentas", "legado"}:
            raise ValueError("modo do assistente fora da lista")
        injetou_legado = any(item is not None for item in (solicitar, solicitar_alteracao, consultar))
        if injetou_legado and escolhido != "legado":
            # O modo é explícito: um teste que injeta o modelo legado precisa pedir `modo="legado"`, senão ele
            # exercitaria em silêncio um caminho que não é o do produto.
            raise ValueError("fakes do modo legado exigem modo='legado'")
        self._legado = escolhido == "legado"
        self._solicitar = solicitar or solicitar_assistente
        self._solicitar_alteracao = solicitar_alteracao or _solicitar_alteracao_padrao
        self._consultar = consultar or aplicar_consulta
        self._turno = turno or solicitar_turno
        self._pesquisar = pesquisar or pesquisar_do_assistente
        self._buscar_na_web = buscar_na_web  # None: a busca real de `ia/busca_web.py` (só roda com a flag ligada)

    async def conversar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        texto: str | None = None,
        acao: AcaoIncluirLugar | AcaoEscolherOpcao | None = None,
    ) -> TurnoDoAssistenteSaida:
        """Turno do assistente: `texto` digitado OU `acao` (clique), exatamente um (E2).

        No turno de ação o servidor resolve o clique no que ELE guardou, não grava fala de usuário (a geração fica com
        `id_mensagem` nulo) e devolve `mensagem_do_usuario = null` e `acao_registrada`. Ação obsoleta → resposta fixa, sem modelo.
        """

        if (texto is None) == (acao is None):
            raise EntradaDePromptInvalida()
        mensagem = texto_de_usuario(texto) if texto is not None else ""
        async with _turno_da_viagem(id_da_viagem):
            contexto = await self._contexto(id_do_solicitante, id_da_viagem)
            # A chave da IA só é exigida quando o modelo vai ser chamado (`_exigir_configuracao` antes de cada chamada): ação
            # obsoleta, desistência, E2b e a pergunta fixa do P2 respondem sem ele e funcionam mesmo sem chave configurada.
            resolvida: AcaoResolvida | None = None
            if acao is not None:
                achada = resolver_acao(acao, id_da_viagem, id_do_solicitante)
                if isinstance(achada, AcaoObsoleta):
                    return await self._responder_obsoleta(id_do_solicitante, id_da_viagem, contexto, achada.texto)
                resolvida = achada
                mensagem = achada.texto_interno
                _ACAO_REGISTRADA.set(AcaoRegistrada(tipo=achada.tipo, rotulo=achada.rotulo))  # type: ignore[arg-type]
            else:
                _ACAO_REGISTRADA.set(None)
            conversa, historico, geracao, fala_do_usuario = await self._registrar(
                id_do_solicitante,
                id_da_viagem,
                mensagem,
                gravar_fala=acao is None,
            )
            candidatos = recomendacoes.recentes(id_da_viagem, id_do_solicitante)
            estado = await self._estado_da_conversa(id_do_solicitante, id_da_viagem, candidatos)
            if viagem_fora_dos_limites(contexto):
                # Viagem antiga fora dos limites atuais: nada vai à OpenAI (AUD-10).
                return await self._encerrar(
                    id_da_viagem,
                    conversa,
                    geracao,
                    fala_do_usuario,
                    "bloqueada",
                    "viagem_fora_dos_limites",
                    "recusada",
                    None,
                    "viagem_fora_dos_limites",
                )
            try:
                if not self._legado:
                    return await self._turno_com_ferramentas(
                        id_do_solicitante,
                        id_da_viagem,
                        conversa,
                        geracao,
                        fala_do_usuario,
                        contexto,
                        mensagem,
                        historico,
                        estado,
                        candidatos,
                        resolvida,
                    )
                pedido = montar_assistente(contexto, mensagem, historico, estado)
                _exigir_configuracao(self._configuracao)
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
                        descartar_fala=True,
                    )
                leitura = None
                confirmacao_digitada = confirmacao_solta(mensagem)
                if confirmacao_digitada:
                    # 'sim' não executa nada: a confirmação é o botão do cartão.
                    leitura = await self._leitura_da_confirmacao_digitada(id_do_solicitante, id_da_viagem)
                elif (forcada := saida_de_horario_inequivoco(contexto, mensagem)) is not None:
                    # Pedido claro de mudar o horário de uma atividade única: não depende de o modelo
                    # classificar como alteração nem de ele interpretar o pedido.
                    leitura = _Leitura(plano=planejar_alteracao(contexto, forcada, mensagem, candidatos))
                elif uso.saida.intencao == "alteracao":
                    leitura = await self._ler_pedido(contexto, mensagem, historico, estado, candidatos)
                texto_verificado = None
                rota_suprimida = (
                    leitura is not None
                    and not confirmacao_digitada
                    and uso.saida.consulta.operacao == "propor_ordem"
                )
                executavel_previsto = (
                    leitura is not None
                    and contexto.proposta is not None
                    and operacao_executavel(leitura.plano) is not None
                )
                # Pedido de mudança vira plano com confirmação; a sugestão de rota não o substitui.
                # Com cartão, a fala é só a frase fixa: consulta externa nenhuma entra nela.
                if (
                    uso.saida.consulta.operacao != "nenhuma"
                    and not rota_suprimida
                    and not confirmacao_digitada
                    and not executavel_previsto
                ):
                    fato = await self._consultar(self._configuracao, contexto, uso.saida.consulta)
                    texto_verificado = fato.texto
                    # Guarda no servidor o place_id dos candidatos mostrados; o modelo nunca o recebe.
                    achados = tuple(getattr(fato, "candidatos", ()) or ())
                    recomendacoes.guardar(id_da_viagem, id_do_solicitante, achados)
                    candidatos = achados or candidatos
                texto_substituto = None
                if leitura is None and texto_verificado is None:
                    # O texto livre do modelo só é publicado se não nomear estabelecimento não verificado.
                    nao_verificados = nomes_nao_verificados(
                        list(uso.saida.estabelecimentos_citados), contexto, candidatos
                    )
                    if nao_verificados:
                        _registro.warning("texto do modelo com nome nao verificado quantidade=%s", len(nao_verificados))
                        texto_substituto = RESPOSTA_SEM_NOMES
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
                        rota_suprimida and _pediu_rota(mensagem),
                        texto_substituto=texto_substituto,
                        # Novo pedido de alteração: classificado pelo modelo, desvio inequívoco ou
                        # detector de verbo. "sim" e perguntas não cancelam.
                        cancelar_pendentes=not confirmacao_digitada
                        and (leitura is not None or pedido_de_alteracao(mensagem, contexto)),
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
            except Exception as erro_inesperado:
                # Nenhuma exceção inesperada deixa a geração em andamento para sempre.
                # T14-50: se foi a OpenAI (chave ou modelo ausentes), a fala da pessoa não fica na conversa.
                await self._encerrar_orfa(
                    id_da_viagem,
                    geracao,
                    descartar=fala_do_usuario if isinstance(erro_inesperado, ErroDaOpenAI) else None,
                )
                raise

    def _decidir_no_servidor(self, acao, pendente, executor, contexto, mensagem):
        """O que o servidor resolve sozinho, sem chamar o modelo (D8, E2b e D9).

        Devolve `("executor", ex)` (cartão ou pergunta já montados), `("fala", texto)` (só desiste) ou None (segue o modelo).
        """

        if acao is None:
            refeito = self._reaplicar_encaixe(pendente, executor, contexto, mensagem, [])
            return ("executor", refeito) if refeito is not None else None
        if acao.candidato is not None and acao.opcao in (None, OPCAO_INCLUIR):
            candidato = acao.candidato
            if _e_hotel(candidato):
                # D9: o hotel que a pessoa clicou na lista que VIU vira o cartão `definir_hospedagem` desse mesmo hotel.
                refeito = self._propor_hotel(executor, contexto, mensagem, candidato, acao.numero_do_dia)
                return ("executor", refeito) if refeito is not None else None
            return None
        pendente = acao.pendente
        if e_desistencia(pendente, acao.opcao):
            return ("fala", TEXTO_DE_CANCELAMENTO)
        if pendente is not None and pendente.codigo == "hospedagem_escolha":
            achado = next((c for _ref, c in pendente.candidatos if c.nome == acao.opcao), None)
            if achado is not None:
                refeito = self._propor_hotel(executor, contexto, mensagem, achado, None)
                return ("executor", refeito) if refeito is not None else None
            return None
        refeito = self._reaplicar_encaixe(pendente, executor, contexto, acao.opcao or mensagem, [])
        if refeito is None:
            refeito = self._reaplicar_itens(pendente, executor, contexto, acao.opcao or mensagem)
        return ("executor", refeito) if refeito is not None else None

    def _reaplicar_itens(self, pendente, executor, contexto, rotulo):
        """E2b: a opção escolhida só CONSENTE ou completa o pedido que travou; o servidor o repete sem o modelo.

        - `inclusao_sem_horario`: a opção é a folga ("19:00–20:30") → vira o horário da inclusão que travou.
        - `escopo_nao_pedido` ("Sim, retirar X", "Incluir o dia 3", "Todos os dias") e `troca_nao_pedida` ("Trocar X"): a
          opção é o consentimento; os mesmos itens passam de novo pelas guardas, que leem a opção como a resposta da pessoa.
        Só vale se o plano refeito sai validado (cartão); senão devolve None e o modelo segue com a escolha como dado.
        """

        from app.ia.composto.linguagem import _normal
        from app.ia.composto.tipos import ItemDeOperacao
        from app.ia.ferramentas import ArgumentosDeProposta

        if pendente is None or not pendente.itens or pendente.codigo not in (
            "inclusao_sem_horario", "escopo_nao_pedido", "troca_nao_pedida", "ponto_obrigatorio"
        ):
            return None
        try:
            itens = [ItemDeOperacao(**dados) for dados in pendente.itens]
            if pendente.codigo == "inclusao_sem_horario":
                folga = re.fullmatch(r"(\d{2}:\d{2})\s*[–-]\s*(\d{2}:\d{2})", (rotulo or "").strip())
                posicao = max(min(pendente.posicao, len(itens)), 1) - 1
                if folga is None or itens[posicao].operacao != "adicionar_parada":
                    return None
                itens[posicao] = itens[posicao].model_copy(update={"hora_de_inicio": folga.group(1), "hora_de_fim": folga.group(2)})
            elif _normal(rotulo).startswith(("nao", "so o dia", "so ")) or "encaixar" in _normal(rotulo):
                return None  # recusa ou outro caminho (encaixe antes/depois, só um dia): quem decide é o modelo
            junto = f"{pendente.mensagem}. {rotulo}" if pendente.mensagem else rotulo
            tentativa = self._novo_executor(executor, contexto, junto)
            tentativa.semear(pendente)
            if pendente.codigo == "ponto_obrigatorio":
                tentativa.remocao_de_obrigatorio_confirmada = _normal(rotulo).startswith("remover")  # T18: consentimento explícito
            tentativa._propor(ArgumentosDeProposta(operacoes=itens))
        except Exception:
            _registro.warning("reaplicacao da opcao nao foi possivel")
            return None
        return tentativa if tentativa.plano is not None else None

    def _novo_executor(self, executor, contexto, mensagem):
        from app.ia.ferramentas import ExecutorDeFerramentas as _Executor

        return _Executor(
            configuracao=self._configuracao,
            contexto=contexto,
            mensagem=mensagem,
            recentes=executor._recentes,
            pesquisar=self._pesquisar,
            anteriores=executor._anteriores,
        )

    def _propor_hotel(self, executor, contexto, mensagem, candidato, numero_do_dia):
        """`definir_hospedagem` do hotel escolhido pelo clique: a escolha da pessoa dispensa o modelo e a guarda de área."""

        from app.ia.composto.tipos import ItemDeOperacao
        from app.ia.ferramentas import ArgumentosDeProposta

        try:
            tentativa = self._novo_executor(executor, contexto, mensagem)
            tentativa.lugares_do_turno["b1"] = replace(candidato, por_area=False, opcoes_da_area=())
            item = ItemDeOperacao(operacao="definir_hospedagem", lugar_ref="b1", numero_do_dia=numero_do_dia)
            tentativa._propor(ArgumentosDeProposta(operacoes=[item]))
        except Exception:  # pragma: no cover - o modelo cuida
            _registro.warning("hotel escolhido nao pode ser proposto no servidor")
            return None
        return tentativa if (tentativa.plano is not None or tentativa.plano_recusado is not None) else None

    def _reaplicar_encaixe(self, pendente, executor, contexto, mensagem, historico):
        """Resposta à pergunta `saida/chegada_atividade_nao_cabe`: refaz o plano com a escolha da pessoa, sem o modelo.

        Só quando a mensagem (ou o rótulo da opção clicada) escolhe sem ambiguidade (retirar, manter, ou passar de dia na
        chegada) e o plano refeito sai validado (cartão). Qualquer outra coisa devolve None e o turno segue normal.
        """

        from app.ia.composto.linguagem import _ESCOLHA_MANTER, _ESCOLHA_PASSAR, _ESCOLHA_RETIRAR, _apoio, _normal
        from app.ia.composto.tipos import ItemDeOperacao
        from app.ia.ferramentas import ArgumentosDeProposta

        if pendente is None or pendente.codigo not in ("saida_atividade_nao_cabe", "chegada_atividade_nao_cabe") or not pendente.itens:
            return None
        texto = _normal(mensagem)
        escolhas = [
            nome
            for nome, padrao in (("retirar", _ESCOLHA_RETIRAR), ("manter", _ESCOLHA_MANTER), ("passar_para_dia", _ESCOLHA_PASSAR))
            if _apoio(texto, padrao) and (nome != "passar_para_dia" or pendente.codigo == "chegada_atividade_nao_cabe")
        ]
        if len(escolhas) != 1:
            return None
        dia_destino = re.search(r"\bdia\s+(\d+)\b", texto)
        try:
            itens = []
            for dados in pendente.itens:
                item = ItemDeOperacao(**dados)
                if item.operacao in ("ajustar_chegada", "ajustar_saida", "definir_aeroporto_chegada", "definir_aeroporto_saida"):
                    atualizacao = {"se_nao_couber": escolhas[0]}
                    if escolhas[0] == "passar_para_dia" and dia_destino:
                        atualizacao["numero_do_dia_destino"] = int(dia_destino.group(1))
                    item = item.model_copy(update=atualizacao)
                itens.append(item)
            tentativa = self._novo_executor(executor, contexto, mensagem)
            tentativa.semear(pendente)
            tentativa._propor(ArgumentosDeProposta(operacoes=itens))
        except Exception:  # item antigo que não valida mais: o modelo cuida
            _registro.warning("reaplicacao do encaixe nao foi possivel")
            return None
        return tentativa if tentativa.plano is not None else None

    async def _responder_obsoleta(self, id_do_solicitante, id_da_viagem, contexto, texto):
        """Ação cuja lista/pergunta não vale mais: esclarecimento fixo, sem modelo, sem fala de usuário e sem custo."""

        _ACAO_REGISTRADA.set(None)
        conversa, _historico, geracao, _fala = await self._registrar(id_do_solicitante, id_da_viagem, "", gravar_fala=False)
        executor = ExecutorDeFerramentas(
            configuracao=self._configuracao, contexto=contexto, mensagem="", recentes=(), pesquisar=self._pesquisar
        )
        try:
            return await self._responder_turno(
                id_do_solicitante, id_da_viagem, conversa, geracao, None, None,
                RespostaDoTurno(texto=texto, intencao="esclarecimento"), executor,
            )
        except Exception:
            await self._encerrar_orfa(id_da_viagem, geracao)
            raise

    async def _turno_com_ferramentas(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        conversa: Conversa,
        geracao: Geracao,
        fala_do_usuario: Mensagem,
        contexto,
        mensagem: str,
        historico: list[Fala],
        estado: dict[str, object] | None,
        candidatos: tuple[recomendacoes.Candidato, ...],
        acao: AcaoResolvida | None = None,
    ) -> TurnoDoAssistenteSaida:
        """Turno único: o modelo entende a intenção e pede ferramentas; o servidor valida e escreve.

        "sim" digitado nunca chega ao modelo: não executa e não cria cartão (a confirmação é o botão).
        """

        executor = ExecutorDeFerramentas(
            configuracao=self._configuracao,
            contexto=contexto,
            mensagem=mensagem,
            recentes=candidatos,
            pesquisar=self._pesquisar,
            anteriores=tuple(fala.texto for fala in historico[-3:] if fala.texto != mensagem),
            buscar_na_web=self._buscar_na_web,
            escopo=(id_da_viagem, id_do_solicitante),
            # Nomes que a conversa recente já citou (pergunta anterior, oferta do assistente): "procure" depois de "quanto
            # custa o ingresso do Louvre?" pode repetir o nome em frase de busca/negativa, sem virar fato verificado.
            citavel="\n".join([*(fala.texto for fala in historico[-6:]), mensagem]),
            mensagem_anterior_da_pessoa=next(
                (fala.texto for fala in reversed(historico) if fala.quem_escreveu == "usuario" and fala.texto != mensagem), ""
            ),
        )
        uso: UsoDoTurno | None = None
        # D-F1: "Sim", "Pode", "Isso mesmo" só são confirmação solta quando NÃO há pergunta pendente. Havendo (por
        # exemplo, a da guarda de escopo: "Você não pediu para retirar X…"), a resposta é dessa pergunta e vai ao
        # modelo, que reaproveita o pedido (`pedido_aguardando_resposta`); a guarda lê o consentimento.
        pedido_pendente = recomendacoes.pedido_pendente(id_da_viagem, id_do_solicitante)
        pergunta_pendente = pedido_pendente is not None
        executor.semear(pedido_pendente)  # D8: o aeroporto/hotel achado no turno anterior sobrevive à pergunta
        # B12: a pergunta pendente é SEMPRE mais recente que qualquer cartão que exista: preparar um cartão apaga o pedido
        # pendente (`_responder_turno`) e uma pergunta nova só nasce de uma proposta recusada. Portanto "sim" digitado
        # responde à pergunta, e o "use o botão" de um cartão anterior não é dado no lugar dela.
        cidade_inviavel = None if confirmacao_solta(mensagem) else destino_inviavel_citado(contexto, mensagem)
        # Tarefa 16 (C2): "sim/pode/claro" só é interceptado quando há um cartão aguardando (a resposta fixa manda usar o botão).
        # Sem cartão pendente é conversa (aceite de uma oferta, como "pode" depois de "posso pesquisar?") e vai ao modelo com o
        # histórico. Nenhum caminho executa nada: a confirmação continua sendo só o botão.
        confirmacao_com_cartao = None
        if confirmacao_solta(mensagem) and not pergunta_pendente:
            leitura = await self._leitura_da_confirmacao_digitada(id_do_solicitante, id_da_viagem)
            if leitura.plano.codigo == "confirmacao_pendente":
                confirmacao_com_cartao = leitura
        if confirmacao_com_cartao is not None:
            leitura = confirmacao_com_cartao
            resposta = RespostaDoTurno(texto=leitura.plano.resumo, intencao="esclarecimento", plano=leitura.plano)
        else:
            if cidade_inviavel is not None:
                # D18: o servidor não responde sozinho; acrescenta a dica ao contexto e o modelo decide (explica a
                # limitação e oferece alternativas, ou atende o outro pedido da mesma mensagem).
                dica = dica_de_destino_inviavel(contexto, cidade_inviavel)
                estado = {**(estado or {}), "dica_do_servidor": dica}
                # B10: o modelo vai citar a cidade ao explicar a limitação; o verificador não pode trocá-la pela resposta genérica
                executor.nomes_extras = (cidade_inviavel, *dica["destinos_da_viagem"])  # type: ignore[arg-type]
            # D2: hora de voo sem dia ("meu voo sai às 21h"): dica determinística + rodada forçada de proposta.
            voo = voo_citado(contexto, mensagem)
            if voo is not None:
                estado = {**(estado or {}), "dica_de_voo": dica_de_voo(voo)}
                executor.voo_esperado = voo
            # S10 turno 2: a pessoa escolhe (nome, "o segundo", "opção 2") um hotel da lista de área já mostrada → cartão direto.
            previas = list(historico)
            if previas and previas[-1].quem_escreveu == "usuario" and previas[-1].texto == mensagem:
                previas = previas[:-1]  # a própria mensagem atual, se o histórico a trouxe
            ultima_do_assistente = previas[-1].texto if previas and previas[-1].quem_escreveu != "usuario" else None
            ultima_e_do_assistente = ultima_do_assistente is not None
            escolhido = hotel_escolhido_da_lista(
                candidatos,
                mensagem,
                imediato=ultima_e_do_assistente
                and lista_de_hotel_imediata(
                    candidatos, ultima_do_assistente, recomendacoes.lista_exibida_no_ultimo_turno(id_da_viagem, id_do_solicitante)
                ),
            )
            if escolhido is not None and not confirmacao_solta(mensagem):
                estado = {**(estado or {}), "dica_de_escolha_de_hotel": {
                    "ref": f"r{escolhido.numero}", "nome": escolhido.nome,
                    "orientacao": (
                        f"A pessoa escolheu o hotel {escolhido.nome} da lista que você mostrou. Chame propor_alteracao com "
                        f"definir_hospedagem e lugar_ref=r{escolhido.numero}. Não pergunte se quer incluir nem ver detalhes."
                    ),
                }}
                executor.escolha_de_hotel = escolhido
            # Pedido de hotel/aeroporto numa cidade distante: a resposta estruturada (`inviavel_geografico` com opções)
            # fica pronta; se o modelo preparar um cartão com outra parte do pedido, o cartão prevalece.
            cidade_da_hospedagem = hospedagem_fora_da_viagem(contexto, mensagem)
            if cidade_da_hospedagem is None:
                municipio = municipio_vizinho_pedido(contexto, mensagem)
                if municipio is not None:
                    executor.municipio_pedido = municipio
                    estado = {**(estado or {}), "dica_de_hospedagem": dica_de_municipio_vizinho(municipio)}
            if cidade_da_hospedagem is not None and not confirmacao_solta(mensagem):
                executor.hospedagem_distante = cidade_da_hospedagem
                executor.plano_recusado = plano_inviavel_por_cidade(
                    contexto,
                    cidade_da_hospedagem,
                    "aeroporto" if "aeroporto" in mensagem.casefold() else "hospedagem",
                )
                executor.nomes_extras = (*executor.nomes_extras, cidade_da_hospedagem)
            if acao is not None and acao.candidato is not None and not _e_hotel(acao.candidato):
                # D19: o clique em "Incluir no roteiro" é o pedido completo; se o horário do modelo colidir, o servidor encaixa.
                executor.encaixe_automatico = True
                executor.dia_do_encaixe = acao.numero_do_dia
            ultima = next((f.texto for f in reversed(historico) if f.quem_escreveu != "usuario"), None) if historico and historico[-1].quem_escreveu != "usuario" else None
            exibida_agora = recomendacoes.lista_exibida_no_ultimo_turno(id_da_viagem, id_do_solicitante)
            # T18 (B4): a trava de inclusão lê o estado, não a `intencao` do modelo.
            executor.oferta_de_inclusao = exibida_agora is not None
            executor.pedido_por_clique = acao is not None
            executor.ha_pergunta_pendente = pergunta_pendente
            sem_verbo = None if acao is not None or confirmacao_solta(mensagem) else escolha_sem_verbo(candidatos, mensagem, exibida_agora)
            if sem_verbo is not None:
                # P2: "a terceira" digitada, sem verbo: pergunta fixa com dois botões (incluir / ver detalhes) em vez de texto livre.
                pergunta = f"O que você quer fazer com {sem_verbo.nome}?"
                executor.pedido_recusado = PedidoPendente(
                    pergunta=pergunta, itens=(), posicao=1, total=1, codigo=CODIGO_OPCAO_SEM_VERBO,
                    candidatos=((f"r{sem_verbo.numero}", sem_verbo),), opcoes=(OPCAO_INCLUIR, OPCAO_DETALHES),
                )
                executor.plano_recusado = plano_de_pergunta(CODIGO_OPCAO_SEM_VERBO, pergunta, [OPCAO_INCLUIR, OPCAO_DETALHES])
                decidido = ("pergunta", None)
            else:
                decidido = None if confirmacao_solta(mensagem) else self._decidir_no_servidor(
                    acao, pedido_pendente, executor, contexto, mensagem
                )
            if decidido is not None and decidido[0] == "pergunta":
                uso = None
                resposta = montar_resposta_do_turno(SaidaDoTurno(intencao="esclarecimento", texto="O que prefere?"), executor, contexto)
            elif decidido is not None and decidido[0] == "fala":
                # E2b: a opção só desiste ("Manter como está"): resposta fixa, sem modelo; nada muda e a pergunta se encerra.
                recomendacoes.limpar_pedido(id_da_viagem, id_do_solicitante)
                uso = None
                resposta = RespostaDoTurno(texto=decidido[1], intencao="esclarecimento")
            elif decidido is not None:
                # D8/E2b/D9: a resposta à pergunta de encaixe, a opção que o servidor sabe aplicar e o hotel escolhido na lista
                # são refeitos no servidor, sem nova chamada ao modelo: o cartão sai (ou a pergunta, se ainda faltar algo).
                executor = decidido[1]
                uso = None
                resposta = montar_resposta_do_turno(SaidaDoTurno(intencao="alteracao", texto="Preparei a alteração."), executor, contexto)
            else:
                pedido = montar_turno(contexto, mensagem, historico, estado)
                _exigir_configuracao(self._configuracao)  # sobe como antes (integracao_indisponivel); a geração é fechada como falha
                try:
                    extras = (
                        {"revisar": executor.revisar, "garantir_busca": executor.garantir_busca}
                        if self._turno is solicitar_turno
                        else {}
                    )
                    uso = await self._turno(
                        self._configuracao,
                        instrucoes=pedido.instrucoes,
                        entrada=_entrada(pedido),
                        ferramentas=ferramentas_do_turno(self._configuracao),
                        executar=executor.executar,
                        **extras,
                    )
                except PrazoDaOpenAIEsgotado as erro:
                    if executor.plano is None and executor.plano_recusado is None:
                        return await self._encerrar_por_prazo(id_da_viagem, conversa, geracao, fala_do_usuario, erro)
                    # O prazo estourou depois de a ferramenta já ter preparado (ou recusado) a alteração: o cartão
                    # e a pergunta são do servidor e não dependem do texto final do modelo. Responde com eles.
                    _registro.warning("prazo do turno esgotado com plano ja decidido")
                    uso = None
                    resposta = montar_resposta_do_turno(
                        SaidaDoTurno(intencao="alteracao", texto="Prazo esgotado."), executor, contexto
                    )
                except ErroDaOpenAI as erro:
                    return await self._encerrar_provedor(id_da_viagem, conversa, geracao, fala_do_usuario, erro)
                except RespostaEstruturadaInvalida:
                    return await self._encerrar(
                        id_da_viagem, conversa, geracao, fala_do_usuario,
                        "bloqueada", "resposta_invalida", "recusada", None, "resposta_invalida",
                        descartar_fala=True,
                    )
                else:
                    _registro.info(
                        "turno rodadas=%s ferramentas=%s pesquisas=%s",
                        uso.rodadas, len(uso.ferramentas), executor.pesquisas,
                    )
                    resposta = montar_resposta_do_turno(uso.saida, executor, contexto)
        try:
            return await self._responder_turno(
                id_do_solicitante, id_da_viagem, conversa, geracao, fala_do_usuario, uso, resposta, executor
            )
        except RecursoNaoEncontrado:
            await self._encerrar(
                id_da_viagem, conversa, geracao, fala_do_usuario,
                "falhou", "viagem_indisponivel", "falhou", uso, "viagem_indisponivel",
            )
            raise
        except (IntegrityError, OperationalError):
            _registro.warning("falha ao gravar a resposta do assistente")
            return await self._encerrar(
                id_da_viagem, conversa, geracao, fala_do_usuario,
                "falhou", "falha_de_gravacao", "concluida", uso, None,
            )

    async def _encerrar_por_prazo(
        self,
        id_da_viagem: uuid.UUID,
        conversa: Conversa,
        geracao: Geracao,
        fala_do_usuario: Mensagem,
        erro: ErroDaOpenAI,
    ) -> TurnoDoAssistenteSaida:
        """O prazo total do turno acabou sem plano: a geração falha (`prazo_esgotado`) e a pessoa recebe uma
        fala honesta, que não afirma nada: demorou, nada foi alterado, pode tentar de novo."""

        turno = await self._encerrar_provedor(id_da_viagem, conversa, geracao, fala_do_usuario, erro)
        # T14-50: a fala da pessoa foi descartada; o texto vai em `avisos` e nada é gravado na conversa.
        return turno.model_copy(update={"avisos": [TEXTO_DE_PRAZO_ESGOTADO, *turno.avisos]})

    async def _responder_turno(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        conversa: Conversa,
        geracao: Geracao,
        fala_do_usuario: Mensagem,
        uso: UsoDoTurno | None,
        resposta: RespostaDoTurno,
        executor: ExecutorDeFerramentas,
    ) -> TurnoDoAssistenteSaida:
        async with self._fabrica() as sessao:
            if not await ViagemRepository(sessao).pertence_ao_usuario(id_da_viagem, id_do_solicitante):
                raise RecursoNaoEncontrado()
            gravada = await GeracaoRepository(sessao).buscar_da_viagem(geracao.id, id_da_viagem)
            conversa_gravada = await ConversaRepository(sessao).bloquear_da_viagem(id_da_viagem)
            if gravada is None or conversa_gravada is None or conversa_gravada.id != conversa.id:
                raise RecursoNaoEncontrado()
            agora = _agora()
            mensagens = MensagemRepository(sessao)
            plano = resposta.plano
            texto = resposta.texto
            if resposta.com_cartao and plano is not None:
                # Com cartão a fala é a frase fixa com o resumo: nunca texto livre do modelo.
                texto = texto_de_alteracao_preparada(plano.resumo, plano)
            elif NOMES_INTERNOS.search(texto):
                texto = ""
            texto = texto.strip() or _SEM_TEXTO_SEGURO
            fala = Mensagem(
                id_da_conversa=conversa_gravada.id,
                ordem_da_mensagem=1 + await mensagens.maior_ordem(conversa_gravada.id),
                quem_escreveu="assistente",
                texto_da_mensagem=texto,
                data_envio=agora,
                # T17: os links acompanham a fala no histórico (só os do servidor: busca web revalidada ou site do Google Maps).
                fontes=(
                    [{"titulo": f.titulo, "url": f.url, "origem": f.origem, **({"oficial": True} if f.oficial else {})} for f in resposta.fontes]
                    if resposta.fontes and not resposta.com_cartao
                    else None
                ),
                fontes_consultadas_em=resposta.consultado_em if resposta.fontes and not resposta.com_cartao else None,
            )
            await mensagens.adicionar(fala)
            chamada = None
            if uso is not None:
                chamada = _chamada(gravada.id, "concluida", None, uso)
                await ChamadaIARepository(sessao).adicionar(chamada)
            gravada.status_geracao = "concluida"
            gravada.id_proposta_gerada = None
            gravada.codigo_erro = None
            gravada.data_fim = agora
            await GeracaoRepository(sessao).atualizar(gravada)
            conversa_gravada.data_atualizacao = agora
            await ConversaRepository(sessao).atualizar(conversa_gravada)
            if executor.houve_proposta:
                # Novo pedido de alteração, mesmo recusado: a pendente anterior não pode ser confirmada por engano.
                await ConfirmacaoRepository(sessao).cancelar_pendentes(id_da_viagem, id_do_solicitante, agora)
            if plano is not None and resposta.com_cartao:
                plano = await gravar_plano(
                    sessao,
                    id_do_solicitante,
                    id_da_viagem,
                    gravada.id,
                    executor.contexto,
                    plano,
                    validade=timedelta(minutes=self._configuracao.viagen_confirmacao_minutos),
                    candidato=(
                        executor.candidatos_do_plano[0] if len(executor.candidatos_do_plano) == 1 else None
                    ),
                    candidatos_das_operacoes=executor.candidatos_do_plano,
                )
                fala_do_cartao = texto_de_alteracao_preparada(plano.resumo, plano)
                if plano.pode_executar and fala.texto_da_mensagem != fala_do_cartao:
                    fala.texto_da_mensagem = fala_do_cartao
            elif plano is None:
                plano = plano_de_conversa(_CLASSIFICACAO_DO_PLANO.get(resposta.intencao, "esclarecimento"))
            await sessao.commit()
            # E2: pergunta com opções vira pedido pendente com identificador (a tela devolve o id e o índice no clique).
            pedido_guardado = executor.pedido_recusado
            if executor.plano is None and plano is not None and plano.pergunta and plano.opcoes:
                if pedido_guardado is None:
                    pedido_guardado = PedidoPendente(
                        pergunta=plano.pergunta, itens=(), posicao=1, total=1, codigo=plano.codigo
                    )
                pedido_guardado = replace(pedido_guardado, opcoes=tuple(plano.opcoes))
                executor.pedido_recusado = pedido_guardado
                plano = plano.model_copy(update={"id_da_pergunta": pedido_guardado.id})
            if executor.plano is not None:
                # F-B6: cartão preparado no turno: o pedido pendente (pergunta) some, mesmo que uma chamada anterior
                # do mesmo turno tenha sido recusada. Cartão mais recente prevalece sobre pergunta mais antiga.
                recomendacoes.limpar_pedido(id_da_viagem, id_do_solicitante)
            elif executor.pedido_recusado is not None:
                recomendacoes.guardar_pedido(id_da_viagem, id_do_solicitante, executor.pedido_recusado)
            id_da_lista = None
            if resposta.lugares and not resposta.manter_lista:
                # A lista que a pessoa viu vira a base de "o segundo". O place_id fica só no servidor.
                id_da_lista = recomendacoes.guardar(
                    id_da_viagem,
                    id_do_solicitante,
                    tuple(item.candidato.com_numero(item.numero) for item in resposta.lugares),
                )
            elif resposta.lugares:
                id_da_lista = recomendacoes.id_da_lista_vigente(id_da_viagem, id_do_solicitante)
            recomendacoes.marcar_exibicao(id_da_viagem, id_do_solicitante, id_da_lista)  # E2-1: o que ESTE turno mostrou
            return _turno(
                conversa_gravada,
                fala_do_usuario,
                fala,
                gravada,
                chamada,
                [],
                [] if resposta.com_cartao else resposta.informacoes_ausentes,
                resposta.avisos,
                plano,
                intencao=resposta.intencao,
                lugares=[_lugar_recomendado(item) for item in resposta.lugares],
                id_da_lista=id_da_lista,
                fontes=[FonteDoTurno(titulo=f.titulo, url=f.url, origem=f.origem, oficial=f.oficial) for f in resposta.fontes],
                consultado_em=resposta.consultado_em,
            )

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
        gravar_fala: bool = True,
    ):
        try:
            return await self._gravar_pedido(id_do_solicitante, id_da_viagem, texto, gravar_fala)
        except IntegrityError:
            return await self._gravar_pedido(id_do_solicitante, id_da_viagem, texto, gravar_fala)

    async def _gravar_pedido(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        texto: str,
        gravar_fala: bool = True,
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
                limite=self._configuracao.viagen_limite_historico_mensagens,
            )
            fala = None
            if (
                gravar_fala
                and anteriores
                and anteriores[-1].quem_escreveu == "usuario"
                and anteriores[-1].texto_da_mensagem == texto
            ):
                # Reenvio de um turno que falhou (M4): a última fala é da pessoa, sem resposta, e é a
                # mesma. Reaproveita a fala em vez de duplicá-la no histórico. A geração é nova.
                fala = anteriores[-1]
                anteriores = anteriores[:-1]
            if fala is None and gravar_fala:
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
                id_mensagem=fala.id if fala is not None else None,  # turno de ação: nenhuma fala de usuário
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
            historico = _historico_dentro_do_orcamento(
                [
                    Fala(quem_escreveu=item.quem_escreveu, texto=item.texto_da_mensagem)
                    for item in anteriores
                ],
                self._configuracao.viagen_limite_historico_caracteres,
            )
            return conversa, historico, geracao, fala

    async def _leitura_da_confirmacao_digitada(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> _Leitura:
        pendentes = await ExecucaoDeAlteracao(self._fabrica, self._configuracao).listar_pendentes(
            id_do_solicitante,
            id_da_viagem,
        )
        if pendentes:
            return _Leitura(plano=plano_de_confirmacao_pendente())
        return _Leitura(plano=plano_de_confirmacao_solta())

    async def _estado_da_conversa(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        candidatos: tuple[recomendacoes.Candidato, ...],
    ) -> dict[str, object] | None:
        """O que a conversa já produziu, sem identificador: alterações recentes e recomendações numeradas.

        Resolve "esse", "o segundo", "desfaz" e "pode ser às 15h" no turno seguinte (M1). Só leitura.
        """

        agora = _agora()
        validade = timedelta(minutes=self._configuracao.viagen_confirmacao_minutos)
        alteracoes: list[dict[str, str]] = []
        try:
            async with self._fabrica() as sessao:
                linhas = await ConfirmacaoRepository(sessao).listar_recentes(
                    id_da_viagem, id_do_solicitante, LIMITE_DE_ALTERACOES_NO_ESTADO
                )
            for linha in linhas:
                situacao = linha.situacao
                if (
                    situacao == "pendente"
                    and linha.data_criacao is not None
                    and agora > linha.data_criacao + validade
                ):
                    situacao = "expirada"
                alteracoes.append({"situacao": situacao, "resumo": linha.explicacao})
        except (OperationalError, IntegrityError):
            _registro.warning("estado da conversa sem alteracoes recentes")
        estado: dict[str, object] = {}
        pendente = recomendacoes.pedido_pendente(id_da_viagem, id_do_solicitante)
        if pendente is not None:
            estado["pedido_aguardando_resposta"] = {
                "pergunta": pendente.pergunta,
                "pedido_que_travou": pendente.posicao,
                "total_de_pedidos": pendente.total,
                "pedidos": list(pendente.itens),
            }
        if alteracoes:
            estado["alteracoes_recentes"] = alteracoes
        if candidatos:
            estado["recomendacoes_recentes"] = [
                {
                    "ref": f"r{item.numero}",
                    "numero": item.numero,
                    "nome": item.nome,
                    "endereco": item.endereco or item.cidade or "",
                    "categoria": item.categoria or "",
                }
                for item in candidatos
            ]
        return estado or None

    async def _ler_pedido(
        self,
        contexto,
        mensagem: str,
        historico: list[Fala],
        estado: dict[str, object] | None = None,
        candidatos: tuple[recomendacoes.Candidato, ...] = (),
    ) -> _Leitura:
        if confirmacao_solta(mensagem):
            return _Leitura(plano=plano_de_confirmacao_solta())
        if contexto.proposta is None:
            return _Leitura(plano=plano_sem_proposta())
        pedido = montar_alteracao(contexto, mensagem, historico, estado)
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
        plano = planejar_alteracao(contexto, uso.saida, mensagem, candidatos)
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
        cancelar_pendentes: bool = False,
        texto_substituto: str | None = None,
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
            if texto_substituto is not None and texto_verificado is None:
                texto = texto_substituto
            if NOMES_INTERNOS.search(texto):
                # Nome de operação ou de consulta é interno: o texto livre não chega à pessoa.
                texto = ""
            executavel = (
                leitura is not None
                and contexto.proposta is not None
                and operacao_executavel(leitura.plano) is not None
            )
            if leitura is not None:
                # Turno de alteração: a fala é montada pelo backend. O texto livre do modelo
                # poderia pedir confirmação, prometer horário ou chamar de proposta o que foi recusado.
                # Com cartão, a fala é só a frase fixa: o resumo da alteração já está no cartão.
                if executavel:
                    texto = texto_de_alteracao_preparada(leitura.plano.resumo, leitura.plano)
                else:
                    partes = [texto_verificado or "", leitura.plano.resumo]
                    if rota_suprimida:
                        partes.append(AVISO_DE_ROTA_NAO_CALCULADA)
                    texto = "\n\n".join(parte for parte in partes if parte)
            texto = texto.strip() or _SEM_TEXTO_SEGURO
            # Aviso do modelo num turno de alteração repete "é só proposta" em linguagem técnica;
            # o plano traz os avisos do backend. Nos demais turnos só sai o que cita o backend.
            avisos = (
                []
                if leitura is not None
                else [
                    aviso
                    for aviso in uso.saida.avisos
                    if "backend" not in _normal(aviso) and not NOMES_INTERNOS.search(aviso)
                ]
            )
            if executavel and rota_suprimida:
                avisos.append(AVISO_DE_ROTA_NAO_CALCULADA)
            if texto_verificado is not None:
                avisos.append("A consulta externa não foi gravada no roteiro.")
            if texto_substituto is not None and texto_verificado is None:
                avisos.append(AVISO_NOMES_NAO_VERIFICADOS)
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
            if cancelar_pendentes:
                # Novo pedido de alteração (mesmo recusado): a pendente anterior não pode ser
                # confirmada por engano. A conversa já está travada; a ordem é conversa -> confirmações.
                await ConfirmacaoRepository(sessao).cancelar_pendentes(id_da_viagem, id_do_solicitante, agora)
            plano = None if leitura is None else leitura.plano
            if plano is not None:
                plano = await gravar_plano(
                    sessao,
                    id_do_solicitante,
                    id_da_viagem,
                    gravada.id,
                    contexto,
                    plano,
                    validade=timedelta(minutes=self._configuracao.viagen_confirmacao_minutos),
                )
                if plano.pode_executar:
                    # Invariante: com cartão válido a fala é sempre a frase fixa com o resumo do plano
                    # (nunca texto livre do modelo), qualquer que seja o caminho.
                    fala_do_cartao = texto_de_alteracao_preparada(plano.resumo, plano)
                    if resposta.texto_da_mensagem != fala_do_cartao:
                        resposta.texto_da_mensagem = fala_do_cartao
            await sessao.commit()
            return _turno(
                conversa_gravada,
                fala_do_usuario,
                resposta,
                gravada,
                chamada,
                _sugestoes_do_turno(
                    uso.saida.sugestoes, leitura, executavel, list(uso.saida.informacoes_ausentes)
                ),
                []
                if executavel
                else [item for item in uso.saida.informacoes_ausentes if not NOMES_INTERNOS.search(item)],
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
            descartar_fala=True,
        )

    async def _encerrar_orfa(
        self, id_da_viagem: uuid.UUID, geracao: Geracao, descartar: Mensagem | None = None
    ) -> None:
        """Fecha como falhou a geração que ficou aberta por uma exceção inesperada."""

        try:
            async with self._fabrica() as sessao:
                if descartar is not None:
                    await self._descartar_a_fala(sessao, id_da_viagem, descartar, geracao.id)
                    await sessao.commit()  # R5: o descarte vale mesmo que a geração já esteja fechada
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
        *,
        descartar_fala: bool = False,
    ) -> TurnoDoAssistenteSaida:
        """`descartar_fala` (T14-50): a OpenAI não respondeu, então a fala da pessoa não fica na conversa. A pessoa
        reenvia o mesmo texto e nada se duplica. A exclusão e o fechamento da geração são uma só transação."""

        async with self._fabrica() as sessao:
            descartada = False
            if descartar_fala and fala_do_usuario is not None:
                descartada = await self._descartar_a_fala(sessao, id_da_viagem, fala_do_usuario, geracao.id)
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
            return _turno(
                conversa,
                None if descartada else fala_do_usuario,
                None,
                gravada,
                chamada,
                [],
                [],
                [],
                fala_descartada=descartada,
            )

    async def _descartar_a_fala(
        self, sessao: AsyncSession, id_da_viagem: uuid.UUID, fala: Mensagem, id_da_geracao: uuid.UUID
    ) -> bool:
        """Apaga a fala da pessoa deste turno (a conversa é travada antes: ordem conversas → ...). A geração aponta
        para ela com `ON DELETE SET NULL`. Devolve `True` quando a fala **não está mais na conversa** ao fim.

        Se OUTRO turno em voo reaproveitou a mesma fala (M4: reenvio do mesmo texto), ela fica: ela é dele (R3)."""

        await ConversaRepository(sessao).bloquear_da_viagem(id_da_viagem)
        if await GeracaoRepository(sessao).outra_aberta_para_a_mensagem(fala.id, id_da_geracao):
            return False
        await MensagemRepository(sessao).excluir(fala.id)
        return True


def _historico_dentro_do_orcamento(falas: list[Fala], limite_de_caracteres: int) -> list[Fala]:
    """Corta o histórico enviado à IA (AUD-09).

    Cada fala passa por no máximo `LIMITE_DO_TEXTO` caracteres (mensagens antigas
    podem ser maiores) e o conjunto, no máximo `limite_de_caracteres`. Sai primeiro
    o que é mais antigo; a mais recente é a última a ser cortada.
    """

    restante = limite_de_caracteres
    mantidas: list[Fala] = []
    for fala in reversed(falas):
        texto = fala.texto[:LIMITE_DO_TEXTO]
        if len(texto) > restante:
            if not mantidas:
                texto = texto[:restante]
            else:
                break
        if not texto:
            break
        mantidas.append(Fala(quem_escreveu=fala.quem_escreveu, texto=texto))
        restante -= len(texto)
    mantidas.reverse()
    return mantidas


@asynccontextmanager
async def _turno_da_viagem(id_da_viagem: uuid.UUID) -> AsyncIterator[None]:
    """Serializa os turnos da mesma viagem e remove a trava quando ninguém mais a usa."""

    async with _cadastro_de_travas:
        entrada = _travas.get(id_da_viagem)
        if entrada is None:
            entrada = _travas[id_da_viagem] = [asyncio.Lock(), 0]
        entrada[1] += 1
    try:
        async with entrada[0]:
            yield
    finally:
        async with _cadastro_de_travas:
            entrada[1] -= 1
            if entrada[1] <= 0:
                _travas.pop(id_da_viagem, None)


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
    fala_do_usuario: Mensagem | None,
    resposta: Mensagem | None,
    geracao: Geracao,
    chamada: ChamadaIA | None,
    sugestoes: list[str],
    ausencias: list[str],
    avisos: list[str],
    plano: PlanoDeAlteracao | None = None,
    intencao: str | None = None,
    lugares: list[LugarRecomendado] | None = None,
    id_da_lista: uuid.UUID | None = None,
    fala_descartada: bool = False,
    fontes: list[FonteDoTurno] | None = None,
    consultado_em: date | None = None,
) -> TurnoDoAssistenteSaida:
    return TurnoDoAssistenteSaida(
        fala_descartada=fala_descartada,
        conversa=ConversaSaida(
            id=conversa.id,
            id_da_viagem=conversa.id_da_viagem,
            data_criacao=conversa.data_criacao,
            data_atualizacao=conversa.data_atualizacao,
        ),
        mensagem_do_usuario=_mensagem_saida(fala_do_usuario) if fala_do_usuario is not None else None,
        acao_registrada=_ACAO_REGISTRADA.get() if fala_do_usuario is None else None,
        id_da_lista=id_da_lista,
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
        else ChamadaIAResumo(id=chamada.id, resultado=chamada.resultado, codigo_erro=chamada.codigo_erro),
        sugestoes=sugestoes,
        informacoes_ausentes=ausencias,
        avisos=avisos,
        plano=plano,
        intencao=intencao,
        lugares=lugares or [],
        fontes=fontes or [],
        consultado_em=consultado_em if fontes else None,
    )


def _lugar_recomendado(item) -> LugarRecomendado:
    candidato = item.candidato
    return LugarRecomendado(
        numero=item.numero,
        nome=candidato.nome,
        endereco=candidato.endereco,
        categoria=candidato.categoria,
        avaliacao=candidato.avaliacao,
        quantidade_de_avaliacoes=candidato.quantidade_de_avaliacoes,
        faixa_de_preco=preco_legivel(candidato.faixa_de_preco),
        horarios=list(item.horarios),
        url_do_mapa=url_do_lugar(candidato.nome, candidato.endereco, candidato.id_google),
        motivo=item.motivo,
    )



_CLASSIFICACAO_DO_PLANO = {
    "pergunta": "pergunta",
    "recomendacao": "sugestao",
    "informacao_nova": "sugestao",
    "esclarecimento": "esclarecimento",
    "alteracao": "esclarecimento",
}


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


def _e_hotel(candidato) -> bool:
    """O lugar da lista é hospedagem de verdade (tipo principal do Google) ou veio de um pedido de área de hotel."""

    from app.mapas.pesquisa import _HOSPEDAGEM

    return bool(candidato.por_area) or candidato.tipo_principal in _HOSPEDAGEM
