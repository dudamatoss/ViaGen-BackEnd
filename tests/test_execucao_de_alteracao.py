"""Confirmação com repositórios falsos. Não abre banco, OpenAI nem Google."""

import asyncio
import uuid
from datetime import date, time

import pytest

from app.configuracao import Configuracao
from app.erros import ExecucaoRecusada, RecursoNaoEncontrado
from app.modelos.confirmacao import Confirmacao
from app.repositorios.confirmacao import ConfirmacaoRepository
from app.repositorios.conversa import ConversaRepository
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.mensagem import MensagemRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.trajeto import TrajetoRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.aplicar_alteracao import MENSAGEM_JA_EXECUTADA, MENSAGEM_LUGAR, MENSAGEM_ROTEIRO_MUDOU
from app.servicos.estado_do_roteiro import estado_do_roteiro
from app.persistencia import registrar_modelos
from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao

registrar_modelos()

_CONTA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_OUTRA = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_VIAGEM = uuid.UUID("11111111-2222-3333-4444-555555555555")
_PROPOSTA = uuid.UUID("33333333-3333-3333-3333-333333333333")
_DIA = uuid.UUID("44444444-4444-4444-4444-444444444444")
_PARADA = uuid.UUID("55555555-5555-5555-5555-555555555555")
_LUGAR = uuid.UUID("66666666-6666-6666-6666-666666666666")
_CONFIRMACAO = uuid.UUID("77777777-7777-7777-7777-777777777777")


class _Mundo:
    def __init__(self) -> None:
        self.posse = True
        self.atual = True
        self.lugar_existe = True
        self.commits = 0
        self.mensagens: list[str] = []
        self.excluidas: list[uuid.UUID] = []
        self.trajetos_excluidos: list[uuid.UUID] = []
        self.dia = type("Dia", (), {"id": _DIA, "numero_do_dia": 1, "data_dia": date(2026, 11, 16)})()
        self.parada = type(
            "Parada",
            (),
            {
                "id": _PARADA,
                "id_do_dia": _DIA,
                "ordem_no_dia": 1,
                "nome_da_parada": "Pão de Açúcar",
                "cidade": "Rio de Janeiro",
                "pais": "Brasil",
                "id_lugar": None,
                "hora_de_inicio": time(9, 0),
                "hora_de_fim": time(11, 0),
                "horario_visita": "ainda_nao_verificado",
                "comentario": None,
            },
        )()
        self.linha = Confirmacao(
            id=_CONFIRMACAO,
            id_do_usuario=_CONTA,
            id_da_viagem=_VIAGEM,
            id_proposta=_PROPOSTA,
            situacao="pendente",
            tipo="alterar_horarios",
            entidade="parada",
            referencia="alterar_horarios:1:1",
            id_do_dia=_DIA,
            id_da_parada=_PARADA,
            numero_do_dia=1,
            ordem_no_dia=1,
            nome_da_parada="Pão de Açúcar",
            hora_de_inicio=time(8, 0),
            hora_de_fim=time(9, 0),
            explicacao="Mudar o horário de Pão de Açúcar.",
            justificativa="",
            estado=estado_do_roteiro(_PROPOSTA, [_dia(self.parada)]),
        )


def _dia(parada):
    from app.servicos.aplicar_alteracao import DiaAlvo, ParadaAlvo

    return DiaAlvo(
        id=_DIA,
        numero_do_dia=1,
        data_dia=date(2026, 11, 16),
        paradas=[
            ParadaAlvo(
                id=parada.id,
                id_do_dia=parada.id_do_dia,
                ordem_no_dia=parada.ordem_no_dia,
                nome_da_parada=parada.nome_da_parada,
                cidade=parada.cidade,
                pais=parada.pais,
                id_lugar=parada.id_lugar,
                hora_de_inicio=parada.hora_de_inicio,
                hora_de_fim=parada.hora_de_fim,
                comentario=parada.comentario,
            )
        ],
    )


class _Sessao:
    def __init__(self, mundo: _Mundo) -> None:
        self.mundo = mundo

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def flush(self):
        return None

    async def commit(self):
        self.mundo.commits += 1


