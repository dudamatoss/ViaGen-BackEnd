"""Tetos de tamanho e de negócio dos contratos de entrada (AUD-09, AUD-10, AUD-15, AUD-23, AUD-17).

Só schema, sem banco. Os valores são os padrões de `Limites` (`app/configuracao.py`).
"""

from datetime import date, timedelta

import pytest
from pydantic import ValidationError
from pydantic_core import PydanticCustomError

from app.configuracao import Limites, limites
from app.esquemas.assistente import PedidoDoAssistente
from app.esquemas.destino import AtualizacaoDeDestino, CadastroDeDestino
from app.esquemas.mensagem import CadastroDeMensagem
from app.esquemas.parada import CadastroDeParada
from app.esquemas.proposta import AtualizacaoDeProposta, CadastroDeProposta
from app.esquemas.trajeto import CadastroDeTrajeto
from app.esquemas.usuario import AtualizacaoDeUsuario, CadastroDeUsuario, CredenciaisDeAcesso
from app.esquemas.viagem import AtualizacaoDeViagem, CadastroDeViagem
from app.senhas_comuns import senha_aceita_no_cadastro, senha_comum

import uuid


def _viagem(**extras):
    dados = {
        "local_de_partida": "São Paulo",
        "quantidade_de_dias": 4,
        "quantidade_de_viajantes": 2,
        "data_de_inicio": (date.today() + timedelta(days=30)).isoformat(),
        "faixa_de_orcamento": "nao_definido",
    }
    dados.update(extras)
    return dados


def _usuario(**extras):
    dados = {
        "nome_completo": "Pessoa de Exemplo",
        "email": "pessoa@exemplo.com",
        "senha": "uma-frase-de-exemplo",
        "data_aceite_termos": "2026-11-03T19:00:00Z",
    }
    dados.update(extras)
    return dados


def _campos(erro: ValidationError) -> set[str]:
    return {".".join(str(parte) for parte in item["loc"]) for item in erro.errors()}


def test_padroes_dos_limites_sao_os_aprovados():
    teto = Limites(_env_file=None)

    assert teto.viagen_limite_dias_maximo == 30
    assert teto.viagen_limite_viajantes_maximo == 50
    assert teto.viagen_limite_destinos_por_viagem == 10
    assert teto.viagen_limite_pontos_por_destino == 20
    assert teto.viagen_limite_data_anos_a_frente == 2
    assert teto.viagen_limite_corpo_bytes == 65536
    assert teto.viagen_limite_login_falhas == 5
    assert teto.viagen_limite_login_janela_minutos == 15
    assert teto.viagen_limite_assistente_turnos_dia == 30
    assert teto.viagen_limite_geracoes_dia == 5
    assert teto.viagen_limite_geracoes_simultaneas == 1
    assert teto.viagen_limite_google_chamadas_dia == 100


def test_limites_se_sobrescrevem_por_variavel_de_ambiente(monkeypatch):
    monkeypatch.setenv("VIAGEN_LIMITE_DIAS_MAXIMO", "15")
    monkeypatch.setenv("VIAGEN_LIMITE_GERACOES_DIA", "2")

    teto = Limites(_env_file=None)

    assert teto.viagen_limite_dias_maximo == 15
    assert teto.viagen_limite_geracoes_dia == 2


def test_limite_fora_da_faixa_segura_e_recusado(monkeypatch):
    monkeypatch.setenv("VIAGEN_LIMITE_CORPO_BYTES", "999999999999")

    with pytest.raises(ValidationError):
        Limites(_env_file=None)


@pytest.mark.parametrize("dias,aceito", [(1, True), (30, True), (0, False), (31, False), (100000, False), (10**9, False), (2**31, False)])
def test_dias_da_viagem_vao_de_1_a_30(dias, aceito):
    if aceito:
        assert CadastroDeViagem.model_validate(_viagem(quantidade_de_dias=dias)).quantidade_de_dias == dias
        return
    with pytest.raises(ValidationError) as erro:
        CadastroDeViagem.model_validate(_viagem(quantidade_de_dias=dias))
    assert _campos(erro.value) == {"quantidade_de_dias"}


@pytest.mark.parametrize("pessoas,aceito", [(1, True), (50, True), (0, False), (51, False), (10**9, False)])
def test_viajantes_vao_de_1_a_50(pessoas, aceito):
    if aceito:
        CadastroDeViagem.model_validate(_viagem(quantidade_de_viajantes=pessoas))
        return
    with pytest.raises(ValidationError):
        CadastroDeViagem.model_validate(_viagem(quantidade_de_viajantes=pessoas))


