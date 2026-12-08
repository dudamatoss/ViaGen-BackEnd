"""Tarefa 20, bateria do Tester (A-*, I-*): preenchimento das hospedagens pela API, com PostgreSQL REAL.

Banco `viagen_auditoria` (nunca `viagen`), contas e lugares com a marca `t20-` removidos no `finally`. O Google é um dublê no
TRANSPORTE HTTP: cota, filtros, identificação e gravação são os de verdade. Nenhuma rede, nenhum custo.
"""

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timezone
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import text

from app import mapas
from app.configuracao import Configuracao
from app.main import criar_aplicacao
from app.mapas import cliente as cliente_de_mapas
from app.mapas.pontos import limpar_cache_de_contexto
from app.modelos.destino import Destino
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.proposta import Proposta
from app.modelos.usuario import Usuario
from app.modelos.viagem import Viagem
from app.servicos import preencher_hospedagens
from app.tokens import criar_token_de_acesso

pytestmark = [pytest.mark.google_simulado_no_teste, pytest.mark.assinaturas_reais, pytest.mark.guardas_t18_reais]

BANCO = "viagen_auditoria"
MARCA = "t20-"
CHAVE = "t20-chave-falsa"
CIDADES = {
    "Roma": (41.90, 12.50, "Itália", "IT"),
    "Bruxelles": (50.85, 4.35, "Bélgica", "BE"),
    "Bruges": (51.21, 3.22, "Bélgica", "BE"),
    "Amsterdam": (52.37, 4.90, "Países Baixos", "NL"),
}
V8 = (("Roma", 3), ("Bruxelles", 2), ("Bruges", 1), ("Amsterdam", 2))


def configuracao(ligado=True, **extra) -> Configuracao:
    import os

    assert BANCO != "viagen"
    return Configuracao(
        _env_file=None, viagen_ambiente="local", viagen_banco_host="localhost", viagen_banco_porta=5432,
        viagen_banco_nome=BANCO, viagen_banco_usuario=os.environ.get("USER", ""), viagen_banco_senha="",
        viagen_jwt_segredo="t20-segredo-somente-de-teste-0123456789abcdef", openai_api_key="", openai_model="",
        google_maps_api_key=CHAVE, viagen_preencher_hospedagem_ativa=ligado, **extra,
    )


class Google:
    """Responde no formato do Places (New). `modo` vale para todas as cidades; `por_cidade` troca uma só."""

    def __init__(self):
        self.modo = "ok"
        self.por_cidade: dict[str, str] = {}
        self.chamadas: list[tuple[str, str]] = []
        self.gancho = None
        self.espera = 0.0

    def lugar(self, cidade, **troca):
        latitude, longitude, pais, sigla = CIDADES[cidade]
        return {
            "id": f"{MARCA}hotel-{cidade.lower()}", "displayName": {"text": f"Hotel t20 {cidade}"},
            "formattedAddress": f"Rua t20, {cidade}, {pais}", "location": {"latitude": latitude, "longitude": longitude},
            "types": ["hotel", "lodging"], "primaryType": "hotel",
            "addressComponents": [
                {"longText": cidade, "shortText": cidade, "types": ["locality"]},
                {"longText": pais, "shortText": sigla, "types": ["country"]},
            ],
            **troca,
        }

    async def __call__(self, pedido: httpx.Request) -> httpx.Response:
        caminho = pedido.url.path
        assert "routes" not in pedido.url.host, "o preenchimento não pode chamar o Routes"
        if caminho.endswith(":autocomplete"):
            self.chamadas.append(("autocomplete", ""))
            return httpx.Response(200, json={})
        if caminho.endswith(":searchText"):
            corpo = json.loads(pedido.content)
            cidade = next(c for c in CIDADES if corpo["textQuery"].find(c) >= 0)
            self.chamadas.append(("busca", cidade))
            if self.espera:
                await asyncio.sleep(self.espera)
            if self.gancho is not None:
                await self.gancho(cidade)
            modo = self.por_cidade.get(cidade, self.modo)
            if modo == "500":
                return httpx.Response(500, json={"error": {"status": "INTERNAL"}})
            if modo == "timeout":
                raise httpx.ReadTimeout("t20", request=pedido)
            lugares = {
                "vazio": [],
                "outra_cidade": [self.lugar("Roma" if cidade != "Roma" else "Bruges")],
                "nao_hotel": [self.lugar(cidade, types=["museum"], primaryType="museum")],
                "sem_coordenada": [self.lugar(cidade, location=None)],
                "aeroporto": [self.lugar(cidade, types=["airport", "lodging"], primaryType="airport")],
            }.get(modo, [self.lugar(cidade)])
            return httpx.Response(200, json={"places": lugares} if lugares else {})
        identificador = caminho.rsplit("/", 1)[-1]
        if identificador.startswith(f"{MARCA}cidade-"):
            cidade = next(c for c in CIDADES if c.lower() == identificador.removeprefix(f"{MARCA}cidade-"))
            latitude, longitude, pais, sigla = CIDADES[cidade]
            self.chamadas.append(("regiao", cidade))
            ponto = lambda d: {"latitude": latitude + d, "longitude": longitude + d}  # noqa: E731
            return httpx.Response(200, json={
                "viewport": {"low": ponto(-0.1), "high": ponto(0.1)}, "location": ponto(0),
                "addressComponents": [{"longText": pais, "shortText": sigla, "types": ["country"]}],
            })
        cidade = next(c for c in CIDADES if identificador.endswith(c.lower()))
        self.chamadas.append(("detalhe", cidade))
        return httpx.Response(200, json=self.lugar(cidade))

    def buscas(self):
        return [cidade for tipo, cidade in self.chamadas if tipo == "busca"]


