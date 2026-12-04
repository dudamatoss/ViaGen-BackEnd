"""Geração de roteiro com sessão e cliente falsos. Não abre o banco nem a rede."""

import asyncio
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx2
import psycopg
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError, APITimeoutError, RateLimitError
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, OperationalError

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.ia.cliente import (
    LIMITE_DE_SAIDA_DA_GERACAO,
    UsoDaSubstituicao,
    esquecer_cliente,
    solicitar_geracao,
)
from app.servicos.contexto_da_viagem import (
    ContextoDaViagem,
    DestinoDoContexto,
    LugarDoContexto,
    PontoDoContexto,
    ViagemDoContexto,
)
from app.ia.erros import (
    LimiteDaOpenAIExcedido,
    OpenAIIndisponivel,
    PrazoDaOpenAIEsgotado,
    RespostaDaOpenAIIncompleta,
    RespostaDaOpenAIInesperada,
)
from app.ia.orquestrador import GeracaoDeRoteiroServico
from app.ia.prompts.comum import INSTRUCOES_GERAIS
from app.ia.prompts.saida import (
    ParadaCandidata,
    ParadaSubstituta,
    RespostaEstruturadaInvalida,
    SaidaDeGeracao,
    SaidaDeSubstituicao,
)
from app.ia.validacao import (
    CandidatoRejeitado,
    lugar_da_parada,
    permanencia_incoerente,
    validar_candidato,
)
from app.main import criar_aplicacao
from app.modelos.chamada_ia import ChamadaIA
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.geracao import Geracao
from app.modelos.parada import Parada
from app.modelos.proposta import Proposta
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.geracao import GeracaoRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.viagem import ViagemRepository
from app.rotas.assistente import obter_geracao_de_roteiro
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.tokens import criar_token_de_acesso
from unittest.mock import AsyncMock

from app.esquemas.usuario import UsuarioSaida

_CONTA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_OUTRA = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_VIAGEM = uuid.UUID("11111111-2222-3333-4444-555555555555")
_LUGAR = uuid.UUID("99999999-8888-7777-6666-555555555555")
_ESTRANHO = uuid.UUID("12121212-3434-5656-7878-909090909090")
_INICIO = date(2026, 12, 1)
_SEGREDO = "d" * 32
_INSTANTE = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)


class _Memoria:
    def __init__(self, falhar_no: int | None = None, erro: Exception | None = None) -> None:
        self.geracoes: dict[uuid.UUID, Geracao] = {}
        self.propostas: dict[uuid.UUID, Proposta] = {}
        self.dias: list[DiaRoteiro] = []
        self.paradas: list[Parada] = []
        self.chamadas: list[ChamadaIA] = []
        self.commits = 0
        self.rollbacks = 0
        self.falhar_no = falhar_no
        self.erro = erro
        self.posse = True
        vigente = Proposta(
            id=uuid.uuid4(),
            id_da_viagem=_VIAGEM,
            numero_da_proposta=1,
            status_exibicao="aprovado",
            atual=True,
            data_inicio=_INICIO,
            quantidade_de_dias=1,
            data_criacao=_INSTANTE,
        )
        self.vigente = vigente
        self.propostas[vigente.id] = vigente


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
        # Consultas de lugar/destino: a memória não guarda nenhum.
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    def in_transaction(self) -> bool:
        return False  # T14-06: o modo sem transação não tem o que confirmar aqui

    async def get(self, classe, identificador):
        # Só a parada é lida por id (segunda tentativa de locais).
        if classe is Parada:
            return next((p for p in self.memoria.paradas if p.id == identificador), None)
        return None

    async def flush(self) -> None:
        for item in self.novos:
            if getattr(item, "id", None) is None:
                item.id = uuid.uuid4()

    async def commit(self) -> None:
        self.memoria.commits += 1
        if self.memoria.falhar_no == self.memoria.commits:
            raise self.memoria.erro or IntegrityError("insert", {}, Exception("falha"))
        for item in self.novos:
            if isinstance(item, Geracao):
                self.memoria.geracoes[item.id] = item
            elif isinstance(item, Proposta):
                self.memoria.propostas[item.id] = item
            elif isinstance(item, DiaRoteiro):
                self.memoria.dias.append(item)
            elif isinstance(item, Parada):
                self.memoria.paradas.append(item)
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


def _lugar() -> LugarDoContexto:
    return LugarDoContexto(
        id=_LUGAR,
        nome_do_lugar="Mercado Modelo",
        endereco_completo=None,
        cidade="Salvador",
        pais="Brasil",
        sigla_do_pais="BR",
        latitude=None,
        longitude=None,
    )


def _contexto(*destinos: str) -> ContextoDaViagem:
    nomes = destinos or ("Salvador",)
    return ContextoDaViagem(
        preferencias=None,
        viagem=ViagemDoContexto(
            id=_VIAGEM,
            local_de_partida="Salvador",
            lugar_de_partida=None,
            quantidade_de_dias=1,
            quantidade_de_viajantes=2,
            data_de_inicio=_INICIO,
            data_de_termino=_INICIO,
            faixa_de_orcamento="nao_definido",
            moeda="BRL",
            atracoes="mercado",
            observacoes=None,
            resumo_do_roteiro=None,
        ),
        destinos=[
            DestinoDoContexto(
                id=uuid.uuid4(),
                ordem_do_destino=ordem,
                nome_destino=nome,
                lugar=_lugar() if nome == "Salvador" else None,
            )
            for ordem, nome in enumerate(nomes, start=1)
        ],
        proposta=None,
        ausencias=[],
    )


_ESTIMATIVA = "Estimativa de planejamento. Horário de planejamento, sem funcionamento confirmado."


def _parada(**trocas) -> dict[str, object]:
    parada = {
        "ordem_no_dia": 1,
        "nome_da_parada": "Mercado Modelo",
        "cidade": "Salvador",
        "pais": "Brasil",
        "hora_de_inicio": "09:00:00",
        "hora_de_fim": "11:00:00",
        "comentario": _ESTIMATIVA,
        "deslocamento": None,
        # Tarefa 9: tipo e atividade principal são obrigatórios na geração.
        "tipo_da_parada": "atracao",
        "atividade_principal": "Passear pelo mercado e conhecer o artesanato local",
        "descricao": "Mercado junto à Baía de Todos os Santos, com lojas de artesanato.",
        "destaques": ["Artesanato", "Vista da baía"],
        "dicas": ["Vá com tempo para caminhar."],
    }
    parada.update(trocas)
    return parada


def _segunda(**trocas) -> dict[str, object]:
    parada = _parada(
        ordem_no_dia=2,
        nome_da_parada="Elevador Lacerda",
        hora_de_inicio="14:00:00",
        hora_de_fim="16:00:00",
    )
    parada.update(trocas)
    return parada


