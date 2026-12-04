"""Regras das paradas de um dia. Não abre outra sessão e não calcula trajeto."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import ConflitoComCodigo, RecursoNaoEncontrado
from app.esquemas.parada import AtualizacaoDeParada, CadastroDeParada, ParadaSaida
from app.modelos.parada import Parada
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico
from app.servicos.hospedagem_do_dia import origem_efetiva
from app.servicos.acesso import bloquear_proposta, exigir_dia_da_conta
from app.servicos.pendencias import obrigatoriedade_da_parada


class ParadaServico(Servico):
    """Atividades do dia, na viagem de quem pede.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. A ordem chega no pedido.
    O lugar, quando vem preenchido, precisa já existir. Esta camada não
    cria lugar, não consulta mapa e não grava trajeto.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._propostas = self.na_sessao(PropostaRepository)
        self._dias = self.na_sessao(DiaRoteiroRepository)
        self._paradas = self.na_sessao(ParadaRepository)
        self._lugares = self.na_sessao(LugarRepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        dados: CadastroDeParada,
    ) -> ParadaSaida:
        await exigir_dia_da_conta(self._viagens, self._propostas, self._dias, id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        await bloquear_proposta(self._propostas, id_da_proposta)  # T14-71
        await self._exigir_lugar(dados.id_lugar)
        parada = Parada(id_do_dia=id_do_dia)
        _aplicar(parada, dados)
        await self._paradas.adicionar(parada)
        await self.concluir()
        return _saida(parada)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        id_da_parada: uuid.UUID,
    ) -> ParadaSaida:
        await exigir_dia_da_conta(self._viagens, self._propostas, self._dias, id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        parada = await self._paradas.buscar_do_dia(id_da_parada, id_do_dia)
        if parada is None:
            raise RecursoNaoEncontrado()
        return _saida(parada)

    async def listar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        *,
        limite: int,
        deslocamento: int = 0,
    ) -> list[ParadaSaida]:
        await exigir_dia_da_conta(self._viagens, self._propostas, self._dias, id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        paradas = await self._paradas.listar(
            id_do_dia,
            limite=limite,
            deslocamento=deslocamento,
        )
        return [_saida(parada) for parada in paradas]

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        id_da_parada: uuid.UUID,
        dados: AtualizacaoDeParada,
        confirmar_remocao_de_obrigatorio: bool = False,
    ) -> ParadaSaida:
        await exigir_dia_da_conta(self._viagens, self._propostas, self._dias, id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        await bloquear_proposta(self._propostas, id_da_proposta)  # T14-71
        if dados.foi_informado("id_lugar"):
            await self._exigir_lugar(dados.id_lugar)
        parada = await self._paradas.buscar_do_dia(id_da_parada, id_do_dia)
        if parada is None:
            raise RecursoNaoEncontrado()
        alteracoes = dados.campos_informados()
        if not alteracoes:
            return _saida(parada)
        deixa_de_ser_ponto = ("tipo_da_parada" in alteracoes and alteracoes["tipo_da_parada"] != parada.tipo_da_parada) or (
            "id_lugar" in alteracoes and alteracoes["id_lugar"] != parada.id_lugar
        )
        if deixa_de_ser_ponto and not confirmar_remocao_de_obrigatorio:
            # BE-12: dar à parada obrigatória o lugar CERTO (o do ponto) é o que resolve a pendência: não pede confirmação.
            novo_lugar = alteracoes.get("id_lugar") if "id_lugar" in alteracoes and "tipo_da_parada" not in alteracoes else None
            await self._exigir_que_nao_seja_obrigatoria(id_da_viagem, id_da_proposta, parada, novo_lugar)
        trocou_o_local = (
            "nome_da_parada" in alteracoes and alteracoes["nome_da_parada"] != parada.nome_da_parada
        ) or ("id_lugar" in alteracoes and alteracoes["id_lugar"] != parada.id_lugar)
        trocou_o_lugar = "id_lugar" in alteracoes and alteracoes["id_lugar"] != parada.id_lugar
        for campo, valor in alteracoes.items():
            setattr(parada, campo, valor)
        if trocou_o_local:
            # M7: trocar o nome ou o lugar deixa a atividade, a descrição, os destaques e as dicas
            # descrevendo o local ANTERIOR, e o comentário (gerado, ou escrito para aquele local) também.
            # Os que não vieram no mesmo pedido são limpos. O tipo fica. Mesma regra do assistente (R3).
            for campo in _CONTEUDO_DO_LOCAL:
                if campo not in alteracoes:
                    setattr(parada, campo, None)
        # Tarefa 12: só hospedagem tem origem. Trocar o tipo a limpa; trocar o lugar do hotel por PATCH é escolha da
        # pessoa fora do assistente, então deixa de ser uma sugestão do ViaGen.
        if parada.tipo_da_parada != "hospedagem":
            parada.origem_da_hospedagem = None
        elif trocou_o_lugar:
            # N7: corrigir só o nome do hotel (digitação) não muda a origem; trocar o LUGAR é escolha da pessoa.
            parada.origem_da_hospedagem = "informada"
        await self._paradas.atualizar(parada)
        await self.concluir()
        return _saida(parada)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        id_da_parada: uuid.UUID,
        confirmar_remocao_de_obrigatorio: bool = False,
    ) -> None:
        await exigir_dia_da_conta(self._viagens, self._propostas, self._dias, id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        await bloquear_proposta(self._propostas, id_da_proposta)  # T14-71
        if not await self._paradas.pertence_ao_dia(id_da_parada, id_do_dia):
            raise RecursoNaoEncontrado()
        if not confirmar_remocao_de_obrigatorio:
            parada = await self._paradas.buscar_do_dia(id_da_parada, id_do_dia)
            if parada is not None:
                await self._exigir_que_nao_seja_obrigatoria(id_da_viagem, id_da_proposta, parada)
        removida = await self._paradas.excluir(id_da_parada)
        if removida is None:
            raise RecursoNaoEncontrado()
        await self.concluir()

    async def _exigir_que_nao_seja_obrigatoria(
        self,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        parada: Parada,
        novo_id_lugar: uuid.UUID | None = None,
    ) -> None:
        """T18 (B3-ii): ponto escolhido pela pessoa não sai nem deixa de ser ponto sem confirmação explícita. Remover uma
        duplicata (outra parada com o mesmo ponto) não pede confirmação."""

        obrigatoria, ha_duplicata = await obrigatoriedade_da_parada(
            self._sessao, id_da_viagem, id_da_proposta, parada, novo_id_lugar
        )
        if obrigatoria and not ha_duplicata:
            raise ConflitoComCodigo(
                "ponto_obrigatorio",
                "Este local foi escolhido por você em Pontos turísticos. Para removê-lo ou trocá-lo, confirme explicitamente.",
            )

    async def pertence(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        id_da_parada: uuid.UUID,
    ) -> bool:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            return False
        if not await self._propostas.pertence_a_viagem(id_da_proposta, id_da_viagem):
            return False
        if not await self._dias.pertence_a_proposta(id_do_dia, id_da_proposta):
            return False
        return await self._paradas.pertence_ao_dia(id_da_parada, id_do_dia)

    async def _exigir_lugar(self, id_lugar: uuid.UUID | None) -> None:
        if id_lugar is None:
            return
        if not await self._lugares.existe(id_lugar):
            raise RecursoNaoEncontrado()


_CONTEUDO_DO_LOCAL = ("atividade_principal", "descricao", "destaques", "dicas", "comentario")


def _aplicar(parada: Parada, dados: CadastroDeParada) -> None:
    parada.ordem_no_dia = dados.ordem_no_dia
    parada.nome_da_parada = dados.nome_da_parada
    parada.cidade = dados.cidade
    parada.pais = dados.pais
    parada.id_lugar = dados.id_lugar
    parada.hora_de_inicio = dados.hora_de_inicio
    parada.hora_de_fim = dados.hora_de_fim
    parada.horario_visita = dados.horario_visita
    parada.comentario = dados.comentario
    parada.tipo_da_parada = dados.tipo_da_parada
    if parada.tipo_da_parada != "hospedagem":
        parada.origem_da_hospedagem = None  # só hospedagem tem origem (Tarefa 12)
    parada.atividade_principal = dados.atividade_principal
    parada.descricao = dados.descricao
    parada.destaques = dados.destaques
    parada.dicas = dados.dicas


def _saida(parada: Parada) -> ParadaSaida:
    return ParadaSaida(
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
        origem_da_hospedagem=origem_efetiva(parada) if parada.tipo_da_parada == "hospedagem" else None,
    )
