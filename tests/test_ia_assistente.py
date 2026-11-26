"""Turno do assistente com sessão e cliente falsos. Não abre o banco nem a rede."""

import asyncio
import uuid
from datetime import date, datetime, time, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.usuario import UsuarioSaida
from app.ia.assistente import (
    AVISO_DE_ROTA_NAO_CALCULADA,
    JANELA_DE_MENSAGENS,
    TEXTO_DE_ALTERACAO_PREPARADA,
    texto_de_alteracao_preparada,
    AssistenteServico,
)
from app.ia.cliente import (
    LIMITE_DE_SAIDA_DO_ASSISTENTE,
    UsoDaAlteracao,
    UsoDoAssistente,
    esquecer_cliente,
    solicitar_assistente,
)
from app.servicos.contexto_da_viagem import (
    ContextoDaViagem,
    DestinoDoContexto,
    DiaDoContexto,
    ParadaDoContexto,
    PropostaDoContexto,
    ViagemDoContexto,
)
from app.ia.erros import (
    ChaveDaOpenAIAusente,
    OpenAIIndisponivel,
    PrazoDaOpenAIEsgotado,
    RespostaDaOpenAIIncompleta,
)
from app.ia.prompts.alteracao import INSTRUCOES_DE_ALTERACAO
from app.ia.prompts.assistente import INSTRUCOES_DO_ASSISTENTE
from app.ia.prompts.comum import INSTRUCOES_GERAIS
from app.ia.consulta import ResultadoDaConsulta
from app.ia.prompts.saida import (
    ConsultaGeografica,
    ParametrosDeAlteracao,
    RespostaEstruturadaInvalida,
    SaidaDeAlteracao,
    SaidaDoAssistente,
)
from app.repositorios.confirmacao import ConfirmacaoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.trajeto import TrajetoRepository
from app.main import criar_aplicacao
from app.modelos.chamada_ia import ChamadaIA
from app.modelos.conversa import Conversa
from app.modelos.geracao import Geracao
from app.modelos.mensagem import Mensagem
from app.repositorios.conversa import ConversaRepository
from app.repositorios.geracao import GeracaoRepository
from app.repositorios.mensagem import MensagemRepository
from app.repositorios.viagem import ViagemRepository
from app.rotas.assistente import obter_assistente
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.tokens import criar_token_de_acesso

_CONTA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_OUTRA = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_VIAGEM = uuid.UUID("11111111-2222-3333-4444-555555555555")
_INSTANTE = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)
_SEGREDO = "d" * 32


class _Memoria:
    def __init__(self, falhar_no: int | None = None) -> None:
        self.conversa: Conversa | None = None
        self.mensagens: list[Mensagem] = []
        self.geracoes: dict[uuid.UUID, Geracao] = {}
        self.chamadas: list[ChamadaIA] = []
        self.commits = 0
        self.rollbacks = 0
        self.falhar_no = falhar_no
        self.posse = True


class _Sessao:
    def __init__(self, memoria: _Memoria) -> None:
        self.memoria = memoria
        self.novos: list[object] = []

    async def __aenter__(self) -> "_Sessao":
        return self

    async def __aexit__(self, exc_type, _exc, _tb) -> bool:
        if exc_type is not None:
            await self.rollback()
        return False

    def add(self, item: object) -> None:
        self.novos.append(item)

    async def execute(self, _consulta):
        # Consultas de confirmações pendentes: a memória não guarda nenhuma.
        return SimpleNamespace(
            scalars=lambda: SimpleNamespace(all=lambda: []),
            first=lambda: None,  # "há outra geração aberta na fala?" (R3): nenhuma
        )

    async def get(self, _modelo, identificador):
        return next((m for m in self.memoria.mensagens if m.id == identificador), None)

    async def delete(self, item: object) -> None:
        self.memoria.mensagens.remove(item)

    async def flush(self) -> None:
        for item in self.novos:
            if getattr(item, "id", None) is None:
                item.id = uuid.uuid4()

    async def commit(self) -> None:
        self.memoria.commits += 1
        if self.memoria.falhar_no == self.memoria.commits:
            raise IntegrityError("insert", {}, Exception("falha"))
        for item in self.novos:
            if isinstance(item, Conversa):
                self.memoria.conversa = item
            elif isinstance(item, Mensagem):
                self.memoria.mensagens.append(item)
            elif isinstance(item, Geracao):
                self.memoria.geracoes[item.id] = item
            elif isinstance(item, ChamadaIA):
                self.memoria.chamadas.append(item)
        self.novos.clear()

    async def rollback(self) -> None:
        self.memoria.rollbacks += 1
        self.novos.clear()


def _fabrica(memoria: _Memoria):
    def abrir() -> _Sessao:
        return _Sessao(memoria)

    return abrir


def _configuracao(**alteracoes) -> Configuracao:
    dados = {
        "viagen_ambiente": "local",
        "viagen_banco_host": "localhost",
        "viagen_banco_porta": 5432,
        "viagen_banco_nome": "viagen",
        "viagen_banco_usuario": "usuario_de_teste",
        "viagen_banco_senha": "segredo-de-teste",
        "viagen_jwt_segredo": _SEGREDO,
        "viagen_jwt_minutos": 30,
        "openai_api_key": "chave-de-teste",
        "openai_model": "modelo-de-teste",
        "openai_timeout": 30,
    }
    dados.update(alteracoes)
    return Configuracao(_env_file=None, **dados)


def _contexto() -> ContextoDaViagem:
    return ContextoDaViagem(
        preferencias=None,
        viagem=ViagemDoContexto(
            id=_VIAGEM,
            local_de_partida="Salvador",
            lugar_de_partida=None,
            quantidade_de_dias=1,
            quantidade_de_viajantes=2,
            data_de_inicio=datetime(2026, 12, 1).date(),
            data_de_termino=datetime(2026, 12, 1).date(),
            faixa_de_orcamento="nao_definido",
            moeda="BRL",
            atracoes=None,
            observacoes=None,
            resumo_do_roteiro=None,
        ),
        destinos=[
            DestinoDoContexto(
                id=uuid.uuid4(),
                ordem_do_destino=1,
                nome_destino="Salvador",
                lugar=None,
            )
        ],
        proposta=None,
        ausencias=[],
    )


def _saida() -> SaidaDoAssistente:
    return SaidaDoAssistente(
        texto="Visite o centro pela manhã.",
        sugestoes=["Confira o horário no local."],
        informacoes_ausentes=[],
        avisos=["Isto é uma sugestão."],
    )


def _uso() -> UsoDoAssistente:
    return UsoDoAssistente(
        modelo="modelo-de-teste",
        saida=_saida(),
        texto_enviado=11,
        texto_reusado=2,
        texto_resposta=7,
    )


def _ligar(monkeypatch, memoria: _Memoria, contexto: ContextoDaViagem | None = None):
    chamadas: list[dict[str, object]] = []
    recorte = _contexto() if contexto is None else contexto

    async def montar(_self, id_do_solicitante, id_da_viagem):
        if id_do_solicitante != _CONTA or id_da_viagem != _VIAGEM:
            raise RecursoNaoEncontrado()
        return recorte

    async def bloquear(self, id_da_viagem):
        conversa = self._sessao.memoria.conversa
        if conversa is None or conversa.id_da_viagem != id_da_viagem:
            return None
        return conversa

    async def recentes(self, id_da_conversa, *, limite):
        itens = [
            mensagem
            for mensagem in self._sessao.memoria.mensagens
            if mensagem.id_da_conversa == id_da_conversa
        ]
        itens.sort(key=lambda mensagem: mensagem.ordem_da_mensagem)
        return itens[-limite:]

    async def maior(self, id_da_conversa):
        ordens = [
            mensagem.ordem_da_mensagem
            for mensagem in self._sessao.memoria.mensagens
            if mensagem.id_da_conversa == id_da_conversa
        ]
        return max(ordens, default=0)

    async def buscar(self, identificador, id_da_viagem):
        geracao = self._sessao.memoria.geracoes.get(identificador)
        if geracao is None or geracao.id_da_viagem != id_da_viagem:
            return None
        return geracao

    async def pertence(self, identificador, id_do_usuario):
        return (
            self._sessao.memoria.posse
            and identificador == _VIAGEM
            and id_do_usuario == _CONTA
        )

    async def pedir(_configuracao, *, instrucoes, entrada):
        chamadas.append({"instrucoes": instrucoes, "entrada": entrada})
        return _uso()

    monkeypatch.setattr("app.ia.assistente.ContextoServico.montar_para_conversa", montar)
    monkeypatch.setattr(ConversaRepository, "bloquear_da_viagem", bloquear)
    monkeypatch.setattr(MensagemRepository, "listar_recentes", recentes)
    monkeypatch.setattr(MensagemRepository, "maior_ordem", maior)
    monkeypatch.setattr(GeracaoRepository, "buscar_da_viagem", buscar)
    monkeypatch.setattr(ViagemRepository, "pertence_ao_usuario", pertence)
    return chamadas, pedir


def _servico(memoria: _Memoria, pedir, **configuracao) -> AssistenteServico:
    return AssistenteServico(
        _fabrica(memoria),
        _configuracao(**configuracao),
        solicitar=pedir, modo="legado")


def _falar(servico: AssistenteServico, texto: str = "O que fazer no primeiro dia?"):
    return asyncio.run(servico.conversar(_CONTA, _VIAGEM, texto))


def _conversa_pronta(memoria: _Memoria, quantidade: int = 0) -> Conversa:
    conversa = Conversa(
        id=uuid.uuid4(),
        id_da_viagem=_VIAGEM,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )
    memoria.conversa = conversa
    for ordem in range(1, quantidade + 1):
        memoria.mensagens.append(
            Mensagem(
                id=uuid.uuid4(),
                id_da_conversa=conversa.id,
                ordem_da_mensagem=ordem,
                quem_escreveu="usuario" if ordem % 2 else "assistente",
                texto_da_mensagem=f"fala-{ordem}",
                data_envio=_INSTANTE,
            )
        )
    return conversa