def _saida(
    paradas: list[dict[str, object]] | None = None,
    **candidato,
) -> SaidaDeGeracao:
    corpo = {
        "quantidade_de_dias": 1,
        "quantidade_de_viajantes": 2,
        "data_de_inicio": "2026-12-01",
        "data_de_termino": "2026-12-01",
        "moeda": "BRL",
        "faixa_de_orcamento": "nao_definido",
        "dias": [
            {
                "numero_do_dia": 1,
                "data_dia": "2026-12-01",
                "titulo_do_dia": "Centro",
                "paradas": paradas if paradas is not None else [_parada(), _segunda()],
            }
        ],
        "avisos": [],
    }
    corpo.update(candidato)
    return SaidaDeGeracao.model_validate(
        {
            "texto": "Resumo para validação.",
            "candidato": corpo,
            "informacoes_ausentes": [],
            "avisos": ["Confirme o horário no local."],
        }
    )


def _uso(saida: SaidaDeGeracao | None = None):
    from app.ia.cliente import UsoDaGeracao

    return UsoDaGeracao(
        modelo="modelo-de-teste",
        saida=saida or _saida(),
        texto_enviado=11,
        texto_reusado=2,
        texto_resposta=7,
    )


def _ligar(monkeypatch, memoria: _Memoria, contexto: ContextoDaViagem | None = None):
    pedidos: list[tuple[uuid.UUID, uuid.UUID]] = []
    chamadas: list[dict[str, object]] = []
    recorte = _contexto() if contexto is None else contexto

    async def montar(_self, id_do_solicitante, id_da_viagem):
        pedidos.append((id_do_solicitante, id_da_viagem))
        if id_do_solicitante != _CONTA:
            raise RecursoNaoEncontrado()
        return recorte

    async def buscar(self, identificador, id_da_viagem):
        geracao = self._sessao.memoria.geracoes.get(identificador)
        if geracao is None or geracao.id_da_viagem != id_da_viagem:
            return None
        return geracao

    async def listar(self, id_da_viagem, *, limite, deslocamento):
        itens = [
            proposta
            for proposta in self._sessao.memoria.propostas.values()
            if proposta.id_da_viagem == id_da_viagem
        ]
        itens.sort(key=lambda proposta: (proposta.numero_da_proposta, str(proposta.id)))
        return itens[deslocamento : deslocamento + limite]

    async def pertence(self, identificador, _id_do_usuario):
        return self._sessao.memoria.posse and identificador == _VIAGEM

    async def pedir(_configuracao, *, instrucoes, entrada):
        chamadas.append({"instrucoes": instrucoes, "entrada": entrada})
        return _uso()

    async def bloquear(self, identificador):
        if identificador != _VIAGEM:
            return None
        return identificador

    async def em_curso(self, id_da_viagem, *, desde, agora):
        from app.repositorios.geracao import aplicar_planejamento_em_curso

        linhas = [
            geracao
            for geracao in self._sessao.memoria.geracoes.values()
            if geracao.id_da_viagem == id_da_viagem
        ]
        return aplicar_planejamento_em_curso(linhas, desde=desde, agora=agora)

    async def sem_resultado(*_args, **_kwargs):
        return []

    async def bloquear_proposta_(self, identificador):  # T14-71/T14-74: o lock da proposta (FOR UPDATE) não existe no fake
        return self._sessao.memoria.propostas.get(identificador)

    async def dias_do_rascunho(self, id_da_proposta, *, limite, deslocamento):
        return [d for d in self._sessao.memoria.dias if d.id_proposta == id_da_proposta][deslocamento : deslocamento + limite]

    async def paradas_dos_dias(self, ids):
        return [p for p in self._sessao.memoria.paradas if p.id_do_dia in ids]

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", sem_resultado)
    monkeypatch.setattr(PropostaRepository, "bloquear", bloquear_proposta_)
    monkeypatch.setattr(DiaRoteiroRepository, "listar", dias_do_rascunho)
    monkeypatch.setattr(ParadaRepository, "listar_dos_dias", paradas_dos_dias)
    monkeypatch.setattr("app.ia.orquestrador.ContextoServico.montar", montar)
    monkeypatch.setattr(ViagemRepository, "bloquear", bloquear)
    monkeypatch.setattr(GeracaoRepository, "planejamento_em_curso", em_curso)
    monkeypatch.setattr(GeracaoRepository, "buscar_da_viagem", buscar)
    monkeypatch.setattr(PropostaRepository, "listar", listar)
    monkeypatch.setattr(ViagemRepository, "pertence_ao_usuario", pertence)
    return pedidos, chamadas, pedir


def _sem_substitutas():
    """Segunda tentativa simulada: nenhuma sugestão aproveitável. Nunca chama a OpenAI de verdade."""

    chamadas: list[object] = []

    async def substituir(_configuracao, *, instrucoes, entrada):
        chamadas.append((instrucoes, entrada))
        return UsoDaSubstituicao(
            modelo="modelo-de-teste",
            saida=SaidaDeSubstituicao(substitutas=[]),
            texto_enviado=5,
            texto_reusado=0,
            texto_resposta=2,
        )

    substituir.chamadas = chamadas
    return substituir


def _servico(memoria: _Memoria, pedir, substituir=None) -> GeracaoDeRoteiroServico:
    return GeracaoDeRoteiroServico(
        _fabrica(memoria),
        _configuracao(),
        solicitar=pedir,
        solicitar_substituicao=substituir or _sem_substitutas(),
    )


def _gerar(servico: GeracaoDeRoteiroServico):
    return asyncio.run(servico.gerar(_CONTA, _VIAGEM))


