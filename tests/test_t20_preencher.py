"""Tarefa 20: POST de preenchimento das hospedagens. Repositórios em memória e Google por dublê (sem banco e sem rede)."""

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from app.erros import Conflito, ExecucaoRecusada, RecursoNaoEncontrado
from app.mapas.erros import CotaDoGoogleExcedida, ErroDoGoogleMaps
from app.servicos import preencher_hospedagens as modulo

_CONTA, _VIAGEM, _PROPOSTA = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


class _Sessao:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_erro):
        return False

    async def commit(self):
        return None


class _Mundo:
    """Roma (dias 1-2, com hotel) e Bruxelles (dias 3-4, sem hotel)."""

    def __init__(self):
        self.proposta = SimpleNamespace(atual=False, status_exibicao="rascunho")
        self.dono = _CONTA
        self.destinos = [
            SimpleNamespace(
                id=uuid.uuid4(), ordem_do_destino=n, nome_destino=cidade, cidade=cidade, sigla_do_pais=None,
                pais=None,  # o país vem das paradas do bloco
                quantidade_de_dias=2, id_google_cidade=f"g-{cidade}",
            )
            for n, cidade in enumerate(("Roma", "Bruxelles"), start=1)
        ]
        self.dias = [SimpleNamespace(id=uuid.uuid4(), numero_do_dia=n) for n in range(1, 5)]
        self.paradas = [self._parada(self.dias[0], 1, "hospedagem", "Roma")]
        self.paradas += [self._parada(d, 2, "atracao", "Roma" if d.numero_do_dia < 3 else "Bruxelles") for d in self.dias]
        self.buscas = []
        self.resultados = [SimpleNamespace(nome_do_lugar="Hotel Real", latitude=50.8, longitude=4.3, tipos=["lodging"])]

    @staticmethod
    def _parada(dia, ordem, tipo, cidade):
        return SimpleNamespace(
            id=uuid.uuid4(), id_do_dia=dia.id, ordem_no_dia=ordem, tipo_da_parada=tipo, cidade=cidade,
            pais="Bélgica" if cidade == "Bruxelles" else "Itália",
            nome_da_parada=f"{tipo} {cidade}", id_lugar=None,
        )


@pytest.fixture
def mundo(monkeypatch):
    modulo.esquecer_memoria()
    mundo = _Mundo()

    def classe(**metodos):
        return type("Repositorio", (), {"__init__": lambda self, _s: None, "LIMITE_MAXIMO": 100, **metodos})

    async def pertence(_self, _viagem, conta):
        return conta == mundo.dono

    async def proposta(_self, _p, _v):
        return mundo.proposta

    async def destinos(_self, _v, limite=100, deslocamento=0):
        return mundo.destinos[deslocamento : deslocamento + limite]

    async def dias(_self, _p, limite=100, deslocamento=0):
        return mundo.dias[deslocamento : deslocamento + limite]

    async def paradas(_self, ids):
        return [p for p in mundo.paradas if p.id_do_dia in ids]

    async def lugares(_self, _ids):
        return []

    async def adicionar(_self, parada):
        mundo.paradas.append(parada)
        return parada

    monkeypatch.setattr(modulo, "ViagemRepository", classe(pertence_ao_usuario=pertence))
    monkeypatch.setattr(modulo, "PropostaRepository", classe(buscar_da_viagem=proposta))
    monkeypatch.setattr(modulo, "DestinoRepository", classe(listar=destinos))
    monkeypatch.setattr(modulo, "DiaRoteiroRepository", classe(listar=dias))
    monkeypatch.setattr(modulo, "ParadaRepository", classe(listar_dos_dias=paradas, adicionar=adicionar))

    monkeypatch.setattr(modulo, "LugarRepository", classe(buscar_por_ids=lugares))

    async def bloquear(*_a):
        return mundo.proposta

    async def regiao(*_a):
        return object()

    async def buscar(*_a, **_k):
        mundo.buscas.append(1)
        return mundo.resultados

    class Identificacao:
        @classmethod
        def da_sessao(cls, *_a, **_k):
            alvo = cls()
            alvo.ligacoes = {}
            return alvo

        async def associar(self, _viagem, copias):
            self.ligacoes[copias[0].id] = SimpleNamespace(id=uuid.uuid4())
            return SimpleNamespace(confirmadas=[copias[0].id], cota_esgotada=False, falhas_do_google=0)

    class Deslocamento:
        def __init__(self, _s):
            pass

        async def assinaturas_dos_dias(self, *_a):
            com_hotel = any(p.tipo_da_parada == "hospedagem" and p.cidade == "Bruxelles" for p in mundo.paradas)
            return {d.id: ("b" if com_hotel and d.numero_do_dia >= 3 else "a") for d in mundo.dias}

    monkeypatch.setattr(modulo, "bloquear_proposta", bloquear)
    monkeypatch.setattr(modulo, "_regiao_do_destino", regiao)
    monkeypatch.setattr(modulo, "_buscar", buscar)
    monkeypatch.setattr(modulo, "IdentificacaoDeParada", Identificacao)
    monkeypatch.setattr(modulo, "DeslocamentoServico", Deslocamento)
    yield mundo
    modulo.esquecer_memoria()


