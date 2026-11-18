"""Contadores de uso em memória (AUD-02). Relógio falso, sem banco e sem rede."""

import logging

import pytest

from app.configuracao import Limites
from app.erros import LimiteExcedido
from app.limitador import (
    CATEGORIA_ASSISTENTE,
    CATEGORIA_GERACAO,
    CATEGORIA_GOOGLE,
    Limitador,
)


class _Relogio:
    def __init__(self) -> None:
        self.agora = 1000.0

    def __call__(self) -> float:
        return self.agora

    def passar(self, segundos: float) -> None:
        self.agora += segundos


def _limitador(**limites) -> tuple[Limitador, _Relogio]:
    relogio = _Relogio()
    return Limitador(Limites(_env_file=None, **limites), relogio), relogio


def _falhar(limitador: Limitador, email: str, vezes: int) -> None:
    for _ in range(vezes):
        limitador.verificar_login(email)
        limitador.registrar_falha_de_login(email)


def _espera(limitador: Limitador, email: str) -> int:
    with pytest.raises(LimiteExcedido) as erro:
        limitador.verificar_login(email)
    return erro.value.espera


def test_devolver_libera_o_ultimo_uso_gasto():
    limitador, _ = _limitador(viagen_limite_geracoes_dia=1)
    limitador.consumir("u", CATEGORIA_GERACAO, 1)
    with pytest.raises(LimiteExcedido):
        limitador.consumir("u", CATEGORIA_GERACAO, 1)
    limitador.devolver("u", CATEGORIA_GERACAO)
    limitador.consumir("u", CATEGORIA_GERACAO, 1)
    limitador.devolver("u", CATEGORIA_GERACAO)
    limitador.devolver("u", CATEGORIA_GERACAO)  # sem uso: não falha
    assert limitador.usos("u", CATEGORIA_GERACAO) == 0


def test_login_tolera_4_falhas_e_o_5o_erro_ativa_o_atraso():
    limitador, _ = _limitador()

    _falhar(limitador, "pessoa@exemplo.com", 4)
    limitador.verificar_login("pessoa@exemplo.com")
    limitador.registrar_falha_de_login("pessoa@exemplo.com")

    assert _espera(limitador, "pessoa@exemplo.com") == 30


def test_atraso_cresce_a_cada_falha_e_tem_teto():
    # janela de 24 h só para a contagem não expirar durante o teste de crescimento
    limitador, relogio = _limitador(viagen_limite_login_janela_minutos=1440)
    email = "pessoa@exemplo.com"
    _falhar(limitador, email, 5)
    esperas = [_espera(limitador, email)]

    for _ in range(8):
        relogio.passar(esperas[-1] + 1)
        limitador.verificar_login(email)
        limitador.registrar_falha_de_login(email)
        esperas.append(_espera(limitador, email))

    assert esperas[:4] == [30, 60, 120, 240]
    assert esperas == sorted(esperas)
    assert max(esperas) == 900  # sem bloqueio permanente: o atraso para de crescer


def test_tentativa_durante_o_atraso_nao_conta_como_nova_falha():
    limitador, relogio = _limitador()
    email = "pessoa@exemplo.com"
    _falhar(limitador, email, 5)

    for _ in range(20):
        with pytest.raises(LimiteExcedido):
            limitador.verificar_login(email)
    relogio.passar(31)
    limitador.verificar_login(email)  # o atraso de 30 s acabou, e as 20 tentativas não o alongaram

    limitador.registrar_falha_de_login(email)
    assert _espera(limitador, email) == 60


def test_retry_after_diminui_com_o_tempo():
    limitador, relogio = _limitador()
    _falhar(limitador, "a@b.co", 5)

    primeira = _espera(limitador, "a@b.co")
    relogio.passar(10)

    assert _espera(limitador, "a@b.co") == primeira - 10


