"""O contexto da IA leva tipo e conteúdo da parada, e a parada antiga continua válida (Tarefa 9)."""

import uuid
from datetime import time

from app.servicos.contexto_da_viagem import ParadaDoContexto
from app.ia.prompts.comum import dados_do_contexto  # noqa: F401  (garante a importação do prompt)


def _base(**extra):
    dados = dict(
        id=uuid.uuid4(),
        ordem_no_dia=1,
        nome_da_parada="Museu",
        cidade="Vitória",
        pais="Brasil",
        hora_de_inicio=time(9),
        hora_de_fim=time(10),
        duracao_em_minutos=60,
        horario_visita="ainda_nao_verificado",
        comentario=None,
        lugar=None,
        deslocamento=None,
    )
    dados.update(extra)
    return dados


def test_parada_antiga_sem_os_campos_novos_continua_valida_no_contexto():
    parada = ParadaDoContexto(**_base())

    assert parada.tipo_da_parada is None and parada.destaques is None


def test_campos_novos_entram_no_contexto():
    parada = ParadaDoContexto(
        **_base(
            tipo_da_parada="atracao",
            atividade_principal="Visitar o acervo",
            descricao="Museu de arte.",
            destaques=["Acervo"],
            dicas=["Vá cedo."],
        )
    )

    dump = parada.model_dump(mode="json")
    assert dump["tipo_da_parada"] == "atracao" and dump["destaques"] == ["Acervo"]


def test_montagem_a_partir_do_orm_copia_os_campos_novos():
    from app.servicos.contexto_da_viagem import _parada as montar
    from app.modelos.parada import Parada

    orm = Parada(
        id=uuid.uuid4(),
        id_do_dia=uuid.uuid4(),
        ordem_no_dia=1,
        nome_da_parada="Museu",
        cidade="Vitória",
        pais="Brasil",
        hora_de_inicio=time(9),
        hora_de_fim=time(10),
        horario_visita="ainda_nao_verificado",
        tipo_da_parada="atracao",
        atividade_principal="Visitar o acervo",
        descricao="Museu de arte.",
        destaques=["Acervo"],
        dicas=["Vá cedo."],
    )

    parada = montar(orm, {}, {}, [])

    assert (parada.tipo_da_parada, parada.atividade_principal, parada.descricao) == (
        "atracao",
        "Visitar o acervo",
        "Museu de arte.",
    )
    assert parada.destaques == ["Acervo"] and parada.dicas == ["Vá cedo."]
