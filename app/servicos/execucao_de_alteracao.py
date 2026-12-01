"""Executa ou cancela uma confirmação pendente. A IA não escreve no banco."""

import copy
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.configuracao import Configuracao
from app.erros import (
    AcaoIndisponivel,
    CalculoDeRotaRecusado,
    Conflito,
    CoordenadasAusentes,
    ExecucaoRecusada,
    RecursoNaoEncontrado,
)
from app.esquemas.confirmacao import ResultadoDaExecucao
from app.esquemas.deslocamento import PedidoDoDia
from app.servicos.acesso import bloquear_proposta
from app.servicos.contexto_da_viagem import ContextoServico
from app.servicos.lugar_da_viagem import cidade_da_viagem, lugar_verificado_aceito
from app.mapas.erros import CotaDoGoogleExcedida, ErroDoGoogleMaps
from app.esquemas.lugar import TETO_DE_CIDADE_E_PAIS, TETO_DO_ENDERECO, TETO_DO_NOME, aparar
from app.modelos.lugar import Lugar
from app.modelos.mensagem import Mensagem
from app.modelos.parada import Parada
from app.repositorios.confirmacao import ConfirmacaoRepository
from app.repositorios.conversa import ConversaRepository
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
    aplicar_varias,
)
from app.repositorios.trecho_da_hospedagem import TrechoDaHospedagemRepository
from app.repositorios.paginacao import listar_todas
from app.servicos.confirmacao_de_alteracao import operacoes_da_linha, plano_da_linha
from app.servicos.deslocamento import DeslocamentoServico
from app.servicos.estado_do_roteiro import estado_do_roteiro
from app.servicos.identificacao_de_parada import IdentificacaoDeParada

_registro = logging.getLogger(__name__)
_MOTIVO_COTA = " O limite de consultas ao mapa foi atingido."
_MOTIVO_MAPA = " O mapa não respondeu a todas as consultas."
_MOTIVO_BANCO = " Não foi possível salvar a confirmação do local."
_CALCULO_INDISPONIVEL = (
    "Os deslocamentos afetados precisam ser recalculados. O cálculo pode ser tentado de novo."
)
_DIAS_NO_MAXIMO_POR_EXECUCAO = 5  # teto de dias medidos (1 chamada ao Routes por cadeia) em uma confirmação
_SO_PONTAS = frozenset({"definir_hospedagem", "definir_aeroporto_chegada", "definir_aeroporto_saida"})


@dataclass
class _Medicao:
    """O que o recálculo da execução fez: o estado, a frase e os dias medidos, pendentes e com falha."""

    estado: str
    aviso: str
    recalculados: list[uuid.UUID] = field(default_factory=list)
    desatualizados: list[uuid.UUID] = field(default_factory=list)
    com_falha: list[uuid.UUID] = field(default_factory=list)


# Operações que trazem um lugar a validar contra a viagem (a hospedagem e os aeroportos entram como as demais).
_COM_CIDADE = frozenset(
    {"adicionar_parada", "substituir_lugar", "definir_hospedagem", "definir_aeroporto_chegada", "definir_aeroporto_saida"}
)


def _valida_cidade(item) -> bool:
    """Só há cidade a conferir quando a operação traz um lugar. Aeroporto só com hora (ajustar_saida) não traz."""

    if item.tipo not in _COM_CIDADE:
        return False
    if item.tipo in ("definir_aeroporto_chegada", "definir_aeroporto_saida"):
        return item.lugar_verificado is not None or item.id_do_lugar is not None
    return True


