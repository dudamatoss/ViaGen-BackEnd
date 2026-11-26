"""Geração de um rascunho de roteiro. A espera externa fica fora da sessão."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, time as hora, timedelta, timezone

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.configuracao import Configuracao, janela_de_geracao_em_curso
from app.erros import RecursoNaoEncontrado
from app.esquemas.chamada_ia import ChamadaIAResumo
from app.esquemas.geracao import GeracaoSaida
from app.esquemas.geracao_roteiro import DiaGerado, GeracaoDeRoteiroSaida, ParadaGerada
from app.esquemas.proposta import PropostaSaida
from app.ia.cliente import (
    UsoDaGeracao,
    UsoDaSubstituicao,
    prazo_da_substituicao,
    solicitar_geracao,
    solicitar_substituicao,
)
from app.ia.avisos import filtrar_avisos_do_modelo
from app.ia.orcamento import ORCAMENTO_TOTAL_DA_GERACAO_EM_SEGUNDOS, TETO_DA_ASSOCIACAO_EM_SEGUNDOS
from app.servicos.contexto_da_viagem import ContextoDaViagem, ContextoServico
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
from app.ia.prompts.saida import ParadaSubstituta, RespostaEstruturadaInvalida, SaidaDeGeracao
from app.ia.prompts.substituicao import montar_substituicao
from app.ia.texto_gerado import Limpeza, limpar_candidato, limpar_substituta
from app.ia.validacao import (
    MARCADOR_DE_ESTIMATIVA,
    CandidatoRejeitado,
    lugar_da_parada,
    ParadaDescartada,
    permanencia_incoerente,
    sanear_candidato,
    validar_candidato,
    viagem_fora_dos_limites,
)
from app.mapas.erros import (
    ChaveDoGoogleMapsAusente,
    CotaDoGoogleExcedida,
    CredenciaisDoGoogleMapsRecusadas,
    ErroDoGoogleMaps,
)
from app.modelos.chamada_ia import ChamadaIA
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.geracao import Geracao
from app.modelos.parada import Parada
from app.modelos.proposta import Proposta
from app.repositorios.chamada_ia import ChamadaIARepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.geracao import GeracaoRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.viagem import ViagemRepository
from app.repositorios.paginacao import listar_todas
from app.esquemas.parada import TIPOS_SEM_LUGAR
from app.mapas.identificacao import exige_lugar
from app.mapas.resolucao import tipo_corrigido
from app.servicos.acesso import bloquear_proposta
from app.servicos.alternativas_reais import candidatos_reais
from app.servicos.identificacao_de_parada import IdentificacaoDeParada, ResultadoDaAssociacao

_registro = logging.getLogger("viagen.ia")
_ABERTAS = ("pendente", "em_andamento")
_FORNECEDOR = "openai"
_MOTIVO = "gerar_roteiro"
_MOTIVO_DA_SEGUNDA_TENTATIVA = "corrigir_roteiro"
# Uma única rodada de nova sugestão (decisão D2) e no máximo 8 vagas por rodada: limita tokens e prazo.
_VAGAS_NO_MAXIMO = 8
_AVISO_COTA = (
    "O limite de consultas ao mapa foi atingido. Alguns locais não puderam ser confirmados e aparecem "
    "como \"Local não confirmado\"."
)
_AVISO_MAPA = (
    "O mapa não respondeu a todas as consultas. Alguns locais não puderam ser confirmados e aparecem "
    "como \"Local não confirmado\"."
)
_AVISO_SEM_TEMPO = (
    "O tempo da geração não deixou espaço para sugerir outras opções às atividades sem local confirmado. "
    "Elas aparecem como \"Local não confirmado\"."
)
_AVISO_TEMPO = (
    "O tempo para confirmar os locais no mapa acabou. Algumas atividades aparecem como "
    "\"Local não confirmado\"."
)
_AVISO_DESCARTE = (
    "{quantidade} atividade(s) sugeridas pela IA foram retiradas do roteiro por estarem fora da cidade do "
    "destino, sem tipo definido ou com horário inválido."
)
_AVISO_SEM_LOCAL = "{quantidade} atividade(s) ficaram sem local confirmado e aparecem como \"Local não confirmado\"."
_AVISO_EDITADO = (
    "Você alterou o rascunho enquanto o assistente confirmava os locais. Por isso as sugestões automáticas de locais "
    "não foram aplicadas e o que você editou foi mantido."
)
_AVISO_ORDEM_EDITADA = "A ordem das atividades não foi reorganizada porque o rascunho foi alterado durante a geração."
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
        solicitar_substituicao=solicitar_substituicao,
    ) -> None:
        self._fabrica = fabrica
        self._configuracao = configuracao
        self._solicitar = solicitar
        self._solicitar_substituicao = solicitar_substituicao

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

        inicio_total = time.monotonic()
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
        # Texto com dado que o ViaGen não verifica (preço, telefone, nota, site) é omitido e o excesso de
        # tamanho é aparado, antes da validação do conteúdo obrigatório (tipo e atividade principal).
        saida_limpa, avisos_de_texto = limpar_candidato(uso.saida)
        uso = replace(uso, saida=saida_limpa)
        descartes: list[ParadaDescartada] = []
        try:
            # Defeito pontual (cidade fora do destino, horário ruim, sobreposição) retira só a parada e a
            # geração paga segue; só o problema estrutural bloqueia. Ver `sanear_candidato`.
            saneada, descartes = sanear_candidato(contexto, uso.saida)
            uso = replace(uso, saida=saneada)
            validar_candidato(contexto, uso.saida, parcial=True)
        except CandidatoRejeitado as erro:
            # `ausencias` é o tamanho de `informacoes_ausentes` DECLARADAS pelo modelo (não é regra de
            # validação). `detalhe` traz só nomes de cidade e contagens, sem dado pessoal.
            _registro.warning(
                "candidato recusado codigo=%s dias=%s paradas=%s ausencias=%s detalhe=%s",
                erro.codigo,
                len(uso.saida.candidato.dias),
                sum(len(dia.paradas) for dia in uso.saida.candidato.dias),
                len(uso.saida.informacoes_ausentes),
                erro.detalhe,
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
            saida, pendentes = await self._gravar(
                id_do_solicitante,
                id_da_viagem,
                geracao_id,
                contexto,
                uso,
                inicio,
                avisos_de_texto,
                descartes,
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
        antes = sum(len(dia.paradas) for dia in saida.dias)
        if pendentes:
            saida = await self._segunda_tentativa(
                id_do_solicitante, id_da_viagem, geracao_id, contexto, saida, pendentes, inicio_total
            )
        recuperadas = sum(len(dia.paradas) for dia in saida.dias) - antes
        saida = await self._renumerar(id_do_solicitante, id_da_viagem, saida)
        saida = _com_aviso_de_descarte(saida, len(descartes) - max(recuperadas, 0))
        return _com_aviso_de_local(saida)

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
        avisos_de_texto: list[str],
        descartes: list[ParadaDescartada] | None = None,
    ) -> tuple[GeracaoDeRoteiroSaida, list["_Vaga"]]:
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
            # T14-06 (entrega 2): o rascunho é confirmado ANTES de falar com o Google. A geração segue `em_andamento`
            # (aponta para a proposta, mas só fecha no fim) e nenhuma conexão fica aberta durante a espera externa.
            geracao.id_proposta_gerada = proposta.id
            geracao.codigo_erro = None
            await GeracaoRepository(sessao).atualizar(geracao)
            await sessao.commit()
            try:
                associacao, aviso_do_mapa = await _associar_lugares(
                    sessao,
                    self._configuracao,
                    id_da_viagem,
                    paradas,
                    ate=time.monotonic() + TETO_DA_ASSOCIACAO_EM_SEGUNDOS,
                )
                # B1: o modo sem transação só confirma ANTES de cada chamada ao Google; a última ligação de lugar fica
                # pendente. Confirma já, para não segurar linha de `paradas` (roteiro) ao pedir a proposta (ordem
                # global: propostas antes do roteiro; senão a exclusão do rascunho forma um ciclo com esta sessão).
                await sessao.commit()
                # Trava a proposta (ordem global: propostas antes da geração) e só então fecha a geração. Se a pessoa
                # excluiu o rascunho nesse meio-tempo, não há o que entregar.
                try:
                    await bloquear_proposta(propostas, proposta.id)
                except RecursoNaoEncontrado:
                    # R1: se foi a VIAGEM que saiu (a geração saiu junto, em cascata), o caminho é o de viagem indisponível.
                    if (
                        not await ViagemRepository(sessao).pertence_ao_usuario(id_da_viagem, id_do_solicitante)
                        or await GeracaoRepository(sessao).buscar_da_viagem(geracao.id, id_da_viagem) is None
                    ):
                        raise
                    geracao.status_geracao = "falhou"
                    geracao.codigo_erro = "rascunho_removido"
                    geracao.id_proposta_gerada = None
                    geracao.data_fim = _agora()
                    await GeracaoRepository(sessao).atualizar(geracao)
                    await sessao.commit()
                    return _resultado(geracao, chamada, None, []), []
                geracao.status_geracao = "concluida"
                geracao.data_fim = _agora()
                await GeracaoRepository(sessao).atualizar(geracao)
                await sessao.commit()
            except (IntegrityError, OperationalError):
                await sessao.rollback()
                await self._descartar_rascunho(id_da_viagem, proposta.id)
                raise
            # Avisos do SISTEMA (mapa, cota, tempo, texto omitido) vêm ANTES dos do modelo: o Frontend
            # mostra só os primeiros e os do modelo podem ser muitos (R1).
            avisos = [*avisos_de_texto]
            if aviso_do_mapa:
                avisos.insert(0, aviso_do_mapa)
            # Os avisos do modelo passam por um filtro: sem termo interno (backend, Google Places, validação,
            # API, JSON) e sem fragmento solto. Eram lidos pelo viajante e confundiam.
            avisos.extend(
                filtrar_avisos_do_modelo(
                    [
                        *uso.saida.avisos,
                        *(aviso.mensagem for aviso in uso.saida.candidato.avisos),
                        *uso.saida.informacoes_ausentes,
                    ]
                )
            )
            # Sem segunda tentativa se o mapa não respondeu: ela só repetiria a falha e gastaria a OpenAI.
            vagas = []
            if (
                associacao is not None
                and not associacao.cota_esgotada
                and not associacao.falhas_do_google
                and not associacao.tempo_esgotado
            ):
                dia_de = {dia.id: dia.numero_do_dia for dia in dias}
                vagas = [
                    _vaga(parada, dia_de[parada.id_do_dia]) for parada in associacao.nao_confirmadas
                ]
                # Paradas descartadas por cidade fora do destino também pedem outra sugestão (mesma rodada).
                dia_id = {dia.numero_do_dia: dia.id for dia in dias}
                # D2: a vaga copia o horário da parada retirada; só nasce se a janela não colidir com uma
                # parada mantida (nem com outra vaga já aceita). Se colidir, só fica retirada, com aviso.
                ocupadas: dict[uuid.UUID, list[tuple[hora, hora]]] = {}
                for parada in paradas:
                    if parada.hora_de_inicio is not None and parada.hora_de_fim is not None:
                        ocupadas.setdefault(parada.id_do_dia, []).append((parada.hora_de_inicio, parada.hora_de_fim))
                for descarte in descartes or []:
                    if not (
                        descarte.motivo in {"cidade", "permanencia"}
                        and descarte.cidade_alvo
                        and descarte.tipo is not None
                        and descarte.numero_do_dia in dia_id
                        and descarte.inicio is not None
                        and descarte.fim is not None
                    ):
                        continue
                    id_do_dia = dia_id[descarte.numero_do_dia]
                    if any(
                        descarte.inicio < fim and inicio < descarte.fim for inicio, fim in ocupadas.get(id_do_dia, [])
                    ):
                        _registro.info("vaga de descarte dispensada: horario colide com parada mantida")
                        continue
                    ocupadas.setdefault(id_do_dia, []).append((descarte.inicio, descarte.fim))
                    vagas.append(_vaga_de_descarte(descarte, id_do_dia))
            resultado = _resultado(
                geracao,
                chamada,
                proposta,
                _dias_saida(dias, paradas),
                uso.saida.texto,
                avisos,
            )
            return resultado, vagas

    async def _segunda_tentativa(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        contexto: ContextoDaViagem,
        saida: GeracaoDeRoteiroSaida,
        vagas: list[_Vaga],
        inicio_total: float,
    ) -> GeracaoDeRoteiroSaida:
        """Uma rodada de nova sugestão só para as atividades sem lugar confirmado (decisão D2).

        A espera da OpenAI ocorre com a sessão fechada. Falha da chamada, resposta inválida ou
        sugestão que o Google também não confirma deixam a atividade como estava, sem lugar. Nada é
        inventado e nenhuma coordenada é atribuída por proximidade.
        """

        # Teto de tempo (A2): a rodada só começa se couber, junto com a associação das substitutas, no
        # orçamento total do POST. Senão: aviso e nenhuma chamada paga.
        decorrido = time.monotonic() - inicio_total
        if decorrido + prazo_da_substituicao(self._configuracao) + TETO_DA_ASSOCIACAO_EM_SEGUNDOS > (
            ORCAMENTO_TOTAL_DA_GERACAO_EM_SEGUNDOS
        ):
            _registro.warning("segunda tentativa de locais dispensada por falta de tempo decorrido=%.0f", decorrido)
            return saida.model_copy(update={"avisos": [_AVISO_SEM_TEMPO, *saida.avisos]})
        vagas = vagas[:_VAGAS_NO_MAXIMO]
        usados = [parada.nome_da_parada for dia in saida.dias for parada in dia.paradas]
        itens_das_vagas = [
            {
                "numero_do_dia": vaga.numero_do_dia,
                "ordem_no_dia": vaga.ordem_no_dia,
                "tipo_da_parada": vaga.tipo_da_parada,
                "cidade": vaga.cidade,
                "pais": vaga.pais,
                "hora_de_inicio": vaga.inicio.isoformat() if vaga.inicio else None,
                "hora_de_fim": vaga.fim.isoformat() if vaga.fim else None,
                "nome_recusado": vaga.nome_recusado,
                # Vaga nova: o nome anterior era de outra cidade, não de um lugar não confirmado.
                "motivo": "cidade_fora_do_destino" if vaga.id_da_parada is None else "local_nao_confirmado",
            }
            for vaga in vagas
        ]
        # M3 (Tarefa 13, opção A): lugares que o Google confirma na cidade da vaga viram uma lista permitida para a
        # IA. Falha do mapa não impede a rodada: segue sem lista, como antes.
        destinos_do_contexto = [
            (destino.cidade or destino.nome_destino, destino.place_id_da_cidade, destino.sigla_do_pais)
            for destino in contexto.destinos
        ]
        try:
            reais = await candidatos_reais(self._configuracao, itens_das_vagas, usados, destinos_do_contexto)
        except ErroDoGoogleMaps as erro:
            _registro.warning("candidatos reais indisponiveis tipo=%s", type(erro).__name__)
            reais = {}
        for item in itens_das_vagas:
            lugares = reais.get((int(item["numero_do_dia"]), int(item["ordem_no_dia"])))  # type: ignore[arg-type]
            if lugares:
                item["candidatos_reais"] = [lugar.nome_do_lugar for lugar in lugares]
        # I2: nome escolhido da lista volta ligado ao resultado do Google (Place ID reaproveitado, sem nova busca).
        candidatos = {
            chave: {_normal(lugar.nome_do_lugar): lugar for lugar in lugares} for chave, lugares in reais.items()
        }
        pedido = montar_substituicao(contexto, itens_das_vagas, usados)
        inicio = _agora()
        try:
            uso = await self._solicitar_substituicao(
                self._configuracao,
                instrucoes=pedido.instrucoes,
                entrada=_entrada(pedido),
            )
        except (ErroDaOpenAI, RespostaEstruturadaInvalida) as erro:
            codigo = _CODIGOS.get(type(erro), "resposta_invalida")
            _registro.warning("segunda tentativa de locais falhou codigo=%s", codigo)
            await self._registrar_chamada(id_da_geracao, "falhou", codigo, erro, inicio)
            return saida
        await self._registrar_chamada(id_da_geracao, "concluida", None, uso, inicio)
        escolhidas = _substitutas_validas(uso.saida.substitutas, vagas, usados)
        if not escolhidas:
            _registro.info("segunda tentativa de locais sem sugestao aproveitavel vagas=%s", len(vagas))
            return saida
        try:
            trocadas, editado = await self._aplicar_substitutas(
                id_do_solicitante,
                id_da_viagem,
                saida.proposta.id if saida.proposta is not None else None,
                saida.dias,
                escolhidas,
                candidatos=candidatos,
                ate=min(
                    time.monotonic() + TETO_DA_ASSOCIACAO_EM_SEGUNDOS,
                    inicio_total + ORCAMENTO_TOTAL_DA_GERACAO_EM_SEGUNDOS,
                ),
            )
        except RecursoNaoEncontrado:
            raise
        except (IntegrityError, OperationalError):
            _registro.warning("falha ao gravar a segunda tentativa de locais")
            return saida
        if editado:
            # T14-74: a pessoa mexeu no rascunho durante a rodada. Nada foi gravado; o aviso vale só para esta resposta.
            _registro.info("segunda tentativa de locais dispensada: rascunho editado durante a rodada")
            return _com_rascunho_editado(saida, _AVISO_EDITADO)
        if not trocadas:
            return saida
        existentes = {parada.id for dia in saida.dias for parada in dia.paradas}
        dias = []
        for dia in saida.dias:
            paradas = [trocadas.get(parada.id, parada) for parada in dia.paradas]
            paradas.extend(
                nova
                for identificador, nova in trocadas.items()
                if identificador not in existentes and nova.id_do_dia == dia.id
            )
            paradas.sort(key=lambda item: item.ordem_no_dia)
            dias.append(dia.model_copy(update={"paradas": paradas}))
        return saida.model_copy(update={"dias": dias})

    async def _renumerar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        saida: GeracaoDeRoteiroSaida,
    ) -> GeracaoDeRoteiroSaida:
        """D1: ordens 1..n em cada dia, na sequência do horário, depois de qualquer descarte.

        O resto do sistema (cálculo de trecho, trajeto, operações do assistente) exige ordens contínuas:
        com a lacuna "1, 2, 4" o trecho 2→4 devolveria 409. Sem lacuna, não grava nada.
        """

        id_da_proposta = saida.proposta.id if saida.proposta is not None else None
        novas: dict[uuid.UUID, int] = {}
        for dia in saida.dias:
            sequencia = sorted(dia.paradas, key=lambda p: (p.hora_de_inicio or hora.min, p.ordem_no_dia))
            for posicao, parada in enumerate(sequencia, start=1):
                if parada.ordem_no_dia != posicao:
                    novas[parada.id] = posicao
        if not novas:
            return saida
        try:
            async with self._fabrica() as sessao:
                if not await ViagemRepository(sessao).pertence_ao_usuario(id_da_viagem, id_do_solicitante):
                    raise RecursoNaoEncontrado()
                repositorio = ParadaRepository(sessao)
                if id_da_proposta is not None:
                    # T14-74: trava a proposta e confere que o roteiro continua como a geração o deixou; se a pessoa
                    # mexeu, não reordena (a ordem dela vale).
                    try:
                        proposta = await bloquear_proposta(PropostaRepository(sessao), id_da_proposta)
                    except RecursoNaoEncontrado:
                        return _com_rascunho_editado(saida, _AVISO_ORDEM_EDITADA)
                    # R2/R7: mesma conferência da 2ª rodada (status, vigência e o rascunho inteiro, horários incluídos).
                    if not _ainda_e_rascunho(proposta) or await _dias_gravados(sessao, id_da_proposta) != saida.dias:
                        return _com_rascunho_editado(saida, _AVISO_ORDEM_EDITADA)
                paradas = [await repositorio.buscar_por_id(identificador) for identificador in novas]
                paradas = [parada for parada in paradas if parada is not None]
                # Duas fases por causa da unicidade (id_do_dia, ordem_no_dia).
                for indice, parada in enumerate(paradas, start=1):
                    parada.ordem_no_dia = 1000 + indice
                await sessao.flush()
                for parada in paradas:
                    parada.ordem_no_dia = novas[parada.id]
                await sessao.commit()
        except (IntegrityError, OperationalError):
            _registro.warning("falha ao renumerar a ordem das paradas")
            return saida
        dias = []
        for dia in saida.dias:
            paradas = [p.model_copy(update={"ordem_no_dia": novas.get(p.id, p.ordem_no_dia)}) for p in dia.paradas]
            paradas.sort(key=lambda p: p.ordem_no_dia)
            dias.append(dia.model_copy(update={"paradas": paradas}))
        return saida.model_copy(update={"dias": dias})

    async def _registrar_chamada(
        self,
        id_da_geracao: uuid.UUID,
        resultado: str,
        codigo: str | None,
        origem: UsoDaSubstituicao | ErroDaOpenAI | None,
        inicio: datetime,
    ) -> None:
        """Grava a custo da segunda chamada num commit próprio, antes de qualquer outra escrita."""

        origem_da_chamada = origem if isinstance(origem, (UsoDaSubstituicao, ErroDaOpenAI)) else None
        async with self._fabrica() as sessao:
            await ChamadaIARepository(sessao).adicionar(
                _chamada(
                    id_da_geracao,
                    resultado,
                    codigo,
                    origem_da_chamada,
                    inicio,
                    ordem=2,
                    motivo=_MOTIVO_DA_SEGUNDA_TENTATIVA,
                )
            )
            await sessao.commit()

    async def _aplicar_substitutas(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID | None,
        dias_da_geracao: list[DiaGerado],
        escolhidas: list[tuple[_Vaga, ParadaSubstituta]],
        *,
        candidatos: dict[tuple[int, int], dict[str, object]] | None = None,
        ate: float | None = None,
    ) -> tuple[dict[uuid.UUID, ParadaGerada], bool]:
        """Troca a atividade, procura o lugar e só mantém a troca onde o Google confirmou.

        T14-06 (entrega 2) e T14-74, em três tempos, **nenhum com transação aberta durante o Google**:
        1. leitura curta das paradas e montagem de **cópias** fora da sessão, já com o texto das substitutas;
        2. o Google resolve o lugar das cópias (`so_resolver`: grava só o catálogo `lugares`);
        3. uma transação curta trava a proposta, confere que o rascunho continua exatamente como a geração o deixou
           e aplica. Se a pessoa o alterou (ou excluiu), **nada é gravado** e o segundo valor devolvido é `True`.
        """

        if id_da_proposta is None:
            return {}, False
        copias: dict[uuid.UUID, Parada] = {}
        novas: set[uuid.UUID] = set()
        async with self._fabrica() as sessao:
            if not await ViagemRepository(sessao).pertence_ao_usuario(id_da_viagem, id_do_solicitante):
                raise RecursoNaoEncontrado()
            repositorio = ParadaRepository(sessao)
            for vaga, nova in escolhidas:
                if vaga.id_da_parada is None:
                    # Vaga de parada descartada: nasce no horário e na cidade da vaga. Se o Google não confirmar a
                    # sugestão, ela nunca chega ao banco.
                    copia = Parada(
                        id=uuid.uuid4(),
                        id_do_dia=vaga.id_do_dia,
                        ordem_no_dia=vaga.ordem_no_dia,
                        cidade=vaga.cidade,
                        pais=vaga.pais,
                        hora_de_inicio=vaga.inicio,
                        hora_de_fim=vaga.fim,
                        horario_visita="ainda_nao_verificado",
                        nome_da_parada=nova.nome_da_parada,
                    )
                    novas.add(copia.id)
                else:
                    real = await repositorio.buscar_por_id(vaga.id_da_parada)
                    if real is None:
                        continue
                    copia = Parada(
                        id=real.id,
                        id_do_dia=real.id_do_dia,
                        ordem_no_dia=real.ordem_no_dia,
                        cidade=real.cidade,
                        pais=real.pais,
                        hora_de_inicio=real.hora_de_inicio,
                        hora_de_fim=real.hora_de_fim,
                        horario_visita=real.horario_visita,
                        nome_da_parada=real.nome_da_parada,
                    )
                _aplicar_substituta(copia, nova, _candidato_da_vaga(candidatos, vaga, nova))
                copias[copia.id] = copia
        if not copias:
            return {}, False
        async with self._fabrica() as sessao:
            identificacao = IdentificacaoDeParada.da_sessao(sessao, self._configuracao, so_resolver=True)
            try:
                associacao = await identificacao.associar(id_da_viagem, list(copias.values()), ate=ate)
            except ErroDoGoogleMaps as erro:
                _registro.warning("segunda tentativa: mapa falhou tipo=%s", type(erro).__name__)
                return {}, False
            await sessao.commit()  # o catálogo `lugares` vale por si; as paradas só mudam no passo 3
        # Chegada, deslocamento e livre não passam por confirmação de lugar: valem como estão.
        confirmadas = set(associacao.confirmadas) | {
            identificador for identificador, copia in copias.items() if copia.tipo_da_parada in TIPOS_SEM_LUGAR
        }
        async with self._fabrica() as sessao:
            if not await ViagemRepository(sessao).pertence_ao_usuario(id_da_viagem, id_do_solicitante):
                raise RecursoNaoEncontrado()
            try:
                proposta = await bloquear_proposta(PropostaRepository(sessao), id_da_proposta)
            except RecursoNaoEncontrado:
                return {}, True
            if not _ainda_e_rascunho(proposta):
                return {}, True  # R2: aprovada ou vigente: o roteiro já é da pessoa
            if await _dias_gravados(sessao, id_da_proposta) != dias_da_geracao:
                return {}, True
            repositorio = ParadaRepository(sessao)
            aplicadas: dict[uuid.UUID, Parada] = {}
            for identificador, copia in copias.items():
                if identificador not in confirmadas:
                    continue
                ligado = identificacao.ligacoes.get(identificador)
                if identificador in novas:
                    parada = Parada(
                        id=identificador,
                        id_do_dia=copia.id_do_dia,
                        ordem_no_dia=copia.ordem_no_dia,
                        cidade=copia.cidade,
                        pais=copia.pais,
                        hora_de_inicio=copia.hora_de_inicio,
                        hora_de_fim=copia.hora_de_fim,
                        horario_visita=copia.horario_visita,
                        nome_da_parada=copia.nome_da_parada,
                    )
                    _copiar_campos(parada, copia)
                    parada.id_lugar = ligado.id if ligado is not None else None
                    await repositorio.adicionar(parada)
                else:
                    parada = await repositorio.buscar_por_id(identificador)
                    if parada is None:
                        continue
                    _copiar_campos(parada, copia)
                    parada.id_lugar = ligado.id if ligado is not None else None
                    await repositorio.atualizar(parada)
                aplicadas[identificador] = parada
            gerada = {identificador: _parada_gerada(parada) for identificador, parada in aplicadas.items()}
            await sessao.commit()
            return gerada, False

    async def _descartar_rascunho(self, id_da_viagem: uuid.UUID, id_da_proposta: uuid.UUID) -> None:
        """Falha de banco depois de o rascunho ser confirmado: não deixa rascunho pela metade (ordem: proposta, cascata)."""

        try:
            async with self._fabrica() as sessao:
                propostas = PropostaRepository(sessao)
                if await propostas.pertence_a_viagem(id_da_proposta, id_da_viagem):
                    await bloquear_proposta(propostas, id_da_proposta)
                    await propostas.excluir(id_da_proposta)
                    await sessao.commit()
        except Exception:  # noqa: BLE001 - melhor esforço; o erro original segue
            _registro.warning("rascunho incompleto nao foi removido")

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
    origem: UsoDaGeracao | UsoDaSubstituicao | ErroDaOpenAI | None,
    inicio: datetime,
    *,
    ordem: int = 1,
    motivo: str = _MOTIVO,
) -> ChamadaIA:
    modelo = _modelo(origem)
    enviado, reusado, recebido = _contagens(origem)
    return ChamadaIA(
        id_geracao=id_da_geracao,
        ordem_da_chamada=ordem,
        fornecedor=_FORNECEDOR,
        modelo=modelo,
        esforco=None,
        modo_de_raciocinio=None,
        motivo=motivo,
        resultado=resultado,
        texto_enviado_para_ia=enviado,
        texto_reusado=reusado,
        texto_resposta=recebido,
        custo_dolar=None,
        codigo_erro=codigo,
        data_inicio=inicio,
        data_fim=_agora(),
    )


def _modelo(origem: UsoDaGeracao | UsoDaSubstituicao | ErroDaOpenAI | None) -> str:
    if isinstance(origem, (UsoDaGeracao, UsoDaSubstituicao)) and origem.modelo:
        return origem.modelo
    nome = getattr(origem, "modelo", None)
    if isinstance(nome, str) and nome.strip():
        return nome.strip()
    return "nao_configurado"


def _contagens(
    origem: UsoDaGeracao | UsoDaSubstituicao | ErroDaOpenAI | None,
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


async def _associar_lugares(
    sessao,
    configuracao: Configuracao,
    id_da_viagem: uuid.UUID,
    paradas: list[Parada],
    *,
    ate: float | None = None,
) -> tuple[ResultadoDaAssociacao | None, str | None]:
    """Liga lugar identificável depois de o rascunho estar confirmado, sem transação aberta durante o Google (T14-06).

    Devolve o resultado e, se o Google falhou, o aviso para a pessoa. Falha do Google não derruba o
    rascunho, mas **não é engolida**: é registrada e vira aviso ("Local não confirmado"). Erro de
    banco sobe e desfaz tudo.
    """

    try:
        associacao = await IdentificacaoDeParada.da_sessao(
            sessao, configuracao, sem_transacao_no_google=True
        ).associar(id_da_viagem, paradas, ate=ate)
    except ErroDoGoogleMaps as erro:
        # Chave ausente ou recusada é configuração quebrada: nível error, só o tipo.
        nivel = (
            logging.ERROR
            if isinstance(erro, (ChaveDoGoogleMapsAusente, CredenciaisDoGoogleMapsRecusadas))
            else logging.WARNING
        )
        _registro.log(nivel, "associacao de lugar falhou tipo=%s", type(erro).__name__)
        return None, _AVISO_COTA if isinstance(erro, CotaDoGoogleExcedida) else _AVISO_MAPA
    if associacao.cota_esgotada:
        _registro.warning("associacao de lugar parou na cota do google falhas=%s", associacao.falhas_do_google)
        return associacao, _AVISO_COTA
    if associacao.falhas_do_google:
        _registro.warning("associacao de lugar com falhas do google falhas=%s", associacao.falhas_do_google)
        return associacao, _AVISO_MAPA
    if associacao.tempo_esgotado:
        _registro.warning("associacao de lugar parou no teto de tempo")
        return associacao, _AVISO_TEMPO
    return associacao, None


@dataclass(frozen=True)
class _Vaga:
    """Atividade que deveria ter lugar e não teve. O horário é da vaga e não muda na nova sugestão."""

    id_da_parada: uuid.UUID | None  # None = parada descartada na validação: ainda não existe no banco
    numero_do_dia: int
    ordem_no_dia: int
    tipo_da_parada: str | None
    nome_recusado: str
    cidade: str
    pais: str
    inicio: hora | None
    fim: hora | None
    id_do_dia: uuid.UUID | None = None  # só nas vagas novas: onde criar a parada


def _vaga(parada: Parada, numero_do_dia: int) -> _Vaga:
    return _Vaga(
        id_da_parada=parada.id,
        numero_do_dia=numero_do_dia,
        ordem_no_dia=parada.ordem_no_dia,
        tipo_da_parada=parada.tipo_da_parada,
        nome_recusado=parada.nome_da_parada,
        cidade=parada.cidade,
        pais=parada.pais,
        inicio=parada.hora_de_inicio,
        fim=parada.hora_de_fim,
    )


def _vaga_de_descarte(descarte: ParadaDescartada, id_do_dia: uuid.UUID) -> _Vaga:
    """Parada descartada por cidade fora do destino vira vaga na cidade CERTA, no mesmo horário."""

    return _Vaga(
        id_da_parada=None,
        numero_do_dia=descarte.numero_do_dia,
        ordem_no_dia=descarte.ordem_no_dia,
        tipo_da_parada=descarte.tipo,
        nome_recusado=descarte.nome,
        cidade=descarte.cidade_alvo or descarte.cidade,
        pais=descarte.pais_alvo or "",
        inicio=descarte.inicio,
        fim=descarte.fim,
        id_do_dia=id_do_dia,
    )


def _com_aviso_de_descarte(saida: GeracaoDeRoteiroSaida, quantidade: int) -> GeracaoDeRoteiroSaida:
    if quantidade <= 0 or saida.geracao.status_geracao != "concluida":
        return saida
    return saida.model_copy(
        update={"avisos": [_AVISO_DESCARTE.format(quantidade=quantidade), *saida.avisos]}
    )


def _com_aviso_de_local(saida: GeracaoDeRoteiroSaida) -> GeracaoDeRoteiroSaida:
    """Conta o que ficou sem lugar depois de tudo e avisa. Deslocamento, chegada e livre não contam."""

    sem_local = sum(
        1
        for dia in saida.dias
        for parada in dia.paradas
        if parada.id_lugar is None and exige_lugar(parada.tipo_da_parada, parada.nome_da_parada)
    )
    if not sem_local or saida.geracao.status_geracao != "concluida":
        return saida
    return saida.model_copy(
        update={"avisos": [_AVISO_SEM_LOCAL.format(quantidade=sem_local), *saida.avisos]}
    )


def _substitutas_validas(
    candidatas: list[ParadaSubstituta],
    vagas: list[_Vaga],
    usados: list[str],
) -> list[tuple[_Vaga, ParadaSubstituta]]:
    """Casa cada sugestão com a vaga pedida. Descarta o que não obedece o pedido."""

    por_vaga = {(vaga.numero_do_dia, vaga.ordem_no_dia): vaga for vaga in vagas}
    vistos = {_normal(nome) for nome in usados} | {_normal(vaga.nome_recusado) for vaga in vagas}
    escolhidas: list[tuple[_Vaga, ParadaSubstituta]] = []
    limpeza = Limpeza()
    for candidata in candidatas:
        vaga = por_vaga.pop((candidata.numero_do_dia, candidata.ordem_no_dia), None)
        if vaga is None or candidata.tipo_da_parada != vaga.tipo_da_parada:
            continue
        if _normal(candidata.nome_da_parada) in vistos:
            continue
        limpa = limpar_substituta(candidata, limpeza)
        if not limpa.atividade_principal:
            continue
        comentario = limpa.comentario
        if not comentario.startswith(MARCADOR_DE_ESTIMATIVA):
            comentario = f"{MARCADOR_DE_ESTIMATIVA}. {comentario}"
        vistos.add(_normal(limpa.nome_da_parada))
        escolhidas.append((vaga, limpa.model_copy(update={"comentario": comentario[:1000]})))
    return escolhidas


def _normal(texto: str) -> str:
    return " ".join(texto.casefold().split())


_CAMPOS_DA_SUBSTITUTA = (
    "nome_da_parada",
    "tipo_da_parada",
    "atividade_principal",
    "descricao",
    "destaques",
    "dicas",
    "comentario",
    "nome_local",
    "resultado_candidato",
)


def _copiar_campos(destino: Parada, origem: Parada) -> None:
    for campo in _CAMPOS_DA_SUBSTITUTA:
        setattr(destino, campo, getattr(origem, campo))


async def _dias_gravados(sessao: AsyncSession, id_da_proposta: uuid.UUID) -> list[DiaGerado]:
    """O rascunho como está no banco, no mesmo formato de `_dias_saida`, para conferir se alguém mexeu (T14-74)."""

    dias = await listar_todas(DiaRoteiroRepository(sessao).listar, id_da_proposta, DiaRoteiroRepository.LIMITE_MAXIMO)
    paradas = await ParadaRepository(sessao).listar_dos_dias([dia.id for dia in dias])
    return _dias_saida(dias, paradas)


def _ainda_e_rascunho(proposta: Proposta) -> bool:
    return proposta.status_exibicao == "rascunho" and not proposta.atual


def _com_rascunho_editado(saida: GeracaoDeRoteiroSaida, aviso: str) -> GeracaoDeRoteiroSaida:
    return saida.model_copy(
        update={
            "rascunho_editado_durante_a_geracao": True,
            "avisos": [aviso, *(a for a in saida.avisos if a != aviso)],
        }
    )


def _candidato_da_vaga(candidatos, vaga: "_Vaga", nova: ParadaSubstituta):
    """O resultado do Google da lista de lugares reais, quando a IA copiou o nome de um deles."""

    return (candidatos or {}).get((vaga.numero_do_dia, vaga.ordem_no_dia), {}).get(_normal(nova.nome_da_parada))


def _aplicar_substituta(parada: Parada, nova: ParadaSubstituta, candidato=None) -> None:
    """Horário, ordem, cidade e país da vaga ficam. Tudo que descreve o local é da nova sugestão."""

    parada.nome_da_parada = nova.nome_da_parada
    parada.tipo_da_parada = nova.tipo_da_parada
    parada.atividade_principal = nova.atividade_principal
    parada.descricao = nova.descricao
    parada.destaques = nova.destaques
    parada.dicas = nova.dicas
    parada.comentario = nova.comentario
    parada.id_lugar = None
    parada.nome_local = nova.nome_local
    parada.resultado_candidato = candidato


def _parada_gerada(parada: Parada) -> ParadaGerada:
    return ParadaGerada(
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
        tipo_da_parada=parada.tipo_da_parada,
        atividade_principal=parada.atividade_principal,
        descricao=parada.descricao,
        destaques=parada.destaques,
        dicas=parada.dicas,
    )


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
                # M1 (Tarefa 13): bar/balada que a IA ainda marcar como `livre` vira restaurante, para buscar lugar.
                tipo_da_parada=tipo_corrigido(parada.tipo_da_parada, parada.nome_da_parada),
                atividade_principal=parada.atividade_principal,
                descricao=parada.descricao,
                destaques=parada.destaques,
                dicas=parada.dicas,
                # Tarefa 12: o hotel gerado é sempre uma sugestão do ViaGen (a pessoa o troca pelo assistente).
                origem_da_hospedagem="sugerida" if parada.tipo_da_parada == "hospedagem" else None,
            )
            atividade.nome_local = parada.nome_local  # M2: transitório, só ajuda a busca do lugar
            await paradas_repo.adicionar(atividade)
            paradas.append(atividade)
    return dias, paradas


async def _todas(repositorio: PropostaRepository, id_da_viagem: uuid.UUID) -> list[Proposta]:
    return await listar_todas(repositorio.listar, id_da_viagem, PropostaRepository.LIMITE_MAXIMO)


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
                    tipo_da_parada=parada.tipo_da_parada,
                    atividade_principal=parada.atividade_principal,
                    descricao=parada.descricao,
                    destaques=parada.destaques,
                    dicas=parada.dicas,
                )
                for parada in por_dia.get(dia.id, [])
            ],
        )
        for dia in dias
    ]


def _agora() -> datetime:
    return datetime.now(timezone.utc)