def test_login_certo_zera_a_contagem():
    limitador, _ = _limitador()
    email = "pessoa@exemplo.com"
    _falhar(limitador, email, 4)

    limitador.registrar_sucesso_de_login(email)
    _falhar(limitador, email, 4)

    limitador.verificar_login(email)


def test_sem_nova_falha_o_atraso_acaba_e_a_contagem_decai_com_a_janela():
    limitador, relogio = _limitador()
    email = "pessoa@exemplo.com"
    for _ in range(8):
        limitador.registrar_falha_de_login(email)  # atraso de 240 s

    relogio.passar(15 * 60 + 241)

    limitador.verificar_login(email)
    limitador.registrar_falha_de_login(email)
    limitador.verificar_login(email)  # recomeçou: 1 falha na janela


def test_falhas_antigas_saem_da_janela_de_15_minutos():
    limitador, relogio = _limitador()
    email = "pessoa@exemplo.com"
    _falhar(limitador, email, 4)
    relogio.passar(16 * 60)

    limitador.registrar_falha_de_login(email)

    limitador.verificar_login(email)  # 1 falha na janela, não 5


def test_chave_do_login_ignora_maiusculas_e_espacos_e_nao_afeta_outros_emails():
    limitador, _ = _limitador()
    _falhar(limitador, "Pessoa@Exemplo.com", 5)

    assert _espera(limitador, " pessoa@exemplo.com ") == 30
    limitador.verificar_login("outra@exemplo.com")


def test_cadastro_limita_por_email_e_no_total_por_hora():
    limitador, relogio = _limitador(viagen_limite_cadastro_por_email_hora=2, viagen_limite_cadastro_global_hora=3)

    limitador.registrar_cadastro("a@b.co")
    limitador.registrar_cadastro("A@b.co")
    with pytest.raises(LimiteExcedido) as por_email:
        limitador.registrar_cadastro("a@b.co")
    limitador.registrar_cadastro("c@d.co")
    with pytest.raises(LimiteExcedido) as global_:
        limitador.registrar_cadastro("e@f.co")

    assert 0 < por_email.value.espera <= 3600
    assert 0 < global_.value.espera <= 3600
    relogio.passar(3601)
    limitador.registrar_cadastro("a@b.co")


def test_cota_diaria_por_usuario_e_por_categoria():
    limitador, relogio = _limitador(viagen_limite_google_chamadas_dia=3)

    for _ in range(3):
        limitador.consumir("u1", CATEGORIA_GOOGLE, 3)
    with pytest.raises(LimiteExcedido) as erro:
        limitador.consumir("u1", CATEGORIA_GOOGLE, 3)
    limitador.consumir("u2", CATEGORIA_GOOGLE, 3)  # outro usuário
    limitador.consumir("u1", CATEGORIA_ASSISTENTE, 3)  # outra categoria

    assert limitador.usos("u1", CATEGORIA_GOOGLE) == 3
    assert erro.value.espera == 24 * 3600
    relogio.passar(24 * 3600 + 1)
    limitador.consumir("u1", CATEGORIA_GOOGLE, 3)


def test_cota_usa_o_maior_entre_a_memoria_e_o_banco():
    limitador, _ = _limitador()

    with pytest.raises(LimiteExcedido):
        limitador.consumir("u1", CATEGORIA_ASSISTENTE, 30, ja_usado=30)
    limitador.consumir("u1", CATEGORIA_ASSISTENTE, 30, ja_usado=29)
    with pytest.raises(LimiteExcedido):
        limitador.consumir("u1", CATEGORIA_ASSISTENTE, 30, ja_usado=30)


def test_apagar_viagem_nao_devolve_a_cota_dentro_do_processo():
    limitador, _ = _limitador()
    for _ in range(5):
        limitador.consumir("u1", CATEGORIA_GERACAO, 5, ja_usado=0)

    with pytest.raises(LimiteExcedido):
        limitador.consumir("u1", CATEGORIA_GERACAO, 5, ja_usado=0)  # o banco já não vê as gerações apagadas


