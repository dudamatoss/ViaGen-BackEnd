"""Grava e desfaz no banco isolado `viagen_auditoria`.

Não abre o banco de desenvolvimento `viagen` e não confirma a transação.
"""

import asyncio
import os
from datetime import date, datetime, timezone
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import attributes

from app.configuracao import Configuracao
from app.modelos.aviso_roteiro import AvisoRoteiro
from app.modelos.chamada_ia import ChamadaIA
from app.modelos.configuracao import Configuracao as ConfiguracaoDaConta
from app.modelos.conversa import Conversa
from app.modelos.destino import Destino
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.geracao import Geracao
from app.modelos.lugar import Lugar
from app.modelos.mensagem import Mensagem
from app.modelos.notificacao import Notificacao
from app.modelos.parada import Parada
from app.modelos.preferencia import Preferencia
from app.modelos.proposta import Proposta
from app.modelos.trajeto import Trajeto
from app.modelos.usuario import Usuario
from app.modelos.viagem import Viagem
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.repositorios.aviso_roteiro import AvisoRoteiroRepository
from app.repositorios.chamada_ia import ChamadaIARepository
from app.repositorios.conversa import ConversaRepository
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.geracao import GeracaoRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.mensagem import MensagemRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.trajeto import TrajetoRepository
from app.repositorios.usuario import UsuarioRepository
from app.repositorios.viagem import ViagemRepository

BANCO = "viagen_auditoria"
RAIZ = Path(__file__).resolve().parents[1]


def _aplicar_script(nome: str) -> None:
    script = (RAIZ / "db" / nome).read_text()
    with psycopg.connect(dbname=BANCO, autocommit=True) as conexao:
        with psycopg.ClientCursor(conexao) as cursor:
            cursor.execute(script)


def _garantir_banco() -> None:
    with psycopg.connect(dbname="postgres", autocommit=True) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (BANCO,))
            existe = cursor.fetchone() is not None
        if not existe:
            conexao.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(BANCO)))
    if not existe:
        _aplicar_script("esquema.sql")
    _aplicar_script("migracoes/2026-11-13-destinos-pais-cidade-permanencia.sql")
    _aplicar_script("migracoes/2026-11-14-viagens-orcamento-por-pessoa.sql")
    _aplicar_script("migracoes/2026-11-15-questionario-locomocao-e-pontos.sql")
    _aplicar_script("migracoes/2026-11-15-confirmacoes-de-alteracao.sql")
    _aplicar_script("migracoes/2026-11-15-evitar-pedagios.sql")
    _aplicar_script("migracoes/2026-11-17-usuarios-versao-do-token.sql")
    _aplicar_script("migracoes/2026-11-17-usuarios-versao-dos-termos.sql")
    _aplicar_script("migracoes/2026-11-18-paradas-tipo-e-conteudo.sql")
    _aplicar_script("migracoes/2026-11-23-hospedagem-aeroportos-trechos.sql")
    _aplicar_script("migracoes/2026-11-25-confirmacoes-indices.sql")
    _aplicar_script("migracoes/2026-11-30-t17-chegada-assinatura-fontes.sql")


def _contar_linhas() -> dict[str, int]:
    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                """
                SELECT c.relname
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind = 'r'
                ORDER BY c.relname
                """
            )
            tabelas = [linha[0] for linha in cursor.fetchall()]
            quantidades = {}
            for tabela in tabelas:
                cursor.execute(
                    sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(tabela))
                )
                quantidades[tabela] = cursor.fetchone()[0]
    return quantidades


@pytest.fixture(scope="module", autouse=True)
def banco_isolado():
    assert BANCO != "viagen"
    _garantir_banco()
    yield
    restantes = {tabela: qtd for tabela, qtd in _contar_linhas().items() if qtd}
    assert restantes == {}


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome=BANCO,
        viagen_banco_usuario=os.environ.get("USER", ""),
        viagen_banco_senha="",
    )


def _usuario(email: str) -> Usuario:
    return Usuario(
        nome_completo="Pessoa de teste",
        email=email,
        senha_protegida="hash-de-teste",
        data_aceite_termos=datetime(2026, 10, 30, tzinfo=timezone.utc),
    )


def _viagem(id_do_usuario, id_lugar=None) -> Viagem:
    return Viagem(
        id_do_usuario=id_do_usuario,
        local_de_partida="Casa",
        id_lugar_partida=id_lugar,
        quantidade_de_dias=2,
        quantidade_de_viajantes=1,
        data_de_inicio=date(2026, 11, 1),
        faixa_de_orcamento="nao_definido",
    )


