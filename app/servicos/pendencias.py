"""Situação de um rascunho gerado, recomputada na leitura (T18). Não chama o Google, a IA nem grava.

Tudo aqui é **derivado** (sem coluna nova): quais paradas ainda exigem lugar, se a parada é um ponto obrigatório
(escolhido pela pessoa em `pontos_destino`), de onde vem cada parada e se o rascunho está completo. A fonte do motivo e
dos conflitos são as linhas de `avisos_roteiro` (`pendencia_<motivo>` e `conflito_<codigo>[_<ref>]`) que a geração grava.

Limitação assumida (B3, revisão do contrato): a tabela `lugares` não guarda os tipos do Google, então "lugar válido" aqui
confere coordenada, cidade e país (e o viewport da cidade quando ele está em cache), **não** o tipo do lugar.
"""

import re
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.esquemas.parada import TIPOS_SEM_LUGAR
from app.esquemas.pendencia import Conflito, ObrigatorioSaida, Pendencia
from app.mapas.identificacao import compativel, destino_da_parada, exige_lugar, lugar_aceito
from app.mapas.pontos import contexto_em_cache
from app.mapas.texto import normalizar
from app.modelos.destino import Destino
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.ponto_destino import PontoDestino
from app.repositorios.aviso_roteiro import AvisoRoteiroRepository
from app.repositorios.destino import DestinoRepository
from app.repositorios.geracao import PREFIXO_DE_RETOMADA
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.paginacao import listar_todas
from app.repositorios.parada import ParadaRepository
from app.repositorios.ponto_destino import PontoDestinoRepository

CODIGOS_DE_ERRO_DE_GERACAO_INCOMPLETA = frozenset({"locais_nao_confirmados", "ponto_obrigatorio_sem_janela"})
PREFIXO_DA_PENDENCIA = "pendencia_"
PREFIXO_DO_CONFLITO = "conflito_"
_CODIGOS_DE_CONFLITO = ("sem_janela", "horario_funcionamento", "distancia", "tempo", "dia_indisponivel")
_REF_DO_CONFLITO = re.compile(r"_(p\d+)$")


@dataclass(frozen=True)
class PontoObrigatorio:
    """Ponto escolhido pela pessoa, com a ref que o prompt usa (`p1…`, na ordem do destino e do ponto)."""

    ref: str
    nome: str
    id_google: str
    id_do_destino: uuid.UUID
    cidade: str | None
    pais: str | None
    latitude: Decimal | None = None
    longitude: Decimal | None = None


@dataclass
class SituacaoDoRascunho:
    pendencias: list[Pendencia] = field(default_factory=list)
    total_de_locais: int = 0
    locais_confirmados: int = 0
    obrigatorios: list[ObrigatorioSaida] = field(default_factory=list)
    conflitos: list[Conflito] = field(default_factory=list)
    ids_das_obrigatorias: set[uuid.UUID] = field(default_factory=set)

    @property
    def completa(self) -> bool:
        sem_janela = any(c.codigo == "sem_janela" for c in self.conflitos) or any(
            o.situacao == "em_conflito" and o.id_da_parada is None for o in self.obrigatorios
        )
        return not self.pendencias and not sem_janela


def pontos_obrigatorios(
    destinos: list[Destino], pontos: list[PontoDestino]
) -> list[PontoObrigatorio]:
    """Refs `p1…` na ordem do destino (`ordem_do_destino`) e do ponto (`ordem`): a mesma do prompt da geração."""

    por_destino = {destino.id: destino for destino in destinos}
    ordenados = sorted(
        (ponto for ponto in pontos if ponto.id_do_destino in por_destino),
        key=lambda ponto: (por_destino[ponto.id_do_destino].ordem_do_destino, ponto.ordem),
    )
    return [
        PontoObrigatorio(
            ref=f"p{indice}",
            nome=ponto.nome,
            id_google=ponto.id_google,
            id_do_destino=ponto.id_do_destino,
            cidade=ponto.cidade or por_destino[ponto.id_do_destino].cidade or por_destino[ponto.id_do_destino].nome_destino,
            pais=ponto.pais or por_destino[ponto.id_do_destino].pais,
        )
        for indice, ponto in enumerate(ordenados, start=1)
    ]


