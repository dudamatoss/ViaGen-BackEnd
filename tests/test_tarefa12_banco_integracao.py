"""Tarefa 12: a migration 2026-11-23 no banco isolado `viagen_auditoria`. Tudo dentro de uma transação desfeita ao fim.

Nunca toca o banco `viagen` (desenvolvimento) e não grava nada de forma permanente.
"""

import asyncio
import os
import uuid
from datetime import time

import psycopg
import pytest
from psycopg import errors
from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.parada import Parada
from app.modelos.trecho_da_hospedagem import TrechoDaHospedagem
from app.modelos.viagem import Viagem
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.repositorios.trecho_da_hospedagem import TrechoDaHospedagemRepository
from tests.test_auditoria_persistencia import BANCO

registrar_modelos()


@pytest.fixture(scope="module", autouse=True)
def banco_isolado():
    assert BANCO != "viagen"
    with psycopg.connect(dbname=BANCO) as conexao:
        tem = conexao.execute("SELECT to_regclass('public.trechos_da_hospedagem')").fetchone()[0]
    if tem is None:
        pytest.skip("a migration 2026-11-23 ainda não foi aplicada em viagen_auditoria")


def _semear(conexao) -> dict[str, uuid.UUID]:
    def um(sql: str, *p):
        return conexao.execute(sql, p).fetchone()[0]

    usuario = um(
        "INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos) "
        "VALUES ('Teste', %s, 'x', now()) RETURNING id",
        f"t12-{uuid.uuid4().hex}@exemplo.test",
    )
    lugar = um("INSERT INTO lugares (id_google, nome_do_lugar, tipo_busca, latitude, longitude) "
               "VALUES (%s, 'Galeão', 'geocodificacao', -22.81, -43.25) RETURNING id", f"t12-{uuid.uuid4().hex}")
    viagem = um(
        "INSERT INTO viagens (id_do_usuario, local_de_partida, quantidade_de_dias, quantidade_de_viajantes, data_de_inicio, faixa_de_orcamento) "
        "VALUES (%s, 'Casa', 2, 1, current_date + 30, 'nao_definido') RETURNING id", usuario)
    proposta = um("INSERT INTO propostas (id_da_viagem, numero_da_proposta, data_inicio, quantidade_de_dias) "
                  "VALUES (%s, 1, current_date + 30, 2) RETURNING id", viagem)
    dia = um("INSERT INTO dias_roteiro (id_proposta, numero_do_dia, data_dia) VALUES (%s, 1, current_date + 30) RETURNING id", proposta)
    parada = um("INSERT INTO paradas (id_do_dia, ordem_no_dia, nome_da_parada, cidade, pais) VALUES (%s, 1, 'P', 'Rio', 'Brasil') RETURNING id", dia)
    return {"usuario": usuario, "lugar": lugar, "viagem": viagem, "proposta": proposta, "dia": dia, "parada": parada}


