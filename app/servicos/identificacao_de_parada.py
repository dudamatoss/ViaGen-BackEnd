"""Associa coordenada real à parada antes do cálculo. Não inventa ponto nem muda a ordem."""

import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import TypeGuard

from sqlalchemy.ext.asyncio import AsyncSession

from app.configuracao import Configuracao
from app.erros import CoordenadasAusentes, RecursoNaoEncontrado
from app.esquemas.lugar import (
    TETO_DE_CIDADE_E_PAIS,
    TETO_DO_ENDERECO,
    TETO_DO_NOME,
    CadastroDeLugar,
    aparar,
)
from app.esquemas.parada import TIPOS_SEM_LUGAR
from app.esquemas.pesquisa_lugar import PedidoDePesquisa, ResultadoDePesquisa
from app.mapas.cliente import obter_cliente
from app.mapas.deslocamento import Ponto, ponto_de
from app.mapas.erros import (
    ChaveDoGoogleMapsAusente,
    CotaDoGoogleExcedida,
    CredenciaisDoGoogleMapsRecusadas,
    ErroDoGoogleMaps,
)
from app.mapas.identificacao import (
    AMBIGUO,
    Retangulo,
    cadastro_aceito,
    destino_da_parada,
    dispensa_lugar,
    exige_lugar,
    lugar_aceito,
    mensagem_de_paradas_sem_lugar,
    ponto_da_parada,
    resultado_unico,
)
from app.mapas.pesquisa import detalhar_lugar, pesquisar_no_google
from app.mapas.pontos import retangulo_da_cidade
from app.modelos.destino import Destino
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.ponto_destino import PontoDestino
from app.servicos.disponibilidade_de_deslocamento import (
    limpar_falha_de_identificacao,
    registrar_falha_de_identificacao,
)
from app.repositorios.destino import DestinoRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.ponto_destino import PontoDestinoRepository


_registro = logging.getLogger("viagen.identificacao")


@dataclass
class ResultadoDaAssociacao:
    """O que a associação conseguiu. Parada de deslocamento, chegada ou livre não entra em nenhuma lista."""

    confirmadas: list[uuid.UUID] = field(default_factory=list)
    nao_confirmadas: list[Parada] = field(default_factory=list)
    # Falha do Google (inclusive cota) não pode ser engolida: quem chama sinaliza ao usuário.
    cota_esgotada: bool = False
    falhas_do_google: int = 0
    # O prazo da associação acabou: o restante ficou sem consulta (teto de tempo do POST de geração).
    tempo_esgotado: bool = False


