"""Associa coordenada real à parada antes do cálculo. Não inventa ponto nem muda a ordem."""

import logging
import time
import uuid
from decimal import Decimal
from dataclasses import dataclass, field
from typing import TypeGuard

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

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
from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.mapas.cliente import obter_cliente
from app.mapas.deslocamento import Ponto, ponto_de
from app.mapas.erros import (
    ChaveDoGoogleMapsAusente,
    CotaDoGoogleExcedida,
    CredenciaisDoGoogleMapsRecusadas,
    ErroDoGoogleMaps,
)
from app.mapas.identificacao import (
    chave_da_coordenada,
    endereco_generico,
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
from app.mapas.pesquisa import PedidoDeIdentificacao, autocompletar_lugar, detalhar_lugar, pesquisar_no_google
from app.mapas.pontos import contexto_em_cache, retangulo_da_cidade
from app.mapas.resolucao import (
    LIMIAR_DE_NOME_BRANDO,
    RAIO_DO_VIES_EM_METROS,
    Regiao,
    alvos_do_nome,
    plano_de_consultas,
)
from app.mapas.texto import similaridade_de_nome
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
from app.repositorios.paginacao import listar_todas


_registro = logging.getLogger("viagen.identificacao")


# Teto de tempo das consultas de identificação de uma operação (geração, confirmação e cálculo de deslocamentos):
# depois dele não há consulta nova ao Google. `app/ia/orcamento.py` usa o mesmo valor no orçamento da geração.
TETO_DA_ASSOCIACAO_EM_SEGUNDOS = 60.0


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
    def da_sessao(
        cls,
        sessao: AsyncSession,
        configuracao: Configuracao,
        *,
        sem_transacao_no_google: bool = False,
        so_resolver: bool = False,
    ) -> "IdentificacaoDeParada":
        """Monta com os repositórios da sessão. Ponto único de montagem (geração, cálculo, assistente).

        `sem_transacao_no_google`: ver o construtor."""

        return cls(
            sessao,
            LugarRepository(sessao),
            ParadaRepository(sessao),
            DestinoRepository(sessao),
            PontoDestinoRepository(sessao),
            configuracao,
            sem_transacao_no_google=sem_transacao_no_google,
            so_resolver=so_resolver,
        )

    def __init__(
        self,
        sessao: AsyncSession,
        lugares: LugarRepository,
        paradas: ParadaRepository,
        destinos: DestinoRepository,
        pontos: PontoDestinoRepository,
        configuracao: Configuracao,
        *,
        sem_transacao_no_google: bool = False,
        so_resolver: bool = False,
    ) -> None:
        """`so_resolver` (T14-06 entrega 2): só descobre o lugar de cada parada, sem gravar em `paradas`. Serve para
        paradas que ainda não valem (cópias fora da sessão, a 2ª rodada da geração): o lugar do catálogo (`lugares`) é
        gravado, a ligação fica em `ligacoes` e quem chamou aplica depois, numa transação curta e travada. Exige
        `sem_transacao_no_google`.

        `sem_transacao_no_google` (T14-06): antes de cada chamada ao Google a sessão é confirmada, de modo que
        nenhuma transação/conexão fica aberta durante a espera (com `NullPool` a conexão é fechada). O que foi
        gravado até ali já era para valer (lugar do catálogo e ligação da parada). A ligação passa a ser um
        `UPDATE ... WHERE id_lugar` igual ao lido, para não sobrescrever uma edição feita enquanto o Google respondia.
        Não serve para quem tem escrita **pendente que não deve valer** (a gravação do rascunho da geração)."""

        self._sessao = sessao
        self._sem_transacao_no_google = sem_transacao_no_google or so_resolver
        self._so_resolver = so_resolver
        self.ligacoes: dict[uuid.UUID, Lugar] = {}  # `so_resolver`: parada -> lugar a ligar
        self._lugares = lugares
        self._paradas = paradas
        self._destinos = destinos
        self._pontos = pontos
        self._configuracao = configuracao
        self._alterou = False
        self._detalhes: dict[str, CadastroDeLugar | None] = {}
        self._buscas: dict[tuple[str, str, str], ResultadoDePesquisa | None] = {}
        self._regioes: dict[str, Regiao | None] = {}
        # Que tentativa confirmou cada nome (original, variante, nome_local, autocomplete, branda, candidato): log e auditoria.
        self.origens: dict[tuple[str, str, str], str] = {}
        # Coordenada (4 casas) -> Place ID já aceito nesta associação: cadastro genérico com o pino de outro lugar é recusado.
        self._coordenadas: dict[tuple[str, str], str] = {}
        self._ligadas_agora: set[uuid.UUID] = set()  # paradas ligadas NESTA associação (só estas podem ser desligadas)
        # D-f: falha ao ler o contexto da cidade vale para a associação inteira. Sem este guarda, cada parada
        # repetia a chamada que já tinha falhado (gastava cota e dinheiro) e nenhuma chegava a ser buscada.
        self._falhas_de_regiao: dict[str, ErroDoGoogleMaps] = {}
        self._fundo_de_extras = 10_000  # `pontos()`/`locais()` (sem `associar`) calculam o seu em `_prontos`
        self._cota_esgotada = False
        self._falhas_do_google = 0
        self._ate: float | None = None
        self._tempo_esgotado = False
        # A5/D13: paradas que NÃO tiveram resposta válida (cota, timeout, 5xx, prazo): não entram no registro de
        # "identificação que falhou". Só a falha definitiva (resposta válida sem resultado único) é registrada.
        self.nao_consultadas: set[uuid.UUID] = set()

    async def pontos(self, id_da_viagem: uuid.UUID, paradas: list[Parada], *, ate: float | None = None) -> list[Ponto]:
        self._ate = ate
        prontos = await self._prontos(id_da_viagem, paradas)
        return await self._exigir(paradas, prontos)

    async def locais(
        self,
        id_da_viagem: uuid.UUID,
        paradas: list[Parada],
        *,
        ate: float | None = None,
    ) -> list[Ponto | None]:
        """Um ponto por parada. Ausência fica nula e não derruba as outras. `ate`: como em `associar`."""

        self._ate = ate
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
        # Orçamento de buscas: a 1ª tentativa de cada parada é sempre feita; as tentativas extras (variante, nome
        # local, autocomplete) saem de um fundo de 2 consultas por parada que exige lugar (mínimo 6).
        com_lugar = sum(1 for p in paradas if exige_lugar(p.tipo_da_parada, p.nome_da_parada))
        self._fundo_de_extras = max(6, 2 * com_lugar)
        for parada in paradas:
            if parada.tipo_da_parada in TIPOS_SEM_LUGAR and parada.id_lugar is not None:
                parada.id_lugar = None
                if not self._so_resolver:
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

    async def _desligar_pinos_repetidos(self, prontos: dict[uuid.UUID, Lugar], paradas: list[Parada]) -> None:
        """Sucuri antes da Gruta: duas paradas aceitas com lugares DISTINTOS na mesma coordenada (4 casas) e uma delas
        com endereço genérico ("Cidade - UF, CEP"): o genérico é o pino padrão do Google, não o lugar. Desliga o
        genérico (a parada fica pendente e vira vaga da 2ª rodada). Só mexe em parada ligada NESTA associação: lugar
        que já estava gravado nunca é desfeito."""

        por_coordenada: dict[tuple[str, str], list[uuid.UUID]] = {}
        for identificador, lugar in prontos.items():
            por_coordenada.setdefault(_chave_da_coordenada(lugar.latitude, lugar.longitude), []).append(identificador)
        por_id = {parada.id: parada for parada in paradas}
        for identificadores in por_coordenada.values():
            if len({prontos[i].id_google for i in identificadores}) < 2:
                continue
            genericos = [i for i in identificadores if endereco_generico(prontos[i].endereco_completo)]
            if not genericos or len(genericos) == len(identificadores):
                continue  # nenhum genérico, ou todos (nada prova qual é o pino): nada a desligar
            for identificador in genericos:
                parada = por_id.get(identificador)
                if parada is None or identificador not in self._ligadas_agora:
                    continue
                _registro.warning("identificacao desligou cadastro generico na coordenada de outro lugar da viagem")
                if self._so_resolver:
                    self.ligacoes.pop(identificador, None)
                elif self._sem_transacao_no_google:
                    # T14-85: no modo sem transação a ligação foi um UPDATE direto; o ORM não enxerga mudança entre o valor
                    # ligado e None (e a cópia da 2ª tentativa nem está na sessão). Desliga por UPDATE condicional na linha real.
                    await self._paradas.ligar_lugar_se_igual(identificador, None, prontos[identificador].id)
                    set_committed_value(parada, "id_lugar", None)
                else:
                    parada.id_lugar = None
                    await self._paradas.atualizar(parada)
                self._alterou = True
                prontos.pop(identificador, None)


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
                self._coordenadas.setdefault(_chave_da_coordenada(lugar.latitude, lugar.longitude), lugar.id_google)
            else:
                pendentes.append((parada, lugar))
        if pendentes:
            await self._completar(id_da_viagem, pendentes, prontos)
        # z1: vale também para `pontos()`/`locais()` (cálculo de deslocamento), que não passam por `associar()`.
        await self._desligar_pinos_repetidos(prontos, paradas)
        return prontos

    async def _completar(
        self,
        id_da_viagem: uuid.UUID,
        pendentes: list[tuple[Parada, Lugar | None]],
        prontos: dict[uuid.UUID, Lugar],
    ) -> None:
        self._fundo_de_extras = min(self._fundo_de_extras, max(6, 2 * len(pendentes)))  # m5: também em pontos()/locais()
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
        regiao = await self._regiao(destino)
        if ligado is not None:
            return await self._completar_ligado(parada, ligado, regiao)
        ponto = ponto_da_parada(parada, selecionados, por_id)
        if ponto is AMBIGUO:
            return None
        if isinstance(ponto, PontoDestino):
            return await self._por_place_id(parada, ponto.id_google, regiao)
        return await self._por_busca(parada, regiao)

    async def _completar_ligado(
        self,
        parada: Parada,
        lugar: Lugar,
        regiao: Regiao | None,
    ) -> Lugar | None:
        dados = await self._detalhe(lugar.id_google)
        if dados is None or not cadastro_aceito(dados, parada, _retangulo_de(regiao), regiao=regiao):
            return None
        _preencher(lugar, dados)
        await self._lugares.atualizar(lugar)
        self._alterou = True
        return lugar

    async def _por_place_id(
        self,
        parada: Parada,
        id_google: str,
        regiao: Regiao | None,
    ) -> Lugar | None:
        retangulo = _retangulo_de(regiao)
        existente = await self._lugares.buscar_por_id_google(id_google)
        if existente is not None and _tem_par(existente):
            if not _coordenada_aceita(existente, parada, retangulo, regiao=regiao, ponto_da_pessoa=True):
                return None
            return await self._ligar(parada, existente, da_pessoa=True)
        dados = await self._detalhe(id_google)
        if dados is None or not cadastro_aceito(dados, parada, retangulo, ponto_da_pessoa=True, regiao=regiao):
            return None
        return await self._gravar(parada, dados, existente, da_pessoa=True)

    async def _por_busca(self, parada: Parada, regiao: Regiao | None) -> Lugar | None:
        retangulo = _retangulo_de(regiao)
        resultado = await self._busca(parada, regiao)
        if resultado is None or resultado.latitude is None or resultado.longitude is None:
            return None
        chave_da_coordenada = _chave_da_coordenada(resultado.latitude, resultado.longitude)
        dono = self._coordenadas.get(chave_da_coordenada)
        if dono is not None and dono != resultado.id_google and endereco_generico(resultado.endereco_completo):
            # Rio Sucuri: cadastro genérico ("Bonito - MS, CEP") na MESMA coordenada de outro lugar já aceito é o pino
            # padrão do Google, não o lugar. Recusa em vez de pôr o marcador no lugar errado.
            _registro.warning("identificacao recusada motivo=coordenada_repetida_em_cadastro_generico")
            return None
        lugar = await self._por_busca_aceita(parada, regiao, resultado, retangulo)
        if lugar is not None:
            self._coordenadas.setdefault(chave_da_coordenada, resultado.id_google)
        return lugar

    async def _por_busca_aceita(
        self, parada: Parada, regiao: Regiao | None, resultado: ResultadoDePesquisa, retangulo: Retangulo | None
    ) -> Lugar | None:
        existente = await self._lugares.buscar_por_id_google(resultado.id_google)
        if existente is not None and _tem_par(existente):
            # O lugar gravado não guarda tipos; vale o que a busca atual trouxe.
            if not _coordenada_aceita(
                existente, parada, retangulo, resultado.tipos, resultado.tipo_principal, regiao=regiao
            ):
                return None
            return await self._ligar(parada, existente)
        dados = _cadastro_da_busca(resultado)
        if not cadastro_aceito(dados, parada, retangulo, regiao=regiao):
            return None
        return await self._gravar(parada, dados, existente)

    async def _gravar(
        self,
        parada: Parada,
        dados: CadastroDeLugar,
        existente: Lugar | None,
        *,
        da_pessoa: bool = False,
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
        return await self._ligar(parada, existente, da_pessoa=da_pessoa)

    async def _ligar(self, parada: Parada, lugar: Lugar, *, da_pessoa: bool = False) -> Lugar | None:
        """`da_pessoa`: o Place ID que a PESSOA escolheu vale por escolha explícita e nunca é desfeito como pino (z2)."""

        if parada.id_lugar != lugar.id:
            if self._so_resolver:
                self.ligacoes[parada.id] = lugar
                if not da_pessoa:
                    self._ligadas_agora.add(parada.id)
                return lugar
            if self._sem_transacao_no_google:
                # T14-06: só liga se ninguém mudou o lugar da parada desde a leitura; senão respeita a edição.
                if not await self._paradas.ligar_lugar_se_igual(parada.id, lugar.id, parada.id_lugar):
                    set_committed_value(parada, "id_lugar", await self._paradas.id_do_lugar(parada.id))
                    return lugar if parada.id_lugar == lugar.id else None
                set_committed_value(parada, "id_lugar", lugar.id)  # o banco já tem; sem UPDATE redundante depois
            else:
                parada.id_lugar = lugar.id
                await self._paradas.atualizar(parada)
            self._alterou = True
            if not da_pessoa:
                self._ligadas_agora.add(parada.id)
        return lugar

    async def _soltar(self) -> None:
        """T14-06: fecha a transação (e devolve a conexão) antes de esperar o Google. Sem efeito fora do modo."""

        if self._sem_transacao_no_google and self._sessao.in_transaction():
            await self._sessao.commit()
            self._alterou = False

    async def _detalhe(self, id_google: str) -> CadastroDeLugar | None:
        if id_google in self._detalhes:
            return self._detalhes[id_google]
        await self._soltar()
        try:
            dados = await detalhar_lugar(self._configuracao, id_google)
        except RecursoNaoEncontrado:
            dados = None
        self._detalhes[id_google] = dados
        return dados

    async def _busca(self, parada: Parada, regiao: Regiao | None) -> ResultadoDePesquisa | None:
        """Resolve o nome da parada em um lugar do Google por tentativas progressivas (ver `mapas/resolucao.py`).

        Cada tentativa só roda se a anterior não confirmou e nenhuma roda depois de um empate entre lugares
        distintos com o mesmo nome (ambíguo: nunca se escolhe). Ao fim, uma passada com limiar de nome mais
        brando considera tudo o que as tentativas trouxeram, mas só aceita candidato único, de tipo conhecido,
        dentro da cidade ou do raio regional. Nunca vale "o primeiro resultado".
        """

        chave = (parada.nome_da_parada, parada.cidade, parada.pais)
        if chave in self._buscas:
            return self._buscas[chave]
        retangulo = _retangulo_de(regiao)
        nome_local = getattr(parada, "nome_local", None)
        estrangeiro = bool(regiao and regiao.sigla_do_pais and regiao.sigla_do_pais.upper() != "BR")
        alvos = alvos_do_nome(parada.nome_da_parada, nome_local, estrangeiro=estrangeiro, ignorar=(parada.cidade,))
        # I2: nome escolhido da lista de lugares reais da 2ª rodada traz o resultado do Google junto. Passa pelas
        # mesmas validações (nome, tipo, cidade), sem nova busca e sem depender de reencontrá-lo pelo nome.
        candidato = getattr(parada, "resultado_candidato", None)
        if candidato is not None:
            escolhido = resultado_unico([candidato], parada, retangulo, regiao=regiao, alvos=alvos, coordenadas=self._coordenadas)
            if escolhido is not None:
                self._buscas[chave] = escolhido
                self.origens[chave] = "candidato"
                return escolhido
        coletados: dict[str, ResultadoDePesquisa] = {}
        escolhido: ResultadoDePesquisa | None = None
        ambiguo = False
        for indice, consulta in enumerate(plano_de_consultas(parada.nome_da_parada, nome_local, regiao)):
            if indice > 0 and not self._pode_tentar_mais():
                break
            resultados = await self._consultar(parada, consulta, regiao, alvos)
            for resultado in resultados:
                coletados.setdefault(resultado.id_google, resultado)
            motivos: list[str] = []
            escolhido = resultado_unico(
                resultados, parada, retangulo, regiao=regiao, alvos=alvos, motivos=motivos, coordenadas=self._coordenadas
            )
            if escolhido is not None:
                self.origens[chave] = consulta.origem
                break
            if "ambiguo" in motivos:
                ambiguo = True  # lugares distintos com o mesmo nome: nenhuma outra tentativa os desempata
                break
        if escolhido is None and coletados and not ambiguo:
            # Passada branda só quando não houve ambiguidade (m4): desfazer um empate por um filtro seria escolher.
            escolhido = resultado_unico(
                list(coletados.values()),
                parada,
                retangulo,
                regiao=regiao,
                alvos=alvos,
                limiar_nome=LIMIAR_DE_NOME_BRANDO,
                exigir_tipos=True,
                brando=True,
                motivos=[],
                coordenadas=self._coordenadas,
            )
            if escolhido is not None:
                self.origens[chave] = "branda"
        if escolhido is not None:
            _registro.info("identificacao confirmou por tentativa=%s", self.origens.get(chave))
        self._buscas[chave] = escolhido
        return escolhido

    def _pode_tentar_mais(self) -> bool:
        if self._cota_esgotada:
            return False
        if self._ate is not None and time.monotonic() >= self._ate:
            return False
        if self._fundo_de_extras <= 0:
            return False
        self._fundo_de_extras -= 1
        return True

    async def _consultar(
        self,
        parada: Parada,
        consulta,
        regiao: Regiao | None,
        alvos: tuple[str, ...],
    ) -> list[ResultadoDePesquisa]:
        destino = ", ".join(
            parte for parte in (parada.cidade, regiao.estado if regiao else None, parada.pais) if parte
        )
        if consulta.autocomplete:
            return await self._por_autocomplete(parada, consulta, regiao, alvos)
        await self._soltar()
        return await pesquisar_no_google(
            self._configuracao, _pedido_de_identificacao(consulta, destino, regiao), para_identificacao=True
        )

    async def _por_autocomplete(
        self,
        parada: Parada,
        consulta,
        regiao: Regiao | None,
        alvos: tuple[str, ...],
    ) -> list[ResultadoDePesquisa]:
        """Última tentativa: o autocomplete tolera digitação errada. Só vira candidato o que se parece com o nome
        e só o melhor deles passa pelo detalhe (1 requisição a mais); a coordenada e a validação são as de sempre."""

        centro = regiao.centro_efetivo if regiao else None
        await self._soltar()
        sugestoes = await autocompletar_lugar(
            self._configuracao,
            f"{consulta.texto} {parada.cidade}",
            idioma=consulta.idioma,
            sigla_do_pais=regiao.sigla_do_pais if regiao else None,
            latitude=centro[0] if centro else None,
            longitude=centro[1] if centro else None,
            raio_metros=RAIO_DO_VIES_EM_METROS,
        )
        referencias = (parada.nome_da_parada, *alvos)
        pontuadas = sorted(
            ((max(similaridade_de_nome(r, s.nome, (parada.cidade,)) for r in referencias), s) for s in sugestoes),
            key=lambda par: par[0],
            reverse=True,
        )
        if not pontuadas or pontuadas[0][0] < LIMIAR_DE_NOME_BRANDO:
            return []
        dados = await self._detalhe(pontuadas[0][1].id_google)
        if dados is None or dados.latitude is None or dados.longitude is None:
            return []
        resultado = ResultadoDePesquisa(
            id_google=dados.id_google,
            nome_do_lugar=dados.nome_do_lugar,
            endereco_completo=dados.endereco_completo,
            cidade=dados.cidade,
            pais=dados.pais,
            sigla_do_pais=dados.sigla_do_pais,
            latitude=dados.latitude,
            longitude=dados.longitude,
        )
        resultado._tipos = list(dados.tipos)
        resultado._tipo_principal = dados.tipo_principal
        return [resultado]

    async def _regiao(self, destino: Destino | None) -> Regiao | None:
        """Contexto geográfico do destino (viewport, centro, estado, país). Uma leitura por cidade, com cache de
        sucesso (no processo) e de falha (na associação): D-f."""

        if destino is None or not destino.id_google_cidade:
            return None
        codigo = destino.id_google_cidade
        if codigo in self._regioes:
            return self._regioes[codigo]
        if codigo in self._falhas_de_regiao:
            raise self._falhas_de_regiao[codigo]
        await self._soltar()
        try:
            retangulo = await retangulo_da_cidade(obter_cliente(self._configuracao), codigo)
        except RecursoNaoEncontrado:
            self._regioes[codigo] = None
            return None
        except ErroDoGoogleMaps as erro:
            self._falhas_de_regiao[codigo] = erro
            raise
        contexto = contexto_em_cache(codigo)
        regiao = Regiao(
            centro=contexto.centro if contexto else None,
            retangulo=retangulo,
            estado=contexto.estado if contexto else None,
            estado_sigla=contexto.estado_sigla if contexto else None,
            sigla_do_pais=(contexto.sigla_do_pais if contexto else None) or getattr(destino, "sigla_do_pais", None),
        )
        self._regioes[codigo] = regiao
        return regiao

    async def _destinos_da_viagem(self, id_da_viagem: uuid.UUID) -> list[Destino]:
        return await listar_todas(self._destinos.listar, id_da_viagem, DestinoRepository.LIMITE_MAXIMO)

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


_chave_da_coordenada = chave_da_coordenada  # nome histórico (testes)


def _retangulo_de(regiao: Regiao | None) -> Retangulo | None:
    return regiao.retangulo if regiao is not None else None


def _pedido_de_identificacao(consulta, destino: str, regiao: Regiao | None) -> PedidoDeIdentificacao:
    centro = regiao.centro_efetivo if regiao else None
    return PedidoDeIdentificacao(
        texto=consulta.texto[:200],
        destino=destino[:120] or None,
        limite=5,
        idioma=consulta.idioma,
        codigo_de_regiao=(regiao.sigla_do_pais if regiao else None),
        latitude=Decimal(str(round(centro[0], 6))) if centro else None,
        longitude=Decimal(str(round(centro[1], 6))) if centro else None,
        raio_metros=RAIO_DO_VIES_EM_METROS if centro else None,
    )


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
    *,
    regiao: Regiao | None = None,
    ponto_da_pessoa: bool = False,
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
        regiao=regiao,
        ponto_da_pessoa=ponto_da_pessoa,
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