def test_viagem_propria_grava_rascunho_e_preserva_a_vigente(monkeypatch):
    memoria = _Memoria()
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria)

    resultado = _gerar(_servico(memoria, pedir))

    assert _pedidos == [(_CONTA, _VIAGEM)]
    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == "locais_nao_confirmados"
    assert resultado.proposta is not None
    assert resultado.proposta.status_exibicao == "rascunho"
    assert resultado.proposta.atual is False
    assert resultado.proposta.numero_da_proposta == 2
    assert resultado.proposta.id == resultado.geracao.id_proposta_gerada
    assert memoria.vigente.atual is True
    assert memoria.vigente.status_exibicao == "aprovado"
    assert len(memoria.propostas) == 2
    assert resultado.dias[0].data_dia == _INICIO
    parada = resultado.dias[0].paradas[0]
    # A1: nome igual ao do lugar do destino não liga mais: só a identificação por tipo (aqui sem Google) liga.
    assert parada.id_lugar is None
    assert parada.id_lugar != _ESTRANHO
    assert parada.horario_visita == "ainda_nao_verificado"
    assert resultado.texto == "Resumo para validação."
    # Tarefa 9: o Google não confirmou nenhuma das duas (sem chave nos testes) e a ligação por nome ao lugar
    # do destino não existe mais (A1): as duas ficam sem lugar e o aviso diz isso.
    # R1: o aviso do sistema vem antes do aviso do modelo.
    assert "Este roteiro está INCOMPLETO: 2 local(is)" in resultado.avisos[0]
    assert resultado.avisos[-1] == "Confirme o horário no local."
    chamada = resultado.chamada
    assert chamada is not None
    assert set(chamada.model_dump()) == {"id", "resultado", "codigo_erro"}
    gravada = memoria.chamadas[0]
    # A segunda tentativa simulada fica registrada como a chamada 2, motivo corrigir_roteiro.
    assert [(c.ordem_da_chamada, c.motivo) for c in memoria.chamadas] == [
        (1, "gerar_roteiro"),
        (2, "corrigir_roteiro"),
    ]
    assert gravada.motivo == "gerar_roteiro"
    assert gravada.modelo == "modelo-de-teste"
    assert chamada.resultado == "concluida"
    assert gravada.texto_enviado_para_ia == 11
    assert gravada.texto_reusado == 2
    assert gravada.texto_resposta == 7
    assert gravada.custo_dolar is None
    assert chamada.codigo_erro is None
    assert "Resumo para validação." not in (
        str(gravada.texto_enviado_para_ia),
        str(gravada.texto_resposta),
        gravada.modelo,
    )
    # abrir a tentativa, gravar o rascunho (T14-06 entrega 2: confirmado antes do Google), confirmar a última ligação
    # antes de travar a proposta (B1), fechar a geração e registrar a chamada da segunda tentativa de locais.
    assert memoria.commits == 5
    assert "Salvador" in chamadas[0]["entrada"][0]["content"]
    assert "Salvador" not in chamadas[0]["instrucoes"]
    assert chamadas[0]["instrucoes"].startswith(INSTRUCOES_GERAIS)


def test_viagem_de_outro_usuario_nao_chama_modelo(monkeypatch):
    memoria = _Memoria()
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria)
    servico = _servico(memoria, pedir)

    with pytest.raises(RecursoNaoEncontrado):
        asyncio.run(servico.gerar(_OUTRA, _VIAGEM))

    assert chamadas == []
    assert memoria.geracoes == {}
    assert memoria.commits == 0
    assert memoria.vigente.atual is True


def test_contexto_sem_destino_nao_chama_modelo(monkeypatch):
    memoria = _Memoria()
    recorte = _contexto().model_copy(update={"destinos": []})
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria, recorte)

    resultado = _gerar(_servico(memoria, pedir))

    assert chamadas == []
    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == "contexto_insuficiente"
    assert resultado.chamada is None
    assert resultado.proposta is None
    assert len(memoria.propostas) == 1


def _recusar(monkeypatch, saida: SaidaDeGeracao, codigo: str) -> _Memoria:
    memoria = _Memoria()
    _pedidos, _chamadas, _pedir = _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        return _uso(saida)

    resultado = _gerar(_servico(memoria, pedir))
    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == codigo
    assert resultado.proposta is None
    assert resultado.chamada is not None
    assert resultado.chamada.resultado == "recusada"
    assert memoria.chamadas[-1].texto_enviado_para_ia == 11
    assert len(memoria.propostas) == 1
    assert memoria.vigente.atual is True
    assert memoria.dias == []
    assert memoria.paradas == []
    return memoria


def _saida_raiz(**raiz) -> SaidaDeGeracao:
    saida = _saida()
    return saida.model_copy(update=raiz)


def test_ausencia_declarada_acompanha_o_rascunho_completo(monkeypatch):
    memoria = _Memoria()
    _pedidos, _chamadas, _pedir = _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        return _uso(_saida_raiz(informacoes_ausentes=["Faltou informar as datas preferidas para as refeições."]))

    resultado = _gerar(_servico(memoria, pedir))
    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.proposta is not None
    # frase completa e útil ao viajante passa pelo filtro dos avisos do modelo
    assert "Faltou informar as datas preferidas para as refeições." in resultado.avisos


def test_dia_sem_parada_bloqueia(monkeypatch):
    _recusar(monkeypatch, _saida(paradas=[]), "resposta_incompleta")


def test_data_fora_da_viagem_bloqueia(monkeypatch):
    saida = _saida()
    dia = saida.candidato.dias[0].model_copy(update={"data_dia": date(2026, 12, 2)})
    candidato = saida.candidato.model_copy(update={"dias": [dia]})
    _recusar(
        monkeypatch,
        saida.model_copy(update={"candidato": candidato}),
        "datas_divergentes",
    )


def test_horarios_sobrepostos_estruturais_bloqueiam(monkeypatch):
    # Saneamento (correção destino_extra): uma sobreposição pontual retira só a parada; sobreposição em
    # várias paradas (mais de 1/3 e mais de 1) é estrutural e continua bloqueando.
    saida = _saida(
        paradas=[
            _parada(),
            _parada(ordem_no_dia=2, hora_de_inicio="10:00:00", hora_de_fim="12:00:00"),
            _parada(ordem_no_dia=3, hora_de_inicio="10:30:00", hora_de_fim="11:30:00"),
            _parada(ordem_no_dia=4, hora_de_inicio="14:00:00", hora_de_fim="16:00:00"),
        ]
    )
    _recusar(monkeypatch, saida, "horarios_sobrepostos")


def test_moeda_divergente_bloqueia(monkeypatch):
    saida = _saida()
    candidato = saida.candidato.model_copy(update={"moeda": "USD"})
    _recusar(monkeypatch, saida.model_copy(update={"candidato": candidato}), "moeda_divergente")


def test_forma_invalida_nao_grava_proposta(monkeypatch):
    memoria = _Memoria()
    _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        raise RespostaEstruturadaInvalida()

    resultado = _gerar(_servico(memoria, pedir))

    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == "resposta_invalida"
    assert resultado.proposta is None
    assert resultado.chamada is not None
    assert resultado.chamada.resultado == "recusada"
    assert memoria.vigente.atual is True


@pytest.mark.parametrize(
    ("erro", "codigo"),
    [
        (OpenAIIndisponivel(), "provedor_indisponivel"),
        (PrazoDaOpenAIEsgotado(), "prazo_esgotado"),
        (LimiteDaOpenAIExcedido(), "limite_excedido"),
    ],
)
def test_falha_do_provedor_registra_chamada_sem_proposta(monkeypatch, erro, codigo):
    memoria = _Memoria()
    _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        raise erro

    resultado = _gerar(_servico(memoria, pedir))

    assert resultado.geracao.status_geracao == "falhou"
    assert resultado.geracao.codigo_erro == codigo
    assert resultado.proposta is None
    assert resultado.chamada is not None
    assert resultado.chamada.resultado == "falhou"
    assert resultado.chamada.codigo_erro == codigo
    assert "chave-de-teste" not in str(erro)
    assert len(memoria.propostas) == 1
    assert memoria.vigente.atual is True