def test_so_uma_geracao_por_usuario_ao_mesmo_tempo():
    limitador, _ = _limitador()

    with limitador.geracao_em_andamento("u1"):
        with pytest.raises(LimiteExcedido):
            with limitador.geracao_em_andamento("u1"):
                pass
        with limitador.geracao_em_andamento("u2"):
            pass
    with limitador.geracao_em_andamento("u1"):
        pass


def test_geracao_simultanea_libera_a_vaga_mesmo_com_erro():
    limitador, _ = _limitador()

    with pytest.raises(RuntimeError):
        with limitador.geracao_em_andamento("u1"):
            raise RuntimeError("falha")

    with limitador.geracao_em_andamento("u1"):
        pass


def test_simultaneas_configuraveis():
    limitador, _ = _limitador(viagen_limite_geracoes_simultaneas=2)

    with limitador.geracao_em_andamento("u1"):
        with limitador.geracao_em_andamento("u1"):
            with pytest.raises(LimiteExcedido):
                with limitador.geracao_em_andamento("u1"):
                    pass


def test_memoria_tem_teto_de_chaves(monkeypatch):
    monkeypatch.setattr("app.limitador._MAXIMO_DE_CHAVES", 10)
    limitador, _ = _limitador()

    for numero in range(50):
        limitador.registrar_falha_de_login(f"pessoa{numero}@exemplo.com")

    assert len(limitador._falhas_par) <= 10


def test_log_de_seguranca_nao_traz_email_nem_conta(caplog):
    limitador, _ = _limitador(viagen_limite_google_chamadas_dia=1)
    email = "segredo.pessoal@exemplo.com"

    with caplog.at_level(logging.WARNING, logger="viagen.seguranca"):
        _falhar(limitador, email, 5)
        with pytest.raises(LimiteExcedido):
            limitador.verificar_login(email)
        limitador.consumir("11111111-2222-3333-4444-555555555555", CATEGORIA_GOOGLE, 1)
        with pytest.raises(LimiteExcedido):
            limitador.consumir("11111111-2222-3333-4444-555555555555", CATEGORIA_GOOGLE, 1)

    texto = caplog.text
    assert "login_limitado" in texto
    assert "cota_diaria_excedida" in texto
    assert "segredo.pessoal" not in texto
    assert "exemplo.com" not in texto
    assert "11111111-2222" not in texto


# -- Rodada 2: IP do cliente, teto por e-mail, Retry-After do banco, teto de memória -------------------


def test_atraso_e_por_email_e_ip_a_vitima_em_outro_ip_nao_e_travada():
    limitador, _ = _limitador()
    dona = "dona@exemplo.com"

    _falhar(limitador, dona, 0)  # nada ainda
    for _ in range(5):
        limitador.verificar_login(dona, "198.51.100.7")  # atacante
        limitador.registrar_falha_de_login(dona, "198.51.100.7")

    with pytest.raises(LimiteExcedido):
        limitador.verificar_login(dona, "198.51.100.7")
    limitador.verificar_login(dona, "203.0.113.20")  # a dona, de outro IP, entra normalmente
    limitador.registrar_falha_de_login(dona, "203.0.113.20")
    limitador.verificar_login(dona, "203.0.113.20")


def test_teto_por_email_contem_ataque_distribuido():
    limitador, _ = _limitador()
    dona = "dona@exemplo.com"

    for numero in range(19):  # 19 IPs diferentes, 1 falha cada: abaixo do teto de 20
        limitador.registrar_falha_de_login(dona, f"198.51.100.{numero}")
    limitador.verificar_login(dona, "203.0.113.20")

    limitador.registrar_falha_de_login(dona, "198.51.100.200")  # a 20ª, de qualquer IP

    assert _espera_com_ip(limitador, dona, "203.0.113.20") == 30  # vale até para um IP novo
    assert _espera_com_ip(limitador, dona, "198.51.100.1") == 30
    limitador.verificar_login("outra@exemplo.com", "203.0.113.20")