def parada_e_obrigatoria(parada: Parada, lugar: Lugar | None, obrigatorios: list[PontoObrigatorio]) -> bool:
    """Ponto escolhido pela pessoa: o `id_google` do lugar da parada é o de um ponto da viagem. Último recurso (dado
    antigo, parada ainda sem lugar): atração com o mesmo nome do ponto na mesma cidade."""

    if parada.tipo_da_parada in TIPOS_SEM_LUGAR:
        return False
    if lugar is not None and any(lugar.id_google == ponto.id_google for ponto in obrigatorios):
        return True
    if lugar is None and parada.tipo_da_parada in (None, "atracao"):
        nome = normalizar(parada.nome_da_parada)
        return any(
            normalizar(ponto.nome) == nome and (not ponto.cidade or compativel(ponto.cidade, parada.cidade))
            for ponto in obrigatorios
        )
    return False


def origem_da_parada(tipo: str | None, obrigatoria: bool) -> str | None:
    """`solicitado_pelo_cliente` | `sugerido_pelo_viagen` | nulo (hospedagem, chegada, deslocamento, livre, dado antigo)."""

    if obrigatoria:
        return "solicitado_pelo_cliente"
    if tipo in ("atracao", "restaurante"):
        return "sugerido_pelo_viagen"
    return None


def lugar_valido_para_parada(lugar: Lugar | None, parada: Parada, destinos: list[Destino]) -> bool:
    """Coordenada válida, cidade/país compatíveis e dentro do viewport da cidade (quando em cache). Sem tipo (B3)."""

    if lugar is None or lugar.latitude is None or lugar.longitude is None:
        return False
    try:
        latitude, longitude = Decimal(lugar.latitude), Decimal(lugar.longitude)
    except Exception:  # noqa: BLE001 - dado inválido nunca resolve pendência
        return False
    if not (Decimal(-90) <= latitude <= Decimal(90) and Decimal(-180) <= longitude <= Decimal(180)):
        return False
    retangulo = None
    destino = destino_da_parada(parada, destinos) if destinos else None
    if isinstance(destino, Destino) and destino.id_google_cidade:
        contexto = contexto_em_cache(destino.id_google_cidade)
        retangulo = contexto.retangulo if contexto is not None else None
    return lugar_aceito(
        nome=lugar.nome_do_lugar,
        endereco=lugar.endereco_completo,
        cidade=lugar.cidade,
        pais=lugar.pais,
        latitude=lugar.latitude,
        longitude=lugar.longitude,
        parada=parada,
        retangulo=retangulo,
        exigir_nome=False,
        tipos=None,
        tipo_principal=None,
        regiao=None,
    )


def _codigo_e_ref(problema: str) -> tuple[str, str | None]:
    corpo = problema.removeprefix(PREFIXO_DO_CONFLITO)
    ref = None
    achado = _REF_DO_CONFLITO.search(corpo)
    if achado:
        ref = achado.group(1)
        corpo = corpo[: achado.start()]
    return corpo, ref


@dataclass
class BaseDaViagem:
    """O que é da VIAGEM (igual para todos os rascunhos dela): destinos, pontos e obrigatórios. Carregada uma vez (BE-9)."""

    destinos: list[Destino]
    obrigatorios: list[PontoObrigatorio]


async def carregar_base_da_viagem(sessao: AsyncSession, id_da_viagem: uuid.UUID, destinos: list[Destino] | None = None) -> BaseDaViagem:
    if destinos is None:
        destinos = await listar_todas(DestinoRepository(sessao).listar, id_da_viagem, DestinoRepository.LIMITE_MAXIMO)
    pontos = await PontoDestinoRepository(sessao).listar_dos_destinos([destino.id for destino in destinos])
    return BaseDaViagem(destinos=destinos, obrigatorios=pontos_obrigatorios(destinos, pontos))