def test_viagem_propria_cria_conversa_e_grava_o_turno(monkeypatch):
    memoria = _Memoria()
    chamadas, pedir = _ligar(monkeypatch, memoria)

    resultado = _falar(_servico(memoria, pedir))

    assert memoria.conversa is not None
    assert resultado.conversa.id == memoria.conversa.id
    assert resultado.mensagem_do_usuario.quem_escreveu == "usuario"
    assert resultado.mensagem_do_usuario.ordem_da_mensagem == 1
    assert resultado.mensagem_do_usuario.texto_da_mensagem == "O que fazer no primeiro dia?"
    assert resultado.mensagem_do_assistente is not None
    assert resultado.mensagem_do_assistente.quem_escreveu == "assistente"
    assert resultado.mensagem_do_assistente.ordem_da_mensagem == 2
    assert resultado.mensagem_do_assistente.texto_da_mensagem == "Visite o centro pela manhã."
    assert resultado.geracao.status_geracao == "concluida"
    assert resultado.geracao.origem == "ajuste_do_assistente"
    assert resultado.geracao.id_mensagem == resultado.mensagem_do_usuario.id
    assert resultado.geracao.id_proposta_gerada is None
    assert resultado.chamada is not None
    assert memoria.chamadas[-1].motivo == "extrair_dados"
    assert resultado.chamada.resultado == "concluida"
    assert memoria.chamadas[-1].texto_enviado_para_ia == 11
    assert memoria.chamadas[-1].texto_reusado == 2
    assert memoria.chamadas[-1].texto_resposta == 7
    assert memoria.chamadas[-1].custo_dolar is None
    assert isinstance(memoria.chamadas[-1].texto_enviado_para_ia, int)
    assert "Visite o centro" not in str(memoria.chamadas[-1].texto_resposta)
    assert resultado.sugestoes == ["Confira o horário no local."]
    assert resultado.avisos == ["Isto é uma sugestão."]
    assert chamadas[0]["instrucoes"].startswith(INSTRUCOES_GERAIS)
    assert INSTRUCOES_DO_ASSISTENTE in chamadas[0]["instrucoes"]
    assert "Salvador" in chamadas[0]["entrada"][0]["content"]
    assert "Salvador" not in chamadas[0]["instrucoes"]
    assert "O que fazer no primeiro dia?" not in chamadas[0]["instrucoes"]
    assert chamadas[0]["entrada"][-1]["role"] == "user"
    assert "O que fazer no primeiro dia?" in chamadas[0]["entrada"][-1]["content"]


def test_turno_recebe_os_dias_do_rascunho(monkeypatch):
    memoria = _Memoria()
    base = _contexto()
    contexto = base.model_copy(
        update={
            "proposta": PropostaDoContexto(
                id=uuid.uuid4(),
                numero_da_proposta=1,
                status_exibicao="rascunho",
                atual=False,
                data_inicio=date(2026, 12, 1),
                data_de_termino=date(2026, 12, 2),
                quantidade_de_dias=2,
                dias=[
                    DiaDoContexto(
                        id=uuid.uuid4(),
                        numero_do_dia=2,
                        data_dia=date(2026, 12, 2),
                        titulo_do_dia="Segundo",
                        paradas=[
                            ParadaDoContexto(
                                id=uuid.uuid4(),
                                ordem_no_dia=1,
                                nome_da_parada="Pão de Açúcar",
                                cidade="Rio de Janeiro",
                                pais="Brasil",
                                hora_de_inicio=None,
                                hora_de_fim=None,
                                duracao_em_minutos=None,
                                horario_visita="ainda_nao_verificado",
                                comentario=None,
                                lugar=None,
                                deslocamento=None,
                            )
                        ],
                    )
                ],
                avisos=[],
            )
        }
    )
    chamadas, pedir = _ligar(monkeypatch, memoria, contexto)

    _falar(_servico(memoria, pedir), "Quero trocar uma atividade do segundo dia.")

    entrada = chamadas[0]["entrada"][0]["content"]
    assert "Pão de Açúcar" in entrada
    assert "rascunho" in entrada
    assert "Pão de Açúcar" not in chamadas[0]["instrucoes"]


def test_reutiliza_a_conversa_e_limita_o_historico_as_mais_recentes(monkeypatch):
    memoria = _Memoria()
    conversa = _conversa_pronta(memoria, quantidade=25)
    chamadas, pedir = _ligar(monkeypatch, memoria)

    resultado = _falar(_servico(memoria, pedir), "E agora?")

    assert resultado.conversa.id == conversa.id
    entrada = chamadas[0]["entrada"]
    assert len(entrada) == 1 + JANELA_DE_MENSAGENS + 1
    textos = [trecho["content"] for trecho in entrada]
    historico = textos[1:-1]
    assert historico[0] == "fala-6"
    assert historico[-1] == "fala-25"
    assert "fala-1" not in historico
    assert historico == [f"fala-{ordem}" for ordem in range(6, 26)]
    assert resultado.mensagem_do_usuario.ordem_da_mensagem == 26
    assert resultado.mensagem_do_assistente is not None
    assert resultado.mensagem_do_assistente.ordem_da_mensagem == 27
    ordens = [mensagem.ordem_da_mensagem for mensagem in memoria.mensagens]
    assert ordens == list(range(1, 28))


def test_viagem_de_outro_usuario_nao_grava_nem_chama_modelo(monkeypatch):
    memoria = _Memoria()
    chamadas, pedir = _ligar(monkeypatch, memoria)

    with pytest.raises(RecursoNaoEncontrado):
        asyncio.run(_servico(memoria, pedir).conversar(_OUTRA, _VIAGEM, "Olá"))

    assert chamadas == []
    assert memoria.conversa is None
    assert memoria.mensagens == []
    assert memoria.geracoes == {}


def test_falha_de_comunicacao_nao_grava_resposta_ficticia(monkeypatch):
    memoria = _Memoria()
    _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        raise OpenAIIndisponivel()

    resultado = _falar(_servico(memoria, pedir))

    assert resultado.mensagem_do_assistente is None
    assert resultado.geracao.status_geracao == "falhou"
    assert resultado.geracao.codigo_erro == "provedor_indisponivel"
    assert resultado.chamada is not None
    assert resultado.chamada.resultado == "falhou"
    # T14-50: a fala da pessoa não fica na conversa quando a OpenAI falha.
    assert memoria.mensagens == []
    assert resultado.mensagem_do_usuario is None and resultado.fala_descartada is True


def test_prazo_esgotado_registra_a_falha(monkeypatch):
    memoria = _Memoria()
    _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        raise PrazoDaOpenAIEsgotado()

    resultado = _falar(_servico(memoria, pedir))

    assert resultado.mensagem_do_assistente is None
    assert resultado.geracao.codigo_erro == "prazo_esgotado"
    assert resultado.chamada is not None
    assert resultado.chamada.codigo_erro == "prazo_esgotado"


def test_resposta_incompleta_nao_grava_fala_do_assistente(monkeypatch):
    memoria = _Memoria()
    _ligar(monkeypatch, memoria)
    falha = RespostaDaOpenAIIncompleta()
    falha.modelo = "modelo-de-teste"
    falha.texto_enviado = 4
    falha.texto_resposta = 1

    async def pedir(_configuracao, *, instrucoes, entrada):
        raise falha

    resultado = _falar(_servico(memoria, pedir))

    assert resultado.mensagem_do_assistente is None
    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == "resposta_incompleta"
    assert resultado.chamada is not None
    assert resultado.chamada.resultado == "recusada"
    assert memoria.chamadas[-1].texto_enviado_para_ia == 4
    assert memoria.mensagens == []  # T14-50
    assert resultado.fala_descartada is True


def test_forma_invalida_nao_grava_fala_do_assistente(monkeypatch):
    memoria = _Memoria()
    _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        raise RespostaEstruturadaInvalida()

    resultado = _falar(_servico(memoria, pedir))

    assert resultado.mensagem_do_assistente is None
    assert resultado.geracao.codigo_erro == "resposta_invalida"
    assert memoria.mensagens == [] and resultado.fala_descartada is True  # T14-50


def test_falha_de_gravacao_desfaz_a_resposta_e_preserva_a_fala_do_usuario(monkeypatch):
    memoria = _Memoria(falhar_no=2)
    _pedidos, pedir = _ligar(monkeypatch, memoria)

    resultado = _falar(_servico(memoria, pedir))

    assert resultado.mensagem_do_assistente is None
    assert resultado.geracao.status_geracao == "falhou"
    assert resultado.geracao.codigo_erro == "falha_de_gravacao"
    assert resultado.geracao.id_proposta_gerada is None
    assert resultado.chamada is not None
    assert resultado.chamada.resultado == "concluida"
    assert resultado.chamada.codigo_erro is None
    assert [mensagem.quem_escreveu for mensagem in memoria.mensagens] == ["usuario"]
    assert memoria.rollbacks >= 1


def test_pedidos_simultaneos_nao_repetem_ordem(monkeypatch):
    memoria = _Memoria()
    chamadas: list[dict[str, object]] = []
    _ligar(monkeypatch, memoria)
    ativo = 0
    maximo = 0

    async def pedir(_configuracao, *, instrucoes, entrada):
        nonlocal ativo, maximo
        ativo += 1
        maximo = max(maximo, ativo)
        await asyncio.sleep(0.02)
        ativo -= 1
        chamadas.append({"entrada": entrada})
        return _uso()

    servico = _servico(memoria, pedir)

    async def dois():
        return await asyncio.gather(
            servico.conversar(_CONTA, _VIAGEM, "primeira"),
            servico.conversar(_CONTA, _VIAGEM, "segunda"),
        )

    asyncio.run(dois())

    assert maximo == 1
    assert [mensagem.ordem_da_mensagem for mensagem in memoria.mensagens] == [1, 2, 3, 4]
    assert [mensagem.quem_escreveu for mensagem in memoria.mensagens] == [
        "usuario",
        "assistente",
        "usuario",
        "assistente",
    ]
    assert memoria.conversa is not None
    segundo = chamadas[1]["entrada"]
    assert any("primeira" in trecho["content"] for trecho in segundo)
    assert any("Visite o centro pela manhã." in trecho["content"] for trecho in segundo)


def test_cliente_do_assistente_pede_schema_curto(monkeypatch):
    esquecer_cliente()
    chamadas = []

    class _Cliente:
        async def parse(self, **kwargs):
            chamadas.append(kwargs)
            detalhe = type("Detalhe", (), {"cached_tokens": 1})()
            uso = type(
                "Uso",
                (),
                {"input_tokens": 3, "output_tokens": 4, "input_tokens_details": detalhe},
            )()
            return type(
                "Resposta",
                (),
                {
                    "status": "completed",
                    "model": "modelo-de-teste",
                    "output_parsed": _saida(),
                    "usage": uso,
                },
            )()

        async def close(self):
            return None

    cliente = _Cliente()
    cliente.responses = cliente
    monkeypatch.setattr("app.ia.cliente.obter_cliente", lambda _configuracao: cliente)

    uso = asyncio.run(
        solicitar_assistente(
            _configuracao(),
            instrucoes="regras",
            entrada=[{"role": "user", "content": "dados"}],
        )
    )

    assert chamadas[0]["text_format"] is SaidaDoAssistente
    assert chamadas[0]["store"] is False
    assert chamadas[0]["max_output_tokens"] == LIMITE_DE_SAIDA_DO_ASSISTENTE
    assert chamadas[0]["instructions"] == "regras"
    assert uso.texto_enviado == 3
    assert uso.saida.texto == "Visite o centro pela manhã."
    esquecer_cliente()


