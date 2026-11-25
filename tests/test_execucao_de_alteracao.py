"""Confirmação com repositórios falsos. Não abre banco, OpenAI nem Google."""

import asyncio
from types import SimpleNamespace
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
from app.servicos.contexto_da_viagem import ContextoDaViagem, ContextoServico, DestinoDoContexto, ViagemDoContexto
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
                # Tarefa 9: o ORM real tem estes campos (nulos na parada antiga).
                "tipo_da_parada": None,
                "atividade_principal": None,
                "descricao": None,
                "destaques": None,
                "dicas": None,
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

    async def execute(self, *_args, **_kwargs):
        return None

    async def commit(self):
        self.mundo.commits += 1


def _contexto_da_viagem() -> ContextoDaViagem:
    """Contexto mínimo da viagem falsa: partida e destino no Rio de Janeiro. A execução o usa só para a cidade."""

    return ContextoDaViagem(
        preferencias=None,
        viagem=ViagemDoContexto(
            id=_VIAGEM,
            local_de_partida="Rio de Janeiro",
            lugar_de_partida=None,
            quantidade_de_dias=1,
            quantidade_de_viajantes=1,
            data_de_inicio=date(2026, 11, 16),
            data_de_termino=date(2026, 11, 16),
            faixa_de_orcamento="medio",
            moeda="BRL",
            atracoes=None,
            observacoes=None,
            resumo_do_roteiro=None,
        ),
        destinos=[
            DestinoDoContexto(
                id=uuid.uuid4(), ordem_do_destino=1, nome_destino="Rio de Janeiro", cidade="Rio de Janeiro"
            )
        ],
        proposta=None,
        ausencias=[],
    )


def _ligar(monkeypatch, mundo: _Mundo):
    async def contexto(_self, _usuario, _viagem):
        return _contexto_da_viagem()

    monkeypatch.setattr(ContextoServico, "montar_para_conversa", contexto)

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

    async def bloquear_proposta(_self, identificador):  # T14-71: sessão dublê sem SQL; o lock real é testado com duas conexões
        return SimpleNamespace(id=identificador)

    monkeypatch.setattr(PropostaRepository, "bloquear", bloquear_proposta)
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
    assert cancelado.mensagem == "Tudo bem, não alterei o seu roteiro."  # E2/D15: frase natural do cancelamento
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


# ---- confirmação única: validade e motivos do 409 ---------------------------

from datetime import datetime, timedelta, timezone  # noqa: E402

from app.erros import tratar_execucao_recusada  # noqa: E402
from app.servicos.aplicar_alteracao import MENSAGEM_CANCELADA, MENSAGEM_PROPOSTA  # noqa: E402


def _motivo_de(coro) -> str | None:
    with pytest.raises(ExecucaoRecusada) as erro:
        _rodar(coro)
    return erro.value.motivo


def test_motivos_estruturados_do_409(monkeypatch):
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    servico = _servico(mundo, calcular=None)

    mundo.parada.nome_da_parada = "Outro nome"
    assert _motivo_de(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO)) == "roteiro_mudou"
    mundo.parada.nome_da_parada = "Pão de Açúcar"

    mundo.atual = True

    async def outra_proposta(_self, _id):
        return type("Proposta", (), {"id": uuid.uuid4(), "atual": True})()

    monkeypatch.setattr(PropostaRepository, "buscar_exibida", outra_proposta)
    assert _motivo_de(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO)) == "proposta_trocada"
    monkeypatch.undo()
    _ligar(monkeypatch, mundo)

    _rodar(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))
    assert _motivo_de(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO)) == "ja_executada"
    assert _motivo_de(servico.cancelar(_CONTA, _VIAGEM, _CONFIRMACAO)) == "ja_executada"
    assert mundo.commits == 1  # idempotente: a segunda chamada não grava


def test_cancelada_responde_409_com_motivo_e_nao_executa(monkeypatch):
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    servico = _servico(mundo, calcular=None)

    _rodar(servico.cancelar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert _motivo_de(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO)) == "cancelada"
    assert _motivo_de(servico.cancelar(_CONTA, _VIAGEM, _CONFIRMACAO)) == "cancelada"
    assert mundo.parada.hora_de_inicio == time(9, 0)