def test_restricoes_novas_valem_no_banco_e_as_antigas_continuam():
    with psycopg.connect(dbname=BANCO) as conexao:  # sem commit: o rollback é implícito ao sair
        ids = _semear(conexao)

        def tentar(sql: str, *p, esperado):
            with conexao.transaction(force_rollback=True), pytest.raises(esperado):
                conexao.execute(sql, p)

        # viagens: aeroporto e antecedência
        conexao.execute("UPDATE viagens SET id_lugar_aeroporto_chegada = %s, hora_de_chegada = '15:30', id_lugar_aeroporto_saida = %s, "
                        "hora_de_saida = '20:00', antecedencia_da_saida_em_minutos = 180 WHERE id = %s", (ids["lugar"], ids["lugar"], ids["viagem"]))
        tentar("UPDATE viagens SET antecedencia_da_saida_em_minutos = 1441 WHERE id = %s", ids["viagem"], esperado=errors.CheckViolation)
        tentar("UPDATE viagens SET antecedencia_da_saida_em_minutos = -1 WHERE id = %s", ids["viagem"], esperado=errors.CheckViolation)
        tentar("UPDATE viagens SET id_lugar_aeroporto_saida = %s WHERE id = %s", uuid.uuid4(), ids["viagem"], esperado=errors.ForeignKeyViolation)
        # o aeroporto de um lugar não pode ser apagado enquanto a viagem o usa (RESTRICT)
        tentar("DELETE FROM lugares WHERE id = %s", ids["lugar"], esperado=errors.RestrictViolation)

        # paradas.origem_da_hospedagem
        conexao.execute("UPDATE paradas SET tipo_da_parada = 'hospedagem', origem_da_hospedagem = 'informada' WHERE id = %s", (ids["parada"],))
        tentar("UPDATE paradas SET origem_da_hospedagem = 'qualquer' WHERE id = %s", ids["parada"], esperado=errors.CheckViolation)

        # trechos_da_hospedagem
        inserir = ("INSERT INTO trechos_da_hospedagem (id_do_dia, papel, id_parada, id_lugar, tipo_do_ponto, distancia_em_metros, tempo_em_segundos) "
                   "VALUES (%s, %s, %s, %s, %s, %s, %s)")
        conexao.execute(inserir, (ids["dia"], "ida", ids["parada"], ids["lugar"], "aeroporto_de_chegada", 21000, 2400))
        conexao.execute(inserir, (ids["dia"], "retorno", ids["parada"], ids["lugar"], "hospedagem", 6400, 1080))  # um por dia e por papel
        tentar(inserir, ids["dia"], "ida", ids["parada"], ids["lugar"], "hospedagem", 1, 1, esperado=errors.UniqueViolation)
        tentar(inserir, ids["dia"], "meio", ids["parada"], ids["lugar"], "hospedagem", 1, 1, esperado=errors.CheckViolation)
        tentar(inserir, ids["dia"], "ida", ids["parada"], ids["lugar"], "hotel", 1, 1, esperado=errors.CheckViolation)
        tentar(inserir, ids["dia"], "ida", ids["parada"], ids["lugar"], "hospedagem", -1, 1, esperado=errors.CheckViolation)

        # trajetos continua com uma saída e uma chegada por parada (a migration não relaxou nada)
        outra = conexao.execute("INSERT INTO paradas (id_do_dia, ordem_no_dia, nome_da_parada, cidade, pais) VALUES (%s, 2, 'Q', 'Rio', 'Brasil') RETURNING id", (ids["dia"],)).fetchone()[0]
        conexao.execute("INSERT INTO trajetos (id_saida, id_chegada) VALUES (%s, %s)", (ids["parada"], outra))
        tentar("INSERT INTO trajetos (id_saida, id_chegada) VALUES (%s, %s)", ids["parada"], outra, esperado=errors.UniqueViolation)

        # confirmacoes: o tipo novo vale; um inventado não
        base = ("INSERT INTO confirmacoes (id_do_usuario, id_da_viagem, id_proposta, tipo, entidade, referencia, explicacao, estado, operacoes) "
                "VALUES (%s, %s, %s, %s, 'dia', 'r', 'e', 'x', %s::jsonb)")
        operacoes = '[{"tipo": "definir_aeroporto_saida"}]'
        conexao.execute(base, (ids["usuario"], ids["viagem"], ids["proposta"], "ajustar_saida", operacoes))
        conexao.execute(base, (ids["usuario"], ids["viagem"], ids["proposta"], "plano_composto", operacoes))
        tentar(base, ids["usuario"], ids["viagem"], ids["proposta"], "ajustar_voo", operacoes, esperado=errors.CheckViolation)
        tentar(base, ids["usuario"], ids["viagem"], ids["proposta"], "ajustar_saida", None, esperado=errors.CheckViolation)

        # apagar o dia apaga os trechos em cascata
        conexao.execute("DELETE FROM dias_roteiro WHERE id = %s", (ids["dia"],))
        assert conexao.execute("SELECT count(*) FROM trechos_da_hospedagem WHERE id_do_dia = %s", (ids["dia"],)).fetchone()[0] == 0
        conexao.rollback()