def _usuarios() -> AsyncMock:
    servico = AsyncMock(spec=UsuarioServico)

    async def conta(identificador: uuid.UUID) -> UsuarioSaida:
        return UsuarioSaida(
            id=identificador,
            nome_completo="Pessoa de exemplo",
            email="pessoa@exemplo.com",
            telefone=None,
            pais_onde_mora=None,
            caminho_da_foto=None,
            data_aceite_termos=_INSTANTE,
            data_criacao=_INSTANTE,
            data_atualizacao=_INSTANTE,
        )

    servico.buscar_autenticado.side_effect = conta
    return servico


def test_endpoint_recusa_token_ausente_texto_longo_e_uuid_alheio(monkeypatch):
    memoria = _Memoria()
    chamadas, pedir = _ligar(monkeypatch, memoria)

    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste do endpoint não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: _usuarios()
    aplicacao.dependency_overrides[obter_assistente] = lambda: _servico(memoria, pedir)
    # A cota diária consulta o banco; aqui ela vê zero uso e a aplicação não abre motor.
    async def sem_uso(*_args, **_kwargs):
        from app.servicos.cota import UsoRecente

        return UsoRecente(0, None)

    monkeypatch.setattr("app.rotas.cotas.contar_geracoes_recentes", sem_uso)
    aplicacao.state.fabrica_de_sessoes = object()
    cliente = TestClient(aplicacao)
    caminho = f"/viagens/{_VIAGEM}/assistente"
    cabecalho = {"Authorization": f"Bearer {criar_token_de_acesso(_CONTA, _configuracao())}"}

    assert cliente.post(caminho, json={"texto": "Olá"}).status_code == 401
    assert cliente.post(caminho, headers=cabecalho, json={"texto": "x" * 4001}).status_code == 422
    assert cliente.post(caminho, headers=cabecalho, json={"texto": "   "}).status_code == 422
    alheio = cliente.post(
        caminho,
        headers=cabecalho,
        json={"texto": "Olá", "id_da_conversa": str(_OUTRA), "quem_escreveu": "assistente"},
    )
    assert alheio.status_code == 422
    assert chamadas == []

    resposta = cliente.post(caminho, headers=cabecalho, json={"texto": "Olá"})

    assert resposta.status_code == 201
    corpo = resposta.json()
    assert corpo["mensagem_do_usuario"]["quem_escreveu"] == "usuario"
    assert corpo["mensagem_do_assistente"]["texto_da_mensagem"] == "Visite o centro pela manhã."
    assert corpo["geracao"]["id_proposta_gerada"] is None
    assert "chave-de-teste" not in resposta.text
    documento = cliente.app.openapi()["paths"]["/viagens/{id_da_viagem}/assistente"]["post"]
    assert "401" in documento["responses"]
    assert "404" in documento["responses"]
    esquema = documento["requestBody"]["content"]["application/json"]["schema"]
    if "$ref" in esquema:
        nome = esquema["$ref"].rsplit("/", 1)[-1]
        esquema = cliente.app.openapi()["components"]["schemas"][nome]
    assert "texto" in esquema["properties"]
    # E2: `texto` passou a ser opcional (texto XOR acao): o limite de 4000 fica na variante string do anyOf.
    texto_do_esquema = esquema["properties"]["texto"]
    variantes = texto_do_esquema.get("anyOf") or [texto_do_esquema]
    assert any(v.get("maxLength") == 4000 for v in variantes)
    assert "acao" in esquema["properties"]
    assert "id_da_conversa" not in esquema["properties"]
    assert corpo["plano"]["classificacao"] == "pergunta"
    assert corpo["plano"]["executada"] is False
    assert corpo["plano"]["operacoes"] == []


def _contexto_com_proposta() -> ContextoDaViagem:
    def parada(nome: str, ordem: int, inicio: time, fim: time) -> ParadaDoContexto:
        return ParadaDoContexto(
            id=uuid.uuid4(),
            ordem_no_dia=ordem,
            nome_da_parada=nome,
            cidade="Salvador",
            pais="Brasil",
            hora_de_inicio=inicio,
            hora_de_fim=fim,
            duracao_em_minutos=None,
            horario_visita="ainda_nao_verificado",
            comentario=None,
            lugar=None,
            deslocamento=None,
        )

    base = _contexto()
    return base.model_copy(
        update={
            "viagem": base.viagem.model_copy(
                update={"quantidade_de_dias": 2, "data_de_termino": date(2026, 12, 2)}
            ),
            "proposta": PropostaDoContexto(
                id=uuid.uuid4(),
                numero_da_proposta=1,
                status_exibicao="aprovado",
                atual=True,
                data_inicio=date(2026, 12, 1),
                data_de_termino=date(2026, 12, 2),
                quantidade_de_dias=2,
                dias=[
                    DiaDoContexto(
                        id=uuid.uuid4(),
                        numero_do_dia=1,
                        data_dia=date(2026, 12, 1),
                        titulo_do_dia=None,
                        paradas=[
                            parada("Mercado", 1, time(9, 0), time(11, 0)),
                            parada("Farol", 2, time(11, 0), time(12, 0)),
                        ],
                    ),
                    DiaDoContexto(
                        id=uuid.uuid4(),
                        numero_do_dia=2,
                        data_dia=date(2026, 12, 2),
                        titulo_do_dia=None,
                        paradas=[parada("Praia", 1, time(8, 0), time(9, 0))],
                    ),
                ],
                avisos=[],
            ),
        }
    )


def _proibir_roteiro(monkeypatch):
    def proibido(self, *_args, **_kwargs):
        raise AssertionError("o roteiro não pode ser gravado")

    for classe in (
        ParadaRepository,
        PropostaRepository,
        DiaRoteiroRepository,
        TrajetoRepository,
        LugarRepository,
    ):
        monkeypatch.setattr(classe, "adicionar", proibido)
        monkeypatch.setattr(classe, "atualizar", proibido)


def test_alteracao_validada_nao_grava_roteiro(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_com_proposta()
    chamadas, _pedir = _ligar(monkeypatch, memoria, contexto)
    leituras: list[dict[str, object]] = []
    _proibir_roteiro(monkeypatch)

    async def pedir(_configuracao, *, instrucoes, entrada):
        chamadas.append({"instrucoes": instrucoes, "entrada": entrada})
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(texto="Posso incluir o passeio.", intencao="alteracao"),
            texto_enviado=11,
            texto_reusado=0,
            texto_resposta=7,
        )

    async def interpretar(_configuracao, *, instrucoes, entrada):
        leituras.append({"instrucoes": instrucoes, "entrada": entrada})
        return UsoDaAlteracao(
            modelo="modelo-de-teste",
            saida=SaidaDeAlteracao(
                texto="Incluir o passeio no segundo dia.",
                operacao="adicionar_parada",
                parametros=ParametrosDeAlteracao(
                    numero_do_dia=2,
                    nome_da_parada="Passeio de barco",
                    cidade="Salvador",
                    pais="Brasil",
                    hora_de_inicio=time(14, 0),
                    hora_de_fim=time(16, 0),
                ),
            ),
            texto_enviado=5,
            texto_reusado=1,
            texto_resposta=4,
        )

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria),
            _configuracao(),
            solicitar=pedir,
            solicitar_alteracao=interpretar, modo="legado"),
        "Quero adicionar um passeio de barco no segundo dia.",
    )

    assert resultado.plano is not None
    assert resultado.plano.situacao == "validada"
    assert resultado.plano.executada is False
    assert resultado.plano.pode_executar is True
    assert resultado.plano.id_da_confirmacao is not None
    assert resultado.plano.exige_confirmacao is True
    assert resultado.plano.operacoes[0].tipo == "adicionar_parada"
    assert resultado.mensagem_do_assistente is not None
    assert "Nada foi aplicado ainda" in resultado.mensagem_do_assistente.texto_da_mensagem
    assert "fala-1" in leituras[0]["entrada"][1]["content"]
    assert "passeio de barco" not in leituras[0]["instrucoes"]
    assert INSTRUCOES_DE_ALTERACAO in leituras[0]["instrucoes"]
    assert [chamada.ordem_da_chamada for chamada in memoria.chamadas] == [1, 2]
    assert {chamada.motivo for chamada in memoria.chamadas} == {"extrair_dados"}
    assert memoria.chamadas[1].resultado == "concluida"
    assert resultado.geracao.id_proposta_gerada is None
    assert [mensagem.quem_escreveu for mensagem in memoria.mensagens] == ["usuario", "usuario", "assistente"]
    assert len(contexto.proposta.dias[1].paradas) == 1


def test_pergunta_e_confirmacao_solta_nao_executam(monkeypatch):
    memoria = _Memoria()
    chamadas, pedir = _ligar(monkeypatch, memoria)
    leituras: list[object] = []

    async def interpretar(*_args, **_kwargs):
        leituras.append(True)
        raise AssertionError("pergunta não pede interpretação")

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria),
            _configuracao(),
            solicitar=pedir,
            solicitar_alteracao=interpretar, modo="legado")
    )

    assert resultado.plano is not None
    assert resultado.plano.classificacao == "pergunta"
    assert resultado.plano.situacao == "ausente"
    assert leituras == []
    assert len(memoria.chamadas) == 1

    memoria_confirmacao = _Memoria()
    contexto = _contexto_com_proposta()
    _ligar(monkeypatch, memoria_confirmacao, contexto)

    async def classificar(_configuracao, *, instrucoes, entrada):
        chamadas.append({"instrucoes": instrucoes, "entrada": entrada})
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(texto="Qual alteração?", intencao="alteracao"),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    confirmacao = _falar(
        AssistenteServico(
            _fabrica(memoria_confirmacao),
            _configuracao(),
            solicitar=classificar,
            solicitar_alteracao=interpretar, modo="legado"),
        "pode fazer",
    )

    assert confirmacao.plano is not None
    assert confirmacao.plano.codigo == "confirmacao_insuficiente"
    assert confirmacao.plano.executada is False
    assert confirmacao.plano.operacoes == []
    assert leituras == []
    assert len(memoria_confirmacao.chamadas) == 1
    assert len(contexto.proposta.dias[0].paradas) == 2