def test_resposta_incompleta_do_provedor_fica_recusada(monkeypatch):
    memoria = _Memoria()
    _ligar(monkeypatch, memoria)
    falha = RespostaDaOpenAIIncompleta()
    falha.modelo = "modelo-de-teste"
    falha.texto_enviado = 4
    falha.texto_resposta = 1

    async def pedir(_configuracao, *, instrucoes, entrada):
        raise falha

    resultado = _gerar(_servico(memoria, pedir))

    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == "resposta_incompleta"
    assert resultado.chamada is not None
    assert resultado.chamada.resultado == "recusada"
    assert memoria.chamadas[-1].texto_enviado_para_ia == 4
    assert resultado.proposta is None
    assert memoria.vigente.atual is True


@pytest.mark.parametrize("erro", [IntegrityError("insert", {}, Exception("falha")), OperationalError("insert", {}, Exception("falha"))])
def test_falha_de_gravacao_desfaz_o_rascunho_e_mantem_a_vigente(monkeypatch, erro):
    memoria = _Memoria(falhar_no=2, erro=erro)
    _pedidos, _chamadas, pedir = _ligar(monkeypatch, memoria)

    resultado = _gerar(_servico(memoria, pedir))

    assert resultado.geracao.status_geracao == "falhou"
    assert resultado.geracao.codigo_erro == "falha_de_gravacao"
    assert resultado.geracao.id_proposta_gerada is None
    assert resultado.proposta is None
    assert resultado.chamada is not None
    assert resultado.chamada.resultado == "concluida"
    assert resultado.chamada.codigo_erro is None
    assert memoria.chamadas[-1].texto_enviado_para_ia == 11
    assert isinstance(memoria.chamadas[-1].texto_enviado_para_ia, int)
    assert memoria.vigente.atual is True
    assert list(memoria.propostas) == [memoria.vigente.id]
    assert memoria.dias == []
    assert memoria.paradas == []
    assert memoria.rollbacks >= 1


def test_falha_do_google_na_associacao_nao_derruba_o_rascunho(monkeypatch):
    from app.mapas.erros import GoogleMapsIndisponivel
    from app.servicos.identificacao_de_parada import IdentificacaoDeParada

    memoria = _Memoria()
    _pedidos, _chamadas, pedir = _ligar(monkeypatch, memoria)

    async def falhar(_self, _id_da_viagem, _paradas, **_opcoes):
        raise GoogleMapsIndisponivel()

    monkeypatch.setattr(IdentificacaoDeParada, "associar", falhar)

    resultado = _gerar(_servico(memoria, pedir))

    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.proposta is not None
    assert len(memoria.propostas) == 2
    assert memoria.dias and memoria.paradas
    assert memoria.rollbacks == 0


@pytest.mark.parametrize(
    "erro",
    [IntegrityError("insert", {}, Exception("falha")), OperationalError("insert", {}, Exception("falha"))],
)
def test_falha_de_banco_na_associacao_nao_e_engolida_e_desfaz_tudo(monkeypatch, erro):
    from app.servicos.identificacao_de_parada import IdentificacaoDeParada

    memoria = _Memoria()
    _pedidos, _chamadas, pedir = _ligar(monkeypatch, memoria)

    async def falhar(_self, _id_da_viagem, _paradas, **_opcoes):
        raise erro

    monkeypatch.setattr(IdentificacaoDeParada, "associar", falhar)

    async def pertence_(self, identificador, _id_da_viagem):
        return identificador in self._sessao.memoria.propostas

    async def excluir_(self, identificador):  # emula a cascata do banco (dias e paradas saem com a proposta)
        m = self._sessao.memoria
        m.propostas.pop(identificador, None)
        ids = {d.id for d in m.dias if d.id_proposta == identificador}
        m.dias[:] = [d for d in m.dias if d.id not in ids]
        m.paradas[:] = [p for p in m.paradas if p.id_do_dia not in ids]

    monkeypatch.setattr(PropostaRepository, "pertence_a_viagem", pertence_)
    monkeypatch.setattr(PropostaRepository, "excluir", excluir_)

    resultado = _gerar(_servico(memoria, pedir))

    assert resultado.geracao.status_geracao == "falhou"
    assert resultado.geracao.codigo_erro == "falha_de_gravacao"
    assert resultado.proposta is None
    # T14-06 entrega 2: o rascunho já estava confirmado quando o banco falhou; o BE o remove (não deixa pela metade).
    assert list(memoria.propostas) == [memoria.vigente.id]
    assert memoria.dias == []
    assert memoria.paradas == []
    assert memoria.rollbacks >= 1


def test_perda_de_posse_na_gravacao_nao_cria_proposta(monkeypatch):
    memoria = _Memoria()
    _ligar(monkeypatch, memoria)

    async def pedir(_configuracao, *, instrucoes, entrada):
        memoria.posse = False
        return _uso()

    with pytest.raises(RecursoNaoEncontrado):
        _gerar(_servico(memoria, pedir))

    geracao = next(iter(memoria.geracoes.values()))
    assert geracao.status_geracao == "falhou"
    assert geracao.codigo_erro == "viagem_indisponivel"
    assert geracao.id_proposta_gerada is None
    assert list(memoria.propostas) == [memoria.vigente.id]
    assert memoria.vigente.atual is True


def test_validacao_aceita_horarios_encostados_e_rejeita_destino_extra():
    contexto = _contexto()
    encostado = _saida(
        paradas=[
            _parada(hora_de_fim="11:00:00"),
            _parada(
                ordem_no_dia=2,
                nome_da_parada="Farol",
                hora_de_inicio="11:00:00",
                hora_de_fim="12:00:00",
            ),
        ]
    )
    validar_candidato(contexto, encostado)
    extra = _saida(paradas=[_parada(cidade="Lisboa", pais="Portugal")])
    with pytest.raises(CandidatoRejeitado) as falha:
        validar_candidato(contexto, extra)
    assert falha.value.codigo == "destino_extra"
    assert "Lisboa" not in str(falha.value)


def test_validacao_exige_cada_destino_e_nao_liga_lugar_ambiguo():
    contexto = _contexto("Salvador", "Recife")
    with pytest.raises(CandidatoRejeitado) as falha:
        validar_candidato(contexto, _saida())
    assert falha.value.codigo == "destino_ausente"
    repetido = _lugar().model_copy(update={"id": _ESTRANHO})
    ambiguo = contexto.model_copy(
        update={
            "destinos": [
                contexto.destinos[0],
                DestinoDoContexto(
                    id=uuid.uuid4(),
                    ordem_do_destino=2,
                    nome_destino="Salvador",
                    lugar=repetido,
                ),
            ]
        }
    )
    assert lugar_da_parada(ambiguo, _saida().candidato.dias[0].paradas[0]) is None
    # A1: o lugar do DESTINO é a cidade e não liga mais parada por nome (nem com tipo, nem sem).
    assert lugar_da_parada(contexto, _saida().candidato.dias[0].paradas[0]) is None
    sem_tipo = _saida([_parada(tipo_da_parada=None), _segunda()]).candidato.dias[0].paradas[0]
    assert lugar_da_parada(contexto, sem_tipo) is None