class IdentificacaoDeParada:
    """Preenche lugar e coordenada quando a identificação é única e da mesma cidade.

    Parada com tipo (atração, restaurante, hospedagem) é sempre pesquisada, e o lugar só vale se o
    Google o classificar no mesmo tipo. Deslocamento, chegada e livre nunca recebem lugar. Parada
    sem tipo (anterior à Tarefa 9) segue a regra antiga de atividade genérica por nome.
    """

    @classmethod
    def da_sessao(cls, sessao: AsyncSession, configuracao: Configuracao) -> "IdentificacaoDeParada":
        """Monta com os repositórios da sessão. Ponto único de montagem (geração, cálculo, assistente)."""

        return cls(
            sessao,
            LugarRepository(sessao),
            ParadaRepository(sessao),
            DestinoRepository(sessao),
            PontoDestinoRepository(sessao),
            configuracao,
        )

    def __init__(
        self,
        sessao: AsyncSession,
        lugares: LugarRepository,
        paradas: ParadaRepository,
        destinos: DestinoRepository,
        pontos: PontoDestinoRepository,
        configuracao: Configuracao,
    ) -> None:
        self._sessao = sessao
        self._lugares = lugares
        self._paradas = paradas
        self._destinos = destinos
        self._pontos = pontos
        self._configuracao = configuracao
        self._alterou = False
        self._detalhes: dict[str, CadastroDeLugar | None] = {}
        self._buscas: dict[tuple[str, str, str], ResultadoDePesquisa | None] = {}
        self._viewports: dict[str, Retangulo | None] = {}
        self._cota_esgotada = False
        self._falhas_do_google = 0
        self._ate: float | None = None
        self._tempo_esgotado = False
        # A5/D13: paradas que NÃO tiveram resposta válida (cota, timeout, 5xx, prazo): não entram no registro de
        # "identificação que falhou". Só a falha definitiva (resposta válida sem resultado único) é registrada.
        self.nao_consultadas: set[uuid.UUID] = set()

    async def pontos(self, id_da_viagem: uuid.UUID, paradas: list[Parada]) -> list[Ponto]:
        prontos = await self._prontos(id_da_viagem, paradas)
        return await self._exigir(paradas, prontos)

    async def locais(
        self,
        id_da_viagem: uuid.UUID,
        paradas: list[Parada],
    ) -> list[Ponto | None]:
        """Um ponto por parada. Ausência fica nula e não derruba as outras."""

        prontos = await self._prontos(id_da_viagem, paradas)
        return await self._opcionais(paradas, prontos)

    async def associar(
        self,
        id_da_viagem: uuid.UUID,
        paradas: list[Parada],
        *,
        ate: float | None = None,
    ) -> ResultadoDaAssociacao:
        """Liga o lugar quando a correspondência é única. Não inventa coordenada.

        Não faz commit: quem chama decide a transação (a geração grava tudo junto).
        Devolve o que ficou sem lugar entre as paradas que deveriam ter um.
        `ate` é um instante de `time.monotonic()`: depois dele nenhuma consulta nova ao Google é feita
        (as paradas restantes ficam sem lugar) e `tempo_esgotado` sobe. Chegada, deslocamento e livre
        nunca guardam lugar: um `id_lugar` que tenham é descartado aqui.
        """

        self._ate = ate
        for parada in paradas:
            if parada.tipo_da_parada in TIPOS_SEM_LUGAR and parada.id_lugar is not None:
                parada.id_lugar = None
                await self._paradas.atualizar(parada)
                self._alterou = True
        prontos = await self._prontos(id_da_viagem, paradas)
        resultado = ResultadoDaAssociacao(
            cota_esgotada=self._cota_esgotada,
            falhas_do_google=self._falhas_do_google,
            tempo_esgotado=self._tempo_esgotado,
        )
        for parada in paradas:
            if parada.id in prontos:
                resultado.confirmadas.append(parada.id)
            elif exige_lugar(parada.tipo_da_parada, parada.nome_da_parada):
                resultado.nao_confirmadas.append(parada)
        # D13: a falha definitiva na geração também alimenta a disponibilidade (erro de serviço não, A5).
        registrar_falha_de_identificacao(
            [p.id for p in resultado.nao_confirmadas if p.id not in self.nao_consultadas]
        )
        limpar_falha_de_identificacao(resultado.confirmadas)
        return resultado

    async def _prontos(
        self,
        id_da_viagem: uuid.UUID,
        paradas: list[Parada],
    ) -> dict[uuid.UUID, Lugar]:
        identificadores = [parada.id_lugar for parada in paradas if parada.id_lugar is not None]
        lugares = {
            lugar.id: lugar
            for lugar in await self._lugares.buscar_por_ids(identificadores)
        }
        prontos: dict[uuid.UUID, Lugar] = {}
        pendentes: list[tuple[Parada, Lugar | None]] = []
        for parada in paradas:
            if parada.tipo_da_parada in TIPOS_SEM_LUGAR:
                # Chegada, deslocamento e livre nunca viram ponto, mesmo com `id_lugar` herdado.
                continue
            lugar = lugares.get(parada.id_lugar) if parada.id_lugar is not None else None
            if _tem_par(lugar):
                prontos[parada.id] = lugar
            else:
                pendentes.append((parada, lugar))
        if pendentes:
            await self._completar(id_da_viagem, pendentes, prontos)
        return prontos

    async def _completar(
        self,
        id_da_viagem: uuid.UUID,
        pendentes: list[tuple[Parada, Lugar | None]],
        prontos: dict[uuid.UUID, Lugar],
    ) -> None:
        destinos = await self._destinos_da_viagem(id_da_viagem)
        por_id = {destino.id: destino for destino in destinos}
        selecionados = await self._pontos.listar_dos_destinos(list(por_id))
        for parada, ligado in pendentes:
            if parada.tipo_da_parada in TIPOS_SEM_LUGAR:
                continue
            lugar = await self._resolver(parada, ligado, destinos, por_id, selecionados)
            if lugar is not None and _tem_par(lugar):
                prontos[parada.id] = lugar

    async def _resolver(
        self,
        parada: Parada,
        ligado: Lugar | None,
        destinos: list[Destino],
        por_id: dict[uuid.UUID, Destino],
        selecionados: list[PontoDestino],
    ) -> Lugar | None:
        if self._cota_esgotada:
            # Sem mais consultas depois da cota: cada uma falharia do mesmo jeito.
            self.nao_consultadas.add(parada.id)
            return None
        if self._ate is not None and time.monotonic() >= self._ate:
            self._tempo_esgotado = True
            self.nao_consultadas.add(parada.id)
            return None
        try:
            return await self._resolver_lugar(parada, ligado, destinos, por_id, selecionados)
        except (ErroDoGoogleMaps, RecursoNaoEncontrado) as erro:
            if isinstance(erro, (ChaveDoGoogleMapsAusente, CredenciaisDoGoogleMapsRecusadas)):
                raise
            if isinstance(erro, ErroDoGoogleMaps):
                self.nao_consultadas.add(parada.id)
                self._falhas_do_google += 1
                self._cota_esgotada = self._cota_esgotada or isinstance(erro, CotaDoGoogleExcedida)
                _registro.warning("identificacao de parada falhou no google tipo=%s", type(erro).__name__)
            return None

    async def _resolver_lugar(
        self,
        parada: Parada,
        ligado: Lugar | None,
        destinos: list[Destino],
        por_id: dict[uuid.UUID, Destino],
        selecionados: list[PontoDestino],
    ) -> Lugar | None:
        if ligado is None and dispensa_lugar(parada.tipo_da_parada, parada.nome_da_parada):
            return None
        destino = destino_da_parada(parada, destinos) if destinos else None
        if destino is AMBIGUO:
            return None
        if destinos and destino is None:
            return None
        retangulo = await self._retangulo(destino)
        if ligado is not None:
            return await self._completar_ligado(parada, ligado, retangulo)
        ponto = ponto_da_parada(parada, selecionados, por_id)
        if ponto is AMBIGUO:
            return None
        if isinstance(ponto, PontoDestino):
            return await self._por_place_id(parada, ponto.id_google, retangulo)
        return await self._por_busca(parada, retangulo)

    async def _completar_ligado(
        self,
        parada: Parada,
        lugar: Lugar,
        retangulo: Retangulo | None,
    ) -> Lugar | None:
        dados = await self._detalhe(lugar.id_google)
        if dados is None or not cadastro_aceito(dados, parada, retangulo):
            return None
        _preencher(lugar, dados)
        await self._lugares.atualizar(lugar)
        self._alterou = True
        return lugar

    async def _por_place_id(
        self,
        parada: Parada,
        id_google: str,
        retangulo: Retangulo | None,
    ) -> Lugar | None:
        existente = await self._lugares.buscar_por_id_google(id_google)
        if existente is not None and _tem_par(existente):
            if not _coordenada_aceita(existente, parada, retangulo):
                return None
            return await self._ligar(parada, existente)
        dados = await self._detalhe(id_google)
        if dados is None or not cadastro_aceito(dados, parada, retangulo, ponto_da_pessoa=True):
            return None
        return await self._gravar(parada, dados, existente)

    async def _por_busca(self, parada: Parada, retangulo: Retangulo | None) -> Lugar | None:
        resultado = await self._busca(parada, retangulo)
        if resultado is None or resultado.latitude is None or resultado.longitude is None:
            return None
        existente = await self._lugares.buscar_por_id_google(resultado.id_google)
        if existente is not None and _tem_par(existente):
            # O lugar gravado não guarda tipos; vale o que a busca atual trouxe.
            if not _coordenada_aceita(existente, parada, retangulo, resultado.tipos, resultado.tipo_principal):
                return None
            return await self._ligar(parada, existente)
        dados = _cadastro_da_busca(resultado)
        if not cadastro_aceito(dados, parada, retangulo):
            return None
        return await self._gravar(parada, dados, existente)

    async def _gravar(
        self,
        parada: Parada,
        dados: CadastroDeLugar,
        existente: Lugar | None,
    ) -> Lugar:
        if existente is None:
            existente = Lugar(
                id_google=dados.id_google,
                nome_do_lugar=dados.nome_do_lugar,
                tipo_busca=dados.tipo_busca,
            )
            _preencher(existente, dados)
            await self._lugares.adicionar(existente)
        else:
            _preencher(existente, dados)
            await self._lugares.atualizar(existente)
        self._alterou = True
        return await self._ligar(parada, existente)

    async def _ligar(self, parada: Parada, lugar: Lugar) -> Lugar:
        if parada.id_lugar != lugar.id:
            parada.id_lugar = lugar.id
            await self._paradas.atualizar(parada)
            self._alterou = True
        return lugar

    async def _detalhe(self, id_google: str) -> CadastroDeLugar | None:
        if id_google in self._detalhes:
            return self._detalhes[id_google]
        try:
            dados = await detalhar_lugar(self._configuracao, id_google)
        except RecursoNaoEncontrado:
            dados = None
        self._detalhes[id_google] = dados
        return dados

    async def _busca(
        self,
        parada: Parada,
        retangulo: Retangulo | None,
    ) -> ResultadoDePesquisa | None:
        chave = (parada.nome_da_parada, parada.cidade, parada.pais)
        if chave in self._buscas:
            return self._buscas[chave]
        destino = ", ".join(parte for parte in (parada.cidade, parada.pais) if parte)
        pedido = PedidoDePesquisa(
            texto=parada.nome_da_parada[:200],
            destino=destino[:120] or None,
            limite=5,
        )
        resultados = await pesquisar_no_google(self._configuracao, pedido, para_identificacao=True)
        escolhido = resultado_unico(resultados, parada, retangulo)
        self._buscas[chave] = escolhido
        return escolhido

    async def _retangulo(self, destino: Destino | None) -> Retangulo | None:
        if destino is None or not destino.id_google_cidade:
            return None
        codigo = destino.id_google_cidade
        if codigo in self._viewports:
            return self._viewports[codigo]
        try:
            retangulo = await retangulo_da_cidade(obter_cliente(self._configuracao), codigo)
        except RecursoNaoEncontrado:
            retangulo = None
        self._viewports[codigo] = retangulo
        return retangulo

    async def _destinos_da_viagem(self, id_da_viagem: uuid.UUID) -> list[Destino]:
        acumulado: list[Destino] = []
        deslocamento = 0
        limite = DestinoRepository.LIMITE_MAXIMO
        while True:
            pagina = await self._destinos.listar(
                id_da_viagem,
                limite=limite,
                deslocamento=deslocamento,
            )
            acumulado.extend(pagina)
            if len(pagina) < limite:
                return acumulado
            deslocamento += limite

    async def _exigir(
        self,
        paradas: list[Parada],
        prontos: dict[uuid.UUID, Lugar],
    ) -> list[Ponto]:
        medidos, falhas = self._pontos_e_falhas(paradas, prontos)
        if falhas or any(ponto is None for ponto in medidos):
            await self._guardar()
            raise CoordenadasAusentes(mensagem_de_paradas_sem_lugar(falhas))
        await self._guardar()
        return [ponto for ponto in medidos if ponto is not None]

    async def _opcionais(
        self,
        paradas: list[Parada],
        prontos: dict[uuid.UUID, Lugar],
    ) -> list[Ponto | None]:
        medidos, _falhas = self._pontos_e_falhas(paradas, prontos)
        await self._guardar()
        return medidos

    def _pontos_e_falhas(
        self,
        paradas: list[Parada],
        prontos: dict[uuid.UUID, Lugar],
    ) -> tuple[list[Ponto | None], list[str]]:
        medidos: list[Ponto | None] = []
        falhas: list[str] = []
        for parada in paradas:
            lugar = prontos.get(parada.id)
            if lugar is None:
                falhas.append(parada.nome_da_parada)
                medidos.append(None)
                continue
            try:
                medidos.append(ponto_de(lugar.latitude, lugar.longitude))
            except CoordenadasAusentes:
                falhas.append(parada.nome_da_parada)
                medidos.append(None)
        return medidos, falhas

    async def _guardar(self) -> None:
        if not self._alterou:
            return
        self._sessao.expire_on_commit = False
        await self._sessao.commit()
        self._alterou = False