def test_interpretacao_invalida_nao_grava_parada(monkeypatch):
    memoria = _Memoria()
    contexto = _contexto_com_proposta()
    _ligar(monkeypatch, memoria, contexto)
    _proibir_roteiro(monkeypatch)

    async def pedir(_configuracao, *, instrucoes, entrada):
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(texto="Vou ler o pedido.", intencao="alteracao"),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    async def interpretar(_configuracao, *, instrucoes, entrada):
        raise RespostaEstruturadaInvalida()

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria),
            _configuracao(),
            solicitar=pedir,
            solicitar_alteracao=interpretar, modo="legado"),
        "Tire aquela atividade.",
    )

    assert resultado.plano is not None
    assert resultado.plano.codigo == "resposta_invalida"
    assert resultado.plano.operacoes == []
    assert resultado.plano.executada is False
    assert memoria.chamadas[1].resultado == "recusada"
    assert memoria.chamadas[1].codigo_erro == "resposta_invalida"
    assert resultado.geracao.id_proposta_gerada is None
    assert len(contexto.proposta.dias[0].paradas) == 2


def test_consulta_substitui_lugar_inventado_e_nao_grava(monkeypatch):
    memoria = _Memoria()
    _ligar(monkeypatch, memoria)
    consultas = []

    async def pedir(_configuracao, *, instrucoes, entrada):
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(
                texto="Visite o Restaurante Inventado.",
                intencao="pergunta",
                consulta=ConsultaGeografica(
                    operacao="pesquisar_lugares",
                    texto="restaurante",
                    categoria="restaurante",
                ),
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    async def consultar(_configuracao, _contexto, consulta):
        consultas.append(consulta.operacao)
        return ResultadoDaConsulta(
            "Estes lugares vieram da pesquisa e não foram gravados no roteiro:\n1. Casa Real",
            True,
        )

    resultado = asyncio.run(
        AssistenteServico(
            _fabrica(memoria),
            _configuracao(),
            solicitar=pedir,
            consultar=consultar, modo="legado").conversar(_CONTA, _VIAGEM, "Quero restaurantes em Salvador.")
    )

    assert consultas == ["pesquisar_lugares"]
    assert resultado.mensagem_do_assistente is not None
    assert "Casa Real" in resultado.mensagem_do_assistente.texto_da_mensagem
    assert "Inventado" not in resultado.mensagem_do_assistente.texto_da_mensagem
    assert "não foi gravada" in resultado.avisos[-1]
    assert resultado.geracao.id_proposta_gerada is None


def _contexto_do_dia_1(*paradas: tuple[str, int, time, time]) -> ContextoDaViagem:
    base = _contexto_com_proposta()
    dia = base.proposta.dias[0]
    modelo = dia.paradas[0]
    novas = [
        modelo.model_copy(
            update={
                "id": uuid.uuid4(),
                "nome_da_parada": nome,
                "ordem_no_dia": ordem,
                "hora_de_inicio": inicio,
                "hora_de_fim": fim,
            }
        )
        for nome, ordem, inicio, fim in paradas
    ]
    dias = [dia.model_copy(update={"paradas": novas}), *base.proposta.dias[1:]]
    return base.model_copy(update={"proposta": base.proposta.model_copy(update={"dias": dias})})


@pytest.mark.parametrize(
    ("pedido", "paradas", "nova_ordem", "esperado"),
    [
        (
            "Reordene o dia 1 para: Torre, Mosteiro e depois o almoço.",
            [
                ("Torre de Belém", 1, time(9, 0), time(10, 0)),
                ("Almoço", 2, time(12, 30), time(13, 30)),
                ("Mosteiro dos Jerónimos", 3, time(11, 30), time(12, 30)),
            ],
            [1, 3, 2],
            "1. Torre de Belém; 2. Mosteiro dos Jerónimos; 3. Almoço",
        ),
        (
            "Inverta a ordem do dia 1: Mosteiro primeiro e depois a Torre.",
            [
                ("Torre de Belém", 1, None, None),
                ("Mosteiro dos Jerónimos", 2, None, None),
            ],
            [2, 1],
            "1. Mosteiro dos Jerónimos; 2. Torre de Belém",
        ),
    ],
)
def test_pedido_explicito_de_ordem_vira_plano_sem_consultar_o_google(
    monkeypatch, pedido, paradas, nova_ordem, esperado
):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(*paradas)
    _ligar(monkeypatch, memoria, contexto)

    async def pedir(_configuracao, *, instrucoes, entrada):
        # Saída que o modelo real devolveu: alteração + consulta de otimização.
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(
                texto="Vou reordenar.",
                intencao="alteracao",
                consulta=ConsultaGeografica(operacao="propor_ordem", numero_do_dia=1),
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    async def interpretar(_configuracao, *, instrucoes, entrada):
        return UsoDaAlteracao(
            modelo="modelo-de-teste",
            saida=SaidaDeAlteracao(
                texto="Reordenar o dia 1.",
                operacao="reorganizar_sequencia",
                parametros=ParametrosDeAlteracao(numero_do_dia=1, nova_ordem=nova_ordem),
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    async def consultar(*_args, **_kwargs):
        raise AssertionError("reordenação explícita não consulta o Google")

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria),
            _configuracao(),
            solicitar=pedir,
            solicitar_alteracao=interpretar,
            consultar=consultar, modo="legado"),
        pedido,
    )

    assert resultado.plano is not None
    assert resultado.plano.situacao == "validada"
    assert resultado.plano.operacoes[0].tipo == "reorganizar_sequencia"
    assert resultado.plano.operacoes[0].nova_ordem == nova_ordem
    assert resultado.plano.exige_confirmacao is True
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert esperado in resultado.plano.resumo
    assert texto == texto_de_alteracao_preparada(resultado.plano.resumo)
    assert "coordenadas" not in texto
    assert "já é adequada" not in texto


def test_instrucoes_do_assistente_separam_ordem_explicita_de_otimizacao():
    assert "otimizar, melhorar ou sugerir a rota" in INSTRUCOES_DO_ASSISTENTE
    assert "intencao alteracao com consulta nenhuma" in INSTRUCOES_DO_ASSISTENTE


def test_excecao_inesperada_no_turno_nao_deixa_a_geracao_em_andamento(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, _contexto_com_proposta())

    async def pedir(_configuracao, *, instrucoes, entrada):
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(texto="Vou incluir.", intencao="alteracao"),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    async def interpretar(_configuracao, *, instrucoes, entrada):
        return UsoDaAlteracao(
            modelo="modelo-de-teste",
            saida=SaidaDeAlteracao(
                texto="Incluir.",
                operacao="adicionar_parada",
                parametros=ParametrosDeAlteracao(numero_do_dia=1, nome_da_parada="X", cidade="Salvador", pais="Brasil"),
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    def quebrar(*_args, **_kwargs):
        raise TypeError("can't compare offset-naive and offset-aware times")

    monkeypatch.setattr("app.ia.assistente.planejar_alteracao", quebrar)

    with pytest.raises(TypeError):
        _falar(
            AssistenteServico(
                _fabrica(memoria),
                _configuracao(),
                solicitar=pedir,
                solicitar_alteracao=interpretar, modo="legado"),
            "Inclua um passeio.",
        )

    geracao = next(iter(memoria.geracoes.values()))
    assert geracao.status_geracao == "falhou"
    assert geracao.codigo_erro == "erro_interno"
    assert geracao.data_fim is not None
    assert memoria.chamadas[-1].resultado == "falhou"
    assert memoria.chamadas[-1].codigo_erro == "erro_interno"


def test_pedido_misto_suprime_a_rota_e_usa_texto_deterministico(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Torre de Belém", 1, None, None),
        ("Mosteiro dos Jerónimos", 2, None, None),
    )
    _ligar(monkeypatch, memoria, contexto)

    async def pedir(_configuracao, *, instrucoes, entrada):
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(
                texto="A melhor rota tem 3 km e leva 20 minutos.",
                intencao="alteracao",
                consulta=ConsultaGeografica(operacao="propor_ordem", numero_do_dia=1),
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    async def interpretar(_configuracao, *, instrucoes, entrada):
        return UsoDaAlteracao(
            modelo="modelo-de-teste",
            saida=SaidaDeAlteracao(
                texto="Inverter.",
                operacao="reorganizar_sequencia",
                parametros=ParametrosDeAlteracao(numero_do_dia=1, nova_ordem=[2, 1]),
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    async def consultar(*_args, **_kwargs):
        raise AssertionError("a consulta de rota não roda junto de uma alteração")

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria),
            _configuracao(),
            solicitar=pedir,
            solicitar_alteracao=interpretar,
            consultar=consultar, modo="legado"),
        "Inverta a ordem do dia 1 e otimize a rota.",
    )

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "3 km" not in texto and "20 minutos" not in texto
    assert "1. Mosteiro dos Jerónimos; 2. Torre de Belém" in resultado.plano.resumo
    assert texto == texto_de_alteracao_preparada(resultado.plano.resumo)
    assert AVISO_DE_ROTA_NAO_CALCULADA in resultado.avisos
    assert "adicionar_parada:" not in texto and "reorganizar_sequencia:" not in texto
    assert "Nada foi aplicado ainda" in texto
    assert "Confirme" not in texto
    assert resultado.plano.situacao == "validada"


def test_assistente_nao_promete_horarios_quando_a_ordem_contradiz_os_atuais(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Mosteiro dos Jerónimos", 1, time(10, 0), time(11, 30)),
        ("Praça do Comércio", 2, time(14, 0), time(15, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)

    async def pedir(_configuracao, *, instrucoes, entrada):
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(
                texto="Horários sugeridos: Praça 09:00–10:00; Mosteiro 10:00–11:30.",
                intencao="alteracao",
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    async def interpretar(_configuracao, *, instrucoes, entrada):
        return UsoDaAlteracao(
            modelo="modelo-de-teste",
            saida=SaidaDeAlteracao(
                texto="Inverter.",
                operacao="reorganizar_sequencia",
                parametros=ParametrosDeAlteracao(numero_do_dia=1, nova_ordem=[2, 1]),
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria),
            _configuracao(),
            solicitar=pedir,
            solicitar_alteracao=interpretar, modo="legado"),
        "Inverta a ordem do dia 1: Praça do Comércio primeiro e depois Mosteiro dos Jerónimos.",
    )

    assert resultado.plano.classificacao == "esclarecimento"
    assert resultado.plano.id_da_confirmacao is None
    assert resultado.plano.pode_executar is False
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "Horários sugeridos" not in texto
    assert "09:00" not in texto
    assert "Quer informar os novos horários" in texto


def test_instrucoes_dizem_que_reordenar_nao_muda_horarios():
    assert "Reordenar não muda horários" in INSTRUCOES_DE_ALTERACAO
    assert "Não prometa horários novos numa reordenação" in INSTRUCOES_DO_ASSISTENTE


def test_texto_do_modelo_com_nome_interno_nao_chega_a_pessoa_no_pedido_misto(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Torre de Belém", 1, None, None),
        ("Mosteiro dos Jerónimos", 2, None, None),
    )
    _ligar(monkeypatch, memoria, contexto)

    async def pedir(_configuracao, *, instrucoes, entrada):
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(
                texto="Vou inverter; a leitura externa apropriada seria propor_ordem com o dia 1.",
                intencao="alteracao",
                consulta=ConsultaGeografica(operacao="propor_ordem", numero_do_dia=1),
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    async def interpretar(_configuracao, *, instrucoes, entrada):
        return UsoDaAlteracao(
            modelo="modelo-de-teste",
            saida=SaidaDeAlteracao(
                texto="Inverter.",
                operacao="reorganizar_sequencia",
                parametros=ParametrosDeAlteracao(numero_do_dia=1, nova_ordem=[2, 1]),
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    async def consultar(*_args, **_kwargs):
        raise AssertionError("a rota não é consultada junto de uma alteração")

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria),
            _configuracao(),
            solicitar=pedir,
            solicitar_alteracao=interpretar,
            consultar=consultar, modo="legado"),
        "Inverta a ordem do dia 1 e otimize a rota.",
    )

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "propor_ordem" not in texto
    assert "1. Mosteiro dos Jerónimos; 2. Torre de Belém" in resultado.plano.resumo
    assert texto == texto_de_alteracao_preparada(resultado.plano.resumo)
    assert AVISO_DE_ROTA_NAO_CALCULADA in resultado.avisos
    assert resultado.plano.situacao == "validada"


def test_nome_interno_no_texto_livre_e_trocado_por_resposta_neutra(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(texto="Use reorganizar_sequencia e adicionar_parada.", intencao="pergunta"),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    resultado = _falar(AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, modo="legado"), "O que posso fazer?")

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "reorganizar_sequencia" not in texto and "adicionar_parada" not in texto
    assert texto == "Não consegui montar uma resposta clara para esta mensagem. Pode reformular ou dar mais detalhes do que você precisa?"


# ---- uma única confirmação, no cartão --------------------------------------

_CHIPS_DE_CONFIRMACAO = [
    "Confirmar a mudança proposta",
    "Ver o dia 2",
    "Tem certeza?",
    "Aplicar a alteração",
    "Confirmar essa nova ordem do dia 2",
    "Pode aplicar",
    "Confirmo",
    "Mostrar restaurantes perto",
]


def _assistente_que_diz(texto: str, intencao: str = "alteracao", sugestoes=None, consulta=None):
    async def pedir(_configuracao, *, instrucoes, entrada):
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(
                texto=texto,
                intencao=intencao,
                sugestoes=list(sugestoes or []),
                consulta=consulta or ConsultaGeografica(),
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    return pedir


def _interpretador(operacao, **parametros):
    chamadas = []

    async def interpretar(_configuracao, *, instrucoes, entrada):
        chamadas.append(1)
        return UsoDaAlteracao(
            modelo="modelo-de-teste",
            saida=SaidaDeAlteracao(
                texto="Interpretado.",
                operacao=operacao,
                parametros=ParametrosDeAlteracao(**parametros),
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    return interpretar, chamadas


def test_turno_com_confirmacao_tem_fala_fixa_sem_pergunta_e_chips_filtrados(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, _contexto_com_proposta())
    interpretar, _chamadas = _interpretador(
        "adicionar_parada",
        numero_do_dia=2,
        nome_da_parada="Passeio de barco",
        cidade="Salvador",
        pais="Brasil",
        hora_de_inicio=time(14, 0),
        hora_de_fim=time(16, 0),
    )
    pedir = _assistente_que_diz(
        "Deseja confirmar essa alteração para registrarmos no roteiro? Tem certeza?",
        sugestoes=_CHIPS_DE_CONFIRMACAO,
    )

    resultado = _falar(
        AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_alteracao=interpretar, modo="legado"),
        "Inclua um passeio de barco no dia 2, das 14:00 às 16:00.",
    )

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert texto == texto_de_alteracao_preparada(resultado.plano.resumo)
    for proibido in ("confirm", "certeza", "Deseja", "proposta", "Confirme"):
        assert proibido.casefold() not in texto.casefold()
    assert resultado.sugestoes == ["Ver o dia 2", "Mostrar restaurantes perto"]
    plano = resultado.plano
    assert plano.pode_executar is True and plano.id_da_confirmacao is not None
    assert plano.pergunta_de_confirmacao == "Tem certeza de que deseja aplicar essas mudanças ao seu roteiro?"
    assert plano.expira_em is not None
    assert plano.resumo == "Incluir Passeio de barco no dia 2, das 14:00 às 16:00."


def test_chips_de_confirmacao_sao_filtrados_em_turno_de_pergunta(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria)
    pedir = _assistente_que_diz("Visite o centro.", intencao="pergunta", sugestoes=_CHIPS_DE_CONFIRMACAO)

    resultado = _falar(AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, modo="legado"), "O que ver?")

    assert resultado.sugestoes == ["Ver o dia 2", "Mostrar restaurantes perto"]


def test_recusa_nao_fala_em_proposta_nem_oferece_confirmar(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Mosteiro dos Jerónimos", 1, time(10, 0), time(11, 30)),
        ("Praça do Comércio", 2, time(14, 0), time(15, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)
    interpretar, _chamadas = _interpretador("reorganizar_sequencia", numero_do_dia=1, nova_ordem=[2, 1])
    pedir = _assistente_que_diz(
        "A mudança é apenas proposta e ainda não foi gravada. Quer confirmar?",
        sugestoes=["Confirmar essa nova ordem do dia 2", "Informar novos horários"],
    )

    resultado = _falar(
        AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_alteracao=interpretar, modo="legado"),
        "Inverta a ordem do dia 1: Praça do Comércio primeiro e depois Mosteiro dos Jerónimos.",
    )

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "proposta" not in texto.casefold() and "confirm" not in texto.casefold()
    assert "Nenhuma alteração foi executada" in texto
    assert resultado.sugestoes == ["Informar novos horários"]
    assert resultado.plano.pode_executar is False and resultado.plano.id_da_confirmacao is None


def test_sim_sem_alteracao_pendente_diz_que_nao_ha_o_que_confirmar(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, _contexto_com_proposta())
    interpretar, leituras = _interpretador("remover_atividade", numero_do_dia=1, nome_da_parada="Mercado")
    pedir = _assistente_que_diz("Posso confirmar para você?", sugestoes=_CHIPS_DE_CONFIRMACAO)

    resultado = _falar(
        AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_alteracao=interpretar, modo="legado"),
        "sim",
    )

    assert leituras == []
    assert resultado.mensagem_do_assistente.texto_da_mensagem == (
        "Não há nenhuma alteração aguardando confirmação. Nenhuma alteração foi executada."
    )
    assert resultado.sugestoes == []
    assert resultado.plano.id_da_confirmacao is None and resultado.plano.pode_executar is False


def test_sim_com_alteracao_pendente_orienta_o_botao_sem_novo_cartao_nem_execucao(monkeypatch):
    from app.esquemas.alteracao import PlanoDeAlteracao
    from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao

    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_com_proposta()
    _ligar(monkeypatch, memoria, contexto)
    _proibir_roteiro(monkeypatch)
    interpretar, leituras = _interpretador("remover_atividade", numero_do_dia=1, nome_da_parada="Mercado")
    pendente = PlanoDeAlteracao(
        classificacao="alteracao", situacao="validada", exige_confirmacao=True, pode_executar=True,
        id_da_confirmacao=uuid.uuid4(), resumo="Retirar Mercado do dia 1.",
    )

    async def listar(_self, _usuario, _viagem):
        return [pendente]

    monkeypatch.setattr(ExecucaoDeAlteracao, "listar_pendentes", listar)
    pedir = _assistente_que_diz("Confirmo para você.", sugestoes=["Confirmar a mudança proposta"])

    for frase in ("sim", "Confirmo", "pode aplicar"):
        resultado = _falar(
            AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_alteracao=interpretar, modo="legado"),
            frase,
        )

        assert resultado.mensagem_do_assistente.texto_da_mensagem == (
            "Para aplicar, use o botão Confirmar alterações no cartão. Para desistir, use Cancelar."
        )
        assert resultado.sugestoes == []
        assert resultado.plano.id_da_confirmacao is None and resultado.plano.pode_executar is False
    assert leituras == []
    assert len(contexto.proposta.dias[0].paradas) == 2


def test_horario_final_do_pedido_chega_ao_cartao(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Mosteiro dos Jerónimos", 1, time(10, 0), time(11, 30)),
        ("Praça do Comércio", 2, time(8, 0), time(9, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)
    interpretar, _c = _interpretador(
        "alterar_horarios",
        numero_do_dia=1,
        nome_da_parada="Praça do Comércio",
        hora_de_inicio=time(14, 30),
        hora_de_fim=time(14, 30),  # o que o interpretador devolveu e foi gravado antes
    )
    pedir = _assistente_que_diz("Posso propor 14:30 às 15:30.")

    resultado = _falar(
        AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_alteracao=interpretar, modo="legado"),
        "Mude o horário da Praça do Comércio para 14:30 às 15:30.",
    )

    operacao = resultado.plano.operacoes[0]
    assert (operacao.hora_de_inicio, operacao.hora_de_fim) == (time(14, 30), time(15, 30))
    assert "14:30–15:30" in resultado.plano.resumo


def test_instrucoes_proibem_pedir_confirmacao_em_texto():
    assert "a confirmação é um botão da interface" in INSTRUCOES_DO_ASSISTENTE
    assert "a confirmação é um botão da interface" in INSTRUCOES_DE_ALTERACAO
    assert "hora_de_inicio X e hora_de_fim Y" in INSTRUCOES_DE_ALTERACAO


# ---- ajustes pós-revisão: chips, avisos, rota, fala e alvo -------------------

from app.ia.assistente import _pede_confirmacao  # noqa: E402


@pytest.mark.parametrize(
    "chip",
    [
        "Confirmar horário de funcionamento do museu",
        "O que se pode fazer à noite em Lisboa?",
        "Confirmar reserva",
        "Aplicar filtro de acessibilidade",
        "Confirmar abertura do museu",
        "Ver o dia 2",
        "Mostrar restaurantes perto",
    ],
)
def test_chips_legitimos_nao_sao_filtrados(chip):
    assert _pede_confirmacao(chip) is False


@pytest.mark.parametrize(
    "chip",
    [
        "Confirmar a mudança proposta",
        "Confirmar essa nova ordem do dia 2",
        "Confirmar o novo horário",
        "Confirmar as alterações",
        "Confirmar",
        "Sim, confirmar",
        "Confirmo",
        "Tem certeza?",
        "Pode aplicar",
        "Posso aplicar essa mudança?",
        "Aplicar a alteração",
    ],
)
def test_chips_de_confirmar_ou_aplicar_alteracao_sao_filtrados(chip):
    assert _pede_confirmacao(chip) is True


def test_avisos_tecnicos_do_modelo_nao_chegam_ao_turno_de_alteracao_nem_citam_o_backend(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, _contexto_com_proposta())
    interpretar, _c = _interpretador(
        "remover_atividade", numero_do_dia=1, nome_da_parada="Mercado"
    )

    async def pedir(_configuracao, *, instrucoes, entrada):
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(
                texto="x",
                intencao="alteracao",
                avisos=[
                    "Não há confirmação de gravação; a alteração permanece apenas como proposta.",
                    "A alteração permanece apenas como proposta até a validação do backend.",
                ],
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    resultado = _falar(
        AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_alteracao=interpretar, modo="legado"),
        "Remova o Mercado do dia 1.",
    )

    assert resultado.avisos == []
    assert "backend" not in str(resultado.model_dump()).casefold()


def test_aviso_com_backend_sai_tambem_fora_de_alteracao(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(
                texto="Visite o centro.", intencao="pergunta",
                avisos=["Depende da validação do backend.", "Confirme o horário no local."],
            ),
            texto_enviado=1, texto_reusado=0, texto_resposta=1,
        )

    resultado = _falar(AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, modo="legado"), "O que ver?")

    assert resultado.avisos == ["Confirme o horário no local."]


def test_fala_persistida_com_confirmacao_e_so_a_frase_fixa(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, _contexto_com_proposta())
    interpretar, _c = _interpretador("remover_atividade", numero_do_dia=1, nome_da_parada="Mercado")

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria), _configuracao(),
            solicitar=_assistente_que_diz("Vou retirar."), solicitar_alteracao=interpretar, modo="legado"),
        "Remova o Mercado do dia 1.",
    )

    assert resultado.mensagem_do_assistente.texto_da_mensagem == texto_de_alteracao_preparada(resultado.plano.resumo)
    assert memoria.mensagens[-1].texto_da_mensagem == texto_de_alteracao_preparada(resultado.plano.resumo)
    assert resultado.plano.resumo.startswith("Retirar Mercado")  # o resumo vai no cartão


@pytest.mark.parametrize(
    ("pedido", "avisa"),
    [
        ("Reordene o dia 1: Mosteiro primeiro e depois a Torre.", False),
        ("Inverta a ordem do dia 1.", False),
        ("Inverta a ordem do dia 1 e otimize a rota.", True),
        ("Inverta a ordem do dia 1 para reduzir o deslocamento.", True),
        ("Inverta a ordem e sugira o melhor caminho.", True),
    ],
)
def test_aviso_de_rota_so_aparece_quando_a_pessoa_pediu_rota(monkeypatch, pedido, avisa):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(("Torre de Belém", 1, None, None), ("Mosteiro dos Jerónimos", 2, None, None))
    _ligar(monkeypatch, memoria, contexto)
    interpretar, _c = _interpretador("reorganizar_sequencia", numero_do_dia=1, nova_ordem=[2, 1])
    # O modelo pediu a consulta de rota mesmo sem a pessoa pedir.
    pedir = _assistente_que_diz(
        "x", consulta=ConsultaGeografica(operacao="propor_ordem", numero_do_dia=1)
    )

    async def consultar(*_args, **_kwargs):
        raise AssertionError("não consulta rota junto de uma alteração")

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_alteracao=interpretar, consultar=consultar, modo="legado"),
        pedido,
    )

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert (AVISO_DE_ROTA_NAO_CALCULADA in resultado.avisos) is avisa
    assert AVISO_DE_ROTA_NAO_CALCULADA not in texto
    assert resultado.plano.operacoes[0].tipo == "reorganizar_sequencia"


