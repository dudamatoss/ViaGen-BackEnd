"""E5-R1 / T14-85: no modo `sem_transacao_no_google`, a regra z1 (pino genérico) tem de chegar ao BANCO.

PostgreSQL real (`viagen_auditoria`): dados confirmados com prefixo `e5pino` e REMOVIDOS no `finally` (conta em
cascata + lugares). Nada do Google é chamado: as ligações usam `_ligar` e a regra z1 roda como a passada de `associar`.
"""

import asyncio
import os
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.configuracao import Configuracao
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.proposta import Proposta
from app.modelos.usuario import Usuario
from app.modelos.viagem import Viagem
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.servicos.execucao_de_alteracao import _copia_sem_tipo
from app.servicos.identificacao_de_parada import IdentificacaoDeParada

registrar_modelos()


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None, viagen_ambiente="local", viagen_banco_host="localhost", viagen_banco_porta=5432,
        viagen_banco_nome="viagen_auditoria", viagen_banco_usuario=os.environ.get("USER", ""), viagen_banco_senha="",
    )


async def _montar(fabrica):
    marca = uuid.uuid4().hex[:8]
    async with fabrica() as s:
        u = Usuario(nome_completo="e5pino", email=f"e5pino-{marca}@exemplo.com", senha_protegida="x",
                    data_aceite_termos=datetime(2026, 11, 1, tzinfo=timezone.utc))
        s.add(u); await s.flush()
        v = Viagem(id_do_usuario=u.id, local_de_partida="Casa", quantidade_de_dias=1, quantidade_de_viajantes=1,
                   data_de_inicio=date(2026, 12, 1), faixa_de_orcamento="nao_definido")
        s.add(v); await s.flush()
        p = Proposta(id_da_viagem=v.id, numero_da_proposta=1, data_inicio=date(2026, 12, 1), quantidade_de_dias=1)
        s.add(p); await s.flush()
        d = DiaRoteiro(id_proposta=p.id, numero_do_dia=1, data_dia=date(2026, 12, 1)); s.add(d); await s.flush()
        ids = []
        for ordem, nome in ((1, "Gruta"), (2, "Rio")):
            par = Parada(id_do_dia=d.id, ordem_no_dia=ordem, nome_da_parada=nome, cidade="Bonito", pais="Brasil",
                         horario_visita="ainda_nao_verificado", tipo_da_parada="atracao")
            s.add(par); await s.flush(); ids.append(par.id)
        lat, lng = Decimal("-21.144546"), Decimal("-56.482000")
        bom = Lugar(id_google=f"e5pino-{marca}-a", nome_do_lugar="Gruta", tipo_busca="busca_de_texto_no_google",
                    endereco_completo="Rodovia MS-178, km 20 - Zona Rural, Bonito - MS, 79290-000", latitude=lat, longitude=lng)
        gen = Lugar(id_google=f"e5pino-{marca}-b", nome_do_lugar="Rio", tipo_busca="busca_de_texto_no_google",
                    endereco_completo="Bonito - MS, 79290-000", latitude=lat, longitude=lng)
        s.add_all([bom, gen]); await s.flush()
        await s.commit()
        return u.id, ids, bom.id, gen.id, marca


async def _limpar(fabrica, id_do_usuario, marca):
    async with fabrica() as s:
        await s.execute(text("DELETE FROM usuarios WHERE id = :i"), {"i": id_do_usuario})
        await s.execute(text("DELETE FROM lugares WHERE id_google LIKE :m"), {"m": f"e5pino-{marca}-%"})
        await s.commit()


async def _caso(fabrica, usar_copias: bool, modo: bool):
    u, ids, bom, gen, marca = await _montar(fabrica)
    try:
        async with fabrica() as s:
            paradas = list((await s.execute(select(Parada).where(Parada.id.in_(ids)).order_by(Parada.ordem_no_dia))).scalars())
            lugares = {l.id: l for l in (await s.execute(select(Lugar).where(Lugar.id.in_([bom, gen])))).scalars()}
            alvo = [_copia_sem_tipo(p) for p in paradas] if usar_copias else paradas
            ident = IdentificacaoDeParada.da_sessao(s, _configuracao(), sem_transacao_no_google=modo)
            prontos = {}
            for parada, id_lugar in zip(alvo, (bom, gen)):
                prontos[parada.id] = await ident._ligar(parada, lugares[id_lugar])
            await ident._desligar_pinos_repetidos(prontos, alvo)
            await s.commit()
            em_memoria = {p.nome_da_parada: p.id_lugar for p in alvo}
        async with fabrica() as s:
            linhas = (await s.execute(text("SELECT nome_da_parada, id_lugar FROM paradas WHERE id = ANY(:i) ORDER BY ordem_no_dia"), {"i": ids})).all()
        rotulo = lambda x: "generico" if x == gen else "bom" if x == bom else x
        return {n: rotulo(l) for n, l in linhas}, {n: rotulo(l) for n, l in em_memoria.items()}, set(prontos)
    finally:
        await _limpar(fabrica, u, marca)


@pytest.fixture
def fabrica_real():
    motor = criar_motor(_configuracao())
    yield criar_fabrica_de_sessoes(motor)
    asyncio.run(motor.dispose())


def test_controle_modo_antigo_desliga_o_pino_generico_no_banco(fabrica_real):
    banco, memoria, _ = asyncio.run(_caso(fabrica_real, False, False))
    assert banco == {"Gruta": "bom", "Rio": None} and memoria["Rio"] is None


@pytest.mark.parametrize("copias", [False, True], ids=["paradas_da_sessao", "copias_da_2a_tentativa"])
def test_modo_sem_transacao_desliga_o_pino_generico_tambem_no_banco(fabrica_real, copias):
    banco, memoria, prontos = asyncio.run(_caso(fabrica_real, copias, True))
    assert banco == {"Gruta": "bom", "Rio": None}  # o genérico não pode ficar gravado
    assert memoria["Rio"] is None