def _ligar(monkeypatch, mundo: _Mundo):
    async def pertence(_self, id_da_viagem, id_do_usuario):
        return mundo.posse and id_da_viagem == _VIAGEM and id_do_usuario == _CONTA

    async def buscar_usuario(_self, id_da_viagem, id_do_usuario):
        if not await pertence(_self, id_da_viagem, id_do_usuario):
            return None
        return type("Viagem", (), {"local_de_partida": "Rio de Janeiro"})()

    async def atual(_self, _id):
        return type("Proposta", (), {"id": _PROPOSTA, "atual": mundo.atual})()

    async def bloquear(_self, identificador):
        if identificador != mundo.linha.id:
            return None
        return mundo.linha

    async def listar_dias(_self, _id, *, limite, deslocamento):
        return [] if deslocamento else [mundo.dia]

    async def listar_paradas(_self, _ids):
        return [mundo.parada]

    async def listar_destinos(_self, _id, *, limite, deslocamento):
        if deslocamento:
            return []
        return [type("Destino", (), {"nome_destino": "Rio de Janeiro", "cidade": "Rio de Janeiro"})()]

    async def existe(_self, _id):
        return mundo.lugar_existe

    async def excluir_parada(_self, identificador):
        mundo.excluidas.append(identificador)

    async def adicionar_parada(_self, parada):
        mundo.parada = parada
        return parada

    async def atualizar(_self, item):
        return item

    async def sem_trajeto(_self, *_args, **_kwargs):
        return []

    async def excluir_trajeto(_self, identificador):
        mundo.trajetos_excluidos.append(identificador)

    async def conversa(_self, _id):
        return type("Conversa", (), {"id": uuid.uuid4(), "data_atualizacao": None})()

    async def maior(_self, _id):
        return len(mundo.mensagens)

    async def adicionar_mensagem(_self, mensagem):
        mundo.mensagens.append(mensagem.texto_da_mensagem)
        return mensagem

    async def pendentes(_self, *_args):
        return [mundo.linha] if mundo.linha.situacao == "pendente" else []

    monkeypatch.setattr(ViagemRepository, "pertence_ao_usuario", pertence)
    monkeypatch.setattr(ViagemRepository, "buscar_do_usuario", buscar_usuario)
    monkeypatch.setattr(PropostaRepository, "buscar_atual", atual)
    monkeypatch.setattr(ConfirmacaoRepository, "bloquear", bloquear)
    monkeypatch.setattr(ConfirmacaoRepository, "atualizar", atualizar)
    monkeypatch.setattr(ConfirmacaoRepository, "listar_pendentes", pendentes)
    monkeypatch.setattr(DiaRoteiroRepository, "listar", listar_dias)
    monkeypatch.setattr(ParadaRepository, "listar_dos_dias", listar_paradas)
    monkeypatch.setattr(ParadaRepository, "excluir", excluir_parada)
    monkeypatch.setattr(ParadaRepository, "adicionar", adicionar_parada)
    monkeypatch.setattr(DestinoRepository, "listar", listar_destinos)
    monkeypatch.setattr(LugarRepository, "existe", existe)
    monkeypatch.setattr(TrajetoRepository, "listar_por_saidas", sem_trajeto)
    monkeypatch.setattr(TrajetoRepository, "listar_por_chegada", sem_trajeto)
    monkeypatch.setattr(TrajetoRepository, "excluir", excluir_trajeto)
    monkeypatch.setattr(ConversaRepository, "bloquear_da_viagem", conversa)
    monkeypatch.setattr(ConversaRepository, "atualizar", atualizar)
    monkeypatch.setattr(MensagemRepository, "maior_ordem", maior)
    monkeypatch.setattr(MensagemRepository, "adicionar", adicionar_mensagem)


def _servico(mundo: _Mundo, calcular) -> ExecucaoDeAlteracao:
    def abrir():
        return _Sessao(mundo)

    return ExecucaoDeAlteracao(abrir, _configuracao(), calcular=calcular)


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
        viagen_jwt_segredo="d" * 32,
        viagen_jwt_minutos=30,
        openai_api_key="chave-de-teste",
        openai_model="modelo-de-teste",
        openai_timeout=30,
    )


def _rodar(coro):
    return asyncio.run(coro)


def test_confirma_horario_uma_vez_e_recusa_a_segunda(monkeypatch):
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    chamadas = []

    async def calcular(*_args):
        chamadas.append(True)

    servico = _servico(mundo, calcular)
    resultado = _rodar(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert resultado.plano.executada is True
    assert resultado.plano.pode_executar is False
    assert resultado.deslocamentos == "preservados"
    assert mundo.parada.hora_de_inicio == time(8, 0)
    assert mundo.commits == 1
    assert chamadas == []
    assert mundo.excluidas == []
    with pytest.raises(ExecucaoRecusada) as erro:
        _rodar(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))
    assert str(erro.value) == MENSAGEM_JA_EXECUTADA
    assert mundo.commits == 1