def _espera_com_ip(limitador, email, ip):
    with pytest.raises(LimiteExcedido) as erro:
        limitador.verificar_login(email, ip)
    return erro.value.espera


def test_teto_por_email_e_configuravel():
    limitador, _ = _limitador(viagen_limite_login_falhas_por_email=3)

    for numero in range(3):
        limitador.registrar_falha_de_login("a@b.co", f"10.0.0.{numero}")

    assert _espera_com_ip(limitador, "a@b.co", "10.0.0.99") == 30


def test_login_certo_zera_o_par_e_o_teto_do_email():
    limitador, _ = _limitador(viagen_limite_login_falhas_por_email=3)
    for numero in range(2):
        limitador.registrar_falha_de_login("a@b.co", f"10.0.0.{numero}")

    limitador.registrar_sucesso_de_login("a@b.co", "10.0.0.50")
    limitador.registrar_falha_de_login("a@b.co", "10.0.0.7")
    limitador.registrar_falha_de_login("a@b.co", "10.0.0.8")

    limitador.verificar_login("a@b.co", "10.0.0.9")  # recomeçou do zero: 2 falhas, não 4


def test_cadastro_tambem_limita_por_ip():
    limitador, _ = _limitador(viagen_limite_cadastro_por_ip_hora=2)

    limitador.registrar_cadastro("a@b.co", "198.51.100.7")
    limitador.registrar_cadastro("c@d.co", "198.51.100.7")
    with pytest.raises(LimiteExcedido):
        limitador.registrar_cadastro("e@f.co", "198.51.100.7")
    limitador.registrar_cadastro("e@f.co", "203.0.113.20")  # outro IP segue


def test_retry_after_da_cota_vem_do_banco_quando_so_o_banco_estourou():
    limitador, _ = _limitador()

    with pytest.raises(LimiteExcedido) as so_banco:
        limitador.consumir("u1", CATEGORIA_GERACAO, 5, ja_usado=5, espera_do_banco=4321)
    with pytest.raises(LimiteExcedido) as sem_dado:
        limitador.consumir("u1", CATEGORIA_GERACAO, 5, ja_usado=5)

    assert so_banco.value.espera == 4321
    assert sem_dado.value.espera == 24 * 3600


def test_retry_after_da_cota_vem_da_memoria_quando_ela_estourou(monkeypatch):
    limitador, relogio = _limitador()
    for _ in range(5):
        limitador.consumir("u1", CATEGORIA_GERACAO, 5)
        relogio.passar(60)

    with pytest.raises(LimiteExcedido) as erro:
        limitador.consumir("u1", CATEGORIA_GERACAO, 5, ja_usado=5, espera_do_banco=9)

    assert erro.value.espera == 24 * 3600 - 5 * 60  # a mais antiga (há 5 min) é quem libera a vaga


def test_exigir_folga_nao_gasta_uso():
    limitador, _ = _limitador()
    limitador.exigir_folga("u1", CATEGORIA_GOOGLE, 1)
    limitador.exigir_folga("u1", CATEGORIA_GOOGLE, 1)
    assert limitador.usos("u1", CATEGORIA_GOOGLE) == 0
    limitador.consumir("u1", CATEGORIA_GOOGLE, 1)
    with pytest.raises(LimiteExcedido):
        limitador.exigir_folga("u1", CATEGORIA_GOOGLE, 1)


def test_mapa_de_atrasos_tem_teto_de_chaves(monkeypatch):
    monkeypatch.setattr("app.limitador._MAXIMO_DE_CHAVES", 10)
    limitador, _ = _limitador(viagen_limite_login_falhas=1)

    for numero in range(60):
        limitador.registrar_falha_de_login(f"pessoa{numero}@exemplo.com", "198.51.100.7")

    assert len(limitador._bloqueado_ate) <= 10
    assert len(limitador._falhas_email) <= 10