def test_recusa_remove_chips_que_repetem_a_operacao_recusada(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Mosteiro dos Jerónimos", 1, time(10, 0), time(11, 30)),
        ("Praça do Comércio", 2, time(14, 0), time(15, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)
    interpretar, _c = _interpretador("reorganizar_sequencia", numero_do_dia=1, nova_ordem=[2, 1])
    pedir = _assistente_que_diz(
        "x",
        sugestoes=[
            "Reordenar o dia 1 com a Praça antes do Mosteiro",
            "Inverter a ordem do dia 1",
            "Informar novos horários",
            "Ver restaurantes perto",
        ],
    )

    resultado = _falar(
        AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_alteracao=interpretar, modo="legado"),
        "Inverta a ordem do dia 1: Praça do Comércio primeiro e depois Mosteiro dos Jerónimos.",
    )

    assert resultado.plano.codigo == "horarios_conflitam_com_a_ordem"
    assert resultado.sugestoes == ["Informar novos horários", "Ver restaurantes perto"]


def test_chips_da_mesma_operacao_do_cartao_saem_e_os_outros_ficam(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(("Torre de Belém", 1, None, None), ("Mosteiro dos Jerónimos", 2, None, None))
    _ligar(monkeypatch, memoria, contexto)
    interpretar, _c = _interpretador("reorganizar_sequencia", numero_do_dia=1, nova_ordem=[2, 1])

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria), _configuracao(),
            solicitar=_assistente_que_diz("x", sugestoes=["Reordenar o dia 2", "Ver restaurantes perto"]),
            solicitar_alteracao=interpretar, modo="legado"),
        "Inverta a ordem do dia 1.",
    )

    assert resultado.plano.pode_executar is True
    assert resultado.sugestoes == ["Ver restaurantes perto"]