def _lugar(id_google: str) -> Lugar:
    return Lugar(
        id_google=id_google,
        nome_do_lugar="Marco",
        tipo_busca="geocodificacao",
    )


def test_modelos_repositorios_e_regras_de_exclusao_no_banco_isolado():
    registrar_modelos()
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def executar() -> None:
        try:
            async with fabrica() as sessao:
                nome = (await sessao.execute(text("SELECT current_database()"))).scalar_one()
                assert nome == BANCO
                await _isolar_viagens(sessao)
                await sessao.rollback()

            async with fabrica() as sessao:
                await _email_ignora_maiusculas(sessao)
                await sessao.rollback()

            async with fabrica() as sessao:
                await _ordem_unica_do_destino(sessao)
                await sessao.rollback()

            async with fabrica() as sessao:
                await _uma_proposta_atual(sessao)
                await sessao.rollback()

            async with fabrica() as sessao:
                await _restrict_com_colecao_na_sessao(sessao)
                await sessao.rollback()

            async with fabrica() as sessao:
                await _cascata_com_colecao_na_sessao(sessao)
                await sessao.rollback()

            async with fabrica() as sessao:
                await _set_null_da_mensagem(sessao)
                await sessao.rollback()

            async with fabrica() as sessao:
                await _cascata_da_parada(sessao)
                await sessao.rollback()

            async with fabrica() as sessao:
                await _cadeia_dos_repositorios(sessao)
                await sessao.rollback()
        finally:
            await motor.dispose()

    asyncio.run(executar())


async def _isolar_viagens(sessao) -> None:
    usuarios = UsuarioRepository(sessao)
    viagens = ViagemRepository(sessao)
    dona = await usuarios.adicionar(_usuario("dona@exemplo.com"))
    outro = await usuarios.adicionar(_usuario("outro@exemplo.com"))
    da_dona = await viagens.adicionar(_viagem(dona.id))
    do_outro = await viagens.adicionar(_viagem(outro.id))

    listadas = await viagens.listar(dona.id, limite=10, deslocamento=0)
    assert [item.id for item in listadas] == [da_dona.id]
    assert await viagens.buscar_do_usuario(do_outro.id, dona.id) is None
    assert await viagens.pertence_ao_usuario(da_dona.id, dona.id) is True
    assert await viagens.pertence_ao_usuario(da_dona.id, outro.id) is False


async def _email_ignora_maiusculas(sessao) -> None:
    await UsuarioRepository(sessao).adicionar(_usuario("Pessoa@Exemplo.com"))
    with pytest.raises(IntegrityError):
        async with sessao.begin_nested():
            sessao.add(_usuario("pessoa@exemplo.com"))
            await sessao.flush()


async def _ordem_unica_do_destino(sessao) -> None:
    pessoa = await UsuarioRepository(sessao).adicionar(_usuario("destinos@exemplo.com"))
    viagem = await ViagemRepository(sessao).adicionar(_viagem(pessoa.id))
    destinos = DestinoRepository(sessao)
    await destinos.adicionar(
        Destino(id_da_viagem=viagem.id, ordem_do_destino=1, nome_destino="Recife")
    )
    with pytest.raises(IntegrityError):
        async with sessao.begin_nested():
            sessao.add(
                Destino(id_da_viagem=viagem.id, ordem_do_destino=1, nome_destino="Olinda")
            )
            await sessao.flush()
    encontrados = await destinos.listar(viagem.id, limite=10, deslocamento=0)
    assert [item.nome_destino for item in encontrados] == ["Recife"]


async def _uma_proposta_atual(sessao) -> None:
    pessoa = await UsuarioRepository(sessao).adicionar(_usuario("propostas@exemplo.com"))
    viagem = await ViagemRepository(sessao).adicionar(_viagem(pessoa.id))
    propostas = PropostaRepository(sessao)
    atual = await propostas.adicionar(
        Proposta(
            id_da_viagem=viagem.id,
            numero_da_proposta=1,
            status_exibicao="aprovado",
            atual=True,
            data_inicio=date(2026, 11, 1),
            quantidade_de_dias=2,
        )
    )
    with pytest.raises(IntegrityError):
        async with sessao.begin_nested():
            sessao.add(
                Proposta(
                    id_da_viagem=viagem.id,
                    numero_da_proposta=2,
                    status_exibicao="aprovado_com_ressalvas",
                    atual=True,
                    data_inicio=date(2026, 11, 1),
                    quantidade_de_dias=2,
                )
            )
            await sessao.flush()
    assert (await propostas.buscar_atual(viagem.id)).id == atual.id


