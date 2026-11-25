"""Plano composto: de uma lista de pedidos do modelo a um plano de N operações, validado inteiro.

O modelo pede (`propor_alteracao(operacoes[])`); aqui o backend **expande** os pedidos em operações
simples (as mesmas seis que o plano de uma operação já grava) e valida o conjunto:

- cada operação é planejada por `planejar_alteracao` sobre o **estado resultante da anterior** (um
  contexto em memória, atualizado com a mesma função `aplicar` da execução), então o plano que o cartão
  mostra é o que a execução fará;
- `ajustar_chegada`, `deslocar_a_partir_de` e `ajustar_ritmo` são instruções de alto nível: viram
  `alterar_horarios`, `transferir_entre_dias`, `remover_atividade` e `adicionar_parada`, com o motivo de
  cada uma no texto do cartão. **Nada é apagado sem estar no cartão**;
- a criação de lugar só vem de candidato verificado do Places (`lugar_ref`); o modelo não escolhe id;
- qualquer operação recusada recusa o plano todo, com a pergunta certa. Nada é gravado aqui.

O limite é de `MAXIMO_DE_OPERACOES` (8). A confirmação, a execução atômica e o 409 são os de sempre
(`servicos/confirmacao_de_alteracao.py`, `servicos/execucao_de_alteracao.py`).


Este módulo virou um pacote (Tarefa 14, Etapa 2). Cada submódulo guarda uma parte do plano; os nomes
antigos (inclusive os privados que o assistente e os testes importam) continuam importáveis daqui.
"""