async def situacao_da_proposta(
    sessao: AsyncSession,
    id_da_viagem: uuid.UUID,
    id_da_proposta: uuid.UUID,
    *,
    base: BaseDaViagem | None = None,
    destinos: list[Destino] | None = None,
    dias: list | None = None,
    paradas: list[Parada] | None = None,
    lugares: dict[uuid.UUID, Lugar] | None = None,
) -> SituacaoDoRascunho:
    """Recomputa pendências, obrigatórios e conflitos do rascunho como ele está AGORA no banco.

    BE-9: quem já carregou a viagem (listagem de gerações) ou o roteiro (roteiro completo) passa `base`, `dias`, `paradas` e
    `lugares` e evita repetir as mesmas consultas; sem eles, tudo é lido aqui."""

    if dias is None:
        dias = await listar_todas(DiaRoteiroRepository(sessao).listar, id_da_proposta, DiaRoteiroRepository.LIMITE_MAXIMO)
    if paradas is None:
        paradas = await ParadaRepository(sessao).listar_dos_dias([dia.id for dia in dias])
    numero_do_dia = {dia.id: dia.numero_do_dia for dia in dias}
    if lugares is None:
        lugares = {
            lugar.id: lugar
            for lugar in await LugarRepository(sessao).buscar_por_ids(
                [p.id_lugar for p in paradas if p.id_lugar is not None]
            )
        }
    if base is None:
        base = await carregar_base_da_viagem(sessao, id_da_viagem, destinos)
    destinos, obrigatorios = base.destinos, base.obrigatorios
    avisos = await listar_todas(AvisoRoteiroRepository(sessao).listar, id_da_proposta, AvisoRoteiroRepository.LIMITE_MAXIMO)
    motivo_gravado: dict[uuid.UUID, str] = {}
    conflitos_gravados = []
    for aviso in avisos:
        if aviso.problema.startswith(PREFIXO_DA_PENDENCIA) and aviso.id_parada is not None:
            motivo_gravado[aviso.id_parada] = aviso.problema.removeprefix(PREFIXO_DA_PENDENCIA)
        elif aviso.problema.startswith(PREFIXO_DO_CONFLITO):
            conflitos_gravados.append(aviso)

    situacao = SituacaoDoRascunho()
    for parada in sorted(paradas, key=lambda p: (numero_do_dia.get(p.id_do_dia, 0), p.ordem_no_dia)):
        lugar = lugares.get(parada.id_lugar) if parada.id_lugar is not None else None
        obrigatoria = parada_e_obrigatoria(parada, lugar, obrigatorios)
        if obrigatoria:
            situacao.ids_das_obrigatorias.add(parada.id)
        if not exige_lugar(parada.tipo_da_parada, parada.nome_da_parada):
            continue
        situacao.total_de_locais += 1
        if lugar_valido_para_parada(lugar, parada, destinos):
            situacao.locais_confirmados += 1
            continue
        motivo = motivo_gravado.get(parada.id)
        if motivo not in _MOTIVOS:
            motivo = "lugar_incompativel" if lugar is not None else "nao_encontrado"
        situacao.pendencias.append(
            Pendencia(
                id_da_parada=parada.id,
                numero_do_dia=numero_do_dia.get(parada.id_do_dia, 0),
                ordem_no_dia=parada.ordem_no_dia,
                nome=parada.nome_da_parada,
                tipo=parada.tipo_da_parada or "atracao",
                obrigatoria=obrigatoria,
                motivo=motivo,  # type: ignore[arg-type]
            )
        )

    por_google = {}
    for parada in paradas:
        lugar = lugares.get(parada.id_lugar) if parada.id_lugar is not None else None
        if lugar is not None and parada.id not in por_google.values():
            por_google.setdefault(lugar.id_google, parada)
    conflito_da_ref: dict[str, set[str]] = {}
    for aviso in conflitos_gravados:
        codigo, ref = _codigo_e_ref(aviso.problema)
        conflito_da_ref.setdefault(ref or aviso.problema, set()).add(codigo)
        situacao.conflitos.append(
            Conflito(
                ponto=_nome_do_ponto(ref, obrigatorios, aviso.mensagem),
                ref=ref,
                id_da_parada=aviso.id_parada,
                codigo=codigo,
                explicacao=aviso.mensagem,
            )
        )
    incluidas: set[str] = set()
    for ponto in obrigatorios:
        parada = por_google.get(ponto.id_google) or next(
            (p for p in paradas if parada_e_obrigatoria(p, None, [ponto]) and p.id_lugar is None), None
        )
        em_conflito = "horario_funcionamento" in conflito_da_ref.get(ponto.ref, set())  # `distancia` é só informativo
        if parada is not None and parada.tipo_da_parada not in TIPOS_SEM_LUGAR:
            incluidas.add(ponto.ref)
            situacao.obrigatorios.append(
                ObrigatorioSaida(
                    ref=ponto.ref,
                    nome=ponto.nome,
                    id_google=ponto.id_google,
                    id_da_parada=parada.id,
                    numero_do_dia=numero_do_dia.get(parada.id_do_dia),
                    ordem_no_dia=parada.ordem_no_dia,
                    situacao="em_conflito" if em_conflito else "incluido",
                )
            )
        else:
            situacao.obrigatorios.append(
                ObrigatorioSaida(ref=ponto.ref, nome=ponto.nome, id_google=ponto.id_google, situacao="em_conflito")
            )
    # BE-5: o ponto que estava `sem_janela` e passou a existir no rascunho (CRUD, assistente) não mantém o rascunho incompleto.
    situacao.conflitos = [c for c in situacao.conflitos if not (c.codigo == "sem_janela" and c.ref in incluidas)]
    return situacao