def test_data_de_criacao_fica_entre_hoje_e_dois_anos():
    hoje = date.today()

    assert CadastroDeViagem.model_validate(_viagem(data_de_inicio=hoje.isoformat()))
    assert CadastroDeViagem.model_validate(_viagem(data_de_inicio=(hoje + timedelta(days=700)).isoformat()))
    for data in ("2001-01-01", "9999-12-31", (hoje + timedelta(days=800)).isoformat(), (hoje - timedelta(days=5)).isoformat()):
        with pytest.raises(ValidationError) as erro:
            CadastroDeViagem.model_validate(_viagem(data_de_inicio=data))
        assert erro.value.errors()[0]["type"] == "data_fora_da_faixa"


def test_patch_so_valida_o_que_vier_e_aceita_viagem_antiga():
    assert AtualizacaoDeViagem.model_validate({"observacoes": "mudou"}).campos_informados() == {"observacoes": "mudou"}
    # data antiga (viagem em andamento ou passada) segue editável; só o estouro é recusado
    assert AtualizacaoDeViagem.model_validate({"data_de_inicio": "2020-05-01"})
    for corpo in ({"data_de_inicio": "9999-12-31"}, {"data_de_inicio": "1999-12-31"}, {"quantidade_de_dias": 31}, {"quantidade_de_viajantes": 51}):
        with pytest.raises(ValidationError):
            AtualizacaoDeViagem.model_validate(corpo)


def test_proposta_dia_e_destino_seguem_o_teto_de_dias_e_a_faixa_de_datas():
    assert CadastroDeProposta.model_validate({"data_inicio": "2026-12-01", "quantidade_de_dias": 30})
    for corpo in (
        {"data_inicio": "2026-12-01", "quantidade_de_dias": 31},
        {"data_inicio": "9999-12-31", "quantidade_de_dias": 3},
    ):
        with pytest.raises(ValidationError):
            CadastroDeProposta.model_validate(corpo)
    with pytest.raises(ValidationError):
        AtualizacaoDeProposta.model_validate({"data_inicio": "9999-12-31"})
    assert CadastroDeDestino(nome_destino="Paris", quantidade_de_dias=30)
    with pytest.raises(ValidationError):
        CadastroDeDestino(nome_destino="Paris", quantidade_de_dias=31)
    with pytest.raises(ValidationError):
        AtualizacaoDeDestino(quantidade_de_dias=31)


def test_pontos_por_destino_ate_20():
    def ponto(numero):
        return {"nome": f"Ponto {numero}", "id_google": f"ChIJ{numero}"}

    assert len(CadastroDeDestino.model_validate({"nome_destino": "Roma", "pontos": [ponto(n) for n in range(20)]}).pontos) == 20
    with pytest.raises(ValidationError) as erro:
        CadastroDeDestino.model_validate({"nome_destino": "Roma", "pontos": [ponto(n) for n in range(21)]})
    assert _campos(erro.value) == {"pontos"}
    with pytest.raises(ValidationError):
        AtualizacaoDeDestino.model_validate({"pontos": [ponto(n) for n in range(21)]})


TETOS_DE_TEXTO = [
    (CadastroDeUsuario, _usuario, "nome_completo", 120),
    (CadastroDeUsuario, _usuario, "telefone", 32),
    (CadastroDeUsuario, _usuario, "pais_onde_mora", 80),
    (CadastroDeViagem, _viagem, "local_de_partida", 200),
    (CadastroDeViagem, _viagem, "atracoes", 2000),
    (CadastroDeViagem, _viagem, "observacoes", 2000),
    (CadastroDeViagem, _viagem, "resumo_do_roteiro", 500),
]


@pytest.mark.parametrize("modelo,base,campo,teto", TETOS_DE_TEXTO)
def test_texto_aceita_o_teto_e_recusa_um_a_mais(modelo, base, campo, teto):
    assert modelo.model_validate(base(**{campo: "a" * teto}))
    with pytest.raises(ValidationError) as erro:
        modelo.model_validate(base(**{campo: "a" * (teto + 1)}))
    assert _campos(erro.value) == {campo}