from app.ia.composto.tipos import (
    ANTECEDENCIA_PADRAO_DA_SAIDA,
    Expansao,
    INSTRUCOES,
    ItemDeOperacao,
    OPERACOES_DO_PEDIDO,
    OPERACOES_NOVAS,
    OPERACOES_SIMPLES,
    Primitiva,
    ResultadoDoPlano,
    _DURACAO_PADRAO,
    _FIM_DO_DIA,
    _FOLGA_ENTRE_ATIVIDADES,
    _JANELA_DO_DIA,
    _MARGEM_PADRAO,
    _MAXIMO_DE_RETIRADAS_AO_ADAPTAR,
    _MAXIMO_TRANQUILO_PADRAO,
    _MENOR_ATIVIDADE,
    _MOTIVOS_DE_RECUSA,
    _TIPOS_FIXOS,
    _TIPOS_FORA_DA_CONTA,
    _com_motivo,
    _dia_ou_pergunta,
    _dias_ordenados,
    _duracao,
    _hora,
    _ler_hora,
    _minutos,
    _ordenar_por_ordem_decrescente,
    _ordenar_por_ordem_decrescente_por_dia,
    _pergunta,
    _recusa,
    _saida_horario,
    _saida_remover,
    _texto_hora,
    plano_de_pergunta,
)
from app.ia.composto.contexto_em_memoria import (
    aplicar_ao_contexto,
)
from app.ia.composto.expansoes import (
    _expandir_chegada,
    _expandir_deslocar,
    _expandir_movimentado,
    _expandir_reordenacao,
    _expandir_ritmo,
    _expandir_tranquilo,
    _primeira_folga,
    _primitiva_do_item,
    _prioridade,
)
from app.ia.composto.horarios import (
    _DIT_MANHA,
    _DIT_NOITE,
    _DIT_TARDE,
    _FOLGA_DO_PERIODO,
    _NAO_E_REFEICAO,
    _NOME_DO_PERIODO,
    _ORACAO_DE_CHEGADA,
    _PEDIU_FORA_DO_COMUM,
    _PERIODOS,
    _REFEICOES,
    _REFERENCIA_DE_HORARIO,
    _destacar_periodo,
    _folga_no_periodo,
    _folga_plausivel,
    _folgas_com_duracao,
    _folgas_do_dia,
    _janela_da_operacao,
    _ocupados_sem,
    _pediu_horario_incomum,
    _periodo_do_item,
    _sem_referencias,
    aviso_de_refeicao,
    folgas_de_encaixe,
    periodo_dito,
)
from app.ia.composto.linguagem import (
    _ABERTURA_AFIRMATIVA,
    _AFIRMATIVO,
    _CLAUSULAS,
    _DIA_NUMERO,
    _DIZ_QUE_FICA,
    _ESCOLHA_MANTER,
    _ESCOLHA_PASSAR,
    _ESCOLHA_RETIRAR,
    _ESCOPO_AMPLO,
    _GENERICAS_DE_NOME,
    _NEGATIVO,
    _NEGA_EM_QUALQUER_POSICAO,
    _NUMERO_ORDINAL_DIA,
    _ORD,
    _ORDINAIS,
    _ORDINAIS_DE_DIA,
    _ORDINAL,
    _ORDINAL_DIA,
    _PALAVRAS_SEM_PESO,
    _PEDE_ADAPTAR,
    _PERGUNTA_DE_ATIVIDADE,
    _PERGUNTA_DE_ESCOPO,
    _RITMO_OU_CHEGADA,
    _SO_ESTE_ESCOPO,
    _SUBSTANTIVO_DEPOIS,
    _ULTIMO_DIA,
    _VERBO_DE_INCLUIR,
    _VERBO_DE_REMOVER,
    _VERBO_DE_TIRAR_OU_TROCAR,
    _VERBO_DE_TROCAR,
    _apoio,
    _citada,
    _consente,
    _normal,
    _parada_do_item,
    _resposta,
    dias_citados,
    normalizar_escolha_da_chegada,
    ordinal_escolhido,
)
from app.ia.composto.escopo import (
    _dias_do_escopo,
    _diz_que_fica,
    _esta_nomeada,
    _nome_unico_na_viagem,
    _retirada_negada,
    _verbos_sem_atividade,
    guarda_de_escopo,
    guarda_de_troca,
)
from app.ia.composto.hospedagem import (
    _AVISO_SEM_RESERVA,
    _COM_VERBO,
    _PERGUNTA_DE_INFORMACAO,
    _TIPOS_DE_AEROPORTO,
    _ajustes_da_saida,
    _antecedencia_da_saida,
    _cidades_do_dia,
    _com_hora_da_chegada,
    _da_viagem,
    _destinos_do_estado,
    _eh_aeroporto,
    _eh_registro,
    _expandir_nova,
    _expandir_saida,
    _fora_da_viagem,
    _hospedagens_do_estado,
    _hotel_nomeado,
    _mesma_cidade,
    _perto,
    _planejar_aeroporto,
    _planejar_hospedagem,
    _planejar_nova,
    _saida_neutra,
    escolha_sem_verbo,
    hotel_escolhido_da_lista,
    lista_de_hotel_imediata,
    plano_inviavel_por_cidade,
)
from app.ia.composto.planejamento import (
    _FRASE_DA_INCOERENCIA,
    _alvo_unico_no_original,
    _com_a_atividade_citada,
    _com_ordem_atual,
    _dia_final_incoerente,
    _inclusao_sem_horario,
    _pergunta_de_sobreposicao,
    _planejar_primitiva,
    _rotulo_do_item,
    planejar_operacoes,
)

# Nomes que o módulo único importava e que outros módulos ou testes ainda leem daqui.
import re
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import time
from typing import Callable, Literal
from pydantic import BaseModel, ConfigDict, ValidationError
from app.erros import ExecucaoRecusada
from app.esquemas.alteracao import OperacaoPlanejada, PlanoDeAlteracao
from app.ia.alteracao import (
    _IMPACTO,
    ordem_pedida,
    _achar_parada,
    _esclarecer,
    _plano,
    planejar_alteracao,
)
from app.servicos.contexto_da_viagem import ContextoDaViagem, DiaDoContexto, ParadaDoContexto
from app.ia.esclarecimento import _opcoes_de_atividades
from app.ia.prompts.saida import ParametrosDeAlteracao, SaidaDeAlteracao
from app.servicos.recomendacoes import Candidato
from app.servicos.resumo_da_alteracao import montar_resumo_estruturado, resumo_curto
from app.ia.validacao import _compativel as _cidade_compativel
from app.ia.validacao import _normalizar as _normalizar_cidade
from app.ia.validacao import LIMITE_DE_VIZINHANCA_EM_KM, graus_em_km, lugar_verificado_aceito, pontos_localizados
from app.mapas.pesquisa import categoria_aceita
from app.servicos.aplicar_alteracao import DiaAlvo, ParadaAlvo, _exigir_dia_coerente, aplicar, ordem_cronologica
from app.servicos.confirmacao_de_alteracao import MAXIMO_DE_OPERACOES, operacao_executavel
