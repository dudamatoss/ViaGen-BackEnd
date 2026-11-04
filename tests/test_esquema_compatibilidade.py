"""Compatibilidade dos contratos entre si e com o esquema físico.

Os códigos comparados são os das constraints de `db/esquema.sql`. O schema
não abre o banco. A resposta com dias fica rasa: o dia embutido não traz
paradas nem a proposta de novo.
"""

import inspect
import re
from pathlib import Path

from app.esquemas.aviso_roteiro import CadastroDeAvisoRoteiro, _CONFERENCIAS, _DECISOES
from app.esquemas.chamada_ia import CadastroDeChamadaIA, _MOTIVOS, _RESULTADOS
from app.esquemas.configuracao import CadastroDeConfiguracao, _APARENCIAS
from app.esquemas.conversa import ConversaSaida
from app.esquemas.destino import CadastroDeDestino
from app.esquemas.dia_roteiro import CadastroDeDiaRoteiro, DiaRoteiroSaida
from app.esquemas.geracao import (
    CadastroDeGeracao,
    GeracaoSaida,
    _ORIGENS,
    _STATUS as _STATUS_GERACAO,
)
from app.esquemas.lugar import _TIPOS
from app.esquemas.mensagem import AtualizacaoDeMensagem, CadastroDeMensagem, MensagemSaida, _QUEM
from app.esquemas.notificacao import CadastroDeNotificacao
from app.esquemas.parada import CadastroDeParada, _VISITA
from app.esquemas.preferencia import CadastroDePreferencia, _ACOMODACOES, _ESTILOS
from app.esquemas.proposta import CadastroDeProposta, DiaDeProposta, PropostaDetalhe, _STATUS
from app.esquemas.usuario import UsuarioSaida
from app.esquemas.viagem import CadastroDeViagem, _FAIXAS

_ESQUEMA = Path("db/esquema.sql").read_text()
_PACOTE = Path("app/esquemas")


def _codigos_do_check(nome: str) -> set[str]:
    inicio = _ESQUEMA.index(f"CONSTRAINT {nome}")
    trecho = _ESQUEMA[inicio:]
    cortes = [trecho.find(marca, 1) for marca in ("\n    CONSTRAINT ", "\n);")]
    cortes = [corte for corte in cortes if corte != -1]
    corpo = trecho[: min(cortes)]
    return set(re.findall(r"'([^']*)'", corpo))


def test_codigos_dos_schemas_repetem_o_check_do_esquema():
    assert set(_ESTILOS.values()) == _codigos_do_check("preferencias_estilo")
    assert set(_ACOMODACOES.values()) == _codigos_do_check("preferencias_acomodacao")
    assert set(_APARENCIAS.values()) == _codigos_do_check("configuracoes_aparencia")
    assert _codigos_do_check("configuracoes_idioma") == {"pt-BR"}
    assert _TIPOS == _codigos_do_check("lugares_tipo_busca")
    assert set(_FAIXAS.values()) == _codigos_do_check("viagens_faixa")
    assert _STATUS == _codigos_do_check("propostas_status")
    assert _VISITA == _codigos_do_check("paradas_horario")
    assert _QUEM == _codigos_do_check("mensagens_quem")
    assert _ORIGENS == _codigos_do_check("geracoes_origem")
    assert _STATUS_GERACAO == _codigos_do_check("geracoes_status")
    assert _MOTIVOS == _codigos_do_check("chamadas_motivo")
    assert _RESULTADOS == _codigos_do_check("chamadas_resultado")
    assert _CONFERENCIAS == _codigos_do_check("avisos_conferencia")
    assert _DECISOES == _codigos_do_check("avisos_decisao")


def test_dia_embutido_na_proposta_cabe_no_dia_de_roteiro():
    for nome, campo in DiaDeProposta.model_fields.items():
        assert DiaRoteiroSaida.model_fields[nome].annotation == campo.annotation
    assert "id_proposta" not in DiaDeProposta.model_fields
    assert "paradas" not in DiaDeProposta.model_fields
    assert "PropostaDetalhe" not in str(PropostaDetalhe.model_fields["dias"].annotation)
    assert PropostaDetalhe.model_fields["dias"].annotation == list[DiaDeProposta]


def test_vinculo_de_mensagem_e_geracao_nao_troca_de_tabela():
    assert "id_da_geracao" in CadastroDeMensagem.model_fields
    assert "id_da_geracao" not in AtualizacaoDeMensagem.model_fields
    assert "id_da_geracao" not in MensagemSaida.model_fields
    assert "id_mensagem" in GeracaoSaida.model_fields
    assert "id_mensagem" in CadastroDeGeracao.model_fields
    assert "id_mensagem" not in MensagemSaida.model_fields


def test_resposta_da_conta_nao_publica_senha_e_conversa_nao_tem_corpo():
    assert "senha" not in UsuarioSaida.model_fields
    assert "senha_protegida" not in UsuarioSaida.model_fields
    import app.esquemas.conversa as conversa

    classes = [
        valor
        for valor in vars(conversa).values()
        if inspect.isclass(valor) and valor.__module__ == conversa.__name__
    ]
    assert classes == [ConversaSaida]


def test_identificador_do_pai_nao_entra_no_corpo_de_escrita():
    corpos = (
        (CadastroDePreferencia, "id_do_usuario"),
        (CadastroDeNotificacao, "id_do_usuario"),
        (CadastroDeConfiguracao, "id_do_usuario"),
        (CadastroDeViagem, "id_do_usuario"),
        (CadastroDeDestino, "id_da_viagem"),
        (CadastroDeProposta, "id_da_viagem"),
        (CadastroDeDiaRoteiro, "id_proposta"),
        (CadastroDeParada, "id_do_dia"),
        (CadastroDeGeracao, "id_da_viagem"),
        (CadastroDeChamadaIA, "id_geracao"),
        (CadastroDeAvisoRoteiro, "id_proposta"),
        (CadastroDeMensagem, "id_da_conversa"),
    )
    for corpo, campo in corpos:
        assert campo not in corpo.model_fields


def test_nenhum_schema_consulta_banco():
    for caminho in _PACOTE.glob("*.py"):
        texto = caminho.read_text()
        for proibido in (
            "sqlalchemy",
            "app.modelos",
            "app.repositorios",
            "app.servicos",
            "app.banco",
        ):
            assert proibido not in texto
