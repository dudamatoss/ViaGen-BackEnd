"""Preenche os destinos sem hospedagem com um hotel real, como SUGESTÃO (Tarefa 20, D1/F1).

Desligado por padrão (`VIAGEN_PREENCHER_HOSPEDAGEM_ATIVA`): sem a flag nada é pesquisado nem gravado. Ligado: lê, fecha a
transação, pesquisa no Google (cota da conta) e só então trava a proposta, reconfere o que ainda falta e grava. Repetir não
duplica. Não calcula rota, não apaga nada e não chama a OpenAI.
"""

import logging
import math
import time
import uuid
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError

from app.configuracao import Configuracao
from app.erros import Conflito, ExecucaoRecusada, RecursoNaoEncontrado
from app.esquemas.preencher_hospedagens import HospedagemPendente, HospedagemPreenchida, PreenchimentoDeHospedagens
from app.mapas.erros import CotaDoGoogleExcedida, ErroDoGoogleMaps
from app.modelos.parada import Parada
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.paginacao import listar_todas
from app.repositorios.parada import ParadaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.acesso import bloquear_proposta
from app.servicos.alternativas_reais import _buscar, _regiao_do_destino
from app.servicos.blocos_de_destino import Bloco, blocos_sem_hospedagem, calcular_blocos
from app.servicos.deslocamento import DeslocamentoServico
from app.servicos.hospedagem_do_dia import DiaDoPlano
from app.servicos.identificacao_de_parada import IdentificacaoDeParada

_registro = logging.getLogger("viagen.hospedagens")

MAXIMO_DE_BLOCOS = 6
_CANDIDATOS_POR_BLOCO = 3
_VIZINHANCA_EM_KM = 100.0
_VALIDADE_DO_SEM_RESULTADO = 6 * 60 * 60

# Processo único (como o cálculo do dia): quem está preenchendo e o que o Google já não confirmou (não pagar de novo).
_em_andamento: set[uuid.UUID] = set()
_sem_resultado: dict[tuple[uuid.UUID, int, tuple[int, ...]], float] = {}


def esquecer_memoria() -> None:
    _em_andamento.clear()
    _sem_resultado.clear()


@dataclass(frozen=True)
class _Leitura:
    destinos: list
    dias: list
    paradas_por_dia: dict
    faltando: list[Bloco]
    estrutura: tuple
    lugares: dict


@dataclass(frozen=True)
class _Escolhido:
    bloco: Bloco
    parada: Parada
    id_do_lugar: uuid.UUID


def _registrar_colisao(onde: str, tentativa: int, erro: IntegrityError) -> None:
    """Só o lugar do código e o nome da restrição (nunca valores): é o que falta para explicar um 409 intermitente."""

    restricao = getattr(getattr(getattr(erro, "orig", None), "diag", None), "constraint_name", None)
    _registro.warning("preenchimento: colisao onde=%s tentativa=%d restricao=%s", onde, tentativa, restricao)


def _chave(bloco: Bloco) -> tuple[int, tuple[int, ...]]:
    return bloco.destino.ordem_do_destino, bloco.dias


def _cidade(bloco: Bloco) -> str:
    return bloco.destino.cidade or bloco.destino.nome_destino


def _pendente(bloco: Bloco, motivo: str) -> HospedagemPendente:
    return HospedagemPendente(
        ordem_do_destino=bloco.destino.ordem_do_destino, cidade=_cidade(bloco), dias=list(bloco.dias), motivo=motivo
    )


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


def _pais_do_roteiro(leitura: _Leitura, bloco: Bloco) -> str:
    """País das paradas do próprio bloco; "-" e vazio não são país."""

    for dia in leitura.dias:
        if dia.numero_do_dia in bloco.dias:
            for parada in leitura.paradas_por_dia[dia.id]:
                if parada.pais and parada.pais != "-":
                    return parada.pais
    return ""