def test_tetos_de_mensagem_parada_trajeto_e_assistente():
    assert CadastroDeMensagem(quem_escreveu="usuario", texto_da_mensagem="a" * 4000)
    with pytest.raises(ValidationError):
        CadastroDeMensagem(quem_escreveu="usuario", texto_da_mensagem="a" * 4001)
    with pytest.raises(ValidationError):
        PedidoDoAssistente(texto="a" * 4001)
    with pytest.raises(ValidationError):
        CadastroDeParada(ordem_no_dia=1, nome_da_parada="a" * 201, cidade="Roma", pais="Itália")
    with pytest.raises(ValidationError):
        CadastroDeParada(ordem_no_dia=201, nome_da_parada="Coliseu", cidade="Roma", pais="Itália")
    saida, chegada = uuid.uuid4(), uuid.uuid4()
    assert CadastroDeTrajeto(id_saida=saida, id_chegada=chegada, distancia_em_metros=2_000_000_000)
    with pytest.raises(ValidationError):
        CadastroDeTrajeto(id_saida=saida, id_chegada=chegada, distancia_em_metros=2**31)
    with pytest.raises(ValidationError):
        CadastroDeTrajeto(id_saida=saida, id_chegada=chegada, tempo_em_segundos=10**12)


def test_caractere_nulo_e_recusado_em_qualquer_texto_e_dentro_de_listas():
    with pytest.raises(ValidationError) as erro:
        CadastroDeViagem.model_validate(_viagem(local_de_partida="Sao\x00Paulo"))
    assert erro.value.errors()[0]["type"] == "caractere_nulo"
    with pytest.raises(ValidationError):
        CadastroDeUsuario.model_validate(_usuario(nome_completo="\x00"))
    with pytest.raises(ValidationError):
        PedidoDoAssistente.model_validate({"texto": "oi\x00"})
    with pytest.raises(ValidationError):
        CadastroDeDestino.model_validate(
            {"nome_destino": "Roma", "pontos": [{"nome": "Ponto\x00", "id_google": "ChIJ1"}]}
        )
    with pytest.raises(ValidationError):
        CadastroDeMensagem.model_validate({"quem_escreveu": "usuario", "texto_da_mensagem": "a\x00b"})


def test_link_da_capa_so_aceita_https_limpo():
    assert CadastroDeViagem.model_validate(_viagem(link_da_imagem_de_capa="https://exemplo.test/capa.png"))
    for publico in ("https://cdn.exemplo.com.br/a/b.jpg?x=1", "https://images.example.org:8443/capa.png", "https://xn--caf-dma.example.com/c.png"):
        assert CadastroDeViagem.model_validate(_viagem(link_da_imagem_de_capa=publico))
    assert CadastroDeViagem.model_validate(_viagem(link_da_imagem_de_capa="")).link_da_imagem_de_capa is None
    ruins = [
        "javascript:alert(1)",
        "data:image/png;base64,AAAA",
        "http://exemplo.test/capa.png",
        "//exemplo.test/capa.png",
        "https://usuario:senha@exemplo.test/capa.png",
        "https:///sem-host",
        "ftp://exemplo.test/capa.png",
        "https://exemplo.test/com espaco.png",
        "https://exemplo.test/" + "a" * 2048,
        # O6: IP literal, localhost e nomes internos
        "https://127.0.0.1/capa.png",
        "https://10.0.0.5/capa.png",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/capa.png",
        "https://[2001:db8::1]/capa.png",
        "https://localhost/capa.png",
        "https://LOCALHOST./capa.png",
        "https://intranet/capa.png",
        "https://servidor.local/capa.png",
        "https://servidor.internal/capa.png",
        "https://painel.corp/capa.png",
        "https://2130706433/capa.png",
        "https://127.1/capa.png",
    ]
    for link in ruins:
        with pytest.raises(ValidationError) as erro:
            CadastroDeViagem.model_validate(_viagem(link_da_imagem_de_capa=link))
        assert _campos(erro.value) == {"link_da_imagem_de_capa"}, link
    with pytest.raises(ValidationError):
        AtualizacaoDeViagem.model_validate({"link_da_imagem_de_capa": "javascript:alert(1)"})
    assert AtualizacaoDeViagem.model_validate({"link_da_imagem_de_capa": None}).link_da_imagem_de_capa is None


def test_caminho_da_foto_e_nulo_https_ou_caminho_relativo_simples():
    for bom in ("fotos/perfil", "perfil.png", "https://cdn.exemplo.test/p.png", None, ""):
        assert CadastroDeUsuario.model_validate(_usuario(caminho_da_foto=bom))
    for ruim in ("../segredo", "/etc/passwd", "javascript:alert(1)", "http://exemplo.test/p.png", "a b", "fotos//perfil", "C:\\x", "a" * 501):
        with pytest.raises(ValidationError) as erro:
            CadastroDeUsuario.model_validate(_usuario(caminho_da_foto=ruim))
        assert _campos(erro.value) == {"caminho_da_foto"}, ruim
    with pytest.raises(ValidationError):
        AtualizacaoDeUsuario.model_validate({"caminho_da_foto": "../x"})