def test_expirada_some_da_lista_e_responde_409_expirada(monkeypatch):
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    servico = _servico(mundo, calcular=None)
    agora = datetime.now(timezone.utc)

    mundo.linha.data_criacao = agora - timedelta(minutes=5)
    vigente = _rodar(servico.listar_pendentes(_CONTA, _VIAGEM))
    assert len(vigente) == 1
    assert vigente[0].expira_em is not None
    assert vigente[0].expira_em - mundo.linha.data_criacao == timedelta(minutes=30)
    assert vigente[0].pergunta_de_confirmacao == "Tem certeza de que deseja aplicar essas mudanças ao seu roteiro?"

    mundo.linha.data_criacao = agora - timedelta(minutes=31)
    assert _rodar(servico.listar_pendentes(_CONTA, _VIAGEM)) == []
    assert _motivo_de(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO)) == "expirada"
    assert mundo.parada.hora_de_inicio == time(9, 0)
    assert mundo.commits == 0
    # Desistir de uma expirada continua possível.
    assert _rodar(servico.cancelar(_CONTA, _VIAGEM, _CONFIRMACAO)).plano.pergunta_de_confirmacao is None


def test_validade_configuravel(monkeypatch):
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    servico = _servico(mundo, calcular=None)
    servico._configuracao = servico._configuracao.model_copy(update={"viagen_confirmacao_minutos": 2})
    mundo.linha.data_criacao = datetime.now(timezone.utc) - timedelta(minutes=3)

    assert _motivo_de(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO)) == "expirada"


def test_corpo_do_409_traz_o_motivo_sem_mudar_codigo_nem_mensagem():
    import json

    resposta = _rodar(tratar_execucao_recusada(None, ExecucaoRecusada(MENSAGEM_CANCELADA, "cancelada")))
    corpo = json.loads(resposta.body)

    assert resposta.status_code == 409
    assert corpo == {"codigo": "execucao_recusada", "motivo": "cancelada", "mensagem": MENSAGEM_CANCELADA}
    sem_motivo = json.loads(_rodar(tratar_execucao_recusada(None, ExecucaoRecusada(MENSAGEM_PROPOSTA))).body)
    assert "motivo" not in sem_motivo


def test_nova_confirmacao_cancela_as_pendentes_anteriores_na_mesma_transacao():
    from unittest.mock import AsyncMock, MagicMock

    from app.esquemas.alteracao import OperacaoPlanejada, PlanoDeAlteracao
    from app.servicos.confirmacao_de_alteracao import gravar_plano

    anterior = Confirmacao(id=uuid.uuid4(), situacao="pendente")
    sessao = AsyncMock()
    sessao.add = MagicMock()
    sessao.execute.return_value = MagicMock(scalars=lambda: MagicMock(all=lambda: [anterior]))
    mundo = _Mundo()
    operacao = OperacaoPlanejada(
        referencia="alterar_horarios:1:1", tipo="alterar_horarios", entidade="parada", explicacao="Mudar.",
        valida=True, id_do_dia=_DIA, id_da_parada=_PARADA, hora_de_inicio=time(8, 0), hora_de_fim=time(9, 0),
    )
    plano = PlanoDeAlteracao(
        classificacao="alteracao", situacao="validada", exige_confirmacao=True, resumo="Mudar.", operacoes=[operacao]
    )
    from app.servicos.contexto_da_viagem import PropostaDoContexto

    proposta = PropostaDoContexto(
        id=_PROPOSTA, numero_da_proposta=1, status_exibicao="aprovado", atual=True,
        data_inicio=date(2026, 11, 16), data_de_termino=date(2026, 11, 16), quantidade_de_dias=1, dias=[], avisos=[],
    )
    contexto = MagicMock(proposta=proposta)

    resultado = _rodar(
        gravar_plano(sessao, _CONTA, _VIAGEM, None, contexto, plano, validade=timedelta(minutes=30))
    )

    assert anterior.situacao == "cancelada"
    assert anterior.data_cancelamento is not None
    novo = sessao.add.call_args.args[0]
    assert novo.situacao == "pendente"
    assert resultado.pode_executar is True
    assert resultado.expira_em - novo.data_criacao == timedelta(minutes=30)
    sessao.commit.assert_not_called()  # a transação é de quem chamou
    assert mundo.commits == 0


# ---- ordem das travas e motivo explícito -------------------------------------


def _registrar_travas(monkeypatch, mundo):
    travas: list[str] = []
    original_conversa = ConversaRepository.bloquear_da_viagem
    original_confirmacao = ConfirmacaoRepository.bloquear

    async def conversa(self, id_da_viagem):
        travas.append("conversa")
        return await original_conversa(self, id_da_viagem)

    async def confirmacao(self, identificador):
        travas.append("confirmacao")
        return await original_confirmacao(self, identificador)

    monkeypatch.setattr(ConversaRepository, "bloquear_da_viagem", conversa)
    monkeypatch.setattr(ConfirmacaoRepository, "bloquear", confirmacao)
    return travas