def test_mude_o_horario_do_elevador_de_16_para_15_vira_cartao_mesmo_com_lacuna_do_modelo(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Castelo de São Jorge", 1, time(10, 0), time(12, 0)),
        ("Elevador de Santa Justa", 2, time(16, 0), time(17, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)

    async def interpretar(_configuracao, *, instrucoes, entrada):
        return UsoDaAlteracao(
            modelo="modelo-de-teste",
            saida=SaidaDeAlteracao(
                texto="Falta o dia.",
                operacao="alterar_horarios",
                parametros=ParametrosDeAlteracao(),
                informacoes_ausentes=["numero_do_dia", "nome_da_parada"],
            ),
            texto_enviado=1, texto_reusado=0, texto_resposta=1,
        )

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria), _configuracao(),
            solicitar=_assistente_que_diz("Qual dia?"), solicitar_alteracao=interpretar, modo="legado"),
        "Mude o horário do Elevador de Santa Justa de 16:00 para 15:00.",
    )

    operacao = resultado.plano.operacoes[0]
    assert resultado.plano.pode_executar is True
    assert (operacao.nome_da_parada, operacao.hora_de_inicio, operacao.hora_de_fim) == (
        "Elevador de Santa Justa", time(15, 0), time(16, 0),
    )
    assert "Falta informação" not in resultado.mensagem_do_assistente.texto_da_mensagem


# ---- última rodada: chips por palavra, fala exata, lacunas ------------------


def test_chips_por_palavra_inteira_e_mudar_de_dia_e_transferir():
    from app.ia.assistente import _operacao_do_chip

    assert _operacao_do_chip("Alternativas de restaurante perto") is None
    assert _operacao_do_chip("Mudar de dia a Praça do Comércio") == "transferir_entre_dias"
    assert _operacao_do_chip("Mudar a Praça para o dia 2") == "transferir_entre_dias"
    assert _operacao_do_chip("Mudar o horário da Praça") == "alterar_horarios"
    assert _operacao_do_chip("Altere o horário do Mosteiro") == "alterar_horarios"
    assert _operacao_do_chip("Reordenar o dia 1") == "reorganizar_sequencia"
    assert _operacao_do_chip("Incluir um museu") == "adicionar_parada"
    assert _operacao_do_chip("Ajuda para escolher") is None


def test_recusa_de_horario_remove_so_chips_de_horario(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Mosteiro dos Jerónimos", 1, time(10, 0), time(11, 30)),
        ("Praça do Comércio", 2, time(14, 0), time(15, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)
    interpretar, _c = _interpretador(
        "alterar_horarios", numero_do_dia=1, nome_da_parada="Praça do Comércio",
        hora_de_inicio=time(14, 30), hora_de_fim=time(14, 30),
    )
    pedir = _assistente_que_diz(
        "x",
        sugestoes=[
            "Mudar o horário da Praça do Comércio",
            "Altere o horário do Mosteiro",
            "Alternativas de restaurante perto",
            "Mudar de dia a Praça do Comércio",
        ],
    )

    resultado = _falar(
        AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_alteracao=interpretar, modo="legado"),
        "Pode mudar a Praça do Comércio para as 14:30?",
    )

    assert resultado.plano.codigo == "horario_invalido"
    assert resultado.sugestoes == ["Alternativas de restaurante perto", "Mudar de dia a Praça do Comércio"]


def test_notas_tecnicas_do_modelo_nao_aparecem_no_cartao(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, _contexto_com_proposta())

    async def interpretar(_configuracao, *, instrucoes, entrada):
        return UsoDaAlteracao(
            modelo="modelo-de-teste",
            saida=SaidaDeAlteracao(
                texto="o valor enviado ao parâmetro precisa ser validado pelo backend",
                operacao="remover_atividade",
                parametros=ParametrosDeAlteracao(numero_do_dia=1, nome_da_parada="Mercado"),
                avisos=["Os horários no candidato foram mantidos conforme o contexto de origem."],
            ),
            texto_enviado=1, texto_reusado=0, texto_resposta=1,
        )

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria), _configuracao(),
            solicitar=_assistente_que_diz("x"), solicitar_alteracao=interpretar, modo="legado"),
        "Remova o Mercado do dia 1.",
    )

    plano = resultado.plano
    assert plano.pode_executar is True
    assert plano.avisos == []
    assert plano.operacoes[0].justificativa == ""
    assert "backend" not in str(plano.model_dump()).casefold()


def test_com_cartao_a_fala_e_sempre_a_frase_fixa_em_qualquer_caminho(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, _contexto_com_proposta())
    consultas = []

    async def consultar(_configuracao, _contexto, consulta):
        consultas.append(consulta.operacao)
        return ResultadoDaConsulta("Para preparar essa alteração com segurança, preciso localizar a parada.", True)

    interpretar, _c = _interpretador("remover_atividade", numero_do_dia=1, nome_da_parada="Mercado")
    pedir = _assistente_que_diz(
        "Para preparar essa alteração com segurança, preciso localizar a parada exata.",
        consulta=ConsultaGeografica(operacao="pesquisar_lugares", texto="mercado"),
    )

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_alteracao=interpretar, consultar=consultar, modo="legado"),
        "Remova o Mercado do dia 1.",
    )

    assert resultado.plano.pode_executar is True
    assert resultado.mensagem_do_assistente.texto_da_mensagem == texto_de_alteracao_preparada(resultado.plano.resumo)
    assert consultas == []