def test_cancelada_nao_executa_e_outra_conta_nao_ve(monkeypatch):
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    servico = _servico(mundo, calcular=None)
    cancelado = _rodar(servico.cancelar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert cancelado.plano.executada is False
    assert mundo.linha.situacao == "cancelada"
    assert mundo.parada.hora_de_inicio == time(9, 0)
    assert "não mudou" in cancelado.mensagem
    with pytest.raises(ExecucaoRecusada):
        _rodar(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    mundo.posse = False
    with pytest.raises(RecursoNaoEncontrado):
        _rodar(servico.confirmar(_OUTRA, _VIAGEM, _CONFIRMACAO))


def test_roteiro_alterado_e_lugar_ausente_nao_gravam(monkeypatch):
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    mundo.parada.nome_da_parada = "Outro nome"
    servico = _servico(mundo, calcular=None)

    with pytest.raises(ExecucaoRecusada) as erro:
        _rodar(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert str(erro.value) == MENSAGEM_ROTEIRO_MUDOU
    assert mundo.linha.situacao == "pendente"
    assert mundo.commits == 0

    mundo.parada.nome_da_parada = "Pão de Açúcar"
    mundo.linha.estado = estado_do_roteiro(_PROPOSTA, [_dia(mundo.parada)])
    mundo.linha.tipo = "substituir_lugar"
    mundo.linha.nome_novo = "Parque"
    mundo.linha.cidade = "Rio de Janeiro"
    mundo.linha.pais = "Brasil"
    mundo.linha.id_do_lugar = _LUGAR
    mundo.lugar_existe = False

    with pytest.raises(ExecucaoRecusada) as lugar:
        _rodar(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert str(lugar.value) == MENSAGEM_LUGAR
    assert mundo.parada.nome_da_parada == "Pão de Açúcar"
    assert mundo.parada.id_lugar is None


def test_lista_somente_o_plano_pendente_da_conta(monkeypatch):
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    servico = _servico(mundo, calcular=None)

    planos = _rodar(servico.listar_pendentes(_CONTA, _VIAGEM))

    assert planos[0].id_da_confirmacao == _CONFIRMACAO
    assert planos[0].pode_executar is True
    assert planos[0].executada is False
    mundo.posse = False
    with pytest.raises(RecursoNaoEncontrado):
        _rodar(servico.listar_pendentes(_OUTRA, _VIAGEM))


def test_confirma_o_rascunho_exibido_sem_marcar_vigente(monkeypatch):
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)

    async def exibida(_self, _id):
        return type("Proposta", (), {"id": _PROPOSTA, "atual": False})()

    monkeypatch.setattr(PropostaRepository, "buscar_exibida", exibida)
    servico = _servico(mundo, calcular=None)

    resultado = _rodar(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert resultado.plano.executada is True
    assert mundo.commits == 1
    assert mundo.parada.hora_de_inicio == time(8, 0)


def _segunda_pendente(mundo: _Mundo) -> Confirmacao:
    outra = Confirmacao(
        id=uuid.uuid4(),
        id_do_usuario=_CONTA,
        id_da_viagem=_VIAGEM,
        id_proposta=_PROPOSTA,
        situacao="pendente",
        tipo="alterar_horarios",
        entidade="parada",
        referencia="alterar_horarios:1:2",
        id_do_dia=_DIA,
        id_da_parada=_PARADA,
        numero_do_dia=1,
        ordem_no_dia=1,
        nome_da_parada="Pão de Açúcar",
        hora_de_inicio=time(10, 0),
        hora_de_fim=time(11, 0),
        explicacao="Outro horário.",
        justificativa="",
        estado=mundo.linha.estado,
    )
    return outra


def _listar_todas(monkeypatch, linhas):
    async def pendentes(_self, *_args):
        return [linha for linha in linhas if linha.situacao == "pendente"]

    async def bloquear(_self, identificador):
        return next((linha for linha in linhas if linha.id == identificador), None)

    monkeypatch.setattr(ConfirmacaoRepository, "bloquear", bloquear)

    monkeypatch.setattr(ConfirmacaoRepository, "listar_pendentes", pendentes)


def test_apos_executar_uma_as_outras_pendentes_obsoletas_saem_da_lista(monkeypatch):
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    outra = _segunda_pendente(mundo)
    _listar_todas(monkeypatch, [mundo.linha, outra])
    servico = _servico(mundo, calcular=None)

    antes = _rodar(servico.listar_pendentes(_CONTA, _VIAGEM))
    assert {plano.id_da_confirmacao for plano in antes} == {_CONFIRMACAO, outra.id}

    _rodar(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert _rodar(servico.listar_pendentes(_CONTA, _VIAGEM)) == []
    with pytest.raises(ExecucaoRecusada) as erro:
        _rodar(servico.confirmar(_CONTA, _VIAGEM, outra.id))
    assert str(erro.value) == MENSAGEM_ROTEIRO_MUDOU


def test_nova_proposta_exibida_tira_as_pendentes_da_proposta_anterior(monkeypatch):
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    servico = _servico(mundo, calcular=None)
    assert len(_rodar(servico.listar_pendentes(_CONTA, _VIAGEM))) == 1

    async def nova(_self, _id):
        return type("Proposta", (), {"id": uuid.uuid4(), "atual": False})()

    monkeypatch.setattr(PropostaRepository, "buscar_exibida", nova)

    assert _rodar(servico.listar_pendentes(_CONTA, _VIAGEM)) == []
    assert mundo.linha.situacao == "pendente"