@pytest.mark.parametrize("acao", ["confirmar", "cancelar"])
def test_confirmar_e_cancelar_travam_a_conversa_antes_da_confirmacao(monkeypatch, acao):
    # O turno do assistente trava conversa e depois confirmações. A mesma ordem aqui evita deadlock.
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    travas = _registrar_travas(monkeypatch, mundo)
    servico = _servico(mundo, calcular=None)

    _rodar(getattr(servico, acao)(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert travas[:2] == ["conversa", "confirmacao"]


def test_turno_do_assistente_trava_a_conversa_antes_das_confirmacoes():
    # Contrato da ordem: _responder bloqueia a conversa e só depois grava o plano (cancelar_pendentes).
    import inspect

    from app.ia.assistente import AssistenteServico

    codigo = inspect.getsource(AssistenteServico._responder)
    assert codigo.index("bloquear_da_viagem") < codigo.index("gravar_plano")


def test_toda_mensagem_de_recusa_tem_motivo_e_o_raise_passa_o_motivo():
    import re
    from pathlib import Path

    from app.servicos import aplicar_alteracao as modulo

    mensagens = {nome: valor for nome, valor in vars(modulo).items() if nome.startswith("MENSAGEM_")}
    assert mensagens
    assert set(mensagens.values()) == set(modulo.MOTIVOS_DE_RECUSA)
    for caminho in ("app/servicos/aplicar_alteracao.py", "app/servicos/execucao_de_alteracao.py"):
        texto = (Path(__file__).resolve().parents[1] / caminho).read_text()
        assert not re.findall(r"ExecucaoRecusada\(MENSAGEM_\w+\)", texto), caminho


# ---------- Tarefa 10, etapa B1: A9, M6 e M7 ----------


def _linha_de_substituicao(mundo: _Mundo, cidade: str) -> None:
    mundo.linha.tipo = "substituir_lugar"
    mundo.linha.nome_novo = "Praia de Icaraí"
    mundo.linha.cidade = cidade
    mundo.linha.pais = "Brasil"
    mundo.linha.referencia = "substituir_lugar:1:1"


def test_cidade_de_ponto_escolhido_nao_gera_409_na_confirmacao(monkeypatch):
    """A9: o plano aceitava a cidade de um ponto do questionário e a execução a recusava."""

    from app.servicos.contexto_da_viagem import PontoDoContexto

    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    base = _contexto_da_viagem()
    ponto = PontoDoContexto(ordem=1, nome="Praia de Icaraí", place_id="p1", cidade="Niterói", pais="Brasil")
    contexto = base.model_copy(update={"destinos": [base.destinos[0].model_copy(update={"pontos": [ponto]})]})

    async def montar(_self, _usuario, _viagem):
        return contexto

    async def sem_efeito(*_args, **_kwargs):
        return [], None

    async def sem_medida(*_args, **_kwargs):
        return "preservados", ""

    monkeypatch.setattr(ContextoServico, "montar_para_conversa", montar)
    monkeypatch.setattr(ExecucaoDeAlteracao, "_identificar", sem_efeito)
    monkeypatch.setattr(ExecucaoDeAlteracao, "_medir", sem_medida)
    _linha_de_substituicao(mundo, "Niterói")
    mundo.linha.estado = estado_do_roteiro(_PROPOSTA, [_dia(mundo.parada)])

    resultado = _rodar(_servico(mundo, calcular=None).confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert resultado.plano.executada is True


def test_cidade_fora_da_viagem_continua_recusada_na_confirmacao(monkeypatch):
    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    _linha_de_substituicao(mundo, "Manaus")
    mundo.linha.estado = estado_do_roteiro(_PROPOSTA, [_dia(mundo.parada)])

    with pytest.raises(ExecucaoRecusada) as erro:
        _rodar(_servico(mundo, calcular=None).confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert erro.value.motivo == "cidade"
    assert mundo.linha.situacao == "pendente"
    assert mundo.commits == 0


def test_desfecho_do_mapa_fica_na_fala_gravada_da_conversa(monkeypatch):
    """M7: o aviso de local não confirmado vinha depois do commit e sumia ao recarregar."""

    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    falas: dict[uuid.UUID, object] = {}

    async def adicionar(_self, mensagem):
        mensagem.id = uuid.uuid4()
        falas[mensagem.id] = mensagem
        mundo.mensagens.append(mensagem.texto_da_mensagem)
        return mensagem

    async def buscar(_self, identificador):
        return falas.get(identificador)

    async def sem_medida(*_args, **_kwargs):
        return "calculados", "Os deslocamentos afetados foram calculados de novo."

    async def sem_local(_self, _viagem, _ids, _substituidas=None):
        return ["Praia de Icaraí"], " O mapa não respondeu a todas as consultas."

    monkeypatch.setattr(MensagemRepository, "adicionar", adicionar)
    monkeypatch.setattr(MensagemRepository, "buscar_por_id", buscar)
    monkeypatch.setattr(MensagemRepository, "atualizar", lambda _s, m: _devolver(m))
    monkeypatch.setattr(ExecucaoDeAlteracao, "_identificar", sem_local)
    monkeypatch.setattr(ExecucaoDeAlteracao, "_medir", sem_medida)
    _linha_de_substituicao(mundo, "Rio de Janeiro")
    mundo.linha.estado = estado_do_roteiro(_PROPOSTA, [_dia(mundo.parada)])

    resultado = _rodar(_servico(mundo, calcular=None).confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    gravada = next(iter(falas.values())).texto_da_mensagem
    assert gravada == resultado.mensagem
    assert "Não foi possível confirmar o local no mapa: Praia de Icaraí." in gravada
    assert gravada.startswith("Pronto! ")  # E2/D15: frase natural curta, sem repetir o resumo do cartão
    assert len(falas) == 1


async def _devolver(item):
    return item


class _IdentificacaoFalsa:
    def __init__(self, resultados) -> None:
        self.resultados = list(resultados)
        self.chamadas: list[list] = []

    async def associar(self, _viagem, paradas):
        self.chamadas.append([parada.tipo_da_parada for parada in paradas])
        return self.resultados.pop(0)


class _RepositorioFalso:
    def __init__(self) -> None:
        self.atualizadas: list = []

    async def atualizar(self, parada):
        self.atualizadas.append(parada)


def _associacao(confirmadas=(), nao_confirmadas=(), **campos):
    from app.servicos.identificacao_de_parada import ResultadoDaAssociacao

    return ResultadoDaAssociacao(
        confirmadas=list(confirmadas), nao_confirmadas=list(nao_confirmadas), **campos
    )


def _parada_orm(tipo):
    return type("P", (), {"id": uuid.uuid4(), "nome_da_parada": "Balada X", "tipo_da_parada": tipo})()


def test_substituicao_nao_confirmada_pelo_tipo_herdado_e_retentada_sem_tipo(monkeypatch):
    """M6: hotel trocado por balada ficava "Local não confirmado" por causa do tipo herdado."""

    mundo = _Mundo()
    servico = _servico(mundo, calcular=None)
    parada = _parada_orm("hospedagem")
    identificacao = _IdentificacaoFalsa(
        [_associacao(confirmadas=[parada.id])]  # segunda tentativa, sem tipo, confirma
    )
    repositorio = _RepositorioFalso()
    primeira = _associacao(nao_confirmadas=[parada])

    _rodar(
        servico._reidentificar_substituidas(identificacao, repositorio, primeira, _VIAGEM, {parada.id})
    )

    assert parada.tipo_da_parada is None
    assert repositorio.atualizadas == [parada]
    assert identificacao.chamadas == [[None]]
    assert primeira.nao_confirmadas == []
    assert primeira.confirmadas == [parada.id]


def test_substituicao_continua_nao_confirmada_se_a_segunda_tentativa_tambem_falha():
    mundo = _Mundo()
    servico = _servico(mundo, calcular=None)
    parada = _parada_orm("restaurante")
    identificacao = _IdentificacaoFalsa([_associacao(nao_confirmadas=[parada])])
    primeira = _associacao(nao_confirmadas=[parada])

    _rodar(servico._reidentificar_substituidas(identificacao, _RepositorioFalso(), primeira, _VIAGEM, {parada.id}))

    assert primeira.nao_confirmadas == [parada]


def test_nao_retenta_com_falha_do_google_nem_parada_que_nao_foi_substituida():
    mundo = _Mundo()
    servico = _servico(mundo, calcular=None)
    parada = _parada_orm("hospedagem")
    outra = _parada_orm("atracao")
    identificacao = _IdentificacaoFalsa([])

    falhou = _associacao(nao_confirmadas=[parada], falhas_do_google=1)
    _rodar(servico._reidentificar_substituidas(identificacao, _RepositorioFalso(), falhou, _VIAGEM, {parada.id}))
    sem_cota = _associacao(nao_confirmadas=[parada], cota_esgotada=True)
    _rodar(servico._reidentificar_substituidas(identificacao, _RepositorioFalso(), sem_cota, _VIAGEM, {parada.id}))
    adicionada = _associacao(nao_confirmadas=[outra])
    _rodar(servico._reidentificar_substituidas(identificacao, _RepositorioFalso(), adicionada, _VIAGEM, set()))

    assert identificacao.chamadas == []
    assert parada.tipo_da_parada == "hospedagem" and outra.tipo_da_parada == "atracao"
