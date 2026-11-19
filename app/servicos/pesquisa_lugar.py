"""Pesquisa no Google e gravação só do lugar escolhido."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.configuracao import Configuracao
from app.esquemas.pesquisa_lugar import (
    PedidoDePesquisa,
    ResultadoDePesquisa,
    SelecaoDeLugar,
)
from app.mapas.erros import RespostaDoGoogleMapsInesperada
from app.mapas.pesquisa import detalhar_lugar, filtrar_por_categoria, pesquisar_no_google
from app.repositorios.lugar import LugarRepository
from app.servicos.base import Servico
from app.servicos.lugar import LugarServico, _saida


class PesquisaLugarServico(Servico):
    """A busca não grava. A seleção reutiliza `id_google` e não atualiza a linha antiga."""

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._lugares = self.na_sessao(LugarRepository)
        self._catalogo = self.na_sessao(LugarServico)

    async def pesquisar(
        self,
        configuracao: Configuracao,
        pedido: PedidoDePesquisa,
    ) -> list[ResultadoDePesquisa]:
        resultados = filtrar_por_categoria(await pesquisar_no_google(configuracao, pedido), pedido)
        existentes = await self._lugares.ids_google_existentes(
            [resultado.id_google for resultado in resultados]
        )
        return [
            resultado.model_copy(update={"ja_cadastrado": resultado.id_google in existentes})
            for resultado in resultados
        ]

    async def selecionar(self, id_google: str, configuracao: Configuracao) -> SelecaoDeLugar:
        existente = await self._lugares.buscar_por_id_google(id_google)
        if existente is not None:
            return SelecaoDeLugar(lugar=_saida(existente), criado=False)
        dados = await detalhar_lugar(configuracao, id_google)
        if dados.id_google != id_google:
            raise RespostaDoGoogleMapsInesperada()
        return SelecaoDeLugar(lugar=await self._catalogo.cadastrar(dados), criado=True)
