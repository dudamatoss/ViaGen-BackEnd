"""Lugares que o assistente pesquisou e mostrou nesta viagem, guardados no servidor.

A pesquisa do Google devolve o `place_id`, as coordenadas, a nota, a faixa de preço e o horário. Tudo
isso fica aqui, por conta e viagem, e **o `place_id` nunca vai à OpenAI nem ao cliente**. O modelo
referencia cada candidato por um **ref** do servidor (`b1`, `b2`… para a busca do turno; `r1`, `r2`… para
a última lista mostrada à pessoa) e o servidor escreve o nome, o endereço e os números.

Serve a três coisas:

- resolver "o segundo" e "a opção 2" pelo número que a pessoa viu (`r2`), sem depender do nome que o
  modelo reescreve;
- levar o `place_id` do candidato escolhido, dentro do plano, até a execução (`servicos/confirmacao_de_alteracao.py`
  guarda; `servicos/execucao_de_alteracao.py` cria o `Lugar` só no botão), sem
  buscar o lugar de novo por nome;
- conferir que um nome próprio do texto do modelo veio de um candidato (`ia/verificacao.py`).

Limite conhecido (sem tabela nova): o armazenamento é a memória do processo, com validade e teto. Com
mais de um worker, o turno seguinte pode cair em outro processo e não achar a lista: o assistente então
não reconhece "o segundo", pergunta qual é e o fato fica no log (`candidato nao encontrado`). Nunca é um
problema de segurança: a chave é (viagem, conta), e `recentes` só é chamado depois da checagem de posse.
A persistência durável exige tabela nova e fica para uma etapa com migration autorizada.
"""

import logging
import re
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from decimal import Decimal

from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.validacao import url_https_valida

_registro = logging.getLogger("viagen.ia")

VALIDADE_EM_SEGUNDOS = 1800.0
LIMITE_DE_CONVERSAS = 2048
LIMITE_DE_CANDIDATOS = 10
LIMITE_DO_NOME = 120
LIMITE_DO_ENDERECO = 160
LIMITE_DA_CATEGORIA = 60
LIMITE_DOS_HORARIOS = 7
LIMITE_DA_LINHA_DE_HORARIO = 80

_CONTROLE = re.compile(r"[\x00-\x1f\x7f-\x9f  ]+")


def limpar_texto(texto: str | None, limite: int) -> str:
    """Texto do Google para o contexto e para a tela: sem quebra de linha nem caractere de controle, com teto.

    O `displayName` e o endereço são escritos por terceiros: não carregam instrução nem formatação.
    """

    if not texto:
        return ""
    sem_controle = _CONTROLE.sub(" ", texto)
    return " ".join(sem_controle.split())[:limite].strip()


@dataclass(frozen=True)
class Candidato:
    """Um lugar devolvido pela pesquisa. `numero` é a posição na lista mostrada à pessoa (base 1)."""

    numero: int
    id_google: str
    nome: str
    endereco: str | None
    cidade: str | None
    pais: str | None
    categoria: str | None
    latitude: Decimal | None
    longitude: Decimal | None
    sigla_do_pais: str | None = None
    avaliacao: float | None = None
    quantidade_de_avaliacoes: int | None = None
    faixa_de_preco: str | None = None
    horarios: tuple[str, ...] = ()
    # Tarefa 12: tipos do Google, só para conferir que o lugar escolhido é mesmo hospedagem ou aeroporto.
    tipos: tuple[str, ...] = ()
    tipo_principal: str | None = None
    # Tarefa 16 (M1): site oficial do Google (`websiteUri`, https já validado). Serve de fonte quando a busca web está desligada.
    site: str | None = None
    # D18: veio de pesquisa por ÁREA ("um hotel no Leblon"); `opcoes_da_area` são os nomes da lista mostrada à pessoa.
    por_area: bool = False
    opcoes_da_area: tuple[str, ...] = ()

    def com_numero(self, numero: int) -> "Candidato":
        return Candidato(**{**self.__dict__, "numero": numero})


def _site_https(site: str | None) -> str | None:
    return url_https_valida(site)