def _servico(ligado=True):
    return modulo.PreencherHospedagensServico(_Sessao, SimpleNamespace(viagen_preencher_hospedagem_ativa=ligado))


def _preencher(servico, conta=_CONTA):
    return asyncio.run(servico.preencher(conta, _VIAGEM, _PROPOSTA))


def _hoteis(mundo):
    return [p for p in mundo.paradas if p.tipo_da_parada == "hospedagem" and p.cidade == "Bruxelles"]


def test_a_flag_nasce_desligada():
    from app.configuracao import Configuracao

    assert Configuracao.model_fields["viagen_preencher_hospedagem_ativa"].default is False


def test_desligado_zero_google_zero_trava_zero_escrita(mundo, monkeypatch):
    """B1: a flag é conferida ANTES de região, busca, identificação, trava e lock da proposta."""

    chamadas = []

    def contar(nome):
        async def chamado(*_a, **_k):
            chamadas.append(nome)
            raise AssertionError(nome)

        return chamado

    for nome in ("_regiao_do_destino", "_buscar", "bloquear_proposta"):
        monkeypatch.setattr(modulo, nome, contar(nome))
    monkeypatch.setattr(modulo.IdentificacaoDeParada, "da_sessao", classmethod(lambda *_a, **_k: chamadas.append("identificacao")))
    modulo._em_andamento.add(_PROPOSTA)  # nem a trava é consultada: não vira 409
    antes = list(mundo.paradas)

    saida = _preencher(_servico(ligado=False))

    assert [(p.cidade, p.dias, p.motivo) for p in saida.pendentes] == [("Bruxelles", [3, 4], "desligado")]
    assert saida.preenchidas == [] and saida.dias_desatualizados == []
    assert chamadas == [] and mundo.paradas == antes


def test_preenche_como_sugestao_no_primeiro_dia_do_destino_e_repetir_nao_duplica(mundo):
    saida = _preencher(_servico())
    [parada] = _hoteis(mundo)
    assert parada.origem_da_hospedagem == "sugerida" and parada.id_do_dia == mundo.dias[2].id and parada.ordem_no_dia == 3
    assert [(p.nome, p.numero_do_dia) for p in saida.preenchidas] == [("Hotel Real", 3)]
    assert saida.dias_desatualizados == [mundo.dias[2].id, mundo.dias[3].id]
    segunda = _preencher(_servico())
    assert segunda.preenchidas == [] and segunda.pendentes == [] and len(mundo.buscas) == 1 and len(_hoteis(mundo)) == 1


def test_sem_hotel_confirmado_nao_inventa_e_nao_paga_de_novo(mundo):
    mundo.resultados = []
    for _vez in range(2):
        saida = _preencher(_servico())
        assert [p.motivo for p in saida.pendentes] == ["nenhum_hotel_confirmado"]
    assert len(mundo.buscas) == 1 and _hoteis(mundo) == []


@pytest.mark.parametrize("erro, motivo", [(CotaDoGoogleExcedida(), "cota_do_google"), (ErroDoGoogleMaps("x"), "google_indisponivel")])
def test_falha_do_google_vira_pendencia(mundo, monkeypatch, erro, motivo):
    async def falhar(*_a, **_k):
        raise erro

    monkeypatch.setattr(modulo, "_buscar", falhar)
    assert [p.motivo for p in _preencher(_servico()).pendentes] == [motivo]
    assert _hoteis(mundo) == []


def test_conta_alheia_recebe_404_e_versao_encerrada_409(mundo):
    with pytest.raises(RecursoNaoEncontrado):
        _preencher(_servico(), uuid.uuid4())
    mundo.proposta = SimpleNamespace(atual=False, status_exibicao="arquivada")
    with pytest.raises(ExecucaoRecusada) as recusa:
        _preencher(_servico())
    assert recusa.value.motivo == "proposta_encerrada" and mundo.buscas == []


def test_dois_preenchimentos_ao_mesmo_tempo_o_segundo_recebe_conflito(mundo):
    modulo._em_andamento.add(_PROPOSTA)
    with pytest.raises(Conflito):
        _preencher(_servico())
    assert mundo.buscas == []


def test_roteiro_que_mudou_durante_a_busca_nao_grava(mundo, monkeypatch):
    async def buscar(*_a, **_k):
        mundo.dias = mundo.dias[:3]
        return mundo.resultados

    monkeypatch.setattr(modulo, "_buscar", buscar)
    with pytest.raises(ExecucaoRecusada) as recusa:
        _preencher(_servico())
    assert recusa.value.motivo == "roteiro_mudou" and _hoteis(mundo) == []


def test_pais_vem_das_paradas_do_bloco_e_nunca_e_um_traco(mundo):
    _preencher(_servico())
    assert _hoteis(mundo)[0].pais == "Bélgica"


def test_sem_pais_conhecido_nao_grava_traco(mundo):
    for parada in mundo.paradas:
        parada.pais = "-"
    saida = _preencher(_servico())
    assert [p.motivo for p in saida.pendentes] == ["destino_sem_localidade"]
    assert mundo.buscas == [] and _hoteis(mundo) == []
