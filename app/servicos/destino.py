"""Regras dos destinos de uma viagem. Não abre outra sessão."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.configuracao import limites
from app.erros import Conflito, LimiteDeNegocio, RecursoNaoEncontrado
from app.esquemas.destino import (
    AtualizacaoDeDestino,
    CadastroDeDestino,
    DestinoSaida,
    PontoDestinoSaida,
    PontoDoDestino,
    ReordenacaoDeDestinos,
)
from app.modelos.destino import Destino
from app.modelos.ponto_destino import PontoDestino
from app.repositorios.destino import DestinoRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.ponto_destino import PontoDestinoRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico


class DestinoServico(Servico):
    """Destinos da viagem de quem pede.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. O lugar, quando vem no pedido,
    precisa já existir. Esta camada não cria lugar, não consulta mapa e
    não gera roteiro. A ordem usada é `ordem_do_destino`. País, cidade,
    Place ID e permanência são gravados no próprio destino. O Place ID
    não vira lugar nem ocupa `id_lugar`. O nome não é copiado da cidade.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._destinos = self.na_sessao(DestinoRepository)
        self._lugares = self.na_sessao(LugarRepository)
        self._pontos = self.na_sessao(PontoDestinoRepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        dados: CadastroDeDestino,
    ) -> DestinoSaida:
        await self._exigir_viagem_da_conta(id_do_solicitante, id_da_viagem)
        await self._exigir_lugar(dados.id_lugar)
        existentes = await self._todos(id_da_viagem)
        maximo = limites().viagen_limite_destinos_por_viagem
        if len(existentes) >= maximo:
            raise LimiteDeNegocio(f"Uma viagem aceita no máximo {maximo} destinos.")
        proxima = 1 + max((destino.ordem_do_destino for destino in existentes), default=0)
        destino = Destino(
            id_da_viagem=id_da_viagem,
            ordem_do_destino=proxima,
            nome_destino=dados.nome_destino,
            id_lugar=dados.id_lugar,
            pais=dados.pais,
            sigla_do_pais=dados.sigla_do_pais,
            cidade=dados.cidade,
            id_google_cidade=dados.id_google_cidade,
            quantidade_de_dias=dados.quantidade_de_dias,
        )
        await self._destinos.adicionar(destino)
        pontos = await self._gravar_pontos(destino.id, dados.pontos)
        await self.concluir()
        return _saida(destino, pontos)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_do_destino: uuid.UUID,
    ) -> DestinoSaida:
        await self._exigir_viagem_da_conta(id_do_solicitante, id_da_viagem)
        destino = await self._destinos.buscar_da_viagem(id_do_destino, id_da_viagem)
        if destino is None:
            raise RecursoNaoEncontrado()
        pontos = await self._pontos.listar_dos_destinos([destino.id])
        return _saida(destino, pontos)

    async def listar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        *,
        limite: int,
        deslocamento: int = 0,
    ) -> list[DestinoSaida]:
        await self._exigir_viagem_da_conta(id_do_solicitante, id_da_viagem)
        destinos = await self._destinos.listar(
            id_da_viagem,
            limite=limite,
            deslocamento=deslocamento,
        )
        return await self._saidas(destinos)

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_do_destino: uuid.UUID,
        dados: AtualizacaoDeDestino,
    ) -> DestinoSaida:
        await self._exigir_viagem_da_conta(id_do_solicitante, id_da_viagem)
        if dados.foi_informado("id_lugar"):
            await self._exigir_lugar(dados.id_lugar)
        destino = await self._destinos.buscar_da_viagem(id_do_destino, id_da_viagem)
        if destino is None:
            raise RecursoNaoEncontrado()
        alteracoes = dados.campos_informados()
        alteracoes.pop("pontos", None)
        informou_pontos = dados.foi_informado("pontos")
        if not alteracoes and not informou_pontos:
            pontos = await self._pontos.listar_dos_destinos([destino.id])
            return _saida(destino, pontos)
        for campo, valor in alteracoes.items():
            setattr(destino, campo, valor)
        if alteracoes:
            await self._destinos.atualizar(destino)
        if informou_pontos:
            pontos = await self._gravar_pontos(destino.id, dados.pontos or [])
        else:
            pontos = await self._pontos.listar_dos_destinos([destino.id])
        await self.concluir()
        return _saida(destino, pontos)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_do_destino: uuid.UUID,
    ) -> None:
        await self._exigir_viagem_da_conta(id_do_solicitante, id_da_viagem)
        if not await self._destinos.pertence_a_viagem(id_do_destino, id_da_viagem):
            raise RecursoNaoEncontrado()
        removido = await self._destinos.excluir(id_do_destino)
        if removido is None:
            raise RecursoNaoEncontrado()
        await self._fechar_buracos(id_da_viagem)
        await self.concluir()

    async def pertence(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_do_destino: uuid.UUID,
    ) -> bool:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            return False
        return await self._destinos.pertence_a_viagem(id_do_destino, id_da_viagem)

    async def reordenar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        dados: ReordenacaoDeDestinos,
    ) -> list[DestinoSaida]:
        await self._exigir_viagem_da_conta(id_do_solicitante, id_da_viagem)
        destinos = await self._todos(id_da_viagem)
        por_id = {destino.id: destino for destino in destinos}
        if any(identificador not in por_id for identificador in dados.ids):
            raise RecursoNaoEncontrado()
        if len(dados.ids) != len(por_id) or len(dados.ids) != len(set(dados.ids)):
            raise Conflito()
        ordenados = [por_id[identificador] for identificador in dados.ids]
        if _ja_esta_na_ordem(ordenados):
            return await self._saidas(ordenados)
        maior = max(destino.ordem_do_destino for destino in ordenados)
        for indice, destino in enumerate(ordenados, start=1):
            destino.ordem_do_destino = maior + indice
            await self._destinos.atualizar(destino)
        for indice, destino in enumerate(ordenados, start=1):
            destino.ordem_do_destino = indice
            await self._destinos.atualizar(destino)
        await self.concluir()
        return await self._saidas(ordenados)

    async def _exigir_viagem_da_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> None:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            raise RecursoNaoEncontrado()

    async def _exigir_lugar(self, id_lugar: uuid.UUID | None) -> None:
        if id_lugar is None:
            return
        if not await self._lugares.existe(id_lugar):
            raise RecursoNaoEncontrado()

    async def _todos(self, id_da_viagem: uuid.UUID) -> list[Destino]:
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

    async def _gravar_pontos(
        self,
        id_do_destino: uuid.UUID,
        itens: list[PontoDoDestino],
    ) -> list[PontoDestino]:
        return await self._pontos.substituir(id_do_destino, _linhas_de_ponto(id_do_destino, itens))

    async def _saidas(self, destinos: list[Destino]) -> list[DestinoSaida]:
        pontos = await self._pontos.listar_dos_destinos([destino.id for destino in destinos])
        por_destino: dict[uuid.UUID, list[PontoDestino]] = {}
        for ponto in pontos:
            por_destino.setdefault(ponto.id_do_destino, []).append(ponto)
        return [_saida(destino, por_destino.get(destino.id, [])) for destino in destinos]

    async def _fechar_buracos(self, id_da_viagem: uuid.UUID) -> None:
        restantes = sorted(
            await self._todos(id_da_viagem),
            key=lambda destino: (destino.ordem_do_destino, destino.id),
        )
        for indice, destino in enumerate(restantes, start=1):
            if destino.ordem_do_destino != indice:
                destino.ordem_do_destino = indice
                await self._destinos.atualizar(destino)