def test_senha_tem_teto_de_128_no_cadastro_e_no_login():
    assert CadastroDeUsuario.model_validate(_usuario(senha="xK9#mQ2vLp" * 12 + "ab"))  # 122
    assert CredenciaisDeAcesso(email="pessoa@exemplo.com", senha="a1B!" * 32)  # 128
    for modelo, dados in (
        (CadastroDeUsuario, _usuario(senha="xK9#mQ2vLp" * 13)),
        (CredenciaisDeAcesso, {"email": "pessoa@exemplo.com", "senha": "a" * 129}),
    ):
        with pytest.raises(ValidationError) as erro:
            modelo.model_validate(dados)
        assert _campos(erro.value) == {"senha"}


@pytest.mark.parametrize("senha", ["12345678", "123456789", "password", "Password1", "senha123", "qwertyui", "aaaaaaaa", "abcdefgh", "12345678a", "Corinthians2024", "p@ssw0rd", "abcabcabc"])
def test_cadastro_recusa_senhas_comuns(senha):
    with pytest.raises(ValidationError) as erro:
        CadastroDeUsuario.model_validate(_usuario(senha=senha))
    assert erro.value.errors()[0]["type"] == "senha_fraca"
    assert senha_comum(senha)


def test_cadastro_recusa_senha_igual_ao_email_ou_ao_nome():
    with pytest.raises(ValidationError) as erro:
        CadastroDeUsuario.model_validate(_usuario(senha="pessoa@exemplo.com"))
    assert erro.value.errors()[0]["type"] == "senha_fraca"
    with pytest.raises(ValidationError):
        CadastroDeUsuario.model_validate(_usuario(nome_completo="Joaquim Santos", senha="joaquimsantos"))
    assert not senha_aceita_no_cadastro("pessoa@exemplo.com", "pessoa@exemplo.com", None)
    assert senha_aceita_no_cadastro("cavalo-bateria-grampo", "pessoa@exemplo.com", "Pessoa")


def test_login_nao_aplica_a_politica_de_senhas_comuns():
    # conta antiga com senha fraca precisa continuar entrando
    assert CredenciaisDeAcesso(email="pessoa@exemplo.com", senha="12345678").senha == "12345678"


def test_limites_do_processo_batem_com_os_padroes_do_schema():
    assert limites().viagen_limite_dias_maximo == 30


def test_teto_da_data_e_hoje_mais_2_anos_no_calendario_e_o_dia_seguinte_e_recusado():
    from app.esquemas.tipos import somar_anos

    hoje = date.today()
    teto = somar_anos(hoje, 2)

    assert CadastroDeViagem.model_validate(_viagem(data_de_inicio=teto.isoformat()))
    with pytest.raises(ValidationError) as erro:
        CadastroDeViagem.model_validate(_viagem(data_de_inicio=(teto + timedelta(days=1)).isoformat()))
    assert erro.value.errors()[0]["type"] == "data_fora_da_faixa"
    assert (teto - hoje).days in (730, 731)  # 2 anos de calendário, não 366 x 2 = 732


def test_soma_de_anos_trata_29_de_fevereiro():
    from app.esquemas.tipos import somar_anos

    assert somar_anos(date(2028, 2, 29), 2) == date(2030, 2, 28)
    assert somar_anos(date(2028, 2, 29), 4) == date(2032, 2, 29)
    assert somar_anos(date(2026, 11, 17), 2) == date(2028, 11, 17)


def test_fronteira_exata_com_o_relogio_em_29_de_fevereiro(monkeypatch):
    import app.esquemas.tipos as tipos

    class _Hoje(date):
        @classmethod
        def today(cls):
            return date(2028, 2, 29)

    monkeypatch.setattr(tipos, "date", _Hoje)

    assert tipos.dia_na_faixa_de_criacao(date(2030, 2, 28)) == date(2030, 2, 28)  # hoje + 2 anos
    with pytest.raises(PydanticCustomError):
        tipos.dia_na_faixa_de_criacao(date(2030, 3, 1))  # +1 dia
    assert tipos.dia_na_faixa_de_criacao(date(2028, 2, 28))  # tolerância de ontem
    with pytest.raises(Exception):
        tipos.dia_na_faixa_de_criacao(date(2028, 2, 27))