def instalar(google: Google, conf: Configuracao) -> None:
    """Põe o dublê no lugar do cliente HTTP do Google, mantendo o gancho de cota de verdade."""

    cliente_de_mapas._cliente = httpx.AsyncClient(
        transport=httpx.MockTransport(google), event_hooks={"request": [cliente_de_mapas._contar_chamada]}
    )
    cliente_de_mapas._marca = (cliente_de_mapas._resumo(CHAVE), conf.google_maps_timeout)


async def semear(fabrica, hoteis=(1, 6, 7), *, status="rascunho", atual=False, origem="sugerida", email=None, nome=MARCA, roteiro=V8):
    """Conta, viagem multicidade, proposta e paradas (duas atrações por dia, hotéis nos dias pedidos)."""

    marca = uuid.uuid4().hex[:8]
    async with fabrica() as s:
        usuario = Usuario(
            nome_completo=f"{nome} Tester", email=email or f"{MARCA}{marca}@exemplo.com", senha_protegida="x",
            data_aceite_termos=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )
        s.add(usuario)
        await s.flush()
        total = sum(q for _, q in roteiro)
        viagem = Viagem(
            id_do_usuario=usuario.id, local_de_partida="São Paulo", quantidade_de_dias=total, quantidade_de_viajantes=2,
            data_de_inicio=date(2027, 2, 28), faixa_de_orcamento="nao_definido",
        )
        s.add(viagem)
        await s.flush()
        for ordem, (cidade, quantidade) in enumerate(roteiro, start=1):
            _, _, pais, sigla = CIDADES[cidade]
            s.add(Destino(
                id_da_viagem=viagem.id, ordem_do_destino=ordem, nome_destino=cidade, cidade=cidade, pais=pais,
                sigla_do_pais=sigla, quantidade_de_dias=quantidade, id_google_cidade=f"{MARCA}cidade-{cidade.lower()}",
            ))
        proposta = Proposta(
            id_da_viagem=viagem.id, numero_da_proposta=1, status_exibicao=status, atual=atual,
            data_inicio=date(2027, 2, 28), quantidade_de_dias=total, data_criacao=datetime.now(timezone.utc),
        )
        s.add(proposta)
        await s.flush()
        dias, numero = {}, 0
        for cidade, quantidade in roteiro:
            latitude, longitude, pais, sigla = CIDADES[cidade]
            for _ in range(quantidade):
                numero += 1
                dia = DiaRoteiro(
                    id_proposta=proposta.id, numero_do_dia=numero, data_dia=date.fromordinal(date(2027, 2, 28).toordinal() + numero - 1)
                )
                s.add(dia)
                await s.flush()
                dias[numero] = dia.id
                itens = [(f"Atração {cidade} {numero}.{i}", "atracao", 0.001 * (numero * 10 + i), 9 + 3 * i) for i in (0, 1)]
                if numero in hoteis:
                    itens.insert(0, (f"Hotel {cidade} semeado", "hospedagem", 0.002, None))
                for ordem, (titulo, tipo, desvio, hora) in enumerate(itens, start=1):
                    lugar = Lugar(
                        id_google=f"{MARCA}{marca}-{numero}-{ordem}", nome_do_lugar=titulo, endereco_completo=f"{titulo}, {cidade}",
                        cidade=cidade, pais=pais, sigla_do_pais=sigla, latitude=Decimal(str(round(latitude + desvio, 6))),
                        longitude=Decimal(str(round(longitude + desvio, 6))), tipo_busca="busca_de_texto_no_google",
                    )
                    s.add(lugar)
                    await s.flush()
                    s.add(Parada(
                        id_do_dia=dia.id, ordem_no_dia=ordem, id_lugar=lugar.id, nome_da_parada=titulo, cidade=cidade, pais=pais,
                        hora_de_inicio=time(hora) if hora else None, hora_de_fim=time(hora + 2) if hora else None,
                        horario_visita="ainda_nao_verificado", tipo_da_parada=tipo,
                        origem_da_hospedagem=origem if tipo == "hospedagem" else None,
                    ))
        await s.commit()
        return {"usuario": usuario.id, "viagem": viagem.id, "proposta": proposta.id, "dias": dias, "email": usuario.email}