def _cidade_aceita(contexto, item) -> bool:
    """A mesma regra do plano (D12/D14): lugar verificado vale pela cidade do Google ou por até 100 km das paradas."""

    verificado = item.lugar_verificado
    if verificado is None:
        return cidade_da_viagem(contexto, item.cidade or "")
    # Q3: hotel e aeroporto não aceitam a cidade de partida como "da viagem" (a mesma regra do plano).
    com_partida = item.tipo not in ("definir_hospedagem", "definir_aeroporto_chegada", "definir_aeroporto_saida")
    return lugar_verificado_aceito(
        contexto, verificado.cidade, verificado.pais, verificado.latitude, verificado.longitude, verificado.sigla_do_pais,
        com_partida=com_partida,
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
            mensagem = MENSAGEM_DE_CANCELAMENTO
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
            # T14-71: ordem de locks conversas -> confirmações -> propostas. Depois do lock a leitura do roteiro já
            # enxerga qualquer edição manual que tenha terminado antes; as que vierem depois esperam este commit.
            await bloquear_proposta(PropostaRepository(sessao), proposta.id)
            # E5-R7: uma troca da proposta vigente (`definir_atual`) pode ter terminado entre a primeira conferência e o lock.
            exibida = await PropostaRepository(sessao).buscar_exibida(id_da_viagem)
            if exibida is None or exibida.id != linha.id_proposta:
                raise ExecucaoRecusada(MENSAGEM_PROPOSTA, "proposta_trocada")
            _dias_orm, paradas_orm, alvos = await _carregar_alvos(sessao, linha.id_proposta)
            if estado_do_roteiro(proposta.id, alvos) != linha.estado:
                raise ExecucaoRecusada(MENSAGEM_ROTEIRO_MUDOU, "roteiro_mudou")
            operacoes = operacoes_da_linha(linha)
            if any(_valida_cidade(item) for item in operacoes):
                # A mesma regra do plano (ia.validacao.cidade_da_viagem, sobre o mesmo contexto): antes a
                # execução usava um conjunto menor de cidades e recusava com 409 um plano já validado (A9).
                contexto = await ContextoServico(sessao).montar_para_conversa(id_do_usuario, id_da_viagem)
                for item in operacoes:
                    if _valida_cidade(item) and not _cidade_aceita(contexto, item):
                        raise ExecucaoRecusada(MENSAGEM_CIDADE, "cidade")
            # Lugar de candidato verificado: criado ou reaproveitado AQUI, na transação da execução. Preparar o
            # cartão não grava nada no catálogo.
            operacoes = [await self._com_lugar_do_candidato(sessao, item) for item in operacoes]
            for item in operacoes:
                if item.id_do_lugar is not None and not await LugarRepository(sessao).existe(
                    item.id_do_lugar
                ):
                    raise ExecucaoRecusada(MENSAGEM_LUGAR, "lugar")
            # T17: a assinatura da rota de cada dia ANTES da alteração; depois (e depois da identificação) só os dias cujo plano
            # mudou são recalculados.
            assinaturas_antes = await DeslocamentoServico(sessao).assinaturas_dos_dias(id_do_usuario, id_da_viagem, linha.id_proposta)
            so_pontas = all(item.tipo in _SO_PONTAS for item in operacoes)
            try:
                # Plano composto: todas as operações sobre cópias, em ordem, e uma só sincronização.
                # Qualquer recusa levanta antes de gravar e o conjunto inteiro é descartado (tudo ou nada).
                efeito = (
                    aplicar_varias(operacoes, alvos)
                    if linha.operacoes is not None
                    else aplicar(operacoes[0], alvos)
                )
                if efeito.retirar_trajetos and not so_pontas:
                    # Hotel e aeroporto só mudam as pontas do dia: os trajetos entre atividades continuam válidos (a leitura
                    # segura confere a assinatura). Nada é retirado nesse caso.
                    await self._retirar_trajetos(sessao, paradas_orm, efeito.afetados)
                await self._sincronizar(sessao, paradas_orm, efeito)
                await self._aplicar_na_viagem(sessao, id_da_viagem, operacoes)
                # G3/D12: o trecho de ida/retorno só deixa de valer quando muda o ponto do lado da atividade (a parada trocou de
                # lugar). Trocar o hotel ou o aeroporto, mexer em horário ou reordenar não apaga linha nenhuma: a leitura
                # (`roteiro_completo._trecho_gravado`) só devolve o trecho cujo ponto inicial/final ainda bate com o plano do
                # dia, e o próximo cálculo do dia substitui o resto. Excluir a parada apaga o trecho em cascata no banco.
                await TrechoDaHospedagemRepository(sessao).excluir_das_paradas(
                    [item.id_da_parada for item in operacoes if item.tipo in ("substituir_lugar", "definir_hospedagem") and item.id_da_parada is not None]
                )
            except IntegrityError:
                raise ExecucaoRecusada(MENSAGEM_ORDEM, "ordem") from None
            agora = datetime.now(timezone.utc)
            linha.situacao = "executada"
            linha.data_execucao = agora
            mensagem = _mensagem_de_sucesso(linha, operacoes)
            fala = await self._registrar_fala(sessao, id_da_viagem, mensagem, agora)
            id_da_fala = None if fala is None else fala.id
            mensagem_inicial = mensagem
            await ConfirmacaoRepository(sessao).atualizar(linha)
            try:
                await sessao.commit()
            except IntegrityError:
                raise ExecucaoRecusada(MENSAGEM_ORDEM, "ordem") from None
            plano = plano_da_linha(linha, executada=True)
            dias_das_paradas = [dia.id for dia in efeito.dias if dia.id in efeito.afetados] if not so_pontas else []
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
            substituidas = {
                item.id_da_parada
                for item in operacoes
                if item.tipo == "substituir_lugar" and item.id_da_parada is not None
            }
            novas.extend(sorted(substituidas, key=str))
        sem_local, motivo_do_mapa = await self._identificar(id_da_viagem, novas, substituidas)
        # M4: o plano "depois" é lido DEPOIS da identificação (uma parada nova ganha lugar e muda a rota do dia).
        async with self._fabrica() as sessao_depois:
            assinaturas_depois = await DeslocamentoServico(sessao_depois).assinaturas_dos_dias(id_do_usuario, id_da_viagem, id_proposta)
        mudaram = [identificador for identificador, assinatura in assinaturas_depois.items() if assinaturas_antes.get(identificador) != assinatura]
        ids_para_medir = [i for i in assinaturas_depois if i in mudaram or i in dias_das_paradas]
        medicao = await self._medir_dias(id_do_usuario, id_da_viagem, id_proposta, ids_para_medir, retirar)
        deslocamentos, aviso = medicao.estado, medicao.aviso
        if sem_local:
            nomes = ", ".join(sem_local)
            mensagem = f"{mensagem} Não foi possível confirmar o local no mapa: {nomes}.{motivo_do_mapa or ''}"
        elif motivo_do_mapa:
            mensagem = f"{mensagem}{motivo_do_mapa}"
        if aviso:
            mensagem = f"{mensagem} {aviso}"
        if id_da_fala is not None and mensagem != mensagem_inicial:
            # M7: o aviso de local não confirmado ou de falha do mapa vem depois do commit. Sem isto ele
            # sumia ao recarregar a conversa, que guardava só "foi aplicada".
            await self._completar_fala(id_da_fala, mensagem)
        return ResultadoDaExecucao(
            plano=plano,
            deslocamentos=deslocamentos,
            mensagem=mensagem,
            dias_recalculados=medicao.recalculados,
            dias_desatualizados=medicao.desatualizados,
            dias_com_falha=medicao.com_falha,
        )

    async def _aplicar_na_viagem(self, sessao, id_da_viagem, operacoes) -> None:
        """Aeroporto, hora do voo e antecedência vão para `viagens`. Hora só entra se a pessoa a disse (nunca presumida)."""

        itens = [item for item in operacoes if item.tipo in ("definir_aeroporto_chegada", "definir_aeroporto_saida")]
        # Hora do voo que viajou junto de outra operação (plano no teto de operações): só a hora, nunca o aeroporto.
        itens += [item for item in operacoes if item.registra_voo is not None and item not in itens]
        if not itens:
            return
        repositorio = ViagemRepository(sessao)
        viagem = await repositorio.buscar_por_id(id_da_viagem)
        if viagem is None:
            raise ExecucaoRecusada(MENSAGEM_INVALIDA, "invalida")
        for item in itens:
            chegada = item.tipo == "definir_aeroporto_chegada" if item.registra_voo is None else item.registra_voo == "chegada"
            if item.id_do_lugar is not None and item.registra_voo is None:
                if chegada:
                    viagem.id_lugar_aeroporto_chegada = item.id_do_lugar
                else:
                    viagem.id_lugar_aeroporto_saida = item.id_do_lugar
            if item.hora_do_voo is not None:
                if chegada:
                    viagem.hora_de_chegada = item.hora_do_voo
                else:
                    viagem.hora_de_saida = item.hora_do_voo
            if not chegada and item.antecedencia_em_minutos is not None:
                viagem.antecedencia_da_saida_em_minutos = item.antecedencia_em_minutos
        viagem.data_atualizacao = datetime.now(timezone.utc)
        await repositorio.atualizar(viagem)

    async def _com_lugar_do_candidato(self, sessao, operacao):
        """Operação com `id_do_lugar` do candidato verificado (criando ou reaproveitando o `Lugar`).

        O `id_google` é único no banco. Se outra transação criar o mesmo lugar entre a leitura e a gravação,
        o `INSERT` falha dentro de um savepoint, o lugar existente é relido e a execução segue: a corrida não
        derruba a confirmação nem desfaz o que já foi aplicado.
        """

        dados = operacao.lugar_verificado
        if dados is None or operacao.tipo not in _COM_CIDADE:
            return operacao
        repositorio = LugarRepository(sessao)
        lugar = await repositorio.buscar_por_id_google(dados.id_google)
        if lugar is None:
            candidato = Lugar(
                id_google=dados.id_google,
                nome_do_lugar=aparar(dados.nome_do_lugar, TETO_DO_NOME),
                endereco_completo=aparar(dados.endereco_completo, TETO_DO_ENDERECO),
                cidade=aparar(dados.cidade, TETO_DE_CIDADE_E_PAIS),
                pais=aparar(dados.pais, TETO_DE_CIDADE_E_PAIS),
                sigla_do_pais=dados.sigla_do_pais,
                latitude=dados.latitude,
                longitude=dados.longitude,
                tipo_busca="busca_de_texto_no_google",
            )
            try:
                async with sessao.begin_nested():
                    await repositorio.adicionar(candidato)
                lugar = candidato
            except IntegrityError:
                lugar = await repositorio.buscar_por_id_google(dados.id_google)
                if lugar is None:
                    raise ExecucaoRecusada(MENSAGEM_LUGAR, "lugar") from None
        elif (lugar.latitude is None or lugar.longitude is None) and dados.latitude is not None:
            lugar.latitude, lugar.longitude = dados.latitude, dados.longitude
            await repositorio.atualizar(lugar)
        return operacao.model_copy(update={"id_do_lugar": lugar.id})

    async def _completar_fala(self, id_da_fala: uuid.UUID, texto: str) -> None:
        """Acrescenta o desfecho (mapa, deslocamentos) à fala já gravada. Falha de banco não desfaz a alteração."""

        try:
            async with self._fabrica() as sessao:
                mensagens = MensagemRepository(sessao)
                fala = await mensagens.buscar_por_id(id_da_fala)
                if fala is None:
                    return
                fala.texto_da_mensagem = texto
                await mensagens.atualizar(fala)
                await sessao.commit()
        except SQLAlchemyError:
            _registro.warning("desfecho da alteracao nao gravado na conversa")

    async def _identificar(
        self,
        id_da_viagem: uuid.UUID,
        ids_das_paradas: list[uuid.UUID],
        substituidas: set[uuid.UUID] | None = None,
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
                # T14-06: sem transação aberta durante o Google (a sessão é confirmada antes de cada chamada).
                identificacao = IdentificacaoDeParada.da_sessao(sessao, self._configuracao, sem_transacao_no_google=True)
                associacao = await identificacao.associar(id_da_viagem, paradas)
                await self._reidentificar_substituidas(
                    identificacao, repositorio, associacao, id_da_viagem, substituidas or set()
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

    async def _reidentificar_substituidas(
        self,
        identificacao,
        repositorio,
        associacao,
        id_da_viagem: uuid.UUID,
        substituidas: set[uuid.UUID],
    ) -> None:
        """M6: o tipo herdado da atividade trocada não vale para um lugar de outro tipo.

        Hotel trocado por restaurante, restaurante por balada: o Google não confirma o lugar novo como o
        tipo antigo e a parada ficaria "Local não confirmado" por causa do tipo, não do lugar. Se a
        primeira tentativa não confirmou, o tipo é limpo e a parada segue a regra de parada sem tipo
        (pesquisa por nome, mesma cidade, resultado único). **Se essa tentativa também não confirmar, o
        tipo original é restaurado** (M1): só fica sem tipo quando a regra sem tipo confirmou o lugar. Se
        o Google falhou ou a cota acabou, nada é retentado. Troca vinda de um candidato pesquisado já
        chega ligada pelo `place_id` e não usa este caminho.
        """

        if associacao.cota_esgotada or associacao.falhas_do_google or associacao.tempo_esgotado:
            return
        retentar = [
            parada
            for parada in associacao.nao_confirmadas
            if parada.id in substituidas and parada.tipo_da_parada is not None
        ]
        if not retentar:
            return
        originais = {parada.id: parada.tipo_da_parada for parada in retentar}
        # T14-06: a tentativa sem tipo roda sobre CÓPIAS fora da sessão. Como a identificação confirma a sessão
        # antes de cada chamada ao Google, apagar o tipo na parada gravada o persistiria no meio do caminho. A
        # parada gravada só perde o tipo se a regra sem tipo realmente confirmar o lugar (M1).
        copias = {parada.id: _copia_sem_tipo(parada) for parada in retentar}
        segunda = await identificacao.associar(id_da_viagem, list(copias.values()))
        ainda_sem_lugar = {parada.id for parada in segunda.nao_confirmadas}
        for parada in retentar:
            if parada.id not in ainda_sem_lugar:
                parada.tipo_da_parada = None
                parada.id_lugar = getattr(copias[parada.id], "id_lugar", getattr(parada, "id_lugar", None))
                await repositorio.atualizar(parada)
        ids = set(originais)
        associacao.confirmadas.extend(segunda.confirmadas)
        por_id = {parada.id: parada for parada in retentar}
        associacao.nao_confirmadas = [
            parada for parada in associacao.nao_confirmadas if parada.id not in ids
        ] + [por_id.get(parada.id, parada) for parada in segunda.nao_confirmadas]
        associacao.cota_esgotada = associacao.cota_esgotada or segunda.cota_esgotada
        associacao.tempo_esgotado = associacao.tempo_esgotado or segunda.tempo_esgotado
        associacao.falhas_do_google += segunda.falhas_do_google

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
            parada.origem_da_hospedagem = (
                alvo.origem_da_hospedagem if alvo.tipo_da_parada == "hospedagem" else None
            )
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
                    origem_da_hospedagem=alvo.origem_da_hospedagem if alvo.tipo_da_parada == "hospedagem" else None,
                )
            )

    async def _registrar_fala(self, sessao, id_da_viagem, texto, agora) -> Mensagem | None:
        conversa = await ConversaRepository(sessao).bloquear_da_viagem(id_da_viagem)
        if conversa is None:
            return None
        mensagens = MensagemRepository(sessao)
        fala = Mensagem(
            id_da_conversa=conversa.id,
            ordem_da_mensagem=1 + await mensagens.maior_ordem(conversa.id),
            quem_escreveu="assistente",
            texto_da_mensagem=texto,
            data_envio=agora,
        )
        await mensagens.adicionar(fala)
        conversa.data_atualizacao = agora
        await ConversaRepository(sessao).atualizar(conversa)
        return fala

    async def _medir(self, id_do_usuario, id_da_viagem, id_proposta, dias, retirar):
        medicao = await self._medir_dias(id_do_usuario, id_da_viagem, id_proposta, dias, retirar)
        return medicao.estado, medicao.aviso

    async def _medir_dias(self, id_do_usuario, id_da_viagem, id_proposta, dias, retirar) -> _Medicao:
        """Recalcula só os dias que mudaram (1 chamada ao Routes por cadeia), em sequência e com teto por execução.

        Dia sem o que medir (`AcaoIndisponivel`) não é falha nem entra em `dias_desatualizados`: nunca sairia desse estado.
        Falha do Google ou roteiro que mudou durante o cálculo: o dia fica em `dias_desatualizados` (e `dias_com_falha`).
        """

        if not retirar:
            return _Medicao("preservados", "Os horários mudaram. Os deslocamentos deste dia continuam válidos.")
        if not dias:
            return _Medicao("preservados", "Os deslocamentos já estavam de acordo com o roteiro.")
        medicao = _Medicao("calculados", "Os deslocamentos afetados foram calculados de novo.")
        for posicao, id_do_dia in enumerate(dias):
            if posicao >= _DIAS_NO_MAXIMO_POR_EXECUCAO:
                medicao.desatualizados.append(id_do_dia)  # acima do teto: fica para o cálculo manual do dia
                continue
            try:
                await self._medir_dia(id_do_usuario, id_da_viagem, id_proposta, id_do_dia)
                medicao.recalculados.append(id_do_dia)
            except AcaoIndisponivel:
                continue  # nada mensurável neste dia (faltam locais): sem chamada ao Google, sem falha
            except (ExecucaoRecusada, Conflito):
                # O roteiro mudou durante o cálculo (nada foi gravado) ou outro cálculo do mesmo dia está em andamento: o dia fica
                # desatualizado SEM falha, para o cliente tentar de novo depois.
                medicao.desatualizados.append(id_do_dia)
            except (CalculoDeRotaRecusado, CoordenadasAusentes) as erro:
                medicao.desatualizados.append(id_do_dia)
                medicao.com_falha.append(id_do_dia)
                medicao.aviso = str(erro)
            except Exception:
                _registro.warning("recalculo de deslocamento indisponivel")
                medicao.desatualizados.append(id_do_dia)
                medicao.com_falha.append(id_do_dia)
                medicao.aviso = _CALCULO_INDISPONIVEL
        if medicao.desatualizados:
            medicao.estado = "removidos"  # há dia afetado sem valor exibível (nada foi apagado por isso)
            if not medicao.com_falha:
                medicao.aviso = _CALCULO_INDISPONIVEL
        elif not medicao.recalculados:
            medicao.estado = "removidos"
            medicao.aviso = "Os deslocamentos afetados precisam de locais confirmados para serem calculados."
        return medicao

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


# Hotel ou aeroporto novos mudam a origem/destino de vários dias: os trechos de ida/retorno gravados deixam de valer.
_MUDA_O_PONTO_DO_DIA = frozenset({"definir_hospedagem", "definir_aeroporto_chegada", "definir_aeroporto_saida"})
_COM_OUTRO_EFEITO = frozenset({"adicionar_parada", "substituir_lugar", "reorganizar_sequencia", "transferir_entre_dias"})


MENSAGEM_DE_CANCELAMENTO = "Tudo bem, não alterei o seu roteiro."

_PRINCIPAIS = ("adicionar_parada", "remover_atividade", "substituir_lugar", "transferir_entre_dias", "reorganizar_sequencia")


def _nome_curto(*nomes: str | None) -> str:
    for nome in nomes:
        limpo = " ".join((nome or "").split())
        if limpo:
            return limpo[:80]
    return ""


def _mensagem_natural(linha, operacoes) -> str:
    """Frase curta e natural do que mudou (E2, D15). O nome vem das operações já validadas pelo servidor, nunca do texto livre."""

    por_tipo: dict[str, list] = {}
    for item in operacoes:
        por_tipo.setdefault(item.tipo, []).append(item)
    if linha.tipo == "ajustar_chegada":
        # E2-2: só diz "o dia foi ajustado" se o dia mudou de fato; só o registro da hora do voo (P8) tem a frase do voo.
        mudancas = [item for item in operacoes if item.tipo != "definir_aeroporto_chegada"]
        if not mudancas:
            return "Pronto! O horário do voo foi registrado no seu planejamento."
        dias_afetados = sorted({item.numero_do_dia for item in mudancas if item.numero_do_dia is not None})
        if len(dias_afetados) == 1:
            return f"Pronto! O dia {dias_afetados[0]} foi ajustado à sua chegada."
        return "Pronto! O roteiro foi ajustado à sua chegada."
    horarios = por_tipo.get("alterar_horarios", [])
    dias = sorted({item.numero_do_dia for item in horarios if item.numero_do_dia is not None})
    dia = dias[0] if len(dias) == 1 else None
    if linha.tipo == "deslocar_a_partir_de":
        return f"Pronto! Os horários do dia {dia} foram deslocados." if dia else "Pronto! Os horários foram deslocados."
    if linha.tipo == "ajustar_ritmo":
        return f"Pronto! O ritmo do dia {dia} foi ajustado." if dia else "Pronto! O ritmo do roteiro foi ajustado."
    principais = [tipo for tipo in _PRINCIPAIS if tipo in por_tipo]
    if len(principais) > 1:
        return "Pronto! As alterações foram aplicadas ao seu roteiro."
    if principais:
        tipo = principais[0]
        itens = por_tipo[tipo]
        primeiro = itens[0]
        quantos = len(itens)
        if tipo == "adicionar_parada":
            if quantos > 1:
                return f"Pronto! {quantos} lugares foram adicionados ao seu roteiro."
            nome = _nome_curto(primeiro.nome_novo, primeiro.nome_da_parada)
            onde = f" ao dia {primeiro.numero_do_dia}" if primeiro.numero_do_dia else " ao seu roteiro"
            return f"Pronto! {nome} foi adicionado{onde}." if nome else f"Pronto! O lugar foi adicionado{onde}."
        if tipo == "remover_atividade":
            if quantos > 1:
                return f"Pronto! {quantos} atividades saíram do seu roteiro."
            nome = _nome_curto(primeiro.nome_da_parada)
            return f"Pronto! {nome} saiu do seu roteiro." if nome else "Pronto! A atividade saiu do seu roteiro."
        if tipo == "substituir_lugar":
            if quantos > 1:
                return f"Pronto! {quantos} lugares foram trocados no seu roteiro."
            antigo = _nome_curto(primeiro.nome_da_parada, primeiro.nome_do_lugar_atual)
            novo = _nome_curto(primeiro.nome_novo)
            return f"Pronto! {antigo} foi trocado por {novo}." if antigo and novo else "Pronto! O lugar foi trocado no seu roteiro."
        if tipo == "transferir_entre_dias":
            nome = _nome_curto(primeiro.nome_da_parada)
            destino = primeiro.numero_do_dia_destino
            if quantos == 1 and nome and destino:
                return f"Pronto! {nome} passou para o dia {destino}."
            return "Pronto! As atividades mudaram de dia no seu roteiro."
        return f"Pronto! A ordem das atividades do dia {primeiro.numero_do_dia} foi atualizada." if primeiro.numero_do_dia else "Pronto! A ordem das atividades foi atualizada."
    if horarios:
        if len(horarios) == 1:
            nome = _nome_curto(horarios[0].nome_da_parada)
            return f"Pronto! O horário de {nome} foi atualizado." if nome else "Pronto! O horário foi atualizado."
        return f"Pronto! Os horários do dia {dia} foram atualizados." if dia else "Pronto! Os horários foram atualizados."
    return "Pronto! As alterações foram aplicadas ao seu roteiro."


def _mensagem_de_sucesso(linha, operacoes) -> str:
    """Frase natural do resultado (E2): hospedagem/aeroportos/voo têm a sua; o resto vem de `_mensagem_natural`."""

    tipos = {item.tipo for item in operacoes}
    # Aeroporto sem lugar (só a hora do voo): o que mudou foi o horário, não o aeroporto.
    so_hora = [
        item for item in operacoes
        if item.tipo in ("definir_aeroporto_chegada", "definir_aeroporto_saida") and item.nome_novo is None
    ]
    if so_hora and linha.tipo not in ("ajustar_chegada", "ajustar_saida") and not tipos & (_COM_OUTRO_EFEITO | {"definir_hospedagem"}):
        com_lugar = [item for item in operacoes if item.tipo.startswith("definir_aeroporto") and item.nome_novo is not None]
        if not com_lugar:
            return "Pronto! O horário do voo foi registrado no seu planejamento."
    if linha.tipo in ("ajustar_chegada", "ajustar_saida") and not any(
        item.tipo.startswith("definir_aeroporto") and item.nome_novo is not None for item in operacoes
    ):
        if linha.tipo == "ajustar_saida":
            return "Pronto! O último dia foi ajustado ao seu voo."
        return _mensagem_natural(linha, operacoes)
    if tipos & _MUDA_O_PONTO_DO_DIA and not tipos & _COM_OUTRO_EFEITO:
        if linha.tipo == "ajustar_saida" or ("definir_aeroporto_saida" in tipos and "alterar_horarios" in tipos):
            return "Pronto! O último dia foi ajustado ao seu voo."
        if "definir_hospedagem" in tipos:
            return "Pronto! A hospedagem foi atualizada no seu planejamento."
        if "definir_aeroporto_chegada" in tipos:
            return "Pronto! O aeroporto de chegada foi registrado no seu planejamento."
        return "Pronto! O aeroporto de saída foi registrado no seu planejamento."
    if linha.tipo == "ajustar_saida":
        return "Pronto! O último dia foi ajustado ao seu voo."
    return _mensagem_natural(linha, operacoes)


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
                origem_da_hospedagem=getattr(parada, "origem_da_hospedagem", None),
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


async def _carregar_alvos(sessao, id_da_proposta):
    dias_orm = await _paginar(DiaRoteiroRepository(sessao).listar, id_da_proposta)
    paradas_orm = await ParadaRepository(sessao).listar_dos_dias([dia.id for dia in dias_orm])
    return dias_orm, paradas_orm, _alvos(dias_orm, paradas_orm)


async def _paginar(listar, identificador):
    return await listar_todas(listar, identificador, 100)


def _copia_sem_tipo(parada: Parada) -> Parada:
    """Cópia transitória (fora da sessão) da parada, sem tipo, para a segunda tentativa de identificação (M6)."""

    if isinstance(parada, Parada):
        copia = Parada(**{coluna.key: getattr(parada, coluna.key) for coluna in Parada.__table__.columns})
    else:  # dublê sem ORM (testes)
        copia = copy.copy(parada)
    copia.tipo_da_parada = None
    copia.nome_local = getattr(parada, "nome_local", None)
    return copia
