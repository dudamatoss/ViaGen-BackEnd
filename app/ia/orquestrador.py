"""Geração de um rascunho de roteiro. A espera externa fica fora da sessão."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, time as hora, timedelta, timezone

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.configuracao import Configuracao, janela_de_geracao_em_curso
from app.erros import ConflitoComCodigo, RecursoNaoEncontrado
from app.esquemas.chamada_ia import ChamadaIAResumo
from app.esquemas.geracao import GeracaoSaida
from app.esquemas.geracao_roteiro import DiaGerado, GeracaoDeRoteiroSaida, ParadaGerada
from app.esquemas.pendencia import Ajuste, Conflito, Diagnostico, ObrigatorioSaida, Pendencia
from app.esquemas.proposta import PropostaSaida
from app.ia.hospedagem_da_geracao import completar_hospedagens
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
from app.mapas.cache import cache_de_coordenadas
from app.ia.ancoras import Ancoras, buscar_ancoras, horarios_dos_pontos
from app.ia.obrigatorios import (
    ResultadoDaGarantia,
    aplicar_refs_de_pontos,
    bloco_do_prompt,
    conflitos_de_distancia,
    garantir_obrigatorios,
    nome_coerente,
    pontos_do_contexto,
)
from app.ia.prompts.comum import PedidoPreparado
from app.ia.prompts.roteiro import montar_geracao
from app.ia.prompts.saida import ParadaSubstituta, RespostaEstruturadaInvalida, SaidaDeGeracao
from app.ia.prompts.substituicao import montar_substituicao
from app.ia.texto_gerado import Limpeza, limpar_candidato, limpar_substituta
from app.mapas.identificacao import compativel
from app.mapas.texto import normalizar
from app.ia.validacao import (
    dias_por_destino,
    MARCADOR_DE_ESTIMATIVA,
    CandidatoRejeitado,
    lugar_da_parada,
    ParadaDescartada,
    permanencia_incoerente,
    sanear_candidato,
    validar_candidato,
    viagem_fora_dos_limites,
)
from app.mapas import medicao
from app.mapas.uso import disjuntor_atual, disjuntor_do_google, orcamento_atual, orcamento_da_geracao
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
from app.repositorios.geracao import PREFIXO_DE_RETOMADA, GeracaoRepository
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
from app.servicos.pendencias import (
    CODIGOS_DE_ERRO_DE_GERACAO_INCOMPLETA,
    SituacaoDoRascunho,
    origem_da_parada,
    situacao_da_proposta,
)

_registro = logging.getLogger("viagen.ia")
_ABERTAS = ("pendente", "em_andamento")
_FORNECEDOR = "openai"
_MOTIVO = "gerar_roteiro"
_MOTIVO_DA_SEGUNDA_TENTATIVA = "corrigir_roteiro"
# Uma única rodada de nova sugestão (decisão D2) e no máximo 8 vagas por rodada: limita tokens e prazo.
_VAGAS_NO_MAXIMO = 24  # T18: sem o teto de 8 da D2; o limite real é a saída da OpenAI (6144 tokens ≈ 24 vagas)
_RODADAS_DE_RECUPERACAO = 3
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
        retomar_pendencias: bool = False,
        ao_retomar: Callable[[uuid.UUID], int] | None = None,
    ) -> GeracaoDeRoteiroSaida:
        """`retomar_pendencias` (T18, explícito): retoma o rascunho bloqueado sem chamar a IA do roteiro inteiro; sem geração
        elegível é 409 `nada_a_retomar` e NUNCA gera do zero. `ao_retomar(id_da_proposta)` aplica o teto de retomadas.

        `ao_devolver_a_aberta` roda quando o pedido só devolve a geração já em curso.

        Nesse caso nada foi chamado nem gravado, então a rota devolve o uso da cota (O6).
        """

        # T18 (BE-A1): medição (requisições ao Google, repetições, cache, tempo por fase) e orçamento próprio do Google da
        # geração, abertos para tudo o que rodar neste POST (inclusive as tarefas em paralelo da identificação).
        limite_do_disjuntor = int(getattr(self._configuracao, "viagen_google_falhas_para_abrir", 8))
        with medicao.medindo() as medida, orcamento_da_geracao(), disjuntor_do_google(limite_do_disjuntor):
            try:
                if retomar_pendencias:
                    return await self._retomar(
                        id_do_solicitante,
                        id_da_viagem,
                        ao_devolver_a_aberta=ao_devolver_a_aberta,
                        ao_retomar=ao_retomar,
                    )
                return await self._gerar(
                    id_do_solicitante, id_da_viagem, ao_devolver_a_aberta=ao_devolver_a_aberta
                )
            finally:
                medida.segundos["total"] = time.monotonic() - medida.inicio
                _registro.info("geracao medicao %s", medida.resumo())

    async def _gerar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        *,
        ao_devolver_a_aberta: Callable[[], None] | None = None,
    ) -> GeracaoDeRoteiroSaida:
        inicio_total = time.monotonic()
        contexto, geracao_id, bloqueio = await self._abrir(id_do_solicitante, id_da_viagem)
        if bloqueio is not None:
            if ao_devolver_a_aberta is not None and bloqueio.geracao.status_geracao in _ABERTAS:
                ao_devolver_a_aberta()
            return bloqueio
        if geracao_id is None or contexto is None:
            raise RecursoNaoEncontrado()
        obrigatorios = pontos_do_contexto(contexto)
        with medicao.fase("ancoras"):
            ancoras, horarios = await self._preparar_ancoras(contexto, obrigatorios)
        pedido = montar_geracao(
            contexto,
            pontos_obrigatorios=bloco_do_prompt(obrigatorios),
            lugares_reais=ancoras.bloco_do_prompt(),
        )
        inicio = _agora()
        relogio = time.perf_counter()
        try:
            medicao.contar_chamada_ia()
            with medicao.fase("ia"):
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
        garantia: ResultadoDaGarantia | None = None
        try:
            # Defeito pontual (cidade fora do destino, horário ruim, sobreposição) retira só a parada e a
            # geração paga segue; só o problema estrutural bloqueia. Ver `sanear_candidato`.
            com_refs = aplicar_refs_de_pontos(uso.saida, obrigatorios, ancoras)
            saneada, descartes = sanear_candidato(contexto, com_refs)
            # T18 (M4/B6): o ponto escolhido pela pessoa NUNCA é omitido nem substituído. Depois do saneamento (que pode ter
            # retirado uma parada defeituosa) o servidor o reinsere, cede janela de uma sugestão ou aponta conflito.
            garantia = garantir_obrigatorios(contexto, saneada, obrigatorios, horarios, dias_por_destino(contexto))
            uso = replace(uso, saida=garantia.saida)
            validar_candidato(
                contexto,
                uso.saida,
                parcial=True,
                estrito_com_pontos=True,
                # A garantia trata CADA obrigatório (incluído, reencaixado ou conflito `sem_janela`); a validação nunca pode
                # recusar a saída por "ponto omitido" e perder a geração paga (rodada final do Tester).
                pontos_dispensados=frozenset(normalizar(p.nome) for p in obrigatorios),
            )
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
        apoio, uso = _preparar_apoio(contexto, uso, ancoras, obrigatorios)
        # T20: destino com pernoite sem hotel recebe um já confirmado pelo mapa (sem chamada nova).
        completada, incluidas, avisos_de_hotel = completar_hospedagens(uso.saida, contexto.destinos, ancoras, apoio.ancoradas)
        uso = replace(uso, saida=completada)
        apoio.ancoradas.update(incluidas)
        apoio.avisos.extend(avisos_de_hotel)
        if garantia is not None:
            apoio.avisos.extend(garantia.avisos)
            com_coordenada = [
                replace(p, latitude=lida[0], longitude=lida[1])
                if p.latitude is None and p.id_google and (lida := cache_de_coordenadas.obter(p.id_google))
                else p
                for p in obrigatorios
            ]
            garantia.conflitos.extend(
                conflitos_de_distancia(
                    uso.saida,
                    com_coordenada,
                    garantia.incluidos,
                    _coordenadas_conhecidas(uso.saida, apoio, obrigatorios),
                    float(getattr(self._configuracao, "viagen_distancia_em_linha_reta_km", 80)),
                )
            )
        try:
            saida, pendentes, associacao, obrigatorias_ids = await self._gravar(
                id_do_solicitante,
                id_da_viagem,
                geracao_id,
                contexto,
                uso,
                inicio,
                avisos_de_texto,
                descartes,
                apoio=apoio,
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
        try:
            return await self._depois_de_gravar(
                id_do_solicitante, id_da_viagem, geracao_id, contexto, saida, pendentes, associacao, obrigatorias_ids,
                descartes, garantia, obrigatorios, apoio, inicio_total,
            )
        except BaseException:
            # BE-11: uma falha entre a gravação do rascunho e o fechamento NÃO deixa a linha `em_andamento` até a janela vencer
            # (e virar `falhou/tentativa_interrompida` com o rascunho existindo): fecha como bloqueada, retomável.
            await self._fechar_como_bloqueada(id_da_viagem, geracao_id)
            raise

    async def _fechar_como_bloqueada(self, id_da_viagem: uuid.UUID, id_da_geracao: uuid.UUID) -> None:
        try:
            async with self._fabrica() as sessao:
                geracao = await GeracaoRepository(sessao).buscar_da_viagem(id_da_geracao, id_da_viagem)
                if geracao is not None and geracao.status_geracao == "em_andamento":
                    geracao.status_geracao = "bloqueada"
                    geracao.codigo_erro = "locais_nao_confirmados"
                    geracao.data_fim = _agora()
                    await GeracaoRepository(sessao).atualizar(geracao)
                    await sessao.commit()
        except Exception:  # noqa: BLE001 - melhor esforço; a janela de geração em curso ainda a encerra
            _registro.warning("geracao nao foi fechada apos falha")

    async def _depois_de_gravar(
        self, id_do_solicitante, id_da_viagem, geracao_id, contexto, saida, pendentes, associacao, obrigatorias_ids,
        descartes, garantia, obrigatorios, apoio, inicio_total,
    ) -> GeracaoDeRoteiroSaida:
        antes = sum(len(dia.paradas) for dia in saida.dias)
        motivos = dict(associacao.motivos) if associacao is not None else {}
        for id_da_parada in (apoio.fora_da_regiao if apoio is not None else ()):
            motivos[id_da_parada] = "lugar_incompativel"  # existe, mas fora da região do destino: não é "o Google não encontrou"
        nao_consultadas = {p.id for p in _nao_consultadas_de(associacao)} if associacao is not None else set()
        with medicao.fase("recuperacao"):
            saida = await self._recuperar(
                id_do_solicitante,
                id_da_viagem,
                geracao_id,
                contexto,
                saida,
                pendentes,
                nao_consultadas,
                obrigatorias_ids,
                motivos,
                inicio_total,
            )
        recuperadas = sum(len(dia.paradas) for dia in saida.dias) - antes
        saida = await self._renumerar(id_do_solicitante, id_da_viagem, saida)
        retiradas = sum(descarte.tipo != "hospedagem" for descarte in descartes)  # T20: o hotel tem aviso próprio
        saida = _com_aviso_de_descarte(saida, retiradas - max(recuperadas, 0))
        situacao = _situacao_em_memoria(saida, obrigatorios, garantia, obrigatorias_ids)
        return await self._finalizar(
            id_do_solicitante,
            id_da_viagem,
            geracao_id,
            saida,
            motivos,
            situacao,
            list(garantia.conflitos) if garantia is not None else [],
            list(garantia.ajustes) if garantia is not None else [],
        )

    async def _retomar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        *,
        ao_devolver_a_aberta: Callable[[], None] | None,
        ao_retomar: Callable[[uuid.UUID], int] | None,
    ) -> GeracaoDeRoteiroSaida:
        """Retomada (T18, B1/B2/M9): MESMA linha de `geracoes` (`bloqueada → em_andamento → concluida|bloqueada`), sobre o
        estado ATUAL do rascunho. Resolve o que ainda exige lugar (reassociação sem IA e, se o Google RECUSAR, nova sugestão
        em lote). Não refaz o roteiro, não substitui ponto obrigatório e respeita o que a pessoa editou."""

        inicio_total = time.monotonic()
        async with self._fabrica() as sessao:
            contexto = await ContextoServico(sessao).montar(id_do_solicitante, id_da_viagem)
            agora = _agora()
            if await ViagemRepository(sessao).bloquear(id_da_viagem) is None:
                raise RecursoNaoEncontrado()
            prazo = timedelta(seconds=janela_de_geracao_em_curso(self._configuracao))
            repositorio = GeracaoRepository(sessao)
            # Uma retomada que caiu no meio volta a ser a bloqueada de antes (C4); uma geração ainda no prazo é devolvida.
            aberta = await repositorio.planejamento_em_curso(id_da_viagem, desde=agora - prazo, agora=agora)
            if aberta is not None:
                await sessao.commit()
                if ao_devolver_a_aberta is not None:
                    ao_devolver_a_aberta()
                return _resultado(aberta, None, None, [])
            geracoes = await repositorio.listar(id_da_viagem, limite=20, deslocamento=0)
            candidata = next((g for g in geracoes if g.origem == "planejamento_inicial"), None)
            proposta = None
            if (
                candidata is not None
                and candidata.status_geracao == "bloqueada"
                and candidata.codigo_erro in CODIGOS_DE_ERRO_DE_GERACAO_INCOMPLETA
                and candidata.id_proposta_gerada is not None
            ):
                proposta = await PropostaRepository(sessao).buscar_por_id(candidata.id_proposta_gerada)
            if proposta is None or proposta.status_exibicao != "rascunho" or proposta.atual or candidata is None:
                await sessao.commit()
                raise ConflitoComCodigo(
                    "nada_a_retomar",
                    "Não há geração bloqueada para retomar nesta viagem. Gere o roteiro de novo, se quiser.",
                )
            if not (await situacao_da_proposta(sessao, id_da_viagem, proposta.id)).pendencias:
                # Só `ponto_obrigatorio_sem_janela` (sem local a confirmar): a retomada não tem o que fazer e não gasta a cota.
                await sessao.commit()
                raise ConflitoComCodigo(
                    "nada_a_retomar",
                    "Não há local a confirmar neste roteiro. O que falta é decidir onde incluir um ponto que você escolheu.",
                )
            if ao_retomar is not None:
                vezes = ao_retomar(proposta.id)  # 429 `retomadas_esgotadas` quando passa do teto
                medida = medicao.medicao_atual()
                if medida is not None:
                    medida.retomadas = vezes
            candidata.codigo_erro = f"{PREFIXO_DE_RETOMADA}{candidata.codigo_erro}"
            candidata.status_geracao = "em_andamento"
            candidata.data_inicio = agora
            candidata.data_fim = None
            await repositorio.atualizar(candidata)
            await sessao.commit()
            id_da_geracao, id_da_proposta = candidata.id, proposta.id
        try:
            situacao = await self._ler_situacao(id_da_viagem, id_da_proposta)
            orcamento = orcamento_atual()
            if orcamento is not None:
                orcamento.definir(max(len(situacao[0].pendencias), 1), _google_por_parada(self._configuracao))
            saida, situacao_inicial = situacao[1], situacao[0]
            sem_lugar = {
                p.id_da_parada for p in situacao_inicial.pendencias if p.motivo != "lugar_incompativel"
            }
            motivos: dict[uuid.UUID, str] = {}
            with medicao.fase("recuperacao"):
                saida = await self._recuperar(
                    id_do_solicitante,
                    id_da_viagem,
                    id_da_geracao,
                    contexto,
                    saida,
                    [],
                    sem_lugar,
                    set(situacao_inicial.ids_das_obrigatorias),
                    motivos,
                    inicio_total,
                )
            situacao_final, _ = await self._ler_situacao(id_da_viagem, id_da_proposta)
            ausentes = {o.ref for o in situacao_final.obrigatorios if o.id_da_parada is None}
            conflitos = [c for c in situacao_final.conflitos if c.codigo != "sem_janela" or c.ref in ausentes]
            # a retomada não reabre o que a geração já decidiu: o lugar das paradas vem do banco; o resto do envelope é refeito
            return await self._finalizar(
                id_do_solicitante, id_da_viagem, id_da_geracao, saida, motivos, situacao_final, conflitos, []
            )
        except BaseException:
            await self._devolver_a_bloqueada(id_da_viagem, id_da_geracao)
            raise

    async def _ler_situacao(
        self, id_da_viagem: uuid.UUID, id_da_proposta: uuid.UUID
    ) -> tuple[SituacaoDoRascunho, GeracaoDeRoteiroSaida]:
        """O rascunho como está AGORA no banco: situação derivada e o envelope de resposta com dias e paradas."""

        async with self._fabrica() as sessao:
            situacao = await situacao_da_proposta(sessao, id_da_viagem, id_da_proposta)
            proposta = await PropostaRepository(sessao).buscar_por_id(id_da_proposta)
            if proposta is None:
                raise RecursoNaoEncontrado()
            dias = await listar_todas(DiaRoteiroRepository(sessao).listar, id_da_proposta, DiaRoteiroRepository.LIMITE_MAXIMO)
            paradas = await ParadaRepository(sessao).listar_dos_dias([dia.id for dia in dias])
            geracao = await GeracaoRepository(sessao).buscar_por_proposta(id_da_proposta)
            envelope = _resultado(geracao, None, proposta, _dias_saida(dias, paradas), None, []) if geracao else None
        if envelope is None:
            raise RecursoNaoEncontrado()
        return situacao, envelope

    async def _devolver_a_bloqueada(self, id_da_viagem: uuid.UUID, id_da_geracao: uuid.UUID) -> None:
        """Retomada que falhou no meio: a tentativa volta a ser a bloqueada de antes (continua elegível)."""

        try:
            async with self._fabrica() as sessao:
                geracao = await GeracaoRepository(sessao).buscar_da_viagem(id_da_geracao, id_da_viagem)
                if geracao is not None and (geracao.codigo_erro or "").startswith(PREFIXO_DE_RETOMADA):
                    geracao.status_geracao = "bloqueada"
                    geracao.codigo_erro = geracao.codigo_erro[len(PREFIXO_DE_RETOMADA):]
                    geracao.data_fim = _agora()
                    await GeracaoRepository(sessao).atualizar(geracao)
                    await sessao.commit()
        except Exception:  # noqa: BLE001 - melhor esforço; a janela de geração em curso também a devolve (C4)
            _registro.warning("retomada interrompida nao foi devolvida a bloqueada")

    async def _preparar_ancoras(
        self, contexto: ContextoDaViagem, obrigatorios: list
    ) -> tuple[Ancoras, dict[str, list[str]]]:
        """Reserva o orçamento do Google, busca os lugares reais por cidade e o horário dos pontos escolhidos. Nunca derruba."""

        orcamento = orcamento_atual()
        if orcamento is not None:
            orcamento.definir(contexto.viagem.quantidade_de_dias * 6, _google_por_parada(self._configuracao))
        try:
            ancoras = await buscar_ancoras(self._configuracao, contexto)
        except Exception as erro:  # noqa: BLE001 - sem âncora a geração segue como antes (identificação normal)
            _registro.warning("ancoras falharam tipo=%s", type(erro).__name__)
            ancoras = Ancoras()
        try:
            horarios = await horarios_dos_pontos(self._configuracao, [p.id_google for p in obrigatorios if p.id_google])
        except Exception as erro:  # noqa: BLE001
            _registro.warning("horarios dos pontos falharam tipo=%s", type(erro).__name__)
            horarios = {}
        return ancoras, horarios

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
        *,
        apoio: "_Apoio | None" = None,
    ) -> tuple[GeracaoDeRoteiroSaida, list["_Vaga"], ResultadoDaAssociacao | None, set[uuid.UUID]]:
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
            dias, paradas, obrigatorias_ids = await _dias_e_paradas(sessao, proposta, contexto, uso.saida, apoio)
            chamada = _chamada(geracao.id, "concluida", None, uso, inicio)
            await ChamadaIARepository(sessao).adicionar(chamada)
            # T14-06 (entrega 2): o rascunho é confirmado ANTES de falar com o Google. A geração segue `em_andamento`
            # (aponta para a proposta, mas só fecha no fim) e nenhuma conexão fica aberta durante a espera externa.
            geracao.id_proposta_gerada = proposta.id
            geracao.codigo_erro = None
            await GeracaoRepository(sessao).atualizar(geracao)
            await sessao.commit()
            try:
                _definir_orcamento_do_google(self._configuracao, paradas)
                with medicao.fase("associacao"):
                    associacao, aviso_do_mapa = await _associar_lugares(
                        sessao,
                        self._configuracao,
                        id_da_viagem,
                        paradas,
                        ate=time.monotonic() + TETO_DA_ASSOCIACAO_EM_SEGUNDOS,
                    )
                _registrar_associacao(associacao)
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
                    return _resultado(geracao, chamada, None, []), [], associacao, set()
                # T18: a geração segue `em_andamento` até `_finalizar`: só ela decide `concluida` ou `bloqueada`.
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
            # T18: a recuperação não é mais desligada por falha do Google. Quem o Google RECUSOU (não obrigatório) vira vaga de nova
            # sugestão; quem NÃO foi consultado (cota, timeout, prazo) é reassociado, sem IA, em `_recuperar`.
            vagas = []
            if associacao is not None:
                dia_de = {dia.id: dia.numero_do_dia for dia in dias}
                vagas = [
                    _vaga(parada, dia_de[parada.id_do_dia])
                    for parada in _recusadas_de(associacao)
                    if parada.id not in obrigatorias_ids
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
                        and descarte.tipo != "hospedagem"  # T20: nunca pedir "outro hotel" na cidade do dia (era a cidade errada)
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
                [*avisos, *(apoio.avisos if apoio is not None else [])],
            )
            return resultado, vagas, associacao, obrigatorias_ids

    async def _segunda_tentativa(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        contexto: ContextoDaViagem,
        saida: GeracaoDeRoteiroSaida,
        vagas: list[_Vaga],
        inicio_total: float,
        *,
        ja_tentados: list[str] | None = None,
        tentados: list[str] | None = None,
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
        orcamento = orcamento_atual()
        if orcamento is not None and orcamento.definido:
            orcamento.ampliar(len(vagas), _google_por_parada(self._configuracao))  # a rodada de recuperação tem verba própria
        usados = [parada.nome_da_parada for dia in saida.dias for parada in dia.paradas] + list(ja_tentados or [])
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
            medicao.contar_chamada_ia()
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
        if tentados is not None:
            tentados.extend(nova.nome_da_parada for _vaga_escolhida, nova in escolhidas)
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
        except (IntegrityError, OperationalError) as erro:
            # Só o tipo e o nome da restrição (nunca valores): é o que falta para diagnosticar.
            _registro.warning(
                "falha ao gravar a segunda tentativa de locais tipo=%s restricao=%s",
                type(erro).__name__,
                getattr(getattr(getattr(erro, "orig", None), "diag", None), "constraint_name", None),
            )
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

    async def _recuperar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        contexto: ContextoDaViagem,
        saida: GeracaoDeRoteiroSaida,
        vagas: list["_Vaga"],
        nao_consultadas: set[uuid.UUID],
        obrigatorias_ids: set[uuid.UUID],
        motivos: dict[uuid.UUID, str],
        inicio_total: float,
    ) -> GeracaoDeRoteiroSaida:
        """Laço de recuperação (T18, até 3 rodadas, sem o teto de 8 vagas, não desligado por falha do Google).

        Cada rodada: (1) reassocia, sem IA, as paradas **não consultadas** (cota, timeout, 5xx, prazo: vale tentar de novo);
        (2) pede UMA chamada de IA, em lote, de nova sugestão para as **recusadas** não obrigatórias (o Google respondeu e não
        confirmou), com lugares reais distintos e sem repetir o que já falhou. Ponto obrigatório nunca é substituído."""

        ja_tentados: list[str] = []
        for _ in range(_RODADAS_DE_RECUPERACAO):
            if saida.proposta is None or (not vagas and not nao_consultadas):
                break
            disjuntor = disjuntor_atual()
            if disjuntor is not None and disjuntor.aberto:
                # O Google está fora: reconsultar ou pedir outra sugestão à IA só gastaria sem resultado. A geração termina
                # bloqueada, honesta, e a retomada pode tentar de novo quando ele voltar.
                _registro.warning("recuperacao interrompida: disjuntor do google aberto")
                break
            orcamento = orcamento_atual()
            if nao_consultadas and not (orcamento is not None and orcamento.definido and orcamento.usadas >= (orcamento.maximo or 0)):
                saida, ainda, recusadas_agora, novos_motivos = await self._reassociar(
                    id_do_solicitante, id_da_viagem, saida, nao_consultadas, inicio_total
                )
                motivos.update(novos_motivos)
                cota = any(m == "cota" for m in novos_motivos.values())
                nao_consultadas = set() if cota else ainda
                vagas = vagas + [
                    v for v in _vagas_pendentes(saida, obrigatorias_ids, nao_consultadas) if v.id_da_parada in recusadas_agora
                ]
            vagas = _sem_resolvidas(vagas, saida)
            if not vagas:
                if not nao_consultadas:
                    break
                continue
            tentados: list[str] = []
            antes = {p.id: p.id_lugar for dia in saida.dias for p in dia.paradas}
            saida = await self._segunda_tentativa(
                id_do_solicitante, id_da_viagem, id_da_geracao, contexto, saida, vagas, inicio_total,
                ja_tentados=ja_tentados, tentados=tentados,
            )
            medicao.contar_rodada_de_recuperacao()
            ja_tentados.extend(tentados)
            if saida.proposta is None or any("_AVISO_SEM_TEMPO" in a or a == _AVISO_SEM_TEMPO for a in saida.avisos):
                break
            vagas = _vagas_pendentes(saida, obrigatorias_ids, nao_consultadas)
            if not vagas and not nao_consultadas:
                break
            if all(antes.get(p.id) == p.id_lugar for dia in saida.dias for p in dia.paradas) and not tentados:
                break  # a IA não trouxe nada aproveitável: outra rodada igual não muda o resultado
        return saida

    async def _reassociar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        saida: GeracaoDeRoteiroSaida,
        ids: set[uuid.UUID],
        inicio_total: float,
    ) -> tuple[GeracaoDeRoteiroSaida, set[uuid.UUID], set[uuid.UUID], dict[uuid.UUID, str]]:
        """Reconsulta o Google, sem IA, só para as paradas que NÃO foram consultadas. Devolve (saida, ainda não consultadas,
        agora recusadas, motivos). Ligação por UPDATE condicional: o que a pessoa editou no meio não é sobrescrito."""

        limite = inicio_total + ORCAMENTO_TOTAL_DA_GERACAO_EM_SEGUNDOS
        if time.monotonic() >= limite:
            return saida, ids, set(), {pid: "tempo" for pid in ids}
        ate = min(time.monotonic() + TETO_DA_ASSOCIACAO_EM_SEGUNDOS, limite)
        async with self._fabrica() as sessao:
            if not await ViagemRepository(sessao).pertence_ao_usuario(id_da_viagem, id_do_solicitante):
                raise RecursoNaoEncontrado()
            repositorio = ParadaRepository(sessao)
            paradas = [p for pid in sorted(ids, key=str) if (p := await repositorio.buscar_por_id(pid)) is not None]
            if not paradas:
                return saida, set(), set(), {}
            identificacao = IdentificacaoDeParada.da_sessao(
                sessao, self._configuracao, sem_transacao_no_google=True, com_horario=True
            )
            try:
                associacao = await identificacao.associar(id_da_viagem, paradas, ate=ate)
            except ErroDoGoogleMaps as erro:
                _registro.warning("reassociacao falhou tipo=%s", type(erro).__name__)
                return saida, ids, set(), {}
            await sessao.commit()
            lugares_agora = {p.id: p.id_lugar for p in paradas}
        dias = []
        for dia in saida.dias:
            novas = [
                p.model_copy(update={"id_lugar": lugares_agora[p.id]}) if p.id in lugares_agora else p for p in dia.paradas
            ]
            dias.append(dia.model_copy(update={"paradas": novas}))
        _registro.info(
            "geracao reassociacao confirmadas=%s nao_consultadas=%s recusadas=%s",
            len(associacao.confirmadas), len(associacao.nao_consultadas), len(associacao.recusadas),
        )
        return (
            saida.model_copy(update={"dias": dias}),
            {p.id for p in associacao.nao_consultadas},
            {p.id for p in associacao.recusadas},
            dict(associacao.motivos),
        )

    async def _finalizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        saida: GeracaoDeRoteiroSaida,
        motivos: dict[uuid.UUID, str],
        situacao: SituacaoDoRascunho,
        conflitos: list[Conflito],
        ajustes: list[Ajuste],
    ) -> GeracaoDeRoteiroSaida:
        """Fim honesto (T18): o rascunho só é `concluida` com TODOS os locais confirmados e todos os obrigatórios incluídos.
        Senão a geração termina `bloqueada` (`locais_nao_confirmados` ou `ponto_obrigatorio_sem_janela`), com o rascunho
        gravado, as pendências/conflitos em `avisos_roteiro` e a lista completa na resposta. Nunca silencioso."""

        if saida.proposta is None:
            return saida
        id_da_proposta = saida.proposta.id
        async with self._fabrica() as sessao:
            if not await ViagemRepository(sessao).pertence_ao_usuario(id_da_viagem, id_do_solicitante):
                raise RecursoNaoEncontrado()
            geracao = await GeracaoRepository(sessao).buscar_da_viagem(id_da_geracao, id_da_viagem)
            if geracao is None:
                raise RecursoNaoEncontrado()
            try:
                await bloquear_proposta(PropostaRepository(sessao), id_da_proposta)
            except RecursoNaoEncontrado:
                # BE-11: o rascunho foi excluído enquanto a geração fechava: a linha não fica aberta (nem "interrompida").
                geracao.status_geracao, geracao.codigo_erro = "falhou", "rascunho_removido"
                geracao.id_proposta_gerada = None
                geracao.data_fim = _agora()
                await GeracaoRepository(sessao).atualizar(geracao)
                await sessao.commit()
                return saida.model_copy(update={"geracao": _geracao_saida(geracao), "proposta": None, "dias": []})
            pendencias = [
                p.model_copy(update={"motivo": motivos[p.id_da_parada]})
                if motivos.get(p.id_da_parada) in _MOTIVOS_VALIDOS
                else p
                for p in situacao.pendencias
            ]
            ausentes_refs = {o.ref for o in situacao.obrigatorios if o.id_da_parada is None}
            sem_janela = bool(ausentes_refs) or any(c.codigo == "sem_janela" for c in conflitos)
            await _substituir_avisos(sessao, id_da_proposta, pendencias, conflitos)
            if sem_janela:
                geracao.status_geracao, geracao.codigo_erro = "bloqueada", "ponto_obrigatorio_sem_janela"
            elif pendencias:
                geracao.status_geracao, geracao.codigo_erro = "bloqueada", "locais_nao_confirmados"
            else:
                geracao.status_geracao, geracao.codigo_erro = "concluida", None
            geracao.id_proposta_gerada = id_da_proposta
            geracao.data_fim = _agora()
            await GeracaoRepository(sessao).atualizar(geracao)
            await sessao.commit()
            geracao_saida = _geracao_saida(geracao)
        obrigatorios = situacao.obrigatorios
        em_conflito = {c.ref for c in conflitos if c.ref and c.codigo in ("sem_janela", "horario_funcionamento")}
        obrigatorios = [
            o.model_copy(update={"situacao": "em_conflito"}) if o.ref in em_conflito else o for o in obrigatorios
        ]
        completa = not pendencias and not sem_janela
        dias = []
        for dia in saida.dias:
            paradas = [
                p.model_copy(
                    update={
                        "obrigatoria": p.id in situacao.ids_das_obrigatorias,
                        "origem": origem_da_parada(p.tipo_da_parada, p.id in situacao.ids_das_obrigatorias),
                    }
                )
                for p in dia.paradas
            ]
            dias.append(dia.model_copy(update={"paradas": paradas}))
        avisos = list(saida.avisos)
        if not completa:
            avisos.insert(0, _aviso_de_incompleto(len(pendencias), sem_janela))
        medida = medicao.medicao_atual()
        diagnostico = _diagnostico(medida)
        return saida.model_copy(
            update={
                "geracao": geracao_saida,
                "dias": dias,
                "avisos": avisos,
                "completa": completa,
                "pendencias": pendencias,
                "obrigatorios": obrigatorios,
                "conflitos": conflitos,
                "ajustes": list(ajustes),
                "diagnostico": diagnostico,
            }
        )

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
            # T18: várias rodadas e retomadas: a ordem da chamada é a próxima da geração (UNIQUE id_geracao, ordem).
            existentes = await listar_todas(
                ChamadaIARepository(sessao).listar, id_da_geracao, ChamadaIARepository.LIMITE_MAXIMO
            )
            ordem = 1 + max((chamada.ordem_da_chamada for chamada in existentes), default=1)
            await ChamadaIARepository(sessao).adicionar(
                _chamada(
                    id_da_geracao,
                    resultado,
                    codigo,
                    origem_da_chamada,
                    inicio,
                    ordem=ordem,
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
            identificacao = IdentificacaoDeParada.da_sessao(
                sessao, self._configuracao, so_resolver=True, com_horario=True
            )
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
            # T20: a vaga guarda a ordem que a parada tinha na resposta da IA; se outra parada já a ocupa, a nova vai para o fim do
            # dia (a renumeração final ordena por horário). Antes, a colisão derrubava a gravação de toda a rodada.
            ocupadas = {(p.id_do_dia, p.ordem_no_dia) for dia in dias_da_geracao for p in dia.paradas}
            for identificador, copia in copias.items():
                if identificador not in confirmadas:
                    continue
                ligado = identificacao.ligacoes.get(identificador)
                if identificador in novas:
                    ordem = copia.ordem_no_dia
                    if (copia.id_do_dia, ordem) in ocupadas:
                        ordem = 1 + max(n for dia_id, n in ocupadas if dia_id == copia.id_do_dia)
                    ocupadas.add((copia.id_do_dia, ordem))
                    parada = Parada(
                        id=identificador,
                        id_do_dia=copia.id_do_dia,
                        ordem_no_dia=ordem,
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
            sessao, configuracao, sem_transacao_no_google=True, com_horario=True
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


def _google_por_parada(configuracao: Configuracao) -> int:
    return max(1, int(getattr(configuracao, "viagen_orcamento_google_por_parada", 4)))


def _definir_orcamento_do_google(configuracao: Configuracao, paradas: list[Parada]) -> None:
    """T18 (M3): a geração gasta um orçamento PRÓPRIO do Google, proporcional às paradas que exigem lugar (e não a cota
    diária de 100 consultas da pessoa). `geracoes_dia` e o teto diário do tráfego da geração seguem como freio de abuso."""

    orcamento = orcamento_atual()
    if orcamento is None:
        return
    com_lugar = sum(1 for parada in paradas if exige_lugar(parada.tipo_da_parada, parada.nome_da_parada))
    maximo = orcamento.definir(com_lugar, _google_por_parada(configuracao))
    _registro.info("geracao orcamento do google paradas_com_lugar=%s maximo=%s", com_lugar, maximo)


def _registrar_associacao(associacao: ResultadoDaAssociacao | None) -> None:
    """Uma linha com o saldo da associação: confirmadas × não consultadas (vale tentar de novo) × recusadas (Google
    respondeu e não confirmou), com os motivos agregados. Só contagens."""

    if associacao is None:
        return
    motivos: dict[str, int] = {}
    for motivo in associacao.motivos.values():
        motivos[motivo] = motivos.get(motivo, 0) + 1
    _registro.info(
        "geracao associacao confirmadas=%s nao_consultadas=%s recusadas=%s motivos=%s",
        len(associacao.confirmadas),
        len(associacao.nao_consultadas),
        len(associacao.recusadas),
        motivos,
    )


_MOTIVOS_VALIDOS = frozenset(
    {
        "nao_encontrado",
        "ambiguo",
        "fora_da_cidade",
        "tipo_incompativel",
        "lugar_incompativel",
        "google_indisponivel",
        "cota",
        "tempo",
    }
)


def _coordenadas_conhecidas(
    saida, apoio: "_Apoio", obrigatorios: list
) -> dict[tuple[int, str], tuple[float, float]]:
    """Coordenadas JÁ validadas de paradas do rascunho: o lugar do ponto obrigatório e as âncoras escolhidas. Nada estimado."""

    conhecidas: dict[tuple[int, str], tuple[float, float]] = {}
    por_ref = {p.ref: p for p in obrigatorios}
    for dia in saida.candidato.dias:
        for parada in dia.paradas:
            chave = (dia.numero_do_dia, normalizar(parada.nome_da_parada))
            ponto = por_ref.get((parada.ref_do_ponto or "").strip().lower())
            if ponto is not None:
                # Sem `Lugar` persistido do ponto (viagem nova): a coordenada vem do detalhe do Google já lido para o horário.
                if ponto.latitude is not None and ponto.longitude is not None:
                    conhecidas[chave] = (float(ponto.latitude), float(ponto.longitude))
                    continue
                lida = cache_de_coordenadas.obter(ponto.id_google) if ponto.id_google else None
                if lida:
                    conhecidas[chave] = lida
                    continue
            resultado = apoio.ancoradas.get(chave)
            if resultado is not None and resultado.latitude is not None and resultado.longitude is not None:
                conhecidas[chave] = (float(resultado.latitude), float(resultado.longitude))
    return conhecidas


def _nao_consultadas_de(associacao: ResultadoDaAssociacao) -> list[Parada]:
    """Quem NÃO foi consultado (vale tentar de novo). Resultado sem essa informação mas com cota, falha ou prazo registrados
    é lido com prudência: nada do que ficou sem lugar é tratado como "o Google respondeu e recusou"."""

    if associacao.nao_consultadas:
        return list(associacao.nao_consultadas)
    if associacao.cota_esgotada or associacao.falhas_do_google or associacao.tempo_esgotado:
        return list(associacao.nao_confirmadas)
    return []


def _recusadas_de(associacao: ResultadoDaAssociacao) -> list[Parada]:
    ids = {p.id for p in _nao_consultadas_de(associacao)}
    return [p for p in associacao.nao_confirmadas if p.id not in ids]


def _situacao_em_memoria(
    saida: GeracaoDeRoteiroSaida,
    obrigatorios: list,
    garantia: ResultadoDaGarantia | None,
    obrigatorias_ids: set[uuid.UUID],
) -> SituacaoDoRascunho:
    """Situação do rascunho que ACABOU de ser gerado, a partir do que a geração já sabe (lugar ligado = confirmado pelo
    mapa na hora; a validação de cada ligação é a da identificação). A releitura do banco é para GET, 409 e retomada."""

    situacao = SituacaoDoRascunho()
    por_dia_e_nome: dict[tuple[int, str], ParadaGerada] = {}
    for dia in saida.dias:
        for parada in dia.paradas:
            por_dia_e_nome[(dia.numero_do_dia, normalizar(parada.nome_da_parada))] = parada
            if parada.id in obrigatorias_ids:
                situacao.ids_das_obrigatorias.add(parada.id)
            if not exige_lugar(parada.tipo_da_parada, parada.nome_da_parada):
                continue
            situacao.total_de_locais += 1
            if parada.id_lugar is not None:
                situacao.locais_confirmados += 1
                continue
            situacao.pendencias.append(
                Pendencia(
                    id_da_parada=parada.id,
                    numero_do_dia=dia.numero_do_dia,
                    ordem_no_dia=parada.ordem_no_dia,
                    nome=parada.nome_da_parada,
                    tipo=parada.tipo_da_parada or "atracao",
                    obrigatoria=parada.id in obrigatorias_ids,
                )
            )
    incluidos = garantia.incluidos if garantia is not None else {}
    for ponto in obrigatorios:
        achado = incluidos.get(ponto.ref)
        parada = por_dia_e_nome.get(achado) if achado else None
        if parada is not None:
            situacao.ids_das_obrigatorias.add(parada.id)
        situacao.obrigatorios.append(
            ObrigatorioSaida(
                ref=ponto.ref,
                nome=ponto.nome,
                id_google=ponto.id_google,
                id_da_parada=parada.id if parada is not None else None,
                numero_do_dia=achado[0] if achado and parada is not None else None,
                ordem_no_dia=parada.ordem_no_dia if parada is not None else None,
                situacao="incluido" if parada is not None else "em_conflito",
            )
        )
    return situacao


def _aviso_de_incompleto(pendencias: int, sem_janela: bool) -> str:
    """Primeiro aviso de um rascunho bloqueado (M6): o FE antigo, que apresenta o rascunho como roteiro normal, mostra isto."""

    if sem_janela and not pendencias:
        return (
            "Este roteiro está INCOMPLETO: um local que você escolheu não coube sem tirar outra atividade importante. "
            "Veja as opções antes de aprovar."
        )
    quantidade = f"{pendencias} local(is) não foi(ram) confirmado(s) no mapa" if pendencias else "há locais sem confirmação"
    return (
        f"Este roteiro está INCOMPLETO: {quantidade}. Tente confirmar de novo ou ajuste as atividades antes de aprovar."
    )


def _diagnostico(medida) -> Diagnostico:
    if medida is None:
        return Diagnostico()
    resumo = medida.resumo()
    return Diagnostico(
        chamadas_ia=int(resumo["chamadas_ia"]),
        rodadas_de_recuperacao=int(resumo["rodadas_de_recuperacao"]),
        retomadas=int(resumo["retomadas"]),
        requisicoes_google={k: int(v) for k, v in resumo["requisicoes_google"].items()},
        tentativas_repetidas=int(resumo["tentativas_repetidas"]),
        reaproveitadas_do_cache=int(resumo["reaproveitadas_do_cache"]),
        ancoradas_em_lugar_real=int(resumo["ancoradas_em_lugar_real"]),
        fora_da_lista=int(resumo["fora_da_lista"]),
        disjuntor_do_google_aberto=bool(disjuntor_atual() is not None and disjuntor_atual().aberto),
        segundos={k: float(v) for k, v in resumo["segundos"].items()},
    )


async def _substituir_avisos(sessao, id_da_proposta: uuid.UUID, pendencias: list, conflitos: list) -> None:
    """Ciclo de vida (M3): apaga as linhas `pendencia_*`/`conflito_*` da proposta e grava as de agora. `problema` ≤ 64."""

    from sqlalchemy import delete, or_

    from app.modelos.aviso_roteiro import AvisoRoteiro

    await sessao.execute(
        delete(AvisoRoteiro).where(
            AvisoRoteiro.id_proposta == id_da_proposta,
            or_(AvisoRoteiro.problema.like("pendencia\\_%", escape="\\"), AvisoRoteiro.problema.like("conflito\\_%", escape="\\")),
        )
    )
    for pendencia in pendencias:
        sessao.add(
            AvisoRoteiro(
                id_proposta=id_da_proposta,
                id_parada=pendencia.id_da_parada,
                conferencia="lugar",
                decisao="mostrar_com_aviso",
                problema=f"pendencia_{pendencia.motivo}"[:64],
                mensagem=f"{pendencia.nome} ainda não teve o local confirmado no mapa."[:500],
            )
        )
    for conflito in conflitos:
        sufixo = f"_{conflito.ref}" if conflito.ref else ""
        sessao.add(
            AvisoRoteiro(
                id_proposta=id_da_proposta,
                id_parada=conflito.id_da_parada,
                conferencia="horario" if conflito.codigo == "horario_funcionamento" else "coerencia_com_o_pedido",
                decisao="mostrar_com_aviso",
                problema=f"conflito_{conflito.codigo}{sufixo}"[:64],
                mensagem=conflito.explicacao[:500],
            )
        )
    await sessao.flush()


def _vagas_pendentes(
    saida: GeracaoDeRoteiroSaida, obrigatorias_ids: set[uuid.UUID], nao_consultadas: set[uuid.UUID]
) -> list["_Vaga"]:
    """Paradas que exigem lugar e ainda não têm, não obrigatórias e já consultadas: pedem outra sugestão."""

    vagas = []
    for dia in saida.dias:
        for parada in dia.paradas:
            if (
                parada.id_lugar is None
                and parada.id not in obrigatorias_ids
                and parada.id not in nao_consultadas
                and exige_lugar(parada.tipo_da_parada, parada.nome_da_parada)
            ):
                vagas.append(
                    _Vaga(
                        id_da_parada=parada.id,
                        numero_do_dia=dia.numero_do_dia,
                        ordem_no_dia=parada.ordem_no_dia,
                        tipo_da_parada=parada.tipo_da_parada,
                        nome_recusado=parada.nome_da_parada,
                        cidade=parada.cidade,
                        pais=parada.pais,
                        inicio=parada.hora_de_inicio,
                        fim=parada.hora_de_fim,
                    )
                )
    return vagas


def _sem_resolvidas(vagas: list["_Vaga"], saida: GeracaoDeRoteiroSaida) -> list["_Vaga"]:
    sem_lugar = {p.id for dia in saida.dias for p in dia.paradas if p.id_lugar is None}
    return [v for v in vagas if v.id_da_parada is None or v.id_da_parada in sem_lugar]


@dataclass
class _Apoio:
    """O que a geração sabe sobre âncoras e pontos obrigatórios ao gravar o rascunho (transitório, só em memória)."""

    ancoradas: dict[tuple[int, str], object] = field(default_factory=dict)  # (dia, nome normalizado) -> ResultadoDePesquisa
    lugar_por_ref: dict[str, uuid.UUID] = field(default_factory=dict)  # p* -> Lugar já conhecido do ponto (com coordenada)
    lugar_do_ponto: dict[str, object] = field(default_factory=dict)  # p* -> LugarDoContexto (para o mesmo critério da leitura)
    refs_de_pontos: set[str] = field(default_factory=set)
    fora_da_regiao: set[uuid.UUID] = field(default_factory=set)  # paradas cujo lugar do ponto foi recusado (fora da região do destino)
    avisos: list[str] = field(default_factory=list)


def _preparar_apoio(
    contexto: ContextoDaViagem, uso: UsoDaGeracao, ancoras: Ancoras, obrigatorios: list
) -> tuple[_Apoio, UsoDaGeracao]:
    """Liga cada parada à âncora escolhida pela IA, só se a cidade e o tipo conferem (C3), e força o nome do lugar real."""

    apoio = _Apoio(refs_de_pontos={p.ref for p in obrigatorios})
    lugares_dos_pontos = {}
    contador = 0
    for destino in sorted(contexto.destinos, key=lambda d: (d.ordem_do_destino, str(d.id))):
        for ponto in sorted(destino.pontos, key=lambda p: p.ordem):
            contador += 1
            if ponto.lugar is not None and ponto.lugar.latitude is not None and ponto.lugar.longitude is not None:
                lugares_dos_pontos[f"p{contador}"] = ponto.lugar.id
                apoio.lugar_do_ponto[f"p{contador}"] = ponto.lugar
    apoio.lugar_por_ref = lugares_dos_pontos
    usadas: set[str] = set()
    ancoradas = fora = 0
    dias = []
    for dia in uso.saida.candidato.dias:
        paradas = []
        for parada in dia.paradas:
            nova = parada
            exige = parada.tipo_da_parada in ("atracao", "restaurante", "hospedagem")
            if exige and not parada.ref_do_ponto:
                ancora = ancoras.obter(parada.ref_do_lugar)
                valida = (
                    ancora is not None
                    and ancora.ref not in usadas
                    and ancora.tipo_da_parada == parada.tipo_da_parada
                    and compativel(ancora.cidade, parada.cidade)
                    and nome_coerente(parada.nome_da_parada, ancora.resultado.nome_do_lugar)  # BE-7: o texto da IA é desse lugar
                )
                if valida:
                    usadas.add(ancora.ref)
                    nome = ancora.resultado.nome_do_lugar
                    nova = parada.model_copy(update={"nome_da_parada": nome})
                    apoio.ancoradas[(dia.numero_do_dia, normalizar(nome))] = ancora.resultado
                    ancoradas += 1
                else:
                    fora += 1
            paradas.append(nova)
        dias.append(dia.model_copy(update={"paradas": paradas}))
    medicao.contar_ancoragem(ancoradas, fora)
    candidato = uso.saida.candidato.model_copy(update={"dias": dias})
    return apoio, replace(uso, saida=uso.saida.model_copy(update={"candidato": candidato}))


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
    if quantidade <= 0 or saida.proposta is None:
        return saida
    return saida.model_copy(
        update={"avisos": [_AVISO_DESCARTE.format(quantidade=quantidade), *saida.avisos]}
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
    apoio: "_Apoio | None" = None,
) -> tuple[list[DiaRoteiro], list[Parada], set[uuid.UUID]]:
    dias: list[DiaRoteiro] = []
    paradas: list[Parada] = []
    obrigatorias: set[uuid.UUID] = set()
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
            # T18: ponto escolhido pela pessoa liga DIRETO ao lugar já conhecido dele (sem Google); lugar real da lista de
            # âncoras segue como candidato já validado (sem nova busca).
            ref = (parada.ref_do_ponto or "").strip().lower()
            id_lugar_do_ponto = apoio.lugar_por_ref.get(ref) if apoio is not None and ref else None
            recusado_por_regiao = False
            atividade = Parada(
                id_do_dia=gravado.id,
                ordem_no_dia=parada.ordem_no_dia,
                id_lugar=id_lugar_do_ponto or lugar_da_parada(contexto, parada),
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
            if id_lugar_do_ponto is not None and not _lugar_do_ponto_serve(contexto, apoio.lugar_do_ponto.get(ref), atividade):
                # Um critério só (POST = GET = status): o lugar do ponto que a leitura recusaria (fora da cidade/viewport) não
                # é ligado; a parada fica sem lugar e entra na identificação normal, em vez de ficar `concluida` e `completa=false`.
                atividade.id_lugar = lugar_da_parada(contexto, parada)
                recusado_por_regiao = True
            atividade.nome_local = parada.nome_local  # M2: transitório, só ajuda a busca do lugar
            if apoio is not None:
                atividade.resultado_candidato = apoio.ancoradas.get((dia.numero_do_dia, normalizar(parada.nome_da_parada)))
            await paradas_repo.adicionar(atividade)
            if recusado_por_regiao and apoio is not None:
                apoio.fora_da_regiao.add(atividade.id)
            paradas.append(atividade)
            if ref and apoio is not None and ref in apoio.refs_de_pontos:
                obrigatorias.add(atividade.id)
    return dias, paradas, obrigatorias


def _lugar_do_ponto_serve(contexto: ContextoDaViagem, lugar, atividade: Parada) -> bool:
    """O mesmo teste de `lugar_valido_para_parada` (coordenada, cidade/país e viewport em cache), sobre o lugar do ponto."""

    if lugar is None:
        return True
    from app.mapas.identificacao import lugar_aceito
    from app.mapas.pontos import contexto_em_cache

    from types import SimpleNamespace

    from app.mapas.identificacao import destino_da_parada

    # CF-3: o MESMO destino que a leitura usa (`destino_da_parada`); ambíguo ou nenhum = sem retângulo, como na leitura.
    destinos = [
        SimpleNamespace(cidade=d.cidade, nome_destino=d.nome_destino, pais=d.pais, id_google_cidade=d.place_id_da_cidade)
        for d in contexto.destinos
    ]
    escolhido = destino_da_parada(atividade, destinos)  # type: ignore[arg-type]
    retangulo = None
    if isinstance(escolhido, SimpleNamespace) and escolhido.id_google_cidade:
        em_cache = contexto_em_cache(escolhido.id_google_cidade)
        retangulo = em_cache.retangulo if em_cache is not None else None
    return lugar_aceito(
        nome=lugar.nome_do_lugar, endereco=lugar.endereco_completo, cidade=lugar.cidade, pais=lugar.pais,
        latitude=lugar.latitude, longitude=lugar.longitude, parada=atividade, retangulo=retangulo,
        exigir_nome=False, tipos=None, tipo_principal=None, regiao=None,
    )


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