async def _restrict_com_colecao_na_sessao(sessao) -> None:
    pessoa = await UsuarioRepository(sessao).adicionar(_usuario("lugar@exemplo.com"))
    lugar = await LugarRepository(sessao).adicionar(_lugar("google-restrict"))
    viagem = await ViagemRepository(sessao).adicionar(_viagem(pessoa.id, lugar.id))
    attributes.set_committed_value(lugar, "viagens", [viagem])

    with pytest.raises(IntegrityError):
        async with sessao.begin_nested():
            await LugarRepository(sessao).excluir(lugar.id)

    partida = (
        await sessao.execute(
            text("SELECT id_lugar_partida FROM viagens WHERE id = :id"),
            {"id": viagem.id},
        )
    ).scalar_one()
    assert partida == lugar.id


async def _cascata_com_colecao_na_sessao(sessao) -> None:
    pessoa = await UsuarioRepository(sessao).adicionar(_usuario("cascata@exemplo.com"))
    preferencia = Preferencia(id_do_usuario=pessoa.id, estilo_de_viagem="cultural")
    preferencia.usuario = pessoa
    sessao.add(preferencia)
    sessao.add(Notificacao(id_do_usuario=pessoa.id))
    sessao.add(ConfiguracaoDaConta(id_do_usuario=pessoa.id))
    viagem = _viagem(pessoa.id)
    sessao.add(viagem)
    await sessao.flush()
    attributes.set_committed_value(pessoa, "viagens", [viagem])

    await UsuarioRepository(sessao).excluir(pessoa.id)
    for tabela in ("usuarios", "preferencias", "notificacoes", "configuracoes", "viagens"):
        quantidade = (await sessao.execute(text(f"SELECT count(*) FROM {tabela}"))).scalar_one()
        assert quantidade == 0


async def _set_null_da_mensagem(sessao) -> None:
    pessoa = await UsuarioRepository(sessao).adicionar(_usuario("mensagem@exemplo.com"))
    viagem = await ViagemRepository(sessao).adicionar(_viagem(pessoa.id))
    conversa = await ConversaRepository(sessao).adicionar(Conversa(id_da_viagem=viagem.id))
    mensagem = await MensagemRepository(sessao).adicionar(
        Mensagem(
            id_da_conversa=conversa.id,
            ordem_da_mensagem=1,
            quem_escreveu="usuario",
            texto_da_mensagem="ajusta o roteiro",
        )
    )
    geracao = await GeracaoRepository(sessao).adicionar(
        Geracao(
            id_da_viagem=viagem.id,
            origem="ajuste_do_assistente",
            id_mensagem=mensagem.id,
        )
    )
    attributes.set_committed_value(mensagem, "geracoes", [geracao])

    await MensagemRepository(sessao).excluir(mensagem.id)
    ligacao = (
        await sessao.execute(
            text("SELECT id_mensagem FROM geracoes WHERE id = :id"),
            {"id": geracao.id},
        )
    ).scalar_one()
    assert ligacao is None


async def _cascata_da_parada(sessao) -> None:
    pessoa = await UsuarioRepository(sessao).adicionar(_usuario("parada@exemplo.com"))
    viagem = await ViagemRepository(sessao).adicionar(_viagem(pessoa.id))
    proposta = await PropostaRepository(sessao).adicionar(
        Proposta(
            id_da_viagem=viagem.id,
            numero_da_proposta=1,
            data_inicio=date(2026, 11, 1),
            quantidade_de_dias=1,
        )
    )
    dia = await DiaRoteiroRepository(sessao).adicionar(
        DiaRoteiro(id_proposta=proposta.id, numero_do_dia=1, data_dia=date(2026, 11, 1))
    )
    paradas = ParadaRepository(sessao)
    saida = await paradas.adicionar(
        Parada(
            id_do_dia=dia.id,
            ordem_no_dia=1,
            nome_da_parada="Museu",
            cidade="Recife",
            pais="Brasil",
        )
    )
    chegada = await paradas.adicionar(
        Parada(
            id_do_dia=dia.id,
            ordem_no_dia=2,
            nome_da_parada="Mercado",
            cidade="Recife",
            pais="Brasil",
        )
    )
    trajeto = await TrajetoRepository(sessao).adicionar(
        Trajeto(id_saida=saida.id, id_chegada=chegada.id)
    )
    aviso = await AvisoRoteiroRepository(sessao).adicionar(
        AvisoRoteiro(
            id_proposta=proposta.id,
            id_parada=saida.id,
            conferencia="lugar",
            decisao="mostrar_com_aviso",
            problema="sem_confirmacao",
            mensagem="confira o lugar",
        )
    )
    attributes.set_committed_value(saida, "avisos", [aviso])
    attributes.set_committed_value(saida, "trajeto_saida", trajeto)

    await paradas.excluir(saida.id)
    assert (await sessao.execute(text("SELECT count(*) FROM avisos_roteiro"))).scalar_one() == 0
    assert (await sessao.execute(text("SELECT count(*) FROM trajetos"))).scalar_one() == 0
    assert await paradas.buscar_por_id(chegada.id) is not None