def candidatos_da_pesquisa(
    resultados: list[ResultadoDePesquisa],
    limite: int = LIMITE_DE_CANDIDATOS,
) -> tuple[Candidato, ...]:
    """Só entram resultados com nome utilizável, na mesma ordem e numeração do texto mostrado."""

    candidatos: list[Candidato] = []
    for resultado in resultados:
        nome = limpar_texto(resultado.nome_do_lugar, LIMITE_DO_NOME)
        if not nome or not resultado.id_google:
            continue
        horarios = tuple(
            linha
            for linha in (
                limpar_texto(item, LIMITE_DA_LINHA_DE_HORARIO)
                for item in (resultado.horarios or [])[:LIMITE_DOS_HORARIOS]
            )
            if linha
        )
        candidatos.append(
            Candidato(
                numero=len(candidatos) + 1,
                id_google=resultado.id_google,
                nome=nome,
                endereco=limpar_texto(resultado.endereco_completo, LIMITE_DO_ENDERECO) or None,
                cidade=limpar_texto(resultado.cidade, LIMITE_DO_NOME) or None,
                pais=limpar_texto(resultado.pais, LIMITE_DO_NOME) or None,
                categoria=limpar_texto(resultado.categoria, LIMITE_DA_CATEGORIA) or None,
                latitude=resultado.latitude,
                longitude=resultado.longitude,
                sigla_do_pais=resultado.sigla_do_pais,
                avaliacao=resultado.avaliacao,
                quantidade_de_avaliacoes=resultado.quantidade_de_avaliacoes,
                faixa_de_preco=resultado.faixa_de_preco,
                horarios=horarios,
                tipos=tuple(getattr(resultado, "_tipos", None) or ()),
                tipo_principal=resultado.tipo_principal,
                site=_site_https(resultado.site),
            )
        )
    return tuple(candidatos[:limite])


_guardados: "OrderedDict[tuple[uuid.UUID, uuid.UUID], tuple[float, tuple[Candidato, ...], uuid.UUID]]" = OrderedDict()


def guardar(id_da_viagem: uuid.UUID, id_do_usuario: uuid.UUID, candidatos: tuple[Candidato, ...]) -> uuid.UUID | None:
    """Substitui a lista da viagem pela última lista mostrada. Lista vazia não apaga a anterior.

    Devolve o identificador DESTA lista (E2): o cliente o devolve na ação `incluir_lugar`, e o servidor só a aceita se for a
    lista vigente da conta e da viagem (lista trocada, vencida ou de outro processo → ação obsoleta).
    """

    if not candidatos:
        return None
    chave = (id_da_viagem, id_do_usuario)
    _guardados.pop(chave, None)
    identificador = uuid.uuid4()
    _guardados[chave] = (time.monotonic() + VALIDADE_EM_SEGUNDOS, candidatos, identificador)
    while len(_guardados) > LIMITE_DE_CONVERSAS:
        _guardados.popitem(last=False)
    return identificador


def _lista_vigente(id_da_viagem: uuid.UUID, id_do_usuario: uuid.UUID):
    chave = (id_da_viagem, id_do_usuario)
    item = _guardados.get(chave)
    if item is None:
        return None
    if time.monotonic() >= item[0]:
        _guardados.pop(chave, None)
        return None
    return item


def recentes(id_da_viagem: uuid.UUID, id_do_usuario: uuid.UUID) -> tuple[Candidato, ...]:
    item = _lista_vigente(id_da_viagem, id_do_usuario)
    return () if item is None else item[1]


# E2-1: a lista que o ÚLTIMO turno exibiu (por id). Serve para saber se a mensagem seguinte responde a ela, sem depender de o
# texto da fala citar os nomes (o modelo real não os escreve: os nomes vão em `lugares`). Turno sem lugares limpa a marca.
_exibicoes: "OrderedDict[tuple[uuid.UUID, uuid.UUID], uuid.UUID]" = OrderedDict()


def marcar_exibicao(id_da_viagem: uuid.UUID, id_do_usuario: uuid.UUID, id_da_lista: uuid.UUID | None) -> None:
    chave = (id_da_viagem, id_do_usuario)
    _exibicoes.pop(chave, None)
    if id_da_lista is not None:
        _exibicoes[chave] = id_da_lista
        while len(_exibicoes) > LIMITE_DE_CONVERSAS:
            _exibicoes.popitem(last=False)


def lista_exibida_no_ultimo_turno(id_da_viagem: uuid.UUID, id_do_usuario: uuid.UUID) -> bool:
    """A lista vigente é exatamente a que o último turno mostrou (e ainda não venceu)."""

    exibida = _exibicoes.get((id_da_viagem, id_do_usuario))
    return exibida is not None and exibida == id_da_lista_vigente(id_da_viagem, id_do_usuario)


def id_da_lista_vigente(id_da_viagem: uuid.UUID, id_do_usuario: uuid.UUID) -> uuid.UUID | None:
    item = _lista_vigente(id_da_viagem, id_do_usuario)
    return None if item is None else item[2]