async def limpar(fabrica, *ids_de_usuarios):
    async with fabrica() as s:
        assert (await s.execute(text("SELECT current_database()"))).scalar_one() == BANCO
        for identificador in ids_de_usuarios:
            await s.execute(text("DELETE FROM usuarios WHERE id = :i AND email LIKE :m"), {"i": identificador, "m": f"{MARCA}%"})
        await s.execute(text(
            "DELETE FROM lugares l WHERE l.id_google LIKE :m AND NOT EXISTS (SELECT 1 FROM paradas p WHERE p.id_lugar = l.id)"
        ), {"m": f"{MARCA}%"})
        await s.commit()


async def paradas(fabrica, proposta):
    async with fabrica() as s:
        linhas = await s.execute(text(
            "SELECT p.id, d.numero_do_dia, p.ordem_no_dia, p.nome_da_parada, p.cidade, p.tipo_da_parada, p.origem_da_hospedagem, "
            "p.id_lugar, p.hora_de_inicio FROM paradas p JOIN dias_roteiro d ON d.id = p.id_do_dia WHERE d.id_proposta = :p "
            "ORDER BY d.numero_do_dia, p.ordem_no_dia"
        ), {"p": proposta})
        return [tuple(linha) for linha in linhas]


def hoteis(linhas):
    return [(numero, nome, origem) for _, numero, _, nome, _, tipo, origem, _, _ in linhas if tipo == "hospedagem"]


@asynccontextmanager
async def ambiente(ligado=True, semente=None, **extra):
    """Aplicação real (HTTP em memória), banco isolado, Google dublado, dados removidos ao sair."""

    preencher_hospedagens.esquecer_memoria()
    limpar_cache_de_contexto()
    conf, google = configuracao(ligado, **extra), Google()
    aplicacao = criar_aplicacao(conf)
    criados: list[uuid.UUID] = []
    async with aplicacao.router.lifespan_context(aplicacao):
        fabrica = aplicacao.state.fabrica_de_sessoes
        instalar(google, conf)

        async def nova(**opcoes):
            dados = await semear(fabrica, **opcoes)
            criados.append(dados["usuario"])
            return dados

        try:
            dados = await nova(**(semente or {}))
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=aplicacao), base_url="http://t20") as api:
                yield Ambiente(api, conf, google, fabrica, dados, nova)
        finally:
            await limpar(fabrica, *criados)


class Ambiente:
    def __init__(self, api, conf, google, fabrica, dados, nova):
        self.api, self.conf, self.google, self.fabrica, self.dados, self.nova = api, conf, google, fabrica, dados, nova

    def cabecalho(self, dados=None):
        return {"Authorization": f"Bearer {criar_token_de_acesso((dados or self.dados)['usuario'], self.conf)}"}

    def _base(self, dados):
        d = dados or self.dados
        return f"/viagens/{d['viagem']}/propostas/{d['proposta']}"

    async def preencher(self, dados=None):
        return await self.api.post(f"{self._base(dados)}/hospedagens/faltantes", headers=self.cabecalho(dados))

    async def roteiro(self, dados=None):
        resposta = await self.api.get(f"{self._base(dados)}/roteiro-completo", headers=self.cabecalho(dados))
        assert resposta.status_code == 200, resposta.text
        return resposta.json()

    async def paradas(self, dados=None):
        return await paradas(self.fabrica, (dados or self.dados)["proposta"])