async def _cadeia_dos_repositorios(sessao) -> None:
    pessoa = await UsuarioRepository(sessao).adicionar(_usuario("cadeia@exemplo.com"))
    lugar = await LugarRepository(sessao).adicionar(_lugar("google-cadeia"))
    viagem = await ViagemRepository(sessao).adicionar(_viagem(pessoa.id, lugar.id))
    destino = await DestinoRepository(sessao).adicionar(
        Destino(
            id_da_viagem=viagem.id,
            ordem_do_destino=1,
            nome_destino="Recife",
            id_lugar=lugar.id,
        )
    )
    proposta = await PropostaRepository(sessao).adicionar(
        Proposta(
            id_da_viagem=viagem.id,
            numero_da_proposta=1,
            status_exibicao="aprovado",
            atual=True,
            data_inicio=date(2026, 11, 1),
            quantidade_de_dias=1,
        )
    )
    dia = await DiaRoteiroRepository(sessao).adicionar(
        DiaRoteiro(
            id_proposta=proposta.id,
            numero_do_dia=1,
            data_dia=date(2026, 11, 1),
            titulo_do_dia="Chegada",
        )
    )
    parada = await ParadaRepository(sessao).adicionar(
        Parada(
            id_do_dia=dia.id,
            ordem_no_dia=1,
            id_lugar=lugar.id,
            nome_da_parada="Marco Zero",
            cidade="Recife",
            pais="Brasil",
        )
    )
    conversa = await ConversaRepository(sessao).adicionar(Conversa(id_da_viagem=viagem.id))
    mensagem = await MensagemRepository(sessao).adicionar(
        Mensagem(
            id_da_conversa=conversa.id,
            ordem_da_mensagem=1,
            quem_escreveu="assistente",
            texto_da_mensagem="roteiro pronto",
        )
    )
    geracao = await GeracaoRepository(sessao).adicionar(
        Geracao(
            id_da_viagem=viagem.id,
            origem="planejamento_inicial",
            id_mensagem=mensagem.id,
            id_proposta_gerada=proposta.id,
            status_geracao="concluida",
        )
    )
    chamada = await ChamadaIARepository(sessao).adicionar(
        ChamadaIA(
            id_geracao=geracao.id,
            ordem_da_chamada=1,
            fornecedor="teste",
            modelo="modelo-de-teste",
            motivo="gerar_roteiro",
            resultado="concluida",
            data_inicio=datetime(2026, 10, 30, tzinfo=timezone.utc),
        )
    )
    aviso = await AvisoRoteiroRepository(sessao).adicionar(
        AvisoRoteiro(
            id_proposta=proposta.id,
            id_chamada=chamada.id,
            id_parada=parada.id,
            conferencia="horario",
            decisao="mostrar_com_aviso",
            problema="horario_incerto",
            mensagem="confira o horario",
        )
    )

    assert (await DestinoRepository(sessao).buscar_da_viagem(destino.id, viagem.id)).id == destino.id
    assert (await PropostaRepository(sessao).buscar_atual(viagem.id)).id == proposta.id
    assert (await DiaRoteiroRepository(sessao).buscar_da_proposta(dia.id, proposta.id)).id == dia.id
    assert (await ParadaRepository(sessao).buscar_do_dia(parada.id, dia.id)).id == parada.id
    assert (await ConversaRepository(sessao).buscar_por_viagem(viagem.id)).id == conversa.id
    assert (await MensagemRepository(sessao).buscar_da_conversa(mensagem.id, conversa.id)).id == mensagem.id
    assert (await GeracaoRepository(sessao).buscar_por_proposta(proposta.id)).id == geracao.id
    assert (await ChamadaIARepository(sessao).buscar_da_geracao(chamada.id, geracao.id)).id == chamada.id
    avisos = await AvisoRoteiroRepository(sessao).listar_da_chamada(
        proposta.id,
        chamada.id,
        limite=10,
        deslocamento=0,
    )
    assert [item.id for item in avisos] == [aviso.id]