def _ja_esta_na_ordem(destinos: list[Destino]) -> bool:
    return [destino.ordem_do_destino for destino in destinos] == list(range(1, len(destinos) + 1))


def _linhas_de_ponto(
    id_do_destino: uuid.UUID,
    itens: list[PontoDoDestino],
) -> list[PontoDestino]:
    return [
        PontoDestino(
            id_do_destino=id_do_destino,
            ordem=indice,
            nome=item.nome,
            id_google=item.id_google,
            texto=item.texto,
            local=item.local,
            cidade=item.cidade,
            pais=item.pais,
        )
        for indice, item in enumerate(itens, start=1)
    ]


def _saida(destino: Destino, pontos: list[PontoDestino] | None = None) -> DestinoSaida:
    sigla = destino.sigla_do_pais.strip() if destino.sigla_do_pais else None
    return DestinoSaida(
        id=destino.id,
        id_da_viagem=destino.id_da_viagem,
        ordem_do_destino=destino.ordem_do_destino,
        nome_destino=destino.nome_destino,
        id_lugar=destino.id_lugar,
        pais=destino.pais,
        sigla_do_pais=sigla or None,
        cidade=destino.cidade,
        id_google_cidade=destino.id_google_cidade,
        quantidade_de_dias=destino.quantidade_de_dias,
        pontos=[_ponto(ponto) for ponto in pontos or []],
    )


def _ponto(ponto: PontoDestino) -> PontoDestinoSaida:
    return PontoDestinoSaida(
        id=ponto.id,
        id_do_destino=ponto.id_do_destino,
        ordem=ponto.ordem,
        nome=ponto.nome,
        id_google=ponto.id_google,
        texto=ponto.texto,
        local=ponto.local,
        cidade=ponto.cidade,
        pais=ponto.pais,
    )