def test_horario_com_fuso_vira_relogio_sem_fuso():
    parada = ParadaCandidata(
        ordem_no_dia=1,
        nome_da_parada="Mercado Modelo",
        cidade="Salvador",
        pais="Brasil",
        hora_de_inicio="09:00:00-03:00",
        hora_de_fim="11:30:00+00:00",
    )

    assert parada.hora_de_inicio == time(9, 0)
    assert parada.hora_de_fim == time(11, 30)
    assert parada.hora_de_inicio.tzinfo is None
    relido = ParadaCandidata.model_validate(parada.model_dump(mode="json"))
    assert relido.hora_de_inicio == time(9, 0)
    assert relido.hora_de_fim == time(11, 30)
    curto = ParadaCandidata(
        ordem_no_dia=1,
        nome_da_parada="Mercado Modelo",
        cidade="Salvador",
        pais="Brasil",
        hora_de_inicio="09:00",
        hora_de_fim="10:30-03:00",
    )
    assert curto.hora_de_inicio == time(9, 0)
    assert curto.hora_de_fim == time(10, 30)
    from app.ia.prompts.saida import ler_resposta_de_geracao

    lido = ler_resposta_de_geracao(_saida().model_dump_json())
    assert lido.candidato.dias[0].paradas[0].hora_de_inicio == time(9, 0)


def test_horario_invertido_nao_entra_no_contrato():
    with pytest.raises(ValidationError):
        ParadaCandidata(
            ordem_no_dia=1,
            nome_da_parada="Mercado Modelo",
            cidade="Salvador",
            pais="Brasil",
            hora_de_inicio=time(12, 0),
            hora_de_fim=time(9, 0),
        )


def test_cidade_sem_acento_cobre_o_destino():
    contexto = _contexto()
    destino = contexto.destinos[0].model_copy(update={"nome_destino": "São Salvador"})
    lugar = _lugar().model_copy(update={"cidade": "São Salvador"})
    recorte = contexto.model_copy(
        update={"destinos": [destino.model_copy(update={"lugar": lugar})]}
    )
    validar_candidato(
        recorte,
        _saida(
            paradas=[
                _parada(cidade="Sao Salvador"),
                _segunda(cidade="Sao Salvador"),
            ]
        ),
    )


class _ClienteDeGeracao:
    def __init__(self) -> None:
        self.responses = self
        self.chamadas = []
        self.erro = None
        self.resposta = None

    async def parse(self, **kwargs):
        self.chamadas.append(kwargs)
        if self.erro is not None:
            raise self.erro
        return self.resposta

    async def close(self):
        return None


@pytest.fixture
def _cliente_de_geracao(monkeypatch):
    esquecer_cliente()
    cliente = _ClienteDeGeracao()
    monkeypatch.setattr("app.ia.cliente.obter_cliente", lambda _configuracao: cliente)
    yield cliente
    esquecer_cliente()


def _resposta_parseada(status="completed", parsed=None, usage=True):
    detalhes = SimpleNamespace(cached_tokens=2) if usage else None
    return SimpleNamespace(
        status=status,
        model="modelo-de-teste",
        output_parsed=parsed if parsed is not None else _saida(),
        usage=SimpleNamespace(input_tokens=11, output_tokens=7, input_tokens_details=detalhes)
        if usage
        else None,
    )


def test_cliente_pede_schema_sem_guardar_e_separa_instrucoes(_cliente_de_geracao):
    _cliente_de_geracao.resposta = _resposta_parseada()
    uso = asyncio.run(
        solicitar_geracao(
            _configuracao(),
            instrucoes="regras",
            entrada=[{"role": "user", "content": "dados da viagem"}],
        )
    )

    chamada = _cliente_de_geracao.chamadas[0]
    assert chamada["model"] == "modelo-de-teste"
    assert chamada["instructions"] == "regras"
    assert chamada["input"] == [{"role": "user", "content": "dados da viagem"}]
    assert chamada["store"] is False
    assert chamada["text_format"] is SaidaDeGeracao
    assert chamada["max_output_tokens"] == LIMITE_DE_SAIDA_DA_GERACAO
    assert chamada["timeout"] == 180.0
    assert uso.texto_enviado == 11
    assert uso.texto_reusado == 2
    assert uso.texto_resposta == 7
    assert uso.saida.texto == "Resumo para validação."


def test_cliente_trata_resposta_truncada(_cliente_de_geracao):
    _cliente_de_geracao.resposta = _resposta_parseada(status="incomplete")

    with pytest.raises(RespostaDaOpenAIIncompleta) as falha:
        asyncio.run(
            solicitar_geracao(
                _configuracao(),
                instrucoes="regras",
                entrada=[{"role": "user", "content": "dados"}],
            )
        )

    assert falha.value.texto_enviado == 11
    assert "Resumo" not in str(falha.value)


def test_cliente_rejeita_objeto_ausente_ou_invalido(_cliente_de_geracao):
    _cliente_de_geracao.resposta = _resposta_parseada(parsed={"status_exibicao": "aprovado"})

    with pytest.raises(RespostaDaOpenAIInesperada):
        asyncio.run(
            solicitar_geracao(
                _configuracao(),
                instrucoes="regras",
                entrada=[{"role": "user", "content": "dados"}],
            )
        )


@pytest.mark.parametrize(
    ("erro", "esperado"),
    [
        (lambda: APITimeoutError(_pedido()), PrazoDaOpenAIEsgotado),
        (lambda: RateLimitError("chave-de-teste", response=_resposta_http(429), body=None), LimiteDaOpenAIExcedido),
        (lambda: APIConnectionError(message="chave-de-teste", request=_pedido()), OpenAIIndisponivel),
    ],
)
def test_cliente_classifica_falhas_sem_vazar_a_chave(_cliente_de_geracao, erro, esperado):
    _cliente_de_geracao.erro = erro()

    with pytest.raises(esperado) as falha:
        asyncio.run(
            solicitar_geracao(
                _configuracao(),
                instrucoes="regras",
                entrada=[{"role": "user", "content": "dados"}],
            )
        )

    assert "chave-de-teste" not in str(falha.value)


def _pedido():
    return httpx2.Request("POST", "https://api.openai.com/v1/responses")


def _resposta_http(status: int):
    return httpx2.Response(status, request=_pedido(), headers={"x-request-id": "req-teste"})


def _usuarios() -> AsyncMock:
    servico = AsyncMock(spec=UsuarioServico)

    async def conta_do_token(identificador: uuid.UUID) -> UsuarioSaida:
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

    servico.buscar_autenticado.side_effect = conta_do_token
    return servico