def rodar(caso, **opcoes):
    async def executar():
        async with ambiente(**opcoes) as amb:
            await caso(amb)

    asyncio.run(executar())


def periodos(roteiro):
    return [(h["parada"]["nome"], h["dias"]) for h in roteiro["hospedagens"]]


def test_A05_I01_leituras_mostram_a_falta_e_nunca_gravam_nem_chamam_o_google():
    async def caso(a):
        antes = await a.paradas()
        for _ in range(2):
            roteiro = await a.roteiro()
        assert periodos(roteiro) == [
            ("Hotel Roma semeado", [1, 2, 3]), ("Hotel Bruges semeado", [6]), ("Hotel Amsterdam semeado", [7, 8])
        ]
        assert [(d["cidade"], d["dias"]) for d in roteiro["destinos_sem_hospedagem"]] == [("Bruxelles", [4, 5])]
        por_dia = {d["numero_do_dia"]: d for d in roteiro["dias"]}
        for numero in (4, 5):
            assert por_dia[numero]["hospedagem_do_dia"] is None
            assert any("Sem hospedagem definida" in aviso for aviso in por_dia[numero]["avisos"])
        assert await a.paradas() == antes and a.google.chamadas == []

    rodar(caso)


def test_A17_flag_desligada_nao_pesquisa_nem_grava():
    async def caso(a):
        antes = await a.paradas()
        resposta = await a.preencher()
        assert resposta.status_code == 200
        assert [(p["cidade"], p["motivo"]) for p in resposta.json()["pendentes"]] == [("Bruxelles", "desligado")]
        assert resposta.json()["preenchidas"] == [] and await a.paradas() == antes and a.google.chamadas == []

    rodar(caso, ligado=False)


def test_A01_A02_A16_preenche_uma_vez_como_sugestao_no_primeiro_dia():
    async def caso(a):
        antes = await a.paradas()
        resposta = await a.preencher()
        assert resposta.status_code == 200, resposta.text
        corpo = resposta.json()
        assert [(p["cidade"], p["numero_do_dia"], p["dias"]) for p in corpo["preenchidas"]] == [("Bruxelles", 4, [4, 5])]
        assert corpo["pendentes"] == [] and a.google.buscas() == ["Bruxelles"]
        depois = await a.paradas()
        novas = [linha for linha in depois if linha not in antes]
        assert len(novas) == 1 and set(antes) <= set(depois)
        _, numero, _, nome, cidade, tipo, origem, id_lugar, inicio = novas[0]
        assert (numero, nome, cidade, tipo, origem, inicio) == (4, "Hotel t20 Bruxelles", "Bruxelles", "hospedagem", "sugerida", None)
        assert id_lugar is not None
        assert {a.dados["dias"][4], a.dados["dias"][5]} <= {uuid.UUID(i) for i in corpo["dias_desatualizados"]}
        roteiro = await a.roteiro()
        assert periodos(roteiro)[1] == ("Hotel t20 Bruxelles", [4, 5]) and roteiro["destinos_sem_hospedagem"] == []
        chamadas = len(a.google.chamadas)
        segunda = (await a.preencher()).json()
        assert segunda == {"preenchidas": [], "pendentes": [], "dias_desatualizados": []}
        assert len(a.google.chamadas) == chamadas and await a.paradas() == depois

    rodar(caso)


def test_A03_dois_posts_simultaneos_no_mesmo_processo():
    async def caso(a):
        a.google.espera = 0.2
        respostas = await asyncio.gather(a.preencher(), a.preencher())
        assert sorted(r.status_code for r in respostas) == [200, 409], [r.text for r in respostas]
        assert len([h for h in hoteis(await a.paradas()) if h[0] == 4]) == 1 and a.google.buscas() == ["Bruxelles"]

    rodar(caso)