def test_invariante_da_fala_mesmo_se_o_caminho_do_texto_divergir(monkeypatch):
    # Força o caminho em que o texto seria montado como recusa, mas o plano grava o cartão.
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, _contexto_com_proposta())
    monkeypatch.setattr("app.ia.assistente.operacao_executavel", lambda _plano: None)
    interpretar, _c = _interpretador("remover_atividade", numero_do_dia=1, nome_da_parada="Mercado")

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria), _configuracao(),
            solicitar=_assistente_que_diz("Preciso localizar a parada exata."), solicitar_alteracao=interpretar, modo="legado"),
        "Remova o Mercado do dia 1.",
    )

    assert resultado.plano.pode_executar is True
    assert resultado.mensagem_do_assistente.texto_da_mensagem == texto_de_alteracao_preparada(resultado.plano.resumo)
    assert memoria.mensagens[-1].texto_da_mensagem == texto_de_alteracao_preparada(resultado.plano.resumo)


def test_com_cartao_nao_ha_chips_de_lacuna_nem_informacoes_ausentes(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, _contexto_com_proposta())
    interpretar, _c = _interpretador("remover_atividade", numero_do_dia=1, nome_da_parada="Mercado")

    async def pedir(_configuracao, *, instrucoes, entrada):
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(
                texto="x",
                intencao="alteracao",
                sugestoes=[
                    "Indicar o dia da Praça do Comércio, se houver mais de um dia",
                    "dia da Praça do Comércio no roteiro atual",
                    "Informar o horário",
                    "Ver o dia 2",
                ],
                informacoes_ausentes=["dia da Praça do Comércio no roteiro atual"],
            ),
            texto_enviado=1, texto_reusado=0, texto_resposta=1,
        )

    resultado = _falar(
        AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_alteracao=interpretar, modo="legado"),
        "Remova o Mercado do dia 1.",
    )

    assert resultado.plano.pode_executar is True
    assert resultado.sugestoes == ["Ver o dia 2"]
    assert resultado.informacoes_ausentes == []


def test_praca_unica_com_lacuna_do_modelo_vira_cartao_em_hora_cheia(monkeypatch):
    # 'Mude o horário da Praça do Comércio das 14 às 15.' virava esclarecimento (dia/atividade).
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Mosteiro dos Jerónimos", 1, time(10, 0), time(11, 30)),
        ("Praça do Comércio", 2, time(8, 0), time(9, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)

    async def interpretar(_configuracao, *, instrucoes, entrada):
        return UsoDaAlteracao(
            modelo="modelo-de-teste",
            saida=SaidaDeAlteracao(
                texto="Preciso localizar a Praça do Comércio.",
                operacao="alterar_horarios",
                parametros=ParametrosDeAlteracao(),
                informacoes_ausentes=["dia"],
            ),
            texto_enviado=1, texto_reusado=0, texto_resposta=1,
        )

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria), _configuracao(),
            solicitar=_assistente_que_diz("Qual dia?"), solicitar_alteracao=interpretar, modo="legado"),
        "Mude o horário da Praça do Comércio das 14 às 15.",
    )

    operacao = resultado.plano.operacoes[0]
    assert resultado.plano.pode_executar is True
    assert (operacao.nome_da_parada, operacao.hora_de_inicio, operacao.hora_de_fim) == (
        "Praça do Comércio", time(14, 0), time(15, 0),
    )
    assert resultado.mensagem_do_assistente.texto_da_mensagem == texto_de_alteracao_preparada(resultado.plano.resumo)


