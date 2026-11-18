"""Executa ou cancela uma confirmação pendente. A IA não escreve no banco."""

import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.configuracao import Configuracao
from app.erros import (
    CalculoDeRotaRecusado,
    CoordenadasAusentes,
    ExecucaoRecusada,
    RecursoNaoEncontrado,
)
from app.esquemas.confirmacao import ResultadoDaExecucao
from app.esquemas.deslocamento import PedidoDoDia
from app.ia.validacao import _compativel, _normalizar
from app.mapas.erros import CotaDoGoogleExcedida, ErroDoGoogleMaps
from app.modelos.mensagem import Mensagem
from app.modelos.parada import Parada
from app.repositorios.confirmacao import ConfirmacaoRepository
from app.repositorios.conversa import ConversaRepository
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.mensagem import MensagemRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.trajeto import TrajetoRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.aplicar_alteracao import (
    MENSAGEM_CANCELADA,
    MENSAGEM_CIDADE,
    MENSAGEM_EXPIRADA,
    MENSAGEM_INVALIDA,
    MENSAGEM_JA_EXECUTADA,
    MENSAGEM_LUGAR,
    MENSAGEM_ORDEM,
    MENSAGEM_PROPOSTA,
    MENSAGEM_ROTEIRO_MUDOU,
    MOTIVOS_DE_RECUSA,
    DiaAlvo,
    ParadaAlvo,
    aplicar,
)
from app.servicos.confirmacao_de_alteracao import operacao_da_linha, plano_da_linha
from app.servicos.deslocamento import DeslocamentoServico
from app.servicos.estado_do_roteiro import estado_do_roteiro
from app.servicos.identificacao_de_parada import IdentificacaoDeParada

_registro = logging.getLogger(__name__)
_MOTIVO_COTA = " O limite de consultas ao mapa foi atingido."
_MOTIVO_MAPA = " O mapa não respondeu a todas as consultas."
_MOTIVO_BANCO = " Não foi possível salvar a confirmação do local."
_CALCULO_INDISPONIVEL = (
    "Os deslocamentos afetados foram retirados. O cálculo pode ser tentado de novo."
)