def test_A03b_sem_a_trava_em_memoria_o_banco_garante_um_so_hotel(monkeypatch):
    """Simula dois processos (a trava em memória não os enxerga): a trava da proposta e a reconferência valem sozinhas."""

    class SemMemoria(set):
        def __contains__(self, _item):
            return False

    monkeypatch.setattr(preencher_hospedagens, "_em_andamento", SemMemoria())

    async def caso(a):
        a.google.espera = 0.2
        respostas = await asyncio.gather(a.preencher(), a.preencher(), a.preencher())
        assert [r.status_code for r in respostas] == [200, 200, 200], [r.text for r in respostas]
        assert sum(len(r.json()["preenchidas"]) for r in respostas) == 1
        assert len([h for h in hoteis(await a.paradas()) if h[0] == 4]) == 1

    rodar(caso)


def test_A03c_duas_viagens_resolvendo_o_mesmo_hotel_ao_mesmo_tempo():
    """Duas contas gravam o mesmo `lugares.id_google` em paralelo (índice único): nenhuma pode receber 500."""

    async def caso(a):
        async with a.fabrica() as s:  # sobra de outra execução impede disputar a criação e quebra a limpeza do laço
            assert (await s.execute(text(f"SELECT count(*) FROM lugares WHERE id_google = '{MARCA}hotel-bruxelles'"))).scalar_one() == 0, (
                "banco de teste sujo: remova os dados t20- antes de rodar"
            )
        for _tentativa in range(3):
            primeira, segunda = await a.nova(), await a.nova()
            a.google.espera = 0.1
            respostas = await asyncio.gather(a.preencher(primeira), a.preencher(segunda))
            assert [r.status_code for r in respostas] == [200, 200], [r.text for r in respostas]
            assert [len(r.json()["preenchidas"]) for r in respostas] == [1, 1], [r.json() for r in respostas]
            async with a.fabrica() as s:  # zera o catálogo para a próxima tentativa disputar a criação outra vez
                await s.execute(text(f"DELETE FROM usuarios WHERE id IN ('{primeira['usuario']}', '{segunda['usuario']}')"))
                await s.execute(text(f"DELETE FROM lugares WHERE id_google = '{MARCA}hotel-bruxelles'"))
                await s.commit()
            preencher_hospedagens.esquecer_memoria()

    rodar(caso)


@pytest.mark.parametrize("origem", ["informada", "sugerida"])
def test_A06_hotel_existente_nunca_e_sobrescrito(origem):
    async def caso(a):
        antes = await a.paradas()
        await a.preencher()
        depois = await a.paradas()
        assert [linha for linha in depois if linha[0] in {x[0] for x in antes}] == antes

    rodar(caso, semente={"origem": origem})


def test_A07_hotel_sem_coordenada_ou_no_segundo_dia_conta_como_existente():
    async def caso(a):
        async with a.fabrica() as s:
            await s.execute(text(
                "UPDATE paradas SET id_lugar = NULL, origem_da_hospedagem = 'informada' WHERE id IN (SELECT p.id FROM paradas p "
                "JOIN dias_roteiro d ON d.id = p.id_do_dia WHERE d.id_proposta = :p AND d.numero_do_dia = 5 AND p.tipo_da_parada = 'hospedagem')"
            ), {"p": a.dados["proposta"]})
            await s.commit()
        antes = await a.paradas()
        assert (await a.preencher()).json() == {"preenchidas": [], "pendentes": [], "dias_desatualizados": []}
        assert await a.paradas() == antes and a.google.chamadas == []

    rodar(caso, semente={"hoteis": (1, 5, 6, 7)})


async def _inserir_no_dia(a, numero, tipo, nome):
    async with a.fabrica() as s:
        s.add(Parada(
            id_do_dia=a.dados["dias"][numero], ordem_no_dia=3, nome_da_parada=nome, cidade="Bruxelles", pais="Bélgica",
            horario_visita="ainda_nao_verificado", tipo_da_parada=tipo,
            origem_da_hospedagem="informada" if tipo == "hospedagem" else None,
        ))
        await s.commit()


def test_A08_hotel_definido_pela_pessoa_durante_a_busca_prevalece():
    async def caso(a):
        async def pessoa(_cidade):
            await _inserir_no_dia(a, 4, "hospedagem", "Hotel da pessoa")

        a.google.gancho = pessoa
        resposta = await a.preencher()
        assert resposta.status_code == 200 and resposta.json()["preenchidas"] == [], resposta.text
        assert [h for h in hoteis(await a.paradas()) if h[0] in (4, 5)] == [(4, "Hotel da pessoa", "informada")]

    rodar(caso)


