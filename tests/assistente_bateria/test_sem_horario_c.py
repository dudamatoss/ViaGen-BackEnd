"""D-H1 (corrigido na B17; antes era xfail): adicionar_parada com SÓ hora_de_inicio persiste a parada com hora_de_fim NULL (sem horário de fim).
Origem da investigação: TypeError do harness real em IR2 rep 1 (snapshot fatiava hora NULL). Sonda sem modelo pago."""
import pytest

from tests.assistente_bateria import apoio as a
from tests.assistente_bateria.apoio import final, item, pesquisar, propor
from tests.assistente_bateria.apoio_c import cena_c
from tests.assistente_bateria.test_bateria_c import _google_taberna_museu, _ref_de, cartao

MSG = "Inclui o Museu do Azulejo no dia 2 de manhã e tira o Passeio de bairro."


# B17: D-H1 corrigido no backend (fim pela duração padrão); xfail removido a pedido do Maestro, sem mudar a intenção do teste.
@pytest.mark.parametrize("com_remocao", [True, False], ids=["com_remocao_do_passeio", "so_adicionar"])
def test_adicionar_parada_so_com_inicio_nao_persiste_parada_sem_fim(com_remocao):
    async def cenario():
        async with cena_c() as c:
            c.google = _google_taberna_museu()
            ops = [lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=_ref_de(0)(obs), hora_de_inicio="08:30")]
            if com_remocao:
                ops.append(item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Passeio de bairro"))
            s = await c.falar(MSG, pesquisar("museu", "Museu do Azulejo"), propor(*ops), final("alteracao", "ok"), conferir=False)
            p = cartao(s)
            await c.confirmar(p.id_da_confirmacao)
            nulos = [x[:5] for x in c.snap()["paradas"] if x[3] is None or x[4] is None]
            assert not nulos, f"parada persistida sem horário de início/fim: {nulos}"
    a.rodar(cenario())


# ---- varredura: nenhum caminho com horário parcial persiste NULL (inclui recusas/perguntas: aí nada é gravado) ----
CASOS = {
    "alterar_so_inicio": lambda: [item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo de São Jorge", hora_de_inicio="09:00")],
    "alterar_so_fim": lambda: [item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo de São Jorge", hora_de_fim="11:30")],
    "alterar_so_inicio_passeio": lambda: [item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Passeio de bairro", hora_de_inicio="15:00")],
    "adicionar_so_inicio_dia3": lambda: [lambda obs: item(operacao="adicionar_parada", numero_do_dia=3, lugar_ref=_ref_de(0)(obs), hora_de_inicio="16:00")],
    "adicionar_so_inicio_conflito": lambda: [lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=_ref_de(0)(obs), hora_de_inicio="10:30")],
    "adicionar_so_inicio_noite": lambda: [lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=_ref_de(0)(obs), hora_de_inicio="23:00")],
    "adicionar_so_fim": lambda: [lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=_ref_de(0)(obs), hora_de_fim="09:30")],
    "adicionar_sem_horas": lambda: [lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=_ref_de(0)(obs))],
    "substituir_sem_horas": lambda: [lambda obs: item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Passeio de bairro", lugar_ref=_ref_de(0)(obs))],
    "substituir_com_inicio": lambda: [lambda obs: item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Passeio de bairro", lugar_ref=_ref_de(0)(obs), hora_de_inicio="08:30")],
    "transferir_so_inicio": lambda: [item(operacao="transferir_entre_dias", numero_do_dia=1, numero_do_dia_destino=2, nome_da_parada="Torre de Belém", hora_de_inicio="16:00")],
}


@pytest.mark.parametrize("nome", list(CASOS))
def test_varredura_nenhum_caminho_persiste_parada_com_horario_nulo(nome):
    async def cenario():
        async with cena_c() as c:
            c.google = _google_taberna_museu()
            try:
                s = await c.falar("Inclui o Museu do Azulejo no dia 2.", pesquisar("museu", "Museu do Azulejo"), propor(*CASOS[nome]()), final("alteracao", "ok"), conferir=False)
                p = cartao(s)
            except AssertionError:
                assert not [x for x in c.snap()["paradas"] if x[3] is None or x[4] is None]      # pergunta/recusa: nada gravado
                return
            await c.confirmar(p.id_da_confirmacao)
            nulos = [x[:5] for x in c.snap()["paradas"] if x[3] is None or x[4] is None]
            assert not nulos, f"{nome}: parada persistida sem início/fim: {nulos}"
    a.rodar(cenario())