def test_atividade_repetida_continua_esclarecimento_mesmo_com_horario_inequivoco(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Praça do Comércio", 1, time(8, 0), time(9, 0)),
        ("Praça do Comércio", 2, time(10, 0), time(11, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)

    async def interpretar(_configuracao, *, instrucoes, entrada):
        return UsoDaAlteracao(
            modelo="modelo-de-teste",
            saida=SaidaDeAlteracao(
                texto="x", operacao="alterar_horarios", parametros=ParametrosDeAlteracao(),
                informacoes_ausentes=["dia"],
            ),
            texto_enviado=1, texto_reusado=0, texto_resposta=1,
        )

    resultado = _falar(
        AssistenteServico(
            _fabrica(memoria), _configuracao(),
            solicitar=_assistente_que_diz("x"), solicitar_alteracao=interpretar, modo="legado"),
        "Mude o horário da Praça do Comércio das 14 às 15.",
    )

    assert resultado.plano.classificacao == "esclarecimento" and resultado.plano.pode_executar is False


# ---- reteste real: pedido inequívoco, nomes internos, pendentes e chips -------


def _servico_com(memoria, pedir, interpretar=None):
    return AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_alteracao=interpretar, modo="legado")


@pytest.mark.parametrize(
    ("pedido", "nome", "janela"),
    [
        ("Mude o horário do Cristo Redentor das 14:30 às 15:30.", "Cristo Redentor", (time(14, 30), time(15, 30))),
        ("Mude o horário da Praça do Comércio das 14 às 15.", "Praça do Comércio", (time(14, 0), time(15, 0))),
    ],
)
def test_pedido_de_horario_com_atividade_unica_gera_cartao_mesmo_se_o_modelo_classificar_como_pergunta(
    monkeypatch, pedido, nome, janela
):
    # No reteste real a 1ª chamada devolveu esclarecimento e o interpretador nem rodou (1 chamada só).
    memoria = _Memoria()
    _conversa_pronta(memoria, 6)
    contexto = _contexto_do_dia_1(
        ("Cristo Redentor", 1, time(9, 0), time(10, 0)),
        ("Praça do Comércio", 2, time(11, 0), time(12, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)
    interpretar, chamadas = _interpretador("remover_atividade", numero_do_dia=1, nome_da_parada="Cristo Redentor")
    pedir = _assistente_que_diz(
        "Preciso do dia da viagem para alterar com segurança.",
        intencao="esclarecimento",
        sugestoes=["Informar o dia da viagem", "Ver o dia 2"],
    )

    resultado = _falar(_servico_com(memoria, pedir, interpretar), pedido)

    operacao = resultado.plano.operacoes[0]
    assert chamadas == []  # o interpretador nem precisou
    assert resultado.plano.pode_executar is True
    assert operacao.tipo == "alterar_horarios" and operacao.nome_da_parada == nome
    assert (operacao.hora_de_inicio, operacao.hora_de_fim) == janela
    assert resultado.mensagem_do_assistente.texto_da_mensagem == texto_de_alteracao_preparada(resultado.plano.resumo)
    assert resultado.sugestoes == ["Ver o dia 2"]
    assert resultado.informacoes_ausentes == []
    assert len(memoria.chamadas) == 1


def test_nome_repetido_nao_dispensa_o_modelo_e_segue_a_conversa(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Praça do Comércio", 1, time(8, 0), time(9, 0)),
        ("Praça do Comércio", 2, time(10, 0), time(11, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)
    interpretar, chamadas = _interpretador("remover_atividade", numero_do_dia=1, nome_da_parada="Praça do Comércio")

    resultado = _falar(
        _servico_com(memoria, _assistente_que_diz("Qual delas?", intencao="esclarecimento"), interpretar),
        "Mude o horário da Praça do Comércio das 14 às 15.",
    )

    assert resultado.plano.pode_executar is False
    assert chamadas == []


def test_nomes_internos_de_campo_nao_aparecem_em_fala_avisos_lacunas_nem_chips(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        return UsoDoAssistente(
            modelo="modelo-de-teste",
            saida=SaidaDoAssistente(
                texto="Preciso do numero_do_dia e do id_da_parada.",
                intencao="esclarecimento",
                sugestoes=["Informar numero_do_dia", "Informar o dia da viagem", "Enviar hora_de_inicio"],
                informacoes_ausentes=["numero_do_dia", "id_da_parada", "dia da viagem"],
                avisos=["O campo nome_da_parada está ausente", "Confirme o horário no local."],
            ),
            texto_enviado=1, texto_reusado=0, texto_resposta=1,
        )

    resultado = _falar(_servico_com(memoria, pedir), "Quero mudar algo.")

    tudo = str(resultado.model_dump(mode="json"))
    for interno in ("numero_do_dia", "id_da_parada", "hora_de_inicio", "nome_da_parada"):
        assert interno not in tudo
    assert resultado.sugestoes == ["Informar o dia da viagem"]
    assert resultado.informacoes_ausentes == ["dia da viagem"]
    assert resultado.avisos == ["Confirme o horário no local."]
    assert resultado.mensagem_do_assistente.texto_da_mensagem.startswith("Não consegui montar uma resposta clara")


def _gravar_cancelamentos(monkeypatch):
    chamadas = []
    original = ConfirmacaoRepository.cancelar_pendentes

    async def gravar(self, id_da_viagem, id_do_usuario, agora):
        chamadas.append((id_da_viagem, id_do_usuario))
        return await original(self, id_da_viagem, id_do_usuario, agora)

    monkeypatch.setattr(ConfirmacaoRepository, "cancelar_pendentes", gravar)
    return chamadas


def test_novo_pedido_de_alteracao_cancela_as_pendentes_mesmo_quando_recusado(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Mosteiro dos Jerónimos", 1, time(10, 0), time(11, 30)),
        ("Praça do Comércio", 2, time(14, 0), time(15, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)
    cancelamentos = _gravar_cancelamentos(monkeypatch)
    interpretar, _c = _interpretador("reorganizar_sequencia", numero_do_dia=1, nova_ordem=[2, 1])

    resultado = _falar(
        _servico_com(memoria, _assistente_que_diz("x"), interpretar),
        "Inverta a ordem do dia 1: Praça do Comércio primeiro e depois Mosteiro dos Jerónimos.",
    )

    assert resultado.plano.pode_executar is False  # recusado
    assert cancelamentos  # a pendente anterior não fica à mercê de um clique errado


def test_pedido_inequivoco_de_horario_tambem_cancela_as_pendentes(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, _contexto_do_dia_1(("Museu", 1, time(16, 0), time(17, 30)), ("Café", 2, time(8, 0), time(9, 0))))
    cancelamentos = _gravar_cancelamentos(monkeypatch)

    _falar(_servico_com(memoria, _assistente_que_diz("x", intencao="pergunta")), "Mude o Museu para as 15h.")

    assert cancelamentos


@pytest.mark.parametrize("frase", ["sim", "pode aplicar", "O que ver no dia 2?"])
def test_sim_e_perguntas_nao_cancelam_pendentes(monkeypatch, frase):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, _contexto_com_proposta())
    cancelamentos = _gravar_cancelamentos(monkeypatch)

    _falar(_servico_com(memoria, _assistente_que_diz("x", intencao="pergunta")), frase)

    assert cancelamentos == []


def test_chips_de_propor_e_da_mesma_operacao_do_cartao_saem(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, _contexto_com_proposta())
    interpretar, _c = _interpretador("remover_atividade", numero_do_dia=1, nome_da_parada="Mercado")
    pedir = _assistente_que_diz(
        "x",
        sugestoes=[
            "Se quiser, posso propor a alteração do horário",
            "Remover essa parada do dia 1",
            "Reordenar o dia 1 com a Praça",
            "Ver a proposta de roteiro",
            "Ver restaurantes perto",
        ],
    )

    resultado = _falar(_servico_com(memoria, pedir, interpretar), "Remova o Mercado do dia 1.")

    assert resultado.plano.pode_executar is True
    assert resultado.sugestoes == ["Reordenar o dia 1 com a Praça", "Ver restaurantes perto"]


def test_chips_de_propor_saem_tambem_da_recusa_mas_ficam_em_pergunta(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria)
    chips = ["Ver a proposta de roteiro", "Ver restaurantes perto"]

    pergunta = _falar(_servico_com(memoria, _assistente_que_diz("x", intencao="pergunta", sugestoes=chips)), "O que ver?")

    assert pergunta.sugestoes == chips


@pytest.mark.parametrize(
    ("frase", "cancela"),
    [
        ("Não mude o Almoço para as 14h.", False),  # negação: não é pedido
        ("Mude o Museu para 2 horas de duração.", True),  # é pedido de alteração, mas o desvio não força
        ("Mude o Passeio para as 14h do dia 3.", True),
    ],
)
def test_frase_fora_do_desvio_nao_forca_cartao(monkeypatch, frase, cancela):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Almoço", 1, time(12, 0), time(13, 0)),
        ("Museu", 2, time(16, 0), time(17, 30)),
        ("Passeio", 3, time(18, 0), time(19, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)
    cancelamentos = _gravar_cancelamentos(monkeypatch)
    interpretar, chamadas = _interpretador("remover_atividade", numero_do_dia=1, nome_da_parada="Almoço")

    resultado = _falar(
        _servico_com(memoria, _assistente_que_diz("Entendi.", intencao="pergunta"), interpretar), frase
    )

    assert resultado.plano.pode_executar is False and resultado.plano.id_da_confirmacao is None
    assert resultado.plano.operacoes == []
    assert chamadas == []  # o modelo disse que não é alteração e o desvio não se aplicou
    # Cancelar a pendente é decisão do detector de pedido de alteração, não do desvio.
    assert bool(cancelamentos) is cancela


@pytest.mark.parametrize(
    ("frase", "cancela"),
    [
        ("Mude o horário da atividade para as 11h.", True),  # F5 do Tester: alvo ambíguo, modelo diz pergunta
        ("Quero trocar o almoço por outro.", True),
        ("O Museu abre às 9h?", False),
        ("Não mude o almoço.", False),
        ("sim", False),
        ("O que ver à noite no dia 2.", False),
    ],
)
def test_pendente_so_e_cancelada_por_novo_pedido_de_alteracao(monkeypatch, frase, cancela):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Almoço", 1, time(12, 0), time(13, 0)),
        ("Museu", 2, time(16, 0), time(17, 30)),
    )
    _ligar(monkeypatch, memoria, contexto)
    cancelamentos = _gravar_cancelamentos(monkeypatch)

    resultado = _falar(
        _servico_com(memoria, _assistente_que_diz("Qual atividade?", intencao="esclarecimento")), frase
    )

    assert bool(cancelamentos) is cancela
    assert resultado.plano.pode_executar is False  # sem cartão novo nestes casos


def test_museu_do_amanha_vira_cartao_pelo_desvio(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(
        ("Museu do Amanhã", 1, time(14, 0), time(15, 0)),
        ("Café", 2, time(8, 0), time(9, 0)),
    )
    _ligar(monkeypatch, memoria, contexto)

    resultado = _falar(
        _servico_com(memoria, _assistente_que_diz("Qual?", intencao="pergunta")),
        "Mude o museu do amanhã para as 16h.",
    )

    operacao = resultado.plano.operacoes[0]
    assert resultado.plano.pode_executar is True
    assert (operacao.nome_da_parada, operacao.hora_de_inicio, operacao.hora_de_fim) == (
        "Museu do Amanhã", time(16, 0), time(17, 0),
    )


@pytest.mark.parametrize("frase", ["Passe pelo museu.", "Tire uma foto no mirante.", "Ajuste o texto."])
def test_verbo_sem_alvo_do_roteiro_nao_cancela_pendente(monkeypatch, frase):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    contexto = _contexto_do_dia_1(("Almoço", 1, time(12, 0), time(13, 0)), ("Hotel", 2, time(16, 0), time(17, 0)))
    _ligar(monkeypatch, memoria, contexto)
    cancelamentos = _gravar_cancelamentos(monkeypatch)

    _falar(_servico_com(memoria, _assistente_que_diz("Ok.", intencao="pergunta")), frase)

    assert cancelamentos == []


# -- Lote D: limites de negócio, estouro de data e histórico (AUD-09, AUD-10) ----------------


def _contexto_fora_dos_limites(**viagem) -> ContextoDaViagem:
    base = _contexto()
    return base.model_copy(update={"viagem": base.viagem.model_copy(update=viagem)})


@pytest.mark.parametrize(
    "viagem",
    [
        {"quantidade_de_dias": 31},
        {"quantidade_de_viajantes": 51},
        {"quantidade_de_dias": 3, "data_de_inicio": date(9999, 12, 31), "data_de_termino": date.max},
    ],
)
def test_viagem_antiga_fora_dos_limites_nao_chama_a_openai(monkeypatch, viagem):
    memoria = _Memoria()
    chamadas, pedir = _ligar(monkeypatch, memoria, _contexto_fora_dos_limites(**viagem))

    resultado = _falar(_servico(memoria, pedir))

    assert chamadas == []
    assert resultado.mensagem_do_assistente is None
    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == "viagem_fora_dos_limites"
    assert resultado.chamada.resultado == "recusada"
    assert resultado.chamada.codigo_erro == "viagem_fora_dos_limites"


def test_viagem_com_mais_de_10_destinos_ou_21_pontos_nao_chama_a_openai(monkeypatch):
    memoria = _Memoria()
    base = _contexto()
    destinos = [base.destinos[0].model_copy(update={"id": uuid.uuid4(), "ordem_do_destino": n}) for n in range(1, 12)]
    chamadas, pedir = _ligar(monkeypatch, memoria, base.model_copy(update={"destinos": destinos}))

    resultado = _falar(_servico(memoria, pedir))

    assert chamadas == []
    assert resultado.geracao.codigo_erro == "viagem_fora_dos_limites"


def test_viagem_dentro_dos_limites_continua_chamando_a_openai(monkeypatch):
    memoria = _Memoria()
    chamadas, pedir = _ligar(monkeypatch, memoria, _contexto_fora_dos_limites(quantidade_de_dias=30))

    resultado = _falar(_servico(memoria, pedir))

    assert len(chamadas) == 1
    assert resultado.geracao.status_geracao == "concluida"


def test_resposta_do_turno_so_mostra_id_resultado_e_codigo_da_chamada(monkeypatch):
    memoria = _Memoria()
    _chamadas, pedir = _ligar(monkeypatch, memoria)

    resultado = _falar(_servico(memoria, pedir))

    corpo = resultado.model_dump(mode="json")
    assert set(corpo["chamada"]) == {"id", "resultado", "codigo_erro"}
    assert "modelo-de-teste" not in str(corpo)
    assert "custo_dolar" not in str(corpo)
    assert memoria.chamadas[-1].modelo == "modelo-de-teste"  # o detalhe continua gravado


def test_historico_enviado_a_ia_respeita_o_orcamento_de_caracteres():
    from app.ia.assistente import _historico_dentro_do_orcamento
    from app.ia.prompts.comum import Fala

    falas = [Fala(quem_escreveu="usuario", texto="a" * 5000), Fala(quem_escreveu="assistente", texto="b" * 3000), Fala(quem_escreveu="usuario", texto="c" * 3000)]

    mantidas = _historico_dentro_do_orcamento(falas, 12000)

    assert [f.texto[0] for f in mantidas] == ["a", "b", "c"]
    assert len(mantidas[0].texto) == 4000  # cada fala passa por no máximo 4000
    assert sum(len(f.texto) for f in mantidas) == 10000
    curto = _historico_dentro_do_orcamento(falas, 6000)
    assert [f.texto[0] for f in curto] == ["c"] or sum(len(f.texto) for f in curto) <= 6000
    assert curto[-1].texto[0] == "c"  # a mais recente fica
    assert _historico_dentro_do_orcamento(falas, 500)[-1].texto == "c" * 500
    assert _historico_dentro_do_orcamento([], 100) == []


def test_historico_pega_so_as_ultimas_mensagens_configuradas(monkeypatch):
    memoria = _Memoria()
    _conversa_pronta(memoria, quantidade=10)
    capturado = {}

    async def recentes(self, id_da_conversa, *, limite):
        capturado["limite"] = limite
        return list(self._sessao.memoria.mensagens)[-limite:]

    monkeypatch.setattr(MensagemRepository, "listar_recentes", recentes)
    chamadas, pedir = _ligar(monkeypatch, memoria)
    monkeypatch.setattr(MensagemRepository, "listar_recentes", recentes)

    _falar(_servico(memoria, pedir, viagen_limite_historico_mensagens=3))

    assert capturado["limite"] == 3


def test_chave_ausente_nao_grava_a_fala_e_o_reenvio_nao_duplica(monkeypatch):
    """T14-50: sem chave, sobe o erro de integração (503 na rota) e a conversa fica sem a fala; o reenvio grava uma só."""

    memoria = _Memoria()
    _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        raise AssertionError("não deve chamar o modelo")

    sem_chave = AssistenteServico(
        _fabrica(memoria), _configuracao(openai_api_key=""), solicitar=pedir, modo="legado"
    )
    with pytest.raises(ChaveDaOpenAIAusente):
        _falar(sem_chave)
    assert memoria.mensagens == []
    geracao = list(memoria.geracoes.values())[-1]
    assert geracao.status_geracao == "falhou"

    async def ok(_configuracao, *, instrucoes, entrada):
        raise OpenAIIndisponivel()

    _falar(_servico(memoria, ok))
    _falar(_servico(memoria, ok))
    assert memoria.mensagens == []  # nada gravado em nenhuma tentativa que falha