def _http(monkeypatch, servico: GeracaoDeRoteiroServico) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste do endpoint não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: _usuarios()
    aplicacao.dependency_overrides[obter_geracao_de_roteiro] = lambda: servico
    # A cota diária consulta o banco; aqui ela vê zero uso e a aplicação não abre motor.
    async def sem_uso(*_args, **_kwargs):
        from app.servicos.cota import UsoRecente

        return UsoRecente(0, None)

    monkeypatch.setattr("app.rotas.cotas.contar_geracoes_recentes", sem_uso)
    aplicacao.state.fabrica_de_sessoes = object()
    return TestClient(aplicacao)


def test_endpoint_exige_token_e_usa_o_dono_do_token(monkeypatch):
    memoria = _Memoria()
    pedidos, _chamadas, pedir = _ligar(monkeypatch, memoria)
    cliente = _http(monkeypatch, _servico(memoria, pedir))
    caminho = f"/viagens/{_VIAGEM}/geracoes/roteiro"

    sem_token = cliente.post(caminho, json={"id_do_solicitante": str(_OUTRA)})
    assert sem_token.status_code == 401

    resposta = cliente.post(
        caminho,
        headers={"Authorization": f"Bearer {criar_token_de_acesso(_CONTA, _configuracao())}"},
        json={"id_do_solicitante": str(_OUTRA)},
    )

    assert resposta.status_code == 201
    corpo = resposta.json()
    assert corpo["proposta"]["status_exibicao"] == "rascunho"
    assert corpo["proposta"]["atual"] is False
    assert corpo["geracao"]["id_da_viagem"] == str(_VIAGEM)
    assert pedidos == [(_CONTA, _VIAGEM)]
    assert "chave-de-teste" not in resposta.text
    documento = cliente.app.openapi()["paths"]["/viagens/{id_da_viagem}/geracoes/roteiro"]["post"]
    # T18: o corpo é OPCIONAL (`{"retomar_pendencias": true}`); sem corpo continua gerando do zero.
    assert documento["requestBody"].get("required", False) is False
    assert "401" in documento["responses"]
    assert "404" in documento["responses"]


def test_endpoint_esconde_viagem_de_outra_conta(monkeypatch):
    memoria = _Memoria()
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria)
    cliente = _http(monkeypatch, _servico(memoria, pedir))

    resposta = cliente.post(
        f"/viagens/{_VIAGEM}/geracoes/roteiro",
        headers={"Authorization": f"Bearer {criar_token_de_acesso(_OUTRA, _configuracao())}"},
    )

    assert resposta.status_code == 404
    assert chamadas == []
    assert memoria.geracoes == {}


def _geracao_aberta(**trocas) -> Geracao:
    agora = datetime.now(timezone.utc)
    dados = {
        "id": uuid.uuid4(),
        "id_da_viagem": _VIAGEM,
        "origem": "planejamento_inicial",
        "id_mensagem": None,
        "status_geracao": "em_andamento",
        "id_proposta_gerada": None,
        "codigo_erro": None,
        "data_pedido": agora,
        "data_inicio": agora,
        "data_fim": None,
    }
    dados.update(trocas)
    return Geracao(**dados)


def test_geracao_em_curso_nao_chama_o_modelo_de_novo(monkeypatch):
    memoria = _Memoria()
    aberta = _geracao_aberta()
    memoria.geracoes[aberta.id] = aberta
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria)
    antes = len(memoria.propostas)

    resultado = _gerar(_servico(memoria, pedir))

    assert chamadas == []
    assert resultado.geracao.id == aberta.id
    assert resultado.geracao.status_geracao == "em_andamento"
    assert resultado.proposta is None
    assert len(memoria.propostas) == antes


def test_geracao_ainda_rodando_depois_do_prazo_da_openai_nao_inicia_outra(monkeypatch):
    # R2: 200 s > 180 s da OpenAI, mas a associação e a gravação ainda podem estar rodando.
    memoria = _Memoria()
    instante = datetime.now(timezone.utc) - timedelta(seconds=200)
    aberta = _geracao_aberta(data_pedido=instante, data_inicio=instante)
    memoria.geracoes[aberta.id] = aberta
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria)

    resultado = _gerar(_servico(memoria, pedir))

    assert chamadas == []
    assert resultado.geracao.id == aberta.id
    assert aberta.status_geracao == "em_andamento"
    assert aberta.codigo_erro is None


def test_post_que_devolve_a_aberta_avisa_para_devolver_o_uso_da_cota(monkeypatch):
    # O6: devolver a geração já aberta não custa nada; um pedido novo mantém o uso gasto.
    memoria = _Memoria()
    instante = datetime.now(timezone.utc) - timedelta(seconds=60)
    aberta = _geracao_aberta(data_pedido=instante, data_inicio=instante)
    memoria.geracoes[aberta.id] = aberta
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria)
    devolvidos: list[int] = []

    resultado = asyncio.run(
        _servico(memoria, pedir).gerar(
            _CONTA, _VIAGEM, ao_devolver_a_aberta=lambda: devolvidos.append(1)
        )
    )

    assert chamadas == [] and resultado.geracao.id == aberta.id
    assert devolvidos == [1]

    nova_memoria = _Memoria()
    _p, chamadas2, pedir2 = _ligar(monkeypatch, nova_memoria)
    asyncio.run(
        _servico(nova_memoria, pedir2).gerar(
            _CONTA, _VIAGEM, ao_devolver_a_aberta=lambda: devolvidos.append(2)
        )
    )
    assert len(chamadas2) == 1
    assert devolvidos == [1]


def test_geracao_so_e_abandonada_depois_da_janela_com_folga(monkeypatch):
    memoria = _Memoria()
    instante = datetime.now(timezone.utc) - timedelta(seconds=490)
    antiga = _geracao_aberta(data_pedido=instante, data_inicio=instante)
    memoria.geracoes[antiga.id] = antiga
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria)

    resultado = _gerar(_servico(memoria, pedir))

    assert len(chamadas) == 1
    assert antiga.codigo_erro == "tentativa_interrompida"
    assert resultado.geracao.id != antiga.id


def test_tentativa_antiga_sem_desfecho_libera_nova_geracao(monkeypatch):
    memoria = _Memoria()
    instante = datetime.now(timezone.utc) - timedelta(hours=2)
    antiga = _geracao_aberta(data_pedido=instante, data_inicio=instante)
    memoria.geracoes[antiga.id] = antiga
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria)

    resultado = _gerar(_servico(memoria, pedir))

    assert len(chamadas) == 1
    assert antiga.status_geracao == "falhou"
    assert antiga.codigo_erro == "tentativa_interrompida"
    assert resultado.geracao.id != antiga.id
    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.proposta is not None
    assert resultado.proposta.atual is False


def test_falha_anterior_permite_nova_tentativa(monkeypatch):
    memoria = _Memoria()
    agora = datetime.now(timezone.utc)
    falha = _geracao_aberta(
        status_geracao="falhou",
        codigo_erro="prazo_esgotado",
        data_fim=agora,
    )
    memoria.geracoes[falha.id] = falha
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria)

    resultado = _gerar(_servico(memoria, pedir))

    assert len(chamadas) == 1
    assert falha.status_geracao == "falhou"
    assert falha.codigo_erro == "prazo_esgotado"
    assert resultado.proposta is not None
    assert resultado.proposta.id != memoria.vigente.id