def test_A08b_parada_criada_durante_a_busca_nao_colide_na_ordem():
    async def caso(a):
        async def pessoa(_cidade):
            await _inserir_no_dia(a, 4, "livre", "Tempo livre")

        a.google.gancho = pessoa
        resposta = await a.preencher()
        assert resposta.status_code == 200 and len(resposta.json()["preenchidas"]) == 1, resposta.text
        assert [linha[2] for linha in await a.paradas() if linha[1] == 4] == [1, 2, 3, 4]

    rodar(caso)


def test_A09_A10_cota_do_google_acaba_no_meio():
    async def caso(a):
        corpo = (await a.preencher()).json()
        assert [p["cidade"] for p in corpo["preenchidas"]] == ["Bruxelles"], corpo
        assert [(p["cidade"], p["motivo"]) for p in corpo["pendentes"]] == [("Bruges", "cota_do_google"), ("Amsterdam", "cota_do_google")]
        antes, buscas = await a.paradas(), len(a.google.buscas())
        outra = await a.preencher()
        assert outra.status_code == 200 and outra.json()["preenchidas"] == []
        assert {p["motivo"] for p in outra.json()["pendentes"]} == {"cota_do_google"}
        assert await a.paradas() == antes and len(a.google.buscas()) == buscas

    rodar(caso, semente={"hoteis": (1,)}, viagen_limite_google_chamadas_dia=1)


@pytest.mark.parametrize("modo", ["500", "timeout"])
def test_A11_google_fora_nao_grava_e_nao_e_erro_http(modo):
    async def caso(a):
        a.google.modo = modo
        antes = await a.paradas()
        resposta = await a.preencher()
        assert resposta.status_code == 200, resposta.text
        assert [p["motivo"] for p in resposta.json()["pendentes"]] == ["google_indisponivel"]
        assert await a.paradas() == antes
        a.google.modo = "ok"  # falha transitória não fica em memória: a abertura seguinte tenta de novo
        assert len((await a.preencher()).json()["preenchidas"]) == 1

    rodar(caso)


@pytest.mark.parametrize("modo", ["vazio", "outra_cidade", "nao_hotel", "sem_coordenada", "aeroporto"])
def test_A12_resultado_imprestavel_nao_vira_hotel(modo):
    async def caso(a):
        a.google.modo = modo
        antes = await a.paradas()
        for _ in range(2):
            corpo = (await a.preencher()).json()
            assert corpo["preenchidas"] == [] and [p["motivo"] for p in corpo["pendentes"]] == ["nenhum_hotel_confirmado"], corpo
        assert await a.paradas() == antes and a.google.buscas() == ["Bruxelles"], "reabrir a tela não paga de novo"

    rodar(caso)


def test_A13_falha_em_um_bloco_nao_impede_os_outros():
    async def caso(a):
        a.google.por_cidade = {"Bruges": "vazio"}
        corpo = (await a.preencher()).json()
        assert [p["cidade"] for p in corpo["preenchidas"]] == ["Bruxelles", "Amsterdam"], corpo
        assert [(p["cidade"], p["motivo"]) for p in corpo["pendentes"]] == [("Bruges", "nenhum_hotel_confirmado")]
        assert [h[0] for h in hoteis(await a.paradas())] == [1, 4, 7]

    rodar(caso, semente={"hoteis": (1,)})


def test_A14_sem_token_401_e_conta_alheia_404():
    async def caso(a):
        outra = await a.nova()
        rota = f"/viagens/{a.dados['viagem']}/propostas/{a.dados['proposta']}/hospedagens/faltantes"
        assert (await a.api.post(rota)).status_code == 401
        assert (await a.api.post(rota, headers=a.cabecalho(outra))).status_code == 404
        assert a.google.chamadas == []

    rodar(caso)


@pytest.mark.parametrize(
    "status, atual, esperado",
    [("aprovado", True, 200), ("aprovado", False, 409), ("bloqueado", False, 409), ("rascunho", False, 200)],
)
def test_A15_situacao_da_proposta(status, atual, esperado):
    async def caso(a):
        resposta = await a.preencher()
        assert resposta.status_code == esperado, resposta.text
        if esperado == 409:
            assert a.google.chamadas == [] and len(hoteis(await a.paradas())) == 3

    rodar(caso, semente={"status": status, "atual": atual})


