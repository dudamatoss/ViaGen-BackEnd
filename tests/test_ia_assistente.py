"""Turno do assistente com sessão e cliente falsos. Não abre o banco nem a rede."""

import asyncio
import uuid
from datetime import date, datetime, time, timezone
from unittest.mock import AsyncMock

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.usuario import UsuarioSaida
from app.ia.assistente import AVISO_DE_ROTA_NAO_CALCULADA, JANELA_DE_MENSAGENS, AssistenteServico
from app.ia.cliente import (
    LIMITE_DE_SAIDA_DO_ASSISTENTE,
    UsoDaAlteracao,
    UsoDoAssistente,
    esquecer_cliente,
    solicitar_assistente,
)
from app.ia.contexto import (
    ContextoDaViagem,
    DestinoDoContexto,
    DiaDoContexto,
    ParadaDoContexto,
    PropostaDoContexto,
    ViagemDoContexto,
)
from app.ia.erros import (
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
        solicitar=pedir,
    )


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
    assert resultado.chamada.motivo == "extrair_dados"
    assert resultado.chamada.resultado == "concluida"
    assert resultado.chamada.texto_enviado_para_ia == 11
    assert resultado.chamada.texto_reusado == 2
    assert resultado.chamada.texto_resposta == 7
    assert resultado.chamada.custo_dolar is None
    assert isinstance(resultado.chamada.texto_enviado_para_ia, int)
    assert "Visite o centro" not in str(resultado.chamada.texto_resposta)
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
    assert [mensagem.quem_escreveu for mensagem in memoria.mensagens] == ["usuario"]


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
    assert resultado.chamada.texto_enviado_para_ia == 4
    assert memoria.mensagens[-1].quem_escreveu == "usuario"


def test_forma_invalida_nao_grava_fala_do_assistente(monkeypatch):
    memoria = _Memoria()
    _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        raise RespostaEstruturadaInvalida()

    resultado = _falar(_servico(memoria, pedir))

    assert resultado.mensagem_do_assistente is None
    assert resultado.geracao.codigo_erro == "resposta_invalida"
    assert [mensagem.quem_escreveu for mensagem in memoria.mensagens] == ["usuario"]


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
    assert esquema["properties"]["texto"]["maxLength"] == 4000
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
            solicitar_alteracao=interpretar,
        ),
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
    assert "não foi executada" in resultado.mensagem_do_assistente.texto_da_mensagem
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
            solicitar_alteracao=interpretar,
        )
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
            solicitar_alteracao=interpretar,
        ),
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
            solicitar_alteracao=interpretar,
        ),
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
            consultar=consultar,
        ).conversar(_CONTA, _VIAGEM, "Quero restaurantes em Salvador.")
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
                consulta=ConsultaGeografica(operacao="propor_ordem", numero_do_dia=1, transporte="caminhada"),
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
            consultar=consultar,
        ),
        pedido,
    )

    assert resultado.plano is not None
    assert resultado.plano.situacao == "validada"
    assert resultado.plano.operacoes[0].tipo == "reorganizar_sequencia"
    assert resultado.plano.operacoes[0].nova_ordem == nova_ordem
    assert resultado.plano.exige_confirmacao is True
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert esperado in texto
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
                solicitar_alteracao=interpretar,
            ),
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
                consulta=ConsultaGeografica(operacao="propor_ordem", numero_do_dia=1, transporte="caminhada"),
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
            consultar=consultar,
        ),
        "Inverta a ordem do dia 1 e otimize a rota.",
    )

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "3 km" not in texto and "20 minutos" not in texto
    assert "1. Mosteiro dos Jerónimos; 2. Torre de Belém" in texto
    assert texto.endswith(AVISO_DE_ROTA_NAO_CALCULADA)
    assert "adicionar_parada:" not in texto and "reorganizar_sequencia:" not in texto
    assert "Confirme para aplicá-la" in texto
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
            solicitar_alteracao=interpretar,
        ),
        "Inverta a ordem do dia 1: Praça do Comércio primeiro e depois Mosteiro dos Jerónimos.",
    )

    assert resultado.plano.classificacao == "esclarecimento"
    assert resultado.plano.id_da_confirmacao is None
    assert resultado.plano.pode_executar is False
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "Horários sugeridos" not in texto
    assert "09:00" not in texto
    assert "Basta informar os novos horários" in texto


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
                consulta=ConsultaGeografica(operacao="propor_ordem", numero_do_dia=1, transporte="caminhada"),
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
            consultar=consultar,
        ),
        "Inverta a ordem do dia 1 e otimize a rota.",
    )

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "propor_ordem" not in texto
    assert "1. Mosteiro dos Jerónimos; 2. Torre de Belém" in texto
    assert texto.endswith(AVISO_DE_ROTA_NAO_CALCULADA)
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

    resultado = _falar(AssistenteServico(_fabrica(memoria), _configuracao(), solicitar=pedir), "O que posso fazer?")

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "reorganizar_sequencia" not in texto and "adicionar_parada" not in texto
    assert texto == "Não consegui montar uma resposta clara para este pedido. Reformule o que deseja alterar."