def test_orm_le_e_grava_as_colunas_e_a_tabela_nova_e_o_repositorio_substitui_por_dia():
    configuracao = Configuracao(_env_file=None, viagen_ambiente="local", viagen_banco_host="localhost", viagen_banco_porta=5432,
                                viagen_banco_nome=BANCO, viagen_banco_usuario=os.environ.get("USER", ""), viagen_banco_senha="")
    motor = criar_motor(configuracao)
    fabrica = criar_fabrica_de_sessoes(motor)

    async def executar():
        async with fabrica() as sessao:
            try:
                usuario = (await sessao.execute(text("INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos) "
                                                     "VALUES ('T', :e, 'x', now()) RETURNING id"), {"e": f"t12-{uuid.uuid4().hex}@exemplo.test"})).scalar_one()
                lugar = (await sessao.execute(text("INSERT INTO lugares (id_google, nome_do_lugar, tipo_busca) VALUES (:g, 'Hotel', 'geocodificacao') RETURNING id"),
                                              {"g": f"t12-{uuid.uuid4().hex}"})).scalar_one()
                viagem = Viagem(id_do_usuario=usuario, local_de_partida="Casa", quantidade_de_dias=2, quantidade_de_viajantes=1,
                                data_de_inicio=__import__("datetime").date(2026, 12, 1), faixa_de_orcamento="nao_definido",
                                id_lugar_aeroporto_chegada=lugar, hora_de_chegada=time(15, 30), antecedencia_da_saida_em_minutos=120)
                sessao.add(viagem)
                await sessao.flush()
                proposta = (await sessao.execute(text("INSERT INTO propostas (id_da_viagem, numero_da_proposta, data_inicio, quantidade_de_dias) "
                                                      "VALUES (:v, 1, current_date, 2) RETURNING id"), {"v": viagem.id})).scalar_one()
                dia = (await sessao.execute(text("INSERT INTO dias_roteiro (id_proposta, numero_do_dia, data_dia) VALUES (:p, 1, current_date) RETURNING id"),
                                            {"p": proposta})).scalar_one()
                parada = Parada(id_do_dia=dia, ordem_no_dia=1, nome_da_parada="Hotel", cidade="Rio", pais="Brasil", id_lugar=lugar,
                                tipo_da_parada="hospedagem", origem_da_hospedagem="informada")
                sessao.add(parada)
                await sessao.flush()
                id_da_viagem, id_da_parada = viagem.id, parada.id
                sessao.expire_all()

                lida = await sessao.get(Viagem, id_da_viagem)
                assert lida.id_lugar_aeroporto_chegada == lugar and lida.hora_de_chegada == time(15, 30)
                assert lida.id_lugar_aeroporto_saida is None and lida.hora_de_saida is None and lida.antecedencia_da_saida_em_minutos == 120
                assert (await sessao.get(Parada, id_da_parada)).origem_da_hospedagem == "informada"

                repositorio = TrechoDaHospedagemRepository(sessao)
                antigos = [TrechoDaHospedagem(id_do_dia=dia, papel=p, id_parada=id_da_parada, id_lugar=lugar, tipo_do_ponto="hospedagem",
                                              transporte="carro", distancia_em_metros=1, tempo_em_segundos=1) for p in ("ida", "retorno")]
                await repositorio.substituir_do_dia(dia, antigos)
                assert len(await repositorio.listar_dos_dias([dia])) == 2
                novos = [TrechoDaHospedagem(id_do_dia=dia, papel="ida", id_parada=id_da_parada, id_lugar=lugar, tipo_do_ponto="hospedagem",
                                            transporte="carro", distancia_em_metros=999, tempo_em_segundos=60)]
                await repositorio.substituir_do_dia(dia, novos)
                restantes = await repositorio.listar_dos_dias([dia])
                assert [(t.papel, t.distancia_em_metros) for t in restantes] == [("ida", 999)]  # o "retorno" antigo sumiu
                await repositorio.substituir_do_dia(dia, [])
                assert await repositorio.listar_dos_dias([dia]) == []
                assert await repositorio.listar_dos_dias([]) == []
            finally:
                await sessao.rollback()

    try:
        asyncio.run(executar())
    finally:
        asyncio.run(motor.dispose())


