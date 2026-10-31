"""Regras do catálogo de lugares. Não abre outra sessão e não consulta mapa."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.lugar import AtualizacaoDeLugar, CadastroDeLugar, LugarSaida
from app.modelos.lugar import Lugar
from app.repositorios.lugar import LugarRepository
from app.servicos.base import Servico


class LugarServico(Servico):
    """Lugar reconhecido e compartilhado. Não tem dono.

    A sessão chega pronta. O repositório sai dela. Gravação chama
    `concluir` uma vez. Leitura não grava. O código do Google é obrigatório
    e único, comparado como foi gravado. A exclusão de um lugar ainda
    referenciado fica com o `RESTRICT` do banco. Esta camada não chama
    serviço externo.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._lugares = self.na_sessao(LugarRepository)

    async def cadastrar(self, dados: CadastroDeLugar) -> LugarSaida:
        if await self._lugares.existe_id_google(dados.id_google):
            raise Conflito()
        lugar = Lugar(
            id_google=dados.id_google,
            nome_do_lugar=dados.nome_do_lugar,
            tipo_busca=dados.tipo_busca,
        )
        _aplicar(lugar, dados)
        await self._lugares.adicionar(lugar)
        await self.concluir()
        return _saida(lugar)

    async def buscar(self, identificador: uuid.UUID) -> LugarSaida:
        lugar = await self._lugares.buscar_por_id(identificador)
        if lugar is None:
            raise RecursoNaoEncontrado()
        return _saida(lugar)

    async def buscar_por_id_google(self, id_google: str) -> LugarSaida:
        lugar = await self._lugares.buscar_por_id_google(id_google)
        if lugar is None:
            raise RecursoNaoEncontrado()
        return _saida(lugar)

    async def listar(self, *, limite: int, deslocamento: int = 0) -> list[LugarSaida]:
        lugares = await self._lugares.listar(limite=limite, deslocamento=deslocamento)
        return [_saida(lugar) for lugar in lugares]

    async def atualizar(
        self,
        identificador: uuid.UUID,
        dados: AtualizacaoDeLugar,
    ) -> LugarSaida:
        lugar = await self._lugares.buscar_por_id(identificador)
        if lugar is None:
            raise RecursoNaoEncontrado()
        outro = await self._lugares.buscar_por_id_google(dados.id_google)
        if outro is not None and outro.id != lugar.id:
            raise Conflito()
        _aplicar(lugar, dados)
        await self._lugares.atualizar(lugar)
        await self.concluir()
        return _saida(lugar)

    async def excluir(self, identificador: uuid.UUID) -> None:
        removido = await self._lugares.excluir(identificador)
        if removido is None:
            raise RecursoNaoEncontrado()
        await self.concluir()


def _aplicar(lugar: Lugar, dados: CadastroDeLugar | AtualizacaoDeLugar) -> None:
    lugar.id_google = dados.id_google
    lugar.nome_do_lugar = dados.nome_do_lugar
    lugar.endereco_completo = dados.endereco_completo
    lugar.cidade = dados.cidade
    lugar.pais = dados.pais
    lugar.sigla_do_pais = dados.sigla_do_pais
    lugar.latitude = dados.latitude
    lugar.longitude = dados.longitude
    lugar.tipo_busca = dados.tipo_busca


def _saida(lugar: Lugar) -> LugarSaida:
    return LugarSaida(
        id=lugar.id,
        id_google=lugar.id_google,
        nome_do_lugar=lugar.nome_do_lugar,
        endereco_completo=lugar.endereco_completo,
        cidade=lugar.cidade,
        pais=lugar.pais,
        sigla_do_pais=lugar.sigla_do_pais,
        latitude=lugar.latitude,
        longitude=lugar.longitude,
        tipo_busca=lugar.tipo_busca,
        data_consulta=lugar.data_consulta,
    )