def test_turno_do_assistente_nao_impede_a_geracao(monkeypatch):
    memoria = _Memoria()
    turno = _geracao_aberta(origem="ajuste_do_assistente")
    memoria.geracoes[turno.id] = turno
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria)

    resultado = _gerar(_servico(memoria, pedir))

    assert len(chamadas) == 1
    assert turno.status_geracao == "em_andamento"
    assert resultado.geracao.status_geracao == "bloqueada"


def test_geracao_concluida_nao_bloqueia_outro_pedido(monkeypatch):
    memoria = _Memoria()
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria)
    servico = _servico(memoria, pedir)

    primeira = _gerar(servico)
    segunda = _gerar(servico)

    assert len(chamadas) == 2
    assert primeira.proposta is not None
    assert segunda.proposta is not None
    assert primeira.proposta.id != segunda.proposta.id
    assert primeira.geracao.id != segunda.geracao.id


def test_permanencia_e_pontos_respeitam_a_cidade_de_cada_dia():
    rio, paulo = _destinos_do_questionario()
    contexto = _contexto().model_copy(
        update={
            "viagem": _contexto().viagem.model_copy(
                update={
                    "quantidade_de_dias": 7,
                    "quantidade_de_viajantes": 1,
                    "data_de_termino": date(2026, 12, 7),
                    "faixa_de_orcamento": "personalizado",
                    "orcamento_por_pessoa": Decimal("350.00"),
                    "local_de_partida": "Niterói",
                }
            ),
            "destinos": [rio, paulo],
        }
    )
    validar_candidato(contexto, _saida_de_sete_dias())
    misturado = _saida_de_sete_dias()
    misturado.candidato.dias[0].paradas[0].cidade = "São Paulo"
    misturado.candidato.dias[0].paradas[0].nome_da_parada = "MASP"
    with pytest.raises(CandidatoRejeitado) as troca:
        validar_candidato(contexto, misturado)
    assert troca.value.codigo == "permanencia_divergente"

    sem_cristo = _saida_de_sete_dias()
    sem_cristo.candidato.dias[0].paradas[0].nome_da_parada = "Praia de Copacabana"
    with pytest.raises(CandidatoRejeitado) as omissao:
        validar_candidato(contexto, sem_cristo)
    assert omissao.value.codigo == "ponto_omitido"


def test_ponto_omitido_passa_quando_o_aviso_cita_o_nome():
    rio, paulo = _destinos_do_questionario()
    contexto = _contexto().model_copy(
        update={
            "viagem": _contexto().viagem.model_copy(
                update={
                    "quantidade_de_dias": 7,
                    "quantidade_de_viajantes": 1,
                    "data_de_termino": date(2026, 12, 7),
                    "faixa_de_orcamento": "personalizado",
                    "orcamento_por_pessoa": Decimal("350.00"),
                    "local_de_partida": "Niterói",
                }
            ),
            "destinos": [rio, paulo],
        }
    )
    corpo = _saida_de_sete_dias().model_dump()
    corpo["candidato"]["dias"][0]["paradas"][0]["nome_da_parada"] = "Praia de Copacabana"
    corpo["candidato"]["avisos"] = [
        {
            "problema": "ponto_nao_incluido",
            "mensagem": "Cristo Redentor não coube no tempo do destino.",
        }
    ]
    validar_candidato(contexto, SaidaDeGeracao.model_validate(corpo))


def test_viagem_antiga_e_dado_incompleto_continuam_validos():
    antiga = _contexto()
    assert not hasattr(antiga.viagem, "meio_de_locomocao")
    assert antiga.viagem.orcamento_por_pessoa is None
    assert antiga.destinos[0].quantidade_de_dias is None
    assert antiga.destinos[0].place_id_da_cidade is None
    assert antiga.destinos[0].pontos == []
    assert permanencia_incoerente(antiga) is False
    validar_candidato(antiga, _saida())

    incompleta = _contexto("Rio de Janeiro")
    incompleta.destinos[0].pais = None
    incompleta.destinos[0].cidade = None
    incompleta.destinos[0].place_id_da_cidade = None
    assert permanencia_incoerente(incompleta) is False
    validar_candidato(
        incompleta,
        _saida(
            paradas=[
                _parada(cidade="Rio de Janeiro", pais="Brasil"),
                _segunda(cidade="Rio de Janeiro", pais="Brasil"),
            ]
        ),
    )

    exagerada = incompleta.model_copy(deep=True)
    exagerada.destinos[0].quantidade_de_dias = 8
    assert permanencia_incoerente(exagerada) is True


def test_permanencia_incoerente_nao_chama_o_modelo(monkeypatch):
    memoria = _Memoria()
    rio, _paulo = _destinos_do_questionario()
    rio.quantidade_de_dias = 8
    contexto = _contexto().model_copy(
        update={
            "viagem": _contexto().viagem.model_copy(update={"quantidade_de_dias": 7}),
            "destinos": [rio],
        }
    )
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria, contexto)

    resultado = _gerar(_servico(memoria, pedir))

    assert chamadas == []
    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == "permanencia_incoerente"
    assert resultado.proposta is None


def test_lugar_do_ponto_so_liga_catalogo_existente():
    catalogo = LugarDoContexto(
        id=uuid.uuid4(),
        nome_do_lugar="Farol da Barra",
        endereco_completo=None,
        cidade="Salvador",
        pais="Brasil",
        sigla_do_pais="BR",
        latitude=Decimal("-13.0104"),
        longitude=Decimal("-38.5326"),
    )
    ponto = PontoDoContexto(
        ordem=1,
        nome="Farol da Barra",
        place_id="ChIJfarol",
        cidade="Salvador",
        pais="Brasil",
        lugar=catalogo,
    )
    contexto = _contexto()
    contexto.destinos[0].pontos = [ponto]
    parada = _saida(
        paradas=[_parada(nome_da_parada="Farol da Barra", cidade="Salvador", pais="Brasil")]
    ).candidato.dias[0].paradas[0]
    # A1: parada com tipo nunca é ligada por nome. A identificação por tipo (Places) é o único caminho.
    assert lugar_da_parada(contexto, parada) is None
    # O ramo por nome do ponto escolhido só sobrevive para o candidato sem tipo (legado).
    legado = parada.model_copy(update={"tipo_da_parada": None})
    assert lugar_da_parada(contexto, legado) == catalogo.id

    contexto.destinos[0].pontos = [ponto.model_copy(update={"lugar": None})]
    assert lugar_da_parada(contexto, legado) is None