class PreencherHospedagensServico:
    def __init__(self, fabrica, configuracao: Configuracao) -> None:
        self._fabrica = fabrica
        self._configuracao = configuracao

    async def preencher(
        self, id_do_solicitante: uuid.UUID, id_da_viagem: uuid.UUID, id_da_proposta: uuid.UUID
    ) -> PreenchimentoDeHospedagens:
        async with self._fabrica() as sessao:
            leitura = await self._ler(sessao, id_do_solicitante, id_da_viagem, id_da_proposta)
        if not leitura.faltando:
            return PreenchimentoDeHospedagens()
        if not self._configuracao.viagen_preencher_hospedagem_ativa:
            return PreenchimentoDeHospedagens(pendentes=[_pendente(b, "desligado") for b in leitura.faltando])
        atividades = self._coordenadas(leitura)
        if id_da_proposta in _em_andamento:
            raise Conflito("Já há um preenchimento de hospedagens em andamento para este roteiro.")
        _em_andamento.add(id_da_proposta)
        try:
            escolhidos, pendentes = await self._pesquisar(id_da_viagem, id_da_proposta, leitura, atividades)
            if not escolhidos:
                return PreenchimentoDeHospedagens(pendentes=pendentes)
            try:
                preenchidas, desatualizados = await self._gravar(
                    id_do_solicitante, id_da_viagem, id_da_proposta, leitura.estrutura, escolhidos
                )
            except IntegrityError as erro:
                _registrar_colisao("roteiro", 1, erro)
                raise
            return PreenchimentoDeHospedagens(
                preenchidas=preenchidas, pendentes=pendentes, dias_desatualizados=desatualizados
            )
        finally:
            _em_andamento.discard(id_da_proposta)

    async def _ler(self, sessao, id_do_solicitante, id_da_viagem, id_da_proposta) -> _Leitura:
        if not await ViagemRepository(sessao).pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            raise RecursoNaoEncontrado()
        proposta = await PropostaRepository(sessao).buscar_da_viagem(id_da_proposta, id_da_viagem)
        if proposta is None:
            raise RecursoNaoEncontrado()
        if not proposta.atual and proposta.status_exibicao != "rascunho":
            raise ExecucaoRecusada("Esta versão do roteiro não pode mais ser alterada.", "proposta_encerrada")
        destinos = await listar_todas(DestinoRepository(sessao).listar, id_da_viagem, DestinoRepository.LIMITE_MAXIMO)
        dias = await listar_todas(DiaRoteiroRepository(sessao).listar, id_da_proposta, DiaRoteiroRepository.LIMITE_MAXIMO)
        paradas_por_dia: dict = {dia.id: [] for dia in dias}
        for parada in await ParadaRepository(sessao).listar_dos_dias([dia.id for dia in dias]):
            paradas_por_dia[parada.id_do_dia].append(parada)
        plano = [DiaDoPlano(dia.numero_do_dia, paradas_por_dia[dia.id]) for dia in dias]
        ids = [p.id_lugar for paradas in paradas_por_dia.values() for p in paradas if p.id_lugar is not None]
        lugares = {lugar.id: lugar for lugar in await LugarRepository(sessao).buscar_por_ids(ids)} if ids else {}
        blocos = calcular_blocos(plano, destinos, lugares)  # a MESMA regra (com coordenada) da leitura
        estrutura = tuple((getattr(b.destino, "ordem_do_destino", None), b.dias) for b in blocos.blocos)
        return _Leitura(destinos, dias, paradas_por_dia, blocos_sem_hospedagem(plano, blocos), estrutura, lugares)

    @staticmethod
    def _coordenadas(leitura: _Leitura) -> dict[tuple[int, tuple[int, ...]], list[tuple[float, float]]]:
        """Coordenadas das atividades de cada bloco que falta (para recusar hotel longe do que a pessoa vai fazer)."""

        numero_do_dia = {dia.id: dia.numero_do_dia for dia in leitura.dias}
        lugares = leitura.lugares
        resultado: dict = {}
        for bloco in leitura.faltando:
            resultado[_chave(bloco)] = [
                (float(lugar.latitude), float(lugar.longitude))
                for id_do_dia, paradas in leitura.paradas_por_dia.items()
                if numero_do_dia[id_do_dia] in bloco.dias
                for parada in paradas
                if parada.tipo_da_parada != "hospedagem"
                and (lugar := lugares.get(parada.id_lugar)) is not None
                and lugar.latitude is not None
            ]
        return resultado

    async def _pesquisar(self, id_da_viagem, id_da_proposta, leitura: _Leitura, atividades):
        """Fora de qualquer transação aberta durante o Google. Nunca inventa: sem hotel confirmado, fica pendente."""

        escolhidos: list[_Escolhido] = []
        pendentes: list[HospedagemPendente] = []
        agora = time.monotonic()
        for bloco in leitura.faltando[:MAXIMO_DE_BLOCOS]:
            memoria = (id_da_proposta, *_chave(bloco))
            if not bloco.destino.id_google_cidade:
                pendentes.append(_pendente(bloco, "destino_sem_localidade"))
                continue
            if _sem_resultado.get(memoria, 0) > agora:
                pendentes.append(_pendente(bloco, "nenhum_hotel_confirmado"))
                continue
            try:
                escolhido, motivo = await self._um_hotel(id_da_viagem, leitura, bloco, atividades[_chave(bloco)])
            except CotaDoGoogleExcedida:
                escolhido, motivo = None, "cota_do_google"
            except ErroDoGoogleMaps as erro:
                _registro.warning("preenchimento: mapa falhou tipo=%s", type(erro).__name__)
                escolhido, motivo = None, "google_indisponivel"
            if escolhido is not None:
                escolhidos.append(escolhido)
                continue
            if motivo == "nenhum_hotel_confirmado":
                _sem_resultado[memoria] = agora + _VALIDADE_DO_SEM_RESULTADO
            pendentes.append(_pendente(bloco, motivo))
        return escolhidos, pendentes

    async def _um_hotel(self, id_da_viagem, leitura: _Leitura, bloco: Bloco, atividades):
        destino, cidade = bloco.destino, _cidade(bloco)
        regiao = await _regiao_do_destino(self._configuracao, destino.id_google_cidade, destino.sigla_do_pais)
        if regiao is None:
            return None, "destino_sem_localidade"
        pais = destino.pais or _pais_do_roteiro(leitura, bloco)
        if not pais:
            return None, "destino_sem_localidade"
        resultados = await _buscar(
            self._configuracao, regiao, {"cidade": cidade, "pais": pais}, "hospedagem", "hospedagem", set(), limite=8
        )
        uteis = [
            r
            for r in resultados
            if r.latitude is not None
            and r.longitude is not None
            and "airport" not in {t.lower() for t in r.tipos}
            and (not atividades or any(_km(float(r.latitude), float(r.longitude), *p) <= _VIZINHANCA_EM_KM for p in atividades))
        ]
        dia = next(d for d in leitura.dias if d.numero_do_dia == bloco.dias[0])
        for resultado in uteis[:_CANDIDATOS_POR_BLOCO]:
            copia = Parada(
                id=uuid.uuid4(),
                id_do_dia=dia.id,
                ordem_no_dia=1,
                nome_da_parada=resultado.nome_do_lugar,
                cidade=cidade,
                pais=pais,
                horario_visita="ainda_nao_verificado",
                tipo_da_parada="hospedagem",
            )
            copia.resultado_candidato = resultado
            identificacao, associacao = await self._resolver_no_catalogo(id_da_viagem, copia)
            lugar = identificacao.ligacoes.get(copia.id)
            if copia.id in associacao.confirmadas and lugar is not None:
                return _Escolhido(bloco, copia, lugar.id), None
            if associacao.cota_esgotada:
                return None, "cota_do_google"
            if associacao.falhas_do_google:
                return None, "google_indisponivel"
        return None, "nenhum_hotel_confirmado"

    async def _resolver_no_catalogo(self, id_da_viagem, copia: Parada):
        """Grava o hotel em `lugares`. Outro pedido pode inserir o mesmo ao mesmo tempo (`id_google` é único): a segunda
        tentativa o encontra pronto."""

        for tentativa in (1, 2):
            try:
                async with self._fabrica() as sessao:
                    identificacao = IdentificacaoDeParada.da_sessao(sessao, self._configuracao, so_resolver=True)
                    associacao = await identificacao.associar(id_da_viagem, [copia])
                    await sessao.commit()  # o catálogo `lugares` vale por si
                return identificacao, associacao
            except IntegrityError as erro:
                _registrar_colisao("catalogo", tentativa, erro)
                if tentativa == 2:
                    raise
        raise AssertionError("inalcançável")

    async def _gravar(self, id_do_solicitante, id_da_viagem, id_da_proposta, estrutura, escolhidos: list[_Escolhido]):
        async with self._fabrica() as sessao:
            # Posse e situação antes do lock; o roteiro é relido DEPOIS dele.
            await self._ler(sessao, id_do_solicitante, id_da_viagem, id_da_proposta)
            await bloquear_proposta(PropostaRepository(sessao), id_da_proposta)
            atual = await self._ler(sessao, id_do_solicitante, id_da_viagem, id_da_proposta)
            if atual.estrutura != estrutura:
                raise ExecucaoRecusada("O roteiro mudou enquanto procurávamos a hospedagem. Tente de novo.", "roteiro_mudou")
            faltando = {_chave(bloco) for bloco in atual.faltando}
            deslocamento = DeslocamentoServico(sessao)
            antes = await deslocamento.assinaturas_dos_dias(id_do_solicitante, id_da_viagem, id_da_proposta)
            repositorio = ParadaRepository(sessao)
            preenchidas: list[HospedagemPreenchida] = []
            for escolhido in escolhidos:
                if _chave(escolhido.bloco) not in faltando:
                    continue  # já ganhou hotel: repetir a chamada não duplica
                copia = escolhido.parada
                dia = next(d for d in atual.dias if d.numero_do_dia == escolhido.bloco.dias[0])
                ordem = 1 + max((p.ordem_no_dia for p in atual.paradas_por_dia[dia.id]), default=0)
                # Mesmas regras de `definir_hospedagem` (fim do dia, sem horário inventado), mas como SUGESTÃO do ViaGen.
                await repositorio.adicionar(
                    Parada(
                        id=copia.id,
                        id_do_dia=dia.id,
                        ordem_no_dia=ordem,
                        nome_da_parada=copia.nome_da_parada,
                        cidade=copia.cidade,
                        pais=copia.pais,
                        horario_visita="ainda_nao_verificado",
                        tipo_da_parada="hospedagem",
                        origem_da_hospedagem="sugerida",
                        id_lugar=escolhido.id_do_lugar,
                    )
                )
                preenchidas.append(
                    HospedagemPreenchida(
                        ordem_do_destino=escolhido.bloco.destino.ordem_do_destino,
                        cidade=_cidade(escolhido.bloco),
                        dias=list(escolhido.bloco.dias),
                        id_da_parada=copia.id,
                        numero_do_dia=dia.numero_do_dia,
                        nome=copia.nome_da_parada,
                    )
                )
            depois = await deslocamento.assinaturas_dos_dias(id_do_solicitante, id_da_viagem, id_da_proposta)
            await sessao.commit()
        mudaram = [i for i, assinatura in depois.items() if assinatura is not None and antes.get(i) != assinatura]
        return preenchidas, mudaram