def _tem_par(lugar: Lugar | None) -> TypeGuard[Lugar]:
    return lugar is not None and lugar.latitude is not None and lugar.longitude is not None


def _preencher(lugar: Lugar, dados: CadastroDeLugar) -> None:
    if lugar.latitude is None or lugar.longitude is None:
        lugar.latitude = dados.latitude
        lugar.longitude = dados.longitude
    if not lugar.endereco_completo:
        lugar.endereco_completo = dados.endereco_completo
    if not lugar.cidade:
        lugar.cidade = dados.cidade
    if not lugar.pais:
        lugar.pais = dados.pais
    if not lugar.sigla_do_pais:
        lugar.sigla_do_pais = dados.sigla_do_pais
    if not lugar.nome_do_lugar:
        lugar.nome_do_lugar = dados.nome_do_lugar


def _coordenada_aceita(
    lugar: Lugar,
    parada: Parada,
    retangulo: Retangulo | None,
    tipos: list[str] | None = None,
    tipo_principal: str | None = None,
) -> bool:
    return lugar_aceito(
        nome=lugar.nome_do_lugar,
        endereco=lugar.endereco_completo,
        cidade=lugar.cidade,
        pais=lugar.pais,
        latitude=lugar.latitude,
        longitude=lugar.longitude,
        parada=parada,
        retangulo=retangulo,
        exigir_nome=False,
        tipos=tipos,
        tipo_principal=tipo_principal,
    )


def _cadastro_da_busca(resultado: ResultadoDePesquisa) -> CadastroDeLugar:
    cadastro = CadastroDeLugar(
        id_google=resultado.id_google,
        nome_do_lugar=aparar(resultado.nome_do_lugar, TETO_DO_NOME),
        endereco_completo=aparar(resultado.endereco_completo, TETO_DO_ENDERECO),
        cidade=aparar(resultado.cidade, TETO_DE_CIDADE_E_PAIS),
        pais=aparar(resultado.pais, TETO_DE_CIDADE_E_PAIS),
        sigla_do_pais=resultado.sigla_do_pais,
        latitude=resultado.latitude,
        longitude=resultado.longitude,
        tipo_busca="busca_de_texto_no_google",
    )
    cadastro._tipos = list(resultado.tipos)
    cadastro._tipo_principal = resultado.tipo_principal
    return cadastro