def test_I05_erro_na_gravacao_do_segundo_bloco_desfaz_tudo(monkeypatch):
    original = preencher_hospedagens.ParadaRepository.adicionar
    vezes = []

    async def falhar_na_segunda(self, parada):
        vezes.append(1)
        if len(vezes) == 2:
            raise RuntimeError("t20: falha provocada")
        return await original(self, parada)

    monkeypatch.setattr(preencher_hospedagens.ParadaRepository, "adicionar", falhar_na_segunda)

    async def caso(a):
        antes = await a.paradas()
        try:
            resposta = await a.preencher()
            assert resposta.status_code >= 500
        except RuntimeError:
            pass  # o transporte em memória repassa a exceção não tratada
        assert await a.paradas() == antes
        assert (await a.preencher()).status_code == 200, "a trava em memória precisa ser solta após o erro"

    rodar(caso, semente={"hoteis": (1,)})


@pytest.mark.parametrize("ordem_da_vaga", [1, 2])
def test_G_integrity_segunda_rodada_da_geracao_com_ordem_ocupada(ordem_da_vaga):
    """O IntegrityError do log real: a vaga guarda a ordem da resposta da IA, que outra parada já ocupa no dia."""

    from app.ia.orquestrador import GeracaoDeRoteiroServico, _dias_gravados, _Vaga
    from app.ia.prompts.saida import ParadaSubstituta

    async def caso(a):
        servico = GeracaoDeRoteiroServico(a.fabrica, a.conf)
        async with a.fabrica() as s:
            gerados = await _dias_gravados(s, a.dados["proposta"])
        vaga = _Vaga(None, 4, ordem_da_vaga, "restaurante", "Recusado", "Bruxelles", "Bélgica", time(19), time(20), a.dados["dias"][4])
        nova = ParadaSubstituta(
            numero_do_dia=4, ordem_no_dia=ordem_da_vaga, tipo_da_parada="restaurante", nome_da_parada="Hotel t20 Bruxelles",
            atividade_principal="jantar", comentario="estimativa",
        )
        a.google.por_cidade = {}
        a.google.lugar_original = a.google.lugar
        a.google.lugar = lambda cidade, **t: a.google.lugar_original(cidade, types=["restaurant"], primaryType="restaurant")
        trocadas, editado = await servico._aplicar_substitutas(
            a.dados["usuario"], a.dados["viagem"], a.dados["proposta"], gerados, [(vaga, nova)]
        )
        assert not editado and len(trocadas) == 1, (trocadas, editado, a.google.chamadas)
        assert sorted(linha[2] for linha in await a.paradas() if linha[1] == 4) == [1, 2, 3]

    rodar(caso, semente={"hoteis": (1, 6, 7)})


@pytest.mark.parametrize("grafia", ["Bruxelas", "Brussel", "Bruxelles"])
def test_A19_check_in_deslocado_em_outra_grafia_nao_gera_segundo_hotel(grafia):
    async def corpo():
        async with ambiente() as a:
            latitude, longitude, pais, sigla = CIDADES["Bruxelles"]
            async with a.fabrica() as s:
                lugar = Lugar(
                    id_google=f"{MARCA}vespera-{uuid.uuid4().hex[:8]}", nome_do_lugar="Hotel t20 véspera", endereco_completo="Rua t20",
                    cidade=grafia, pais=pais, sigla_do_pais=sigla, latitude=Decimal(str(latitude)), longitude=Decimal(str(longitude)),
                    tipo_busca="busca_de_texto_no_google",
                )
                s.add(lugar)
                await s.flush()
                s.add(Parada(
                    id_do_dia=a.dados["dias"][3], ordem_no_dia=9, id_lugar=lugar.id, nome_da_parada="Hotel t20 véspera",
                    cidade=grafia, pais=pais, horario_visita="ainda_nao_verificado", tipo_da_parada="hospedagem",
                    origem_da_hospedagem="informada",
                ))
                await s.commit()
            antes = await paradas(a.fabrica, a.dados["proposta"])
            resposta = await a.preencher()
            assert resposta.status_code == 200, resposta.text
            assert resposta.json()["preenchidas"] == [] and a.google.chamadas == []
            assert await paradas(a.fabrica, a.dados["proposta"]) == antes

    asyncio.run(corpo())