def lista_por_id(id_da_viagem: uuid.UUID, id_do_usuario: uuid.UUID, id_da_lista: uuid.UUID) -> tuple[Candidato, ...] | None:
    """A lista só se for a vigente desta conta e viagem com este identificador; senão None (ação obsoleta)."""

    item = _lista_vigente(id_da_viagem, id_do_usuario)
    return item[1] if item is not None and item[2] == id_da_lista else None


@dataclass(frozen=True)
class PedidoPendente:
    """Plano que foi recusado com uma pergunta: os pedidos feitos e qual deles travou.

    Guardado para o turno em que a pessoa responde ("Museu (09:00)"): sem isso, os outros pedidos do plano
    ("No pedido 2 de 3") ficariam só no histórico em texto e poderiam se perder. Só dados do pedido (dia,
    atividade, horário, `ref`), nunca identificador do banco. Mesma validade e mesma limitação de processo
    da lista de lugares.
    """

    pergunta: str
    itens: tuple[dict, ...]
    posicao: int
    total: int
    # D8: código da recusa (ex.: "saida_atividade_nao_cabe") e os lugares verificados (b1…) que os itens citam: o candidato do
    # aeroporto achado na busca do turno anterior precisa sobreviver à pergunta, senão a resposta cai em `lugar_desconhecido`.
    codigo: str | None = None
    candidatos: tuple[tuple[str, "Candidato"], ...] = ()
    # E2: identificador da pergunta (volta na ação `escolher_opcao`) e as opções exibidas, na ordem.
    opcoes: tuple[str, ...] = ()
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    # E2b: a mensagem que gerou o pedido; a escolha da opção é lida JUNTO dela pelas guardas ("Tire o Mercado… Sim, retirar o Farol").
    mensagem: str | None = None


_pedidos: "OrderedDict[tuple[uuid.UUID, uuid.UUID], tuple[float, PedidoPendente]]" = OrderedDict()


def guardar_pedido(id_da_viagem: uuid.UUID, id_do_usuario: uuid.UUID, pedido: PedidoPendente) -> None:
    chave = (id_da_viagem, id_do_usuario)
    _pedidos.pop(chave, None)
    _pedidos[chave] = (time.monotonic() + VALIDADE_EM_SEGUNDOS, pedido)
    while len(_pedidos) > LIMITE_DE_CONVERSAS:
        _pedidos.popitem(last=False)


def pedido_pendente(id_da_viagem: uuid.UUID, id_do_usuario: uuid.UUID) -> PedidoPendente | None:
    chave = (id_da_viagem, id_do_usuario)
    item = _pedidos.get(chave)
    if item is None:
        return None
    if time.monotonic() >= item[0]:
        _pedidos.pop(chave, None)
        return None
    return item[1]


def pedido_por_id(id_da_viagem: uuid.UUID, id_do_usuario: uuid.UUID, id_da_pergunta: uuid.UUID) -> PedidoPendente | None:
    pedido = pedido_pendente(id_da_viagem, id_do_usuario)
    return pedido if pedido is not None and pedido.id == id_da_pergunta else None


def limpar_pedido(id_da_viagem: uuid.UUID, id_do_usuario: uuid.UUID) -> None:
    _pedidos.pop((id_da_viagem, id_do_usuario), None)


def registrar_ausencia(ref: str) -> None:
    """Candidato pedido e não encontrado (outro worker, validade vencida ou ref errado). Só log, sem dado."""

    _registro.info("candidato nao encontrado ref=%s", ref)


_ganchos_de_esquecimento: list = []


def ao_esquecer_a_viagem(gancho) -> None:
    """Registra uma função `f(id_da_viagem)` chamada quando a conversa/viagem é excluída (ex.: cache da busca web)."""

    if gancho not in _ganchos_de_esquecimento:
        _ganchos_de_esquecimento.append(gancho)


def esquecer_da_viagem(id_da_viagem: uuid.UUID) -> None:
    """Apaga a lista de todas as contas desta viagem. Chamado ao excluir a conversa ou a viagem."""

    for gancho in _ganchos_de_esquecimento:
        gancho(id_da_viagem)
    for chave in [chave for chave in _guardados if chave[0] == id_da_viagem]:
        _guardados.pop(chave, None)
        _exibicoes.pop(chave, None)
    for chave in [chave for chave in _pedidos if chave[0] == id_da_viagem]:
        _pedidos.pop(chave, None)


def esquecer_todos() -> None:
    """Para os testes."""

    _guardados.clear()
    _pedidos.clear()
    _exibicoes.clear()