def _destinos_do_questionario():
    rio = DestinoDoContexto(
        id=uuid.uuid4(),
        ordem_do_destino=1,
        nome_destino="Rio de Janeiro",
        pais="Brasil",
        sigla_do_pais="BR",
        cidade="Rio de Janeiro",
        place_id_da_cidade="ChIJrio",
        quantidade_de_dias=3,
        pontos=[
            PontoDoContexto(
                ordem=1,
                nome="Cristo Redentor",
                place_id="ChIJcristo",
                cidade="Rio de Janeiro",
                pais="Brasil",
            ),
            PontoDoContexto(
                ordem=2,
                nome="Pão de Açúcar",
                place_id="ChIJpao",
                cidade="Rio de Janeiro",
                pais="Brasil",
            ),
        ],
    )
    paulo = DestinoDoContexto(
        id=uuid.uuid4(),
        ordem_do_destino=2,
        nome_destino="São Paulo",
        pais="Brasil",
        sigla_do_pais="BR",
        cidade="São Paulo",
        place_id_da_cidade="ChIJsp",
        quantidade_de_dias=4,
        pontos=[
            PontoDoContexto(
                ordem=1,
                nome="MASP",
                place_id="ChIJmasp",
                cidade="São Paulo",
                pais="Brasil",
            )
        ],
    )
    return rio, paulo


def _saida_de_sete_dias() -> SaidaDeGeracao:
    dias = []
    for numero in range(1, 8):
        rio = numero <= 3
        dias.append(
            {
                "numero_do_dia": numero,
                "data_dia": date(2026, 12, numero).isoformat(),
                "titulo_do_dia": "Rio" if rio else "São Paulo",
                "paradas": [
                    {
                        "ordem_no_dia": 1,
                        "nome_da_parada": "Cristo Redentor" if numero == 1 else "Pão de Açúcar" if numero == 2 else "MASP" if numero == 4 else "Centro",
                        "cidade": "Rio de Janeiro" if rio else "São Paulo",
                        "pais": "Brasil",
                        "hora_de_inicio": "09:00:00",
                        "hora_de_fim": "11:00:00",
                        "comentario": "Estimativa de planejamento. Manhã.",
                        "deslocamento": None,
                        "tipo_da_parada": "atracao",
                        "atividade_principal": "Visitar o ponto turístico da manhã",
                    },
                    {
                        "ordem_no_dia": 2,
                        "nome_da_parada": "Pão de Açúcar" if rio else "Pinacoteca",
                        "cidade": "Rio de Janeiro" if rio else "São Paulo",
                        "pais": "Brasil",
                        "hora_de_inicio": "14:00:00",
                        "hora_de_fim": "16:00:00",
                        "comentario": "Estimativa de planejamento. Tarde.",
                        "deslocamento": None,
                        "tipo_da_parada": "atracao",
                        "atividade_principal": "Visitar o ponto turístico da tarde",
                    },
                ],
            }
        )
    return SaidaDeGeracao.model_validate(
        {
            "texto": "Resumo para validação.",
            "candidato": {
                "quantidade_de_dias": 7,
                "quantidade_de_viajantes": 1,
                "data_de_inicio": "2026-12-01",
                "data_de_termino": "2026-12-07",
                "moeda": "BRL",
                "faixa_de_orcamento": "personalizado",
                "dias": dias,
                "avisos": [],
            },
            "informacoes_ausentes": [],
            "avisos": [],
        }
    )


@pytest.mark.parametrize(
    ("erro", "nivel"),
    [
        ("ChaveDoGoogleMapsAusente", "ERROR"),
        ("CredenciaisDoGoogleMapsRecusadas", "ERROR"),
        ("GoogleMapsIndisponivel", "WARNING"),
    ],
)
def test_nivel_do_log_da_associacao_so_registra_o_tipo(monkeypatch, caplog, erro, nivel):
    import logging

    from app.mapas import erros
    from app.servicos.identificacao_de_parada import IdentificacaoDeParada

    memoria = _Memoria()
    _pedidos, _chamadas, pedir = _ligar(monkeypatch, memoria)

    async def falhar(_self, _id_da_viagem, _paradas, **_opcoes):
        raise getattr(erros, erro)()

    monkeypatch.setattr(IdentificacaoDeParada, "associar", falhar)
    with caplog.at_level(logging.DEBUG, logger="viagen.ia"):
        resultado = _gerar(_servico(memoria, pedir))

    assert resultado.geracao.status_geracao == "bloqueada"
    registros = [r for r in caplog.records if "associacao de lugar falhou" in r.getMessage()]
    assert [r.levelname for r in registros] == [nivel]
    assert registros[0].getMessage().endswith(f"tipo={erro}")


# -- Lote D: limites de negócio e estouro de data (AUD-10) --------------------------------------


@pytest.mark.parametrize(
    "viagem",
    [
        {"quantidade_de_dias": 31},
        {"quantidade_de_viajantes": 51},
        {"quantidade_de_dias": 3, "data_de_inicio": date(9999, 12, 31), "data_de_termino": date.max},
    ],
)
def test_viagem_antiga_fora_dos_limites_bloqueia_antes_da_openai(monkeypatch, viagem):
    memoria = _Memoria()
    contexto = _contexto().model_copy(update={"viagem": _contexto().viagem.model_copy(update=viagem)})
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria, contexto)

    resultado = _gerar(_servico(memoria, pedir))

    assert chamadas == []
    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == "viagem_fora_dos_limites"
    assert resultado.proposta is None
    assert resultado.chamada is None


def test_mais_de_10_destinos_bloqueia_antes_da_openai(monkeypatch):
    memoria = _Memoria()
    rio, _paulo = _destinos_do_questionario()
    base = _contexto()
    destinos = [rio.model_copy(update={"id": uuid.uuid4(), "ordem_do_destino": n}) for n in range(1, 12)]
    _pedidos, chamadas, pedir = _ligar(monkeypatch, memoria, base.model_copy(update={"destinos": destinos}))

    resultado = _gerar(_servico(memoria, pedir))

    assert chamadas == []
    assert resultado.geracao.codigo_erro == "viagem_fora_dos_limites"


def test_soma_de_dias_que_estoura_a_data_vira_rejeicao_e_nao_overflow():
    from app.servicos.contexto_da_viagem import _termino
    from app.ia.validacao import CandidatoRejeitado, _somar_dias

    assert _termino(date(9999, 12, 31), 3) == date.max
    assert _somar_dias(date(2026, 12, 1), 6) == date(2026, 12, 7)
    with pytest.raises(CandidatoRejeitado) as erro:
        _somar_dias(date(9999, 12, 31), 3)
    assert erro.value.codigo == "viagem_fora_dos_limites"


def test_viagem_de_30_dias_dentro_dos_limites_segue_para_a_openai(monkeypatch):
    from app.ia.validacao import viagem_fora_dos_limites

    contexto = _contexto().model_copy(update={"viagem": _contexto().viagem.model_copy(update={"quantidade_de_dias": 30})})

    assert viagem_fora_dos_limites(contexto) is False