_MOTIVOS = frozenset(
    {
        "nao_encontrado",
        "ambiguo",
        "fora_da_cidade",
        "tipo_incompativel",
        "lugar_incompativel",
        "google_indisponivel",
        "cota",
        "tempo",
    }
)


def _nome_do_ponto(ref: str | None, obrigatorios: list[PontoObrigatorio], padrao: str) -> str:
    for ponto in obrigatorios:
        if ponto.ref == ref:
            return ponto.nome
    return padrao[:80]


async def obrigatoriedade_da_parada(
    sessao: AsyncSession,
    id_da_viagem: uuid.UUID,
    id_da_proposta: uuid.UUID,
    parada: Parada,
    novo_id_lugar: uuid.UUID | None = None,
) -> tuple[bool, bool]:
    """(a parada é um ponto obrigatório, existe OUTRA parada do rascunho com o mesmo ponto).

    A segunda resposta dispensa a confirmação ao remover uma duplicata (M2-iv). Só leitura."""

    destinos = await listar_todas(DestinoRepository(sessao).listar, id_da_viagem, DestinoRepository.LIMITE_MAXIMO)
    pontos = await PontoDestinoRepository(sessao).listar_dos_destinos([destino.id for destino in destinos])
    obrigatorios = pontos_obrigatorios(destinos, pontos)
    if not obrigatorios:
        return False, False
    lugar = await LugarRepository(sessao).buscar_por_id(parada.id_lugar) if parada.id_lugar is not None else None
    if not parada_e_obrigatoria(parada, lugar, obrigatorios):
        return False, False
    if novo_id_lugar is not None:
        # BE-12: trocar o lugar por outro que continua sendo o do ponto (ou por onde a parada ainda é o ponto) não "tira" o ponto.
        novo = await LugarRepository(sessao).buscar_por_id(novo_id_lugar)
        if novo is not None and parada_e_obrigatoria(parada, novo, obrigatorios):
            return False, False
    dias = await listar_todas(DiaRoteiroRepository(sessao).listar, id_da_proposta, DiaRoteiroRepository.LIMITE_MAXIMO)
    outras = [p for p in await ParadaRepository(sessao).listar_dos_dias([dia.id for dia in dias]) if p.id != parada.id]
    lugares = {
        item.id: item
        for item in await LugarRepository(sessao).buscar_por_ids([p.id_lugar for p in outras if p.id_lugar is not None])
    }
    duplicada = any(
        parada_e_obrigatoria(outra, lugares.get(outra.id_lugar) if outra.id_lugar is not None else None, obrigatorios)
        and (lugar is None or lugares.get(outra.id_lugar) is not None and lugares[outra.id_lugar].id_google == lugar.id_google)
        for outra in outras
    )
    return True, duplicada


async def exigir_geracao_completa(sessao: AsyncSession, id_da_viagem: uuid.UUID, id_da_proposta: uuid.UUID) -> None:
    """409 `geracao_incompleta` (T18, M4/M5): o rascunho veio de uma geração `bloqueada` por locais não confirmados ou por
    ponto obrigatório sem janela **e** ainda tem pendência/obrigatório sem lugar. Geração `concluida` antiga nunca recebe."""

    from app.erros import ConflitoComCodigo
    from app.repositorios.geracao import GeracaoRepository

    geracao = await GeracaoRepository(sessao).buscar_por_proposta(id_da_proposta)
    # BE-1: durante a retomada (e depois de uma retomada interrompida, antes de normalizar) o código gravado é
    # `retomando_<origem>`: o fim honesto vale do mesmo jeito.
    codigo = (geracao.codigo_erro or "").removeprefix(PREFIXO_DE_RETOMADA) if geracao is not None else ""
    if geracao is None or codigo not in CODIGOS_DE_ERRO_DE_GERACAO_INCOMPLETA:
        return
    situacao = await situacao_da_proposta(sessao, id_da_viagem, id_da_proposta)
    if situacao.completa:
        return
    raise ConflitoComCodigo(
        "geracao_incompleta",
        "Este roteiro ainda está incompleto: há locais sem confirmação. Tente confirmá-los de novo ou ajuste as atividades antes de aprovar.",
        {"quantidade_de_pendencias": len(situacao.pendencias)},
    )