def test_calculo_e_leitura_de_ponta_a_ponta_no_banco_isolado_com_o_google_mockado(monkeypatch):
    """Semeia um roteiro de 3 dias com hotel e aeroporto, calcula o dia 2 (Google falso) e lê o roteiro completo."""

    from datetime import date

    from app.esquemas.deslocamento import PedidoDoDia
    from app.mapas.deslocamento import TrechoMedido
    from app.repositorios.lugar import LugarRepository
    from app.servicos.deslocamento import DeslocamentoServico
    from app.servicos.roteiro_completo import RoteiroCompletoServico
    from tests.apoio_de_conta import excluir_conta_de_teste

    configuracao = Configuracao(_env_file=None, viagen_ambiente="local", viagen_banco_host="localhost", viagen_banco_porta=5432,
                                viagen_banco_nome=BANCO, viagen_banco_usuario=os.environ.get("USER", ""), viagen_banco_senha="",
                                google_maps_api_key="cole-aqui-a-chave-privada")
    motor = criar_motor(configuracao)
    fabrica = criar_fabrica_de_sessoes(motor)
    chamadas = []

    async def medir(*args, **kwargs):
        chamadas.append(args)
        return [TrechoMedido(6400, 1080, "ida"), TrechoMedido(2000, 600, "meio"), TrechoMedido(7100, 1200, "volta")]

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", medir)

    async def executar():
        marca = uuid.uuid4().hex
        async with fabrica() as sessao:
            usuario = (await sessao.execute(text("INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos) "
                                                 "VALUES ('T12', :e, 'x', now()) RETURNING id"), {"e": f"t12-{marca}@exemplo.test"})).scalar_one()
            await sessao.commit()
        lugares: list[uuid.UUID] = []
        try:
            async with fabrica() as sessao:
                async def lugar(nome, lat, lon, cidade="Rio de Janeiro"):
                    achado = (await sessao.execute(
                        text("INSERT INTO lugares (id_google, nome_do_lugar, tipo_busca, latitude, longitude, cidade, pais) "
                             "VALUES (:g, :n, 'geocodificacao', :la, :lo, :c, 'Brasil') RETURNING id"),
                        {"g": f"t12-{marca}-{nome}", "n": nome, "la": lat, "lo": lon, "c": cidade})).scalar_one()
                    lugares.append(achado)
                    return achado

                hotel, a, c, d, galeao = (await lugar("Hotel", -22.97, -43.18), await lugar("A", -22.91, -43.21), await lugar("C", -22.95, -43.21),
                                          await lugar("D", -22.90, -43.17), await lugar("Galeão", -22.81, -43.25))
                viagem = (await sessao.execute(text(
                    "INSERT INTO viagens (id_do_usuario, local_de_partida, quantidade_de_dias, quantidade_de_viajantes, data_de_inicio, faixa_de_orcamento, "
                    "id_lugar_aeroporto_saida, hora_de_saida) VALUES (:u, 'Casa', 3, 1, :d, 'nao_definido', :g, '20:00') RETURNING id"),
                    {"u": usuario, "d": date(2026, 12, 1), "g": galeao})).scalar_one()
                proposta = (await sessao.execute(text("INSERT INTO propostas (id_da_viagem, numero_da_proposta, data_inicio, quantidade_de_dias) "
                                                      "VALUES (:v, 1, :d, 3) RETURNING id"), {"v": viagem, "d": date(2026, 12, 1)})).scalar_one()
                dias = []
                for numero in (1, 2, 3):
                    dias.append((await sessao.execute(text("INSERT INTO dias_roteiro (id_proposta, numero_do_dia, data_dia) VALUES (:p, :n, :d) RETURNING id"),
                                                      {"p": proposta, "n": numero, "d": date(2026, 12, numero)})).scalar_one())

                async def parada(dia, ordem, nome, lugar_id, tipo, origem=None):
                    return (await sessao.execute(text(
                        "INSERT INTO paradas (id_do_dia, ordem_no_dia, nome_da_parada, cidade, pais, id_lugar, tipo_da_parada, origem_da_hospedagem) "
                        "VALUES (:d, :o, :n, 'Rio de Janeiro', 'Brasil', :l, :t, :og) RETURNING id"),
                        {"d": dia, "o": ordem, "n": nome, "l": lugar_id, "t": tipo, "og": origem})).scalar_one()

                await parada(dias[0], 1, "Hotel", hotel, "hospedagem")  # origem nula: dado anterior à Tarefa 12
                await parada(dias[0], 2, "A", a, "atracao")
                p_c = await parada(dias[1], 1, "C", c, "atracao")
                p_d = await parada(dias[1], 2, "D", d, "atracao")
                await parada(dias[2], 1, "A", a, "atracao")
                await parada(dias[2], 2, "D", d, "atracao")
                await sessao.commit()

                calculo = await DeslocamentoServico(sessao).calcular_dia(usuario, viagem, proposta, dias[1], PedidoDoDia(), configuracao)
                assert len(chamadas) == 1  # uma chamada: hotel → C → D → hotel
                assert calculo.trecho_de_ida.origem.nome == "Hotel" and calculo.trecho_de_retorno.destino.nome == "Hotel"
                assert [t.distancia_em_metros for t in calculo.trechos] == [2000]

            async with fabrica() as sessao:  # leitura em outra sessão: o que ficou gravado
                roteiro = await RoteiroCompletoServico(sessao).buscar(usuario, viagem, proposta)
                dia1, dia2, dia3 = roteiro.dias
                assert dia1.hospedagem_do_dia.origem == "sugerida" and dia1.origem_do_dia.nome == "Hotel"  # a hospedagem é a 1ª parada do dia 1
                assert dia2.trecho_de_ida.distancia_em_metros == 6400 and dia2.trecho_de_retorno.distancia_em_metros == 7100
                assert dia2.trecho_de_ida.polilinha is None  # a polilinha não é gravada
                assert dia3.trecho_de_ida is None and dia3.destino_do_dia.tipo == "aeroporto_de_saida"  # P11: último dia com aeroporto termina nele; ainda não calculado
                assert roteiro.viagem.aeroporto_de_saida.hora == time(20, 0) and roteiro.viagem.aeroporto_de_saida.antecedencia_e_padrao is True
                assert [h.origem for h in roteiro.hospedagens] == ["sugerida"]
                linhas = (await sessao.execute(text("SELECT papel, id_parada, tipo_do_ponto FROM trechos_da_hospedagem ORDER BY papel"))).all()
                assert [(l[0], l[1], l[2]) for l in linhas if l[1] in (p_c, p_d)] == [("ida", p_c, "hospedagem"), ("retorno", p_d, "hospedagem")]

            async with fabrica() as sessao:  # recalcular substitui, não duplica
                await DeslocamentoServico(sessao).calcular_dia(usuario, viagem, proposta, dias[1], PedidoDoDia(), configuracao)
                total = (await sessao.execute(text("SELECT count(*) FROM trechos_da_hospedagem WHERE id_do_dia = :d"), {"d": dias[1]})).scalar_one()
                assert total == 2
        finally:
            async with fabrica() as sessao:
                await excluir_conta_de_teste(sessao, usuario)
            async with fabrica() as sessao:
                repositorio = LugarRepository(sessao)
                for identificador in lugares:
                    await repositorio.excluir(identificador)
                await sessao.commit()

    try:
        asyncio.run(executar())
    finally:
        asyncio.run(motor.dispose())