class ExecucaoDeAlteracao:
    """Confirma ou cancela a linha gravada. O corpo do pedido não escolhe a operação."""

    def __init__(
        self,
        fabrica: async_sessionmaker[AsyncSession],
        configuracao: Configuracao,
        calcular=None,
    ) -> None:
        self._fabrica = fabrica
        self._configuracao = configuracao
        self._calcular = calcular

    @property
    def validade(self) -> timedelta:
        return timedelta(minutes=self._configuracao.viagen_confirmacao_minutos)

    def _expirada(self, linha) -> bool:
        return linha.data_criacao is not None and datetime.now(timezone.utc) > linha.data_criacao + self.validade

    async def listar_pendentes(
        self,
        id_do_usuario: uuid.UUID,
        id_da_viagem: uuid.UUID,
        *,
        limite: int | None = None,
        deslocamento: int = 0,
    ) -> list:
        """Planos ainda confirmáveis. `limite` e `deslocamento` só recortam a resposta da rota (AUD-35)."""

        planos = await self._pendentes_validos(id_do_usuario, id_da_viagem)
        if limite is None:
            return planos
        return planos[deslocamento : deslocamento + limite]

    async def _pendentes_validos(
        self,
        id_do_usuario: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> list:
        async with self._fabrica() as sessao:
            if not await ViagemRepository(sessao).pertence_ao_usuario(id_da_viagem, id_do_usuario):
                raise RecursoNaoEncontrado()
            linhas = await ConfirmacaoRepository(sessao).listar_pendentes(
                id_da_viagem,
                id_do_usuario,
            )
            if not linhas:
                return []
            # Só vale o que ainda pode ser executado: mesma proposta exibida e mesmo estado.
            proposta = await PropostaRepository(sessao).buscar_exibida(id_da_viagem)
            if proposta is None:
                return []
            _dias, _paradas, alvos = await _carregar_alvos(sessao, proposta.id)
            estado = estado_do_roteiro(proposta.id, alvos)
            return [
                plano_da_linha(linha, executada=False, validade=self.validade)
                for linha in linhas
                if linha.id_proposta == proposta.id
                and linha.estado == estado
                and not self._expirada(linha)
            ]

    async def cancelar(
        self,
        id_do_usuario: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_confirmacao: uuid.UUID,
    ) -> ResultadoDaExecucao:
        try:
            return await self._cancelar(id_do_usuario, id_da_viagem, id_da_confirmacao)
        except ExecucaoRecusada as erro:
            raise _com_motivo(erro) from None

    async def confirmar(
        self,
        id_do_usuario: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_confirmacao: uuid.UUID,
    ) -> ResultadoDaExecucao:
        try:
            return await self._confirmar(id_do_usuario, id_da_viagem, id_da_confirmacao)
        except ExecucaoRecusada as erro:
            raise _com_motivo(erro) from None

    async def _cancelar(
        self,
        id_do_usuario: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_confirmacao: uuid.UUID,
    ) -> ResultadoDaExecucao:
        async with self._fabrica() as sessao:
            linha = await self._linha_pendente(sessao, id_do_usuario, id_da_viagem, id_da_confirmacao)
            agora = datetime.now(timezone.utc)
            linha.situacao = "cancelada"
            linha.data_cancelamento = agora
            mensagem = f"{linha.explicacao} A alteração foi cancelada. O roteiro não mudou."
            await self._registrar_fala(sessao, id_da_viagem, mensagem, agora)
            await ConfirmacaoRepository(sessao).atualizar(linha)
            await sessao.commit()
            plano = plano_da_linha(linha, executada=False)
            plano = plano.model_copy(update={"pode_executar": False, "resumo": mensagem})
            return ResultadoDaExecucao(
                plano=plano,
                deslocamentos="preservados",
                mensagem=mensagem,
            )

    async def _confirmar(
        self,
        id_do_usuario: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_confirmacao: uuid.UUID,
    ) -> ResultadoDaExecucao:
        async with self._fabrica() as sessao:
            linha = await self._linha_pendente(sessao, id_do_usuario, id_da_viagem, id_da_confirmacao)
            if self._expirada(linha):
                raise ExecucaoRecusada(MENSAGEM_EXPIRADA, "expirada")
            proposta = await PropostaRepository(sessao).buscar_exibida(id_da_viagem)
            if proposta is None or proposta.id != linha.id_proposta:
                raise ExecucaoRecusada(MENSAGEM_PROPOSTA, "proposta_trocada")
            _dias_orm, paradas_orm, alvos = await _carregar_alvos(sessao, linha.id_proposta)
            if estado_do_roteiro(proposta.id, alvos) != linha.estado:
                raise ExecucaoRecusada(MENSAGEM_ROTEIRO_MUDOU, "roteiro_mudou")
            operacao = operacao_da_linha(linha)
            if operacao.tipo in {"adicionar_parada", "substituir_lugar"}:
                viagem = await ViagemRepository(sessao).buscar_do_usuario(id_da_viagem, id_do_usuario)
                destinos = await _paginar(DestinoRepository(sessao).listar, id_da_viagem)
                if viagem is None or not _cidade_permitida(operacao.cidade or "", viagem, destinos):
                    raise ExecucaoRecusada(MENSAGEM_CIDADE, "cidade")
            if operacao.id_do_lugar is not None and not await LugarRepository(sessao).existe(
                operacao.id_do_lugar
            ):
                raise ExecucaoRecusada(MENSAGEM_LUGAR, "lugar")
            try:
                efeito = aplicar(operacao, alvos)
                if efeito.retirar_trajetos:
                    await self._retirar_trajetos(sessao, paradas_orm, efeito.afetados)
                await self._sincronizar(sessao, paradas_orm, efeito)
            except IntegrityError:
                raise ExecucaoRecusada(MENSAGEM_ORDEM, "ordem") from None
            agora = datetime.now(timezone.utc)
            linha.situacao = "executada"
            linha.data_execucao = agora
            mensagem = f"{linha.explicacao} A alteração foi aplicada ao roteiro."
            await self._registrar_fala(sessao, id_da_viagem, mensagem, agora)
            await ConfirmacaoRepository(sessao).atualizar(linha)
            try:
                await sessao.commit()
            except IntegrityError:
                raise ExecucaoRecusada(MENSAGEM_ORDEM, "ordem") from None
            plano = plano_da_linha(linha, executada=True)
            ids_para_medir = [
                dia.id
                for dia in efeito.dias
                if dia.id in efeito.afetados and len(dia.paradas) >= 2
            ]
            retirar = efeito.retirar_trajetos
            id_proposta = linha.id_proposta
            existentes = {parada.id for parada in paradas_orm}
            novas = [
                parada.id
                for dia in efeito.dias
                if dia.id in efeito.afetados
                for parada in dia.paradas
                if parada.id not in existentes
            ]
            if operacao.tipo == "substituir_lugar" and operacao.id_da_parada is not None:
                novas.append(operacao.id_da_parada)
        sem_local, motivo_do_mapa = await self._identificar(id_da_viagem, novas)
        deslocamentos, aviso = await self._medir(
            id_do_usuario,
            id_da_viagem,
            id_proposta,
            ids_para_medir,
            retirar,
        )
        if sem_local:
            nomes = ", ".join(sem_local)
            mensagem = f"{mensagem} Não foi possível confirmar o local no mapa: {nomes}.{motivo_do_mapa or ''}"
        elif motivo_do_mapa:
            mensagem = f"{mensagem}{motivo_do_mapa}"
        if aviso:
            mensagem = f"{mensagem} {aviso}"
        return ResultadoDaExecucao(plano=plano, deslocamentos=deslocamentos, mensagem=mensagem)

    async def _identificar(
        self,
        id_da_viagem: uuid.UUID,
        ids_das_paradas: list[uuid.UUID],
    ) -> tuple[list[str], str | None]:
        """Parada nova ou trocada passa pela mesma identificação da geração (Places, tipo, cidade).

        Só procura o lugar: não muda ordem, horário nem texto. Devolve os nomes que ficaram sem lugar e,
        quando o mapa foi o motivo, a frase para a mensagem. A alteração já foi gravada: falha do mapa
        (cota, chave, indisponível) **não a desfaz, mas é dita** (M6). Erro de banco é registrado como
        erro e dito, nunca engolido; qualquer outra exceção é bug e sobe.
        """

        if not ids_das_paradas:
            return [], None
        nomes: list[str] = []
        try:
            async with self._fabrica() as sessao:
                repositorio = ParadaRepository(sessao)
                paradas = [
                    parada
                    for parada in [await repositorio.buscar_por_id(item) for item in ids_das_paradas]
                    if parada is not None
                ]
                nomes = [parada.nome_da_parada for parada in paradas]
                associacao = await IdentificacaoDeParada.da_sessao(sessao, self._configuracao).associar(
                    id_da_viagem, paradas
                )
                await sessao.commit()
        except ErroDoGoogleMaps as erro:
            _registro.warning("identificacao da parada alterada: mapa falhou tipo=%s", type(erro).__name__)
            return nomes, _MOTIVO_COTA if isinstance(erro, CotaDoGoogleExcedida) else _MOTIVO_MAPA
        except SQLAlchemyError:
            _registro.exception("identificacao da parada alterada: erro de banco")
            return nomes, _MOTIVO_BANCO
        motivo = None
        if associacao.cota_esgotada:
            motivo = _MOTIVO_COTA
        elif associacao.falhas_do_google:
            motivo = _MOTIVO_MAPA
        return [parada.nome_da_parada for parada in associacao.nao_confirmadas], motivo

    async def _linha_pendente(self, sessao, id_do_usuario, id_da_viagem, id_da_confirmacao):
        if not await ViagemRepository(sessao).pertence_ao_usuario(id_da_viagem, id_do_usuario):
            raise RecursoNaoEncontrado()
        # Ordem de travas igual à do turno do assistente: conversa primeiro, confirmação depois.
        # Invertida, um turno e uma confirmação simultâneos poderiam se travar um ao outro.
        await ConversaRepository(sessao).bloquear_da_viagem(id_da_viagem)
        linha = await ConfirmacaoRepository(sessao).bloquear(id_da_confirmacao)
        if (
            linha is None
            or linha.id_da_viagem != id_da_viagem
            or linha.id_do_usuario != id_do_usuario
        ):
            raise RecursoNaoEncontrado()
        if linha.situacao == "executada":
            raise ExecucaoRecusada(MENSAGEM_JA_EXECUTADA, "ja_executada")
        if linha.situacao == "cancelada":
            raise ExecucaoRecusada(MENSAGEM_CANCELADA, "cancelada")
        if linha.situacao != "pendente":
            raise ExecucaoRecusada(MENSAGEM_INVALIDA, "invalida")
        return linha

    async def _retirar_trajetos(self, sessao, paradas, dias_afetados) -> None:
        ids = [parada.id for parada in paradas if parada.id_do_dia in dias_afetados]
        if not ids:
            return
        repositorio = TrajetoRepository(sessao)
        encontrados = await repositorio.listar_por_saidas(ids)
        for identificador in ids:
            encontrados.extend(await repositorio.listar_por_chegada(identificador))
        vistos = set()
        for trajeto in encontrados:
            if trajeto.id in vistos:
                continue
            vistos.add(trajeto.id)
            await repositorio.excluir(trajeto.id)

    async def _sincronizar(self, sessao, paradas_orm, efeito) -> None:
        desejadas = {
            parada.id: parada
            for dia in efeito.dias
            if dia.id in efeito.afetados
            for parada in dia.paradas
        }
        repositorio = ParadaRepository(sessao)
        removidas = [
            parada
            for parada in paradas_orm
            if parada.id_do_dia in efeito.afetados and parada.id not in desejadas
        ]
        for parada in removidas:
            await repositorio.excluir(parada.id)
        restantes = [parada for parada in paradas_orm if parada not in removidas]
        for indice, parada in enumerate(restantes, start=1):
            if parada.id in desejadas or parada.id_do_dia in efeito.afetados:
                parada.ordem_no_dia = 1000 + indice
        await sessao.flush()
        for parada in restantes:
            alvo = desejadas.get(parada.id)
            if alvo is None:
                continue
            parada.id_do_dia = alvo.id_do_dia
            parada.ordem_no_dia = alvo.ordem_no_dia
            parada.nome_da_parada = alvo.nome_da_parada
            parada.cidade = alvo.cidade
            parada.pais = alvo.pais
            parada.id_lugar = alvo.id_lugar
            parada.hora_de_inicio = alvo.hora_de_inicio
            parada.hora_de_fim = alvo.hora_de_fim
            parada.comentario = alvo.comentario
            parada.tipo_da_parada = alvo.tipo_da_parada
            parada.atividade_principal = alvo.atividade_principal
            parada.descricao = alvo.descricao
            parada.destaques = alvo.destaques
            parada.dicas = alvo.dicas
        await sessao.flush()
        existentes = {parada.id for parada in restantes}
        for alvo in desejadas.values():
            if alvo.id in existentes:
                continue
            await repositorio.adicionar(
                Parada(
                    id=alvo.id,
                    id_do_dia=alvo.id_do_dia,
                    ordem_no_dia=alvo.ordem_no_dia,
                    nome_da_parada=alvo.nome_da_parada,
                    cidade=alvo.cidade,
                    pais=alvo.pais,
                    id_lugar=alvo.id_lugar,
                    hora_de_inicio=alvo.hora_de_inicio,
                    hora_de_fim=alvo.hora_de_fim,
                    horario_visita=alvo.horario_visita,
                    comentario=alvo.comentario,
                    tipo_da_parada=alvo.tipo_da_parada,
                    atividade_principal=alvo.atividade_principal,
                    descricao=alvo.descricao,
                    destaques=alvo.destaques,
                    dicas=alvo.dicas,
                )
            )

    async def _registrar_fala(self, sessao, id_da_viagem, texto, agora) -> None:
        conversa = await ConversaRepository(sessao).bloquear_da_viagem(id_da_viagem)
        if conversa is None:
            return
        mensagens = MensagemRepository(sessao)
        await mensagens.adicionar(
            Mensagem(
                id_da_conversa=conversa.id,
                ordem_da_mensagem=1 + await mensagens.maior_ordem(conversa.id),
                quem_escreveu="assistente",
                texto_da_mensagem=texto,
                data_envio=agora,
            )
        )
        conversa.data_atualizacao = agora
        await ConversaRepository(sessao).atualizar(conversa)

    async def _medir(self, id_do_usuario, id_da_viagem, id_proposta, dias, retirar):
        if not retirar:
            return "preservados", "Os horários mudaram. Os deslocamentos deste dia continuam válidos."
        if not dias:
            return "removidos", _CALCULO_INDISPONIVEL
        try:
            for id_do_dia in dias:
                await self._medir_dia(id_do_usuario, id_da_viagem, id_proposta, id_do_dia)
        except (CalculoDeRotaRecusado, CoordenadasAusentes) as erro:
            return "removidos", str(erro)
        except Exception:
            _registro.warning("recalculo de deslocamento indisponivel")
            return "removidos", _CALCULO_INDISPONIVEL
        return "calculados", "Os deslocamentos afetados foram calculados de novo."

    async def _medir_dia(self, id_do_usuario, id_da_viagem, id_proposta, id_do_dia) -> None:
        if self._calcular is not None:
            await self._calcular(id_do_usuario, id_da_viagem, id_proposta, id_do_dia)
            return
        async with self._fabrica() as sessao:
            await DeslocamentoServico(sessao).calcular_dia(
                id_do_usuario,
                id_da_viagem,
                id_proposta,
                id_do_dia,
                PedidoDoDia(),
                self._configuracao,
            )


def _com_motivo(erro: ExecucaoRecusada) -> ExecucaoRecusada:
    if erro.motivo is None:
        erro.motivo = MOTIVOS_DE_RECUSA.get(str(erro), "invalida")
    return erro


def _alvos(dias_orm, paradas_orm) -> list[DiaAlvo]:
    por_dia: dict[uuid.UUID, list] = {}
    for parada in paradas_orm:
        por_dia.setdefault(parada.id_do_dia, []).append(
            ParadaAlvo(
                id=parada.id,
                id_do_dia=parada.id_do_dia,
                ordem_no_dia=parada.ordem_no_dia,
                nome_da_parada=parada.nome_da_parada,
                cidade=parada.cidade,
                pais=parada.pais,
                id_lugar=parada.id_lugar,
                hora_de_inicio=parada.hora_de_inicio,
                hora_de_fim=parada.hora_de_fim,
                horario_visita=parada.horario_visita,
                comentario=parada.comentario,
                tipo_da_parada=parada.tipo_da_parada,
                atividade_principal=parada.atividade_principal,
                descricao=parada.descricao,
                destaques=parada.destaques,
                dicas=parada.dicas,
            )
        )
    return [
        DiaAlvo(
            id=dia.id,
            numero_do_dia=dia.numero_do_dia,
            data_dia=dia.data_dia,
            paradas=por_dia.get(dia.id, []),
        )
        for dia in dias_orm
    ]


def _cidade_permitida(cidade: str, viagem, destinos) -> bool:
    nomes = {_normalizar(viagem.local_de_partida)}
    for destino in destinos:
        nomes.add(_normalizar(destino.nome_destino))
        if destino.cidade:
            nomes.add(_normalizar(destino.cidade))
    nomes.discard("")
    alvo = _normalizar(cidade)
    return any(_compativel(alvo, nome) for nome in nomes)


async def _carregar_alvos(sessao, id_da_proposta):
    dias_orm = await _paginar(DiaRoteiroRepository(sessao).listar, id_da_proposta)
    paradas_orm = await ParadaRepository(sessao).listar_dos_dias([dia.id for dia in dias_orm])
    return dias_orm, paradas_orm, _alvos(dias_orm, paradas_orm)


async def _paginar(listar, identificador):
    itens = []
    deslocamento = 0
    while True:
        pagina = await listar(identificador, limite=100, deslocamento=deslocamento)
        itens.extend(pagina)
        if len(pagina) < 100:
            return itens
        deslocamento += 100
