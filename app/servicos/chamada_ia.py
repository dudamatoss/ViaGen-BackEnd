"""Regras das chamadas a um modelo. Não abre outra sessão e não chama a IA."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import RecursoNaoEncontrado
from app.esquemas.chamada_ia import (
    AtualizacaoDeChamadaIA,
    CadastroDeChamadaIA,
    ChamadaIASaida,
)
from app.modelos.chamada_ia import ChamadaIA
from app.repositorios.chamada_ia import ChamadaIARepository
from app.repositorios.geracao import GeracaoRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico


class ChamadaIAServico(Servico):
    """Metadados de uma chamada feita durante a geração da viagem de quem pede.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. A chamada nasce ligada a uma
    geração já gravada nessa viagem. A ordem vem no pedido. Apagar a
    chamada esvazia `avisos_roteiro.id_chamada` pelo banco e conserva o
    aviso. Esta camada não escolhe modelo, não calcula custo e não
    consulta o provedor.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._geracoes = self.na_sessao(GeracaoRepository)
        self._chamadas = self.na_sessao(ChamadaIARepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        dados: CadastroDeChamadaIA,
    ) -> ChamadaIASaida:
        await self._geracao_da_conta(id_do_solicitante, id_da_viagem, id_da_geracao)
        chamada = ChamadaIA(
            id_geracao=id_da_geracao,
            ordem_da_chamada=dados.ordem_da_chamada,
            fornecedor=dados.fornecedor,
            modelo=dados.modelo,
            esforco=dados.esforco,
            modo_de_raciocinio=dados.modo_de_raciocinio,
            motivo=dados.motivo,
            resultado=dados.resultado,
            texto_enviado_para_ia=dados.texto_enviado_para_ia,
            texto_reusado=dados.texto_reusado,
            texto_resposta=dados.texto_resposta,
            custo_dolar=dados.custo_dolar,
            codigo_erro=dados.codigo_erro,
            data_inicio=dados.data_inicio,
            data_fim=dados.data_fim,
        )
        await self._chamadas.adicionar(chamada)
        await self.concluir()
        return _saida(chamada)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        id_da_chamada: uuid.UUID,
    ) -> ChamadaIASaida:
        await self._geracao_da_conta(id_do_solicitante, id_da_viagem, id_da_geracao)
        chamada = await self._chamadas.buscar_da_geracao(id_da_chamada, id_da_geracao)
        if chamada is None:
            raise RecursoNaoEncontrado()
        return _saida(chamada)

    async def listar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        *,
        limite: int,
        deslocamento: int = 0,
    ) -> list[ChamadaIASaida]:
        await self._geracao_da_conta(id_do_solicitante, id_da_viagem, id_da_geracao)
        chamadas = await self._chamadas.listar(
            id_da_geracao,
            limite=limite,
            deslocamento=deslocamento,
        )
        return [_saida(chamada) for chamada in chamadas]

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        id_da_chamada: uuid.UUID,
        dados: AtualizacaoDeChamadaIA,
    ) -> ChamadaIASaida:
        await self._geracao_da_conta(id_do_solicitante, id_da_viagem, id_da_geracao)
        chamada = await self._chamadas.buscar_da_geracao(id_da_chamada, id_da_geracao)
        if chamada is None:
            raise RecursoNaoEncontrado()
        chamada.resultado = dados.resultado
        chamada.texto_enviado_para_ia = dados.texto_enviado_para_ia
        chamada.texto_reusado = dados.texto_reusado
        chamada.texto_resposta = dados.texto_resposta
        chamada.custo_dolar = dados.custo_dolar
        chamada.codigo_erro = dados.codigo_erro
        chamada.data_fim = dados.data_fim
        await self._chamadas.atualizar(chamada)
        await self.concluir()
        return _saida(chamada)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        id_da_chamada: uuid.UUID,
    ) -> None:
        await self._geracao_da_conta(id_do_solicitante, id_da_viagem, id_da_geracao)
        if not await self._chamadas.pertence_a_geracao(id_da_chamada, id_da_geracao):
            raise RecursoNaoEncontrado()
        removida = await self._chamadas.excluir(id_da_chamada)
        if removida is None:
            raise RecursoNaoEncontrado()
        await self.concluir()

    async def _geracao_da_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
    ) -> None:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            raise RecursoNaoEncontrado()
        if not await self._geracoes.pertence_a_viagem(id_da_geracao, id_da_viagem):
            raise RecursoNaoEncontrado()


def _saida(chamada: ChamadaIA) -> ChamadaIASaida:
    return ChamadaIASaida(
        id=chamada.id,
        id_geracao=chamada.id_geracao,
        ordem_da_chamada=chamada.ordem_da_chamada,
        fornecedor=chamada.fornecedor,
        modelo=chamada.modelo,
        esforco=chamada.esforco,
        modo_de_raciocinio=chamada.modo_de_raciocinio,
        motivo=chamada.motivo,
        resultado=chamada.resultado,
        texto_enviado_para_ia=chamada.texto_enviado_para_ia,
        texto_reusado=chamada.texto_reusado,
        texto_resposta=chamada.texto_resposta,
        custo_dolar=chamada.custo_dolar,
        codigo_erro=chamada.codigo_erro,
        data_inicio=chamada.data_inicio,
        data_fim=chamada.data_fim,
    )