def test_data_da_alteracao_tem_o_mesmo_teto_da_criacao_e_piso_de_2000():
    from app.esquemas.tipos import dia_na_faixa_de_criacao, somar_anos

    teto = somar_anos(date.today(), 2)

    # fronteira: hoje + 2 anos passa na alteração e na criação; o dia seguinte não passa em nenhuma
    assert AtualizacaoDeViagem.model_validate({"data_de_inicio": teto.isoformat()})
    assert dia_na_faixa_de_criacao(teto) == teto
    with pytest.raises(ValidationError) as erro:
        AtualizacaoDeViagem.model_validate({"data_de_inicio": (teto + timedelta(days=1)).isoformat()})
    assert erro.value.errors()[0]["type"] == "data_fora_da_faixa"
    with pytest.raises(PydanticCustomError):
        dia_na_faixa_de_criacao(teto + timedelta(days=1))
    # o que a alteração antes aceitava (teto + 30 dias) e a IA recusava agora é recusado
    with pytest.raises(ValidationError):
        AtualizacaoDeViagem.model_validate({"data_de_inicio": (teto + timedelta(days=30)).isoformat()})
    # piso de 2000-01-01 mantido: viagem antiga segue editável
    assert AtualizacaoDeViagem.model_validate({"data_de_inicio": "2000-01-01"})
    assert AtualizacaoDeViagem.model_validate({"data_de_inicio": "2020-05-01"})
    with pytest.raises(ValidationError):
        AtualizacaoDeViagem.model_validate({"data_de_inicio": "1999-12-31"})


def test_alteracao_de_viagem_aceita_exatamente_o_que_a_ia_aceita():
    """R4: o PATCH não grava uma data que `viagem_fora_dos_limites` recusaria depois."""

    from app.esquemas.tipos import somar_anos
    from app.servicos.contexto_da_viagem import ContextoDaViagem, ViagemDoContexto
    from app.ia.validacao import viagem_fora_dos_limites

    def recusada_pela_ia(inicio):
        viagem = ViagemDoContexto(
            id=uuid.uuid4(),
            local_de_partida="SP",
            lugar_de_partida=None,
            quantidade_de_dias=3,
            quantidade_de_viajantes=2,
            data_de_inicio=inicio,
            data_de_termino=inicio + timedelta(days=2),
            faixa_de_orcamento="nao_definido",
            moeda="BRL",
            atracoes=None,
            observacoes=None,
            resumo_do_roteiro=None,
        )
        contexto = ContextoDaViagem(preferencias=None, viagem=viagem, destinos=[], proposta=None, ausencias=[])
        return viagem_fora_dos_limites(contexto)

    teto = somar_anos(date.today(), 2)
    for dia, aceita_pelo_patch in ((teto, True), (teto + timedelta(days=1), False), (teto + timedelta(days=30), False)):
        try:
            AtualizacaoDeViagem.model_validate({"data_de_inicio": dia.isoformat()})
            aceito = True
        except ValidationError:
            aceito = False
        assert aceito is aceita_pelo_patch
        assert recusada_pela_ia(dia) is (not aceita_pelo_patch)


def test_data_de_um_dia_do_roteiro_pode_passar_do_teto_ate_a_duracao_maxima():
    from app.esquemas.dia_roteiro import AtualizacaoDeDiaRoteiro, CadastroDeDiaRoteiro
    from app.esquemas.tipos import somar_anos

    teto = somar_anos(date.today(), 2)

    ultimo = teto + timedelta(days=30)
    assert CadastroDeDiaRoteiro(numero_do_dia=30, data_dia=ultimo)
    assert AtualizacaoDeDiaRoteiro(data_dia=ultimo)
    with pytest.raises(ValidationError):
        CadastroDeDiaRoteiro(numero_do_dia=30, data_dia=ultimo + timedelta(days=1))
    # a data de início de uma proposta segue o teto estrito
    assert CadastroDeProposta.model_validate({"data_inicio": teto.isoformat(), "quantidade_de_dias": 3})
    with pytest.raises(ValidationError):
        CadastroDeProposta.model_validate({"data_inicio": (teto + timedelta(days=1)).isoformat(), "quantidade_de_dias": 3})


def test_dia_de_proposta_antiga_perto_do_fim_do_calendario_vira_limite_de_negocio_e_nao_500():
    from app.erros import LimiteDeNegocio
    from app.modelos.proposta import Proposta
    from app.servicos.dia_roteiro import _exigir_data_coerente

    proposta = Proposta(id=uuid.uuid4(), id_da_viagem=uuid.uuid4(), data_inicio=date(9999, 12, 31), quantidade_de_dias=3)

    with pytest.raises(LimiteDeNegocio):
        _exigir_data_coerente(proposta, 5, date(9999, 12, 31))
