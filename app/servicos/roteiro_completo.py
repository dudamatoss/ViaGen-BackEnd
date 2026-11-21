"""Leitura agregada da proposta para o PDF (Tarefa 11, B12). Só lê o banco: sem Google, sem cota, sem gravação.

Uma resposta com viagem, destinos, dias, paradas, o lugar de cada parada (endereço, coordenada, place_id) e o trajeto
gravado que sai dela. A posse é a das demais rotas: viagem ou proposta de outra conta ⇒ 404.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import RecursoNaoEncontrado
from app.esquemas.roteiro_completo import (
    DeslocamentoDoRoteiro,
    DestinoDoRoteiro,
    DiaDoRoteiro,
    LugarDoRoteiro,
    ParadaDoRoteiro,
    RoteiroCompleto,
    ViagemDoRoteiro,
)
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.trajeto import TrajetoRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico


class RoteiroCompletoServico(Servico):
    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._propostas = self.na_sessao(PropostaRepository)
        self._dias = self.na_sessao(DiaRoteiroRepository)
        self._paradas = self.na_sessao(ParadaRepository)
        self._lugares = self.na_sessao(LugarRepository)
        self._destinos = self.na_sessao(DestinoRepository)
        self._trajetos = self.na_sessao(TrajetoRepository)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> RoteiroCompleto:
        viagem = await self._viagens.buscar_do_usuario(id_da_viagem, id_do_solicitante)
        if viagem is None:
            raise RecursoNaoEncontrado()
        proposta = await self._propostas.buscar_da_viagem(id_da_proposta, id_da_viagem)
        if proposta is None:
            raise RecursoNaoEncontrado()
        destinos = await self._todos(self._destinos.listar, id_da_viagem, DestinoRepository.LIMITE_MAXIMO)
        dias = await self._todos(self._dias.listar, id_da_proposta, DiaRoteiroRepository.LIMITE_MAXIMO)
        paradas_por_dia = {dia.id: await self._todos(self._paradas.listar, dia.id, ParadaRepository.LIMITE_MAXIMO) for dia in dias}
        todas = [parada for lista in paradas_por_dia.values() for parada in lista]
        lugares = {
            lugar.id: lugar
            for lugar in await self._lugares.buscar_por_ids([p.id_lugar for p in todas if p.id_lugar is not None])
        }
        trajetos = {t.id_saida: t for t in await self._trajetos.listar_por_saidas([p.id for p in todas])} if todas else {}
        return RoteiroCompleto(
            id_da_viagem=viagem.id,
            id_da_proposta=proposta.id,
            numero_da_proposta=proposta.numero_da_proposta,
            status_exibicao=proposta.status_exibicao,
            atual=proposta.atual,
            data_inicio=proposta.data_inicio,
            quantidade_de_dias=proposta.quantidade_de_dias,
            viagem=ViagemDoRoteiro.model_validate(viagem, from_attributes=True),
            destinos=[DestinoDoRoteiro.model_validate(d, from_attributes=True) for d in destinos],
            dias=[
                DiaDoRoteiro(
                    id=dia.id,
                    numero_do_dia=dia.numero_do_dia,
                    data_dia=dia.data_dia,
                    titulo_do_dia=dia.titulo_do_dia,
                    paradas=[
                        _parada(p, lugares.get(p.id_lugar) if p.id_lugar else None, trajetos.get(p.id))
                        for p in sorted(paradas_por_dia[dia.id], key=lambda item: (item.ordem_no_dia, str(item.id)))
                    ],
                )
                for dia in sorted(dias, key=lambda item: (item.numero_do_dia, str(item.id)))
            ],
        )

    @staticmethod
    async def _todos(listar, alvo: uuid.UUID, limite: int) -> list:
        itens: list = []
        deslocamento = 0
        while True:
            pagina = await listar(alvo, limite=limite, deslocamento=deslocamento)
            itens.extend(pagina)
            if len(pagina) < limite:
                return itens
            deslocamento += limite


def _parada(parada, lugar, trajeto) -> ParadaDoRoteiro:
    return ParadaDoRoteiro(
        id=parada.id,
        ordem_no_dia=parada.ordem_no_dia,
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
        lugar=None if lugar is None else LugarDoRoteiro.model_validate(lugar, from_attributes=True),
        deslocamento=(
            None
            if trajeto is None
            else DeslocamentoDoRoteiro(
                id_chegada=trajeto.id_chegada,
                transporte=trajeto.transporte,
                distancia_em_metros=trajeto.distancia_em_metros,
                tempo_em_segundos=trajeto.tempo_em_segundos,
            )
        ),
    )
