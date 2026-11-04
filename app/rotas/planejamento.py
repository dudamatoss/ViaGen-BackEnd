"""Viagem, destino, proposta, dia e parada da conta autenticada.

O id de quem pede sai de `obter_usuario_atual`. Os UUIDs do caminho são
alvos. A posse percorre a cadeia no serviço: conta, viagem, proposta, dia
e parada. Trajeto continua sem rota.
"""

from fastapi import APIRouter, Depends

from app.autenticacao import obter_usuario_atual
from app.erros import MENSAGEM_CONFLITO, MENSAGEM_NAO_AUTENTICADO, MENSAGEM_NAO_ENCONTRADO
from app.esquemas.destino import (
    AtualizacaoDeDestino,
    CadastroDeDestino,
    DestinoSaida,
    ReordenacaoDeDestinos,
)
from app.esquemas.dia_roteiro import AtualizacaoDeDiaRoteiro, CadastroDeDiaRoteiro, DiaRoteiroSaida
from app.esquemas.parada import AtualizacaoDeParada, CadastroDeParada, ParadaSaida
from app.esquemas.proposta import AtualizacaoDeProposta, CadastroDeProposta, PropostaDetalhe, PropostaSaida
from app.esquemas.tipos import Identificador
from app.esquemas.usuario import UsuarioSaida
from app.esquemas.viagem import AtualizacaoDeViagem, CadastroDeViagem, ViagemSaida
from app.rotas.dependencias import Pagina, paginacao
from app.servicos.base import dependencia_do_servico
from app.servicos.destino import DestinoServico
from app.servicos.dia_roteiro import DiaRoteiroServico
from app.servicos.parada import ParadaServico
from app.servicos.proposta import PropostaServico
from app.servicos.viagem import ViagemServico

roteador = APIRouter(tags=["Viagem"])
obter_servico_de_viagem = dependencia_do_servico(ViagemServico)
obter_servico_de_destino = dependencia_do_servico(DestinoServico)
obter_servico_de_proposta = dependencia_do_servico(PropostaServico)
obter_servico_de_dia = dependencia_do_servico(DiaRoteiroServico)
obter_servico_de_parada = dependencia_do_servico(ParadaServico)

_EXEMPLO_AUSENTE = {"codigo": "nao_encontrado", "mensagem": MENSAGEM_NAO_ENCONTRADO}
_EXEMPLO_CONFLITO = {"codigo": "conflito", "mensagem": MENSAGEM_CONFLITO}
_EXEMPLO_TOKEN = {"codigo": "nao_autenticado", "mensagem": MENSAGEM_NAO_AUTENTICADO}

_RESPOSTAS_DO_TOKEN = {
    401: {
        "description": "Token ausente, inválido, expirado ou conta inexistente.",
        "headers": {
            "WWW-Authenticate": {
                "description": "Esquema exigido no cabeçalho Authorization.",
                "schema": {"type": "string", "example": "Bearer"},
            }
        },
        "content": {"application/json": {"example": _EXEMPLO_TOKEN}},
    },
}
_RESPOSTAS_DE_AUSENCIA = {
    **_RESPOSTAS_DO_TOKEN,
    404: {
        "description": "O alvo não pertence à conta do token, ou o registro não existe.",
        "content": {"application/json": {"example": _EXEMPLO_AUSENTE}},
    },
}
_RESPOSTAS_DE_CONFLITO = {
    **_RESPOSTAS_DE_AUSENCIA,
    409: {
        "description": "A gravação viola uma regra já existente do planejamento.",
        "content": {"application/json": {"example": _EXEMPLO_CONFLITO}},
    },
}


@roteador.post(
    "/usuarios/{identificador}/viagens",
    status_code=201,
    response_model=ViagemSaida,
    summary="Cadastrar a própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def cadastrar_viagem(
    identificador: Identificador,
    dados: CadastroDeViagem,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ViagemServico = Depends(obter_servico_de_viagem),
) -> ViagemSaida:
    """Abre a viagem na conta do token. O corpo não escolhe o dono."""

    return await servico.cadastrar(usuario.id, identificador, dados)


@roteador.get(
    "/usuarios/{identificador}/viagens",
    response_model=list[ViagemSaida],
    summary="Listar as próprias viagens",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def listar_viagens(
    identificador: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: ViagemServico = Depends(obter_servico_de_viagem),
) -> list[ViagemSaida]:
    """Devolve a página da conta do token. Outra conta responde como ausente."""

    return await servico.listar(
        usuario.id,
        identificador,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.get(
    "/viagens/{id_da_viagem}",
    response_model=ViagemSaida,
    summary="Consultar a própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_viagem(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ViagemServico = Depends(obter_servico_de_viagem),
) -> ViagemSaida:
    """Lê a viagem quando ela é da conta do token."""

    return await servico.buscar(usuario.id, id_da_viagem)


@roteador.patch(
    "/viagens/{id_da_viagem}",
    response_model=ViagemSaida,
    summary="Alterar a própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def atualizar_viagem(
    id_da_viagem: Identificador,
    dados: AtualizacaoDeViagem,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ViagemServico = Depends(obter_servico_de_viagem),
) -> ViagemSaida:
    """Grava só os campos enviados. O dono não muda."""

    return await servico.atualizar(usuario.id, id_da_viagem, dados)


@roteador.delete(
    "/viagens/{id_da_viagem}",
    status_code=204,
    summary="Excluir a própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def excluir_viagem(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ViagemServico = Depends(obter_servico_de_viagem),
) -> None:
    """Apaga a viagem da conta do token. Os filhos saem pelo banco."""

    await servico.excluir(usuario.id, id_da_viagem)


@roteador.post(
    "/viagens/{id_da_viagem}/destinos",
    status_code=201,
    response_model=DestinoSaida,
    summary="Cadastrar destino da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def cadastrar_destino(
    id_da_viagem: Identificador,
    dados: CadastroDeDestino,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DestinoServico = Depends(obter_servico_de_destino),
) -> DestinoSaida:
    """Acrescenta o destino no fim da viagem do token."""

    return await servico.cadastrar(usuario.id, id_da_viagem, dados)


@roteador.get(
    "/viagens/{id_da_viagem}/destinos",
    response_model=list[DestinoSaida],
    summary="Listar destinos da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def listar_destinos(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: DestinoServico = Depends(obter_servico_de_destino),
) -> list[DestinoSaida]:
    """Devolve a página de destinos da viagem do token."""

    return await servico.listar(
        usuario.id,
        id_da_viagem,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.put(
    "/viagens/{id_da_viagem}/destinos/ordem",
    response_model=list[DestinoSaida],
    summary="Reordenar destinos da própria viagem",
    responses=_RESPOSTAS_DE_CONFLITO,
)
async def reordenar_destinos(
    id_da_viagem: Identificador,
    dados: ReordenacaoDeDestinos,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DestinoServico = Depends(obter_servico_de_destino),
) -> list[DestinoSaida]:
    """Reescreve a ordem dos destinos da viagem do token."""

    return await servico.reordenar(usuario.id, id_da_viagem, dados)


@roteador.get(
    "/viagens/{id_da_viagem}/destinos/{id_do_destino}",
    response_model=DestinoSaida,
    summary="Consultar destino da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_destino(
    id_da_viagem: Identificador,
    id_do_destino: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DestinoServico = Depends(obter_servico_de_destino),
) -> DestinoSaida:
    """Lê o destino quando a viagem é da conta do token."""

    return await servico.buscar(usuario.id, id_da_viagem, id_do_destino)


@roteador.patch(
    "/viagens/{id_da_viagem}/destinos/{id_do_destino}",
    response_model=DestinoSaida,
    summary="Alterar destino da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def atualizar_destino(
    id_da_viagem: Identificador,
    id_do_destino: Identificador,
    dados: AtualizacaoDeDestino,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DestinoServico = Depends(obter_servico_de_destino),
) -> DestinoSaida:
    """Grava nome e lugar enviados. A posição e a viagem permanecem."""

    return await servico.atualizar(usuario.id, id_da_viagem, id_do_destino, dados)


@roteador.delete(
    "/viagens/{id_da_viagem}/destinos/{id_do_destino}",
    status_code=204,
    summary="Excluir destino da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def excluir_destino(
    id_da_viagem: Identificador,
    id_do_destino: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DestinoServico = Depends(obter_servico_de_destino),
) -> None:
    """Apaga o destino e renumera os restantes da viagem do token."""

    await servico.excluir(usuario.id, id_da_viagem, id_do_destino)


@roteador.post(
    "/viagens/{id_da_viagem}/propostas",
    status_code=201,
    response_model=PropostaSaida,
    summary="Cadastrar proposta da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def cadastrar_proposta(
    id_da_viagem: Identificador,
    dados: CadastroDeProposta,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> PropostaSaida:
    """Cria a versão sem marcá-la como atual."""

    return await servico.cadastrar(usuario.id, id_da_viagem, dados)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas",
    response_model=list[PropostaSaida],
    summary="Listar propostas da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def listar_propostas(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> list[PropostaSaida]:
    """Devolve o histórico de versões da viagem do token."""

    return await servico.listar(
        usuario.id,
        id_da_viagem,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/atual",
    response_model=PropostaSaida | None,
    summary="Consultar a proposta atual da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_proposta_atual(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> PropostaSaida | None:
    """Devolve a versão marcada. Viagem do token sem marca responde nulo."""

    return await servico.buscar_atual(usuario.id, id_da_viagem)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}",
    response_model=PropostaSaida,
    summary="Consultar proposta da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_proposta(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> PropostaSaida:
    """Lê a versão quando a viagem é da conta do token."""

    return await servico.buscar(usuario.id, id_da_viagem, id_da_proposta)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/detalhe",
    response_model=PropostaDetalhe,
    summary="Detalhar proposta da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def detalhar_proposta(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> PropostaDetalhe:
    """Devolve a versão e os dias já gravados."""

    return await servico.detalhar(usuario.id, id_da_viagem, id_da_proposta)


@roteador.patch(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}",
    response_model=PropostaSaida,
    summary="Alterar proposta da própria viagem",
    responses=_RESPOSTAS_DE_CONFLITO,
)
async def atualizar_proposta(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    dados: AtualizacaoDeProposta,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> PropostaSaida:
    """Grava data, duração e status enviados. A marca de atual permanece."""

    return await servico.atualizar(usuario.id, id_da_viagem, id_da_proposta, dados)


@roteador.put(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/atual",
    response_model=PropostaSaida,
    summary="Definir a proposta atual da própria viagem",
    responses=_RESPOSTAS_DE_CONFLITO,
)
async def definir_proposta_atual(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> PropostaSaida:
    """Marca a versão visível e desmarca a anterior na mesma transação."""

    return await servico.definir_atual(usuario.id, id_da_viagem, id_da_proposta)


@roteador.delete(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}",
    status_code=204,
    summary="Excluir proposta da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def excluir_proposta(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> None:
    """Apaga a versão da viagem do token."""

    await servico.excluir(usuario.id, id_da_viagem, id_da_proposta)


@roteador.post(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias",
    status_code=201,
    response_model=DiaRoteiroSaida,
    summary="Cadastrar dia da própria proposta",
    responses=_RESPOSTAS_DE_CONFLITO,
)
async def cadastrar_dia(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    dados: CadastroDeDiaRoteiro,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DiaRoteiroServico = Depends(obter_servico_de_dia),
) -> DiaRoteiroSaida:
    """Grava o dia quando a proposta é da viagem do token."""

    return await servico.cadastrar(usuario.id, id_da_viagem, id_da_proposta, dados)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias",
    response_model=list[DiaRoteiroSaida],
    summary="Listar dias da própria proposta",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def listar_dias(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: DiaRoteiroServico = Depends(obter_servico_de_dia),
) -> list[DiaRoteiroSaida]:
    """Devolve a página de dias da proposta da viagem do token."""

    return await servico.listar(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}",
    response_model=DiaRoteiroSaida,
    summary="Consultar dia da própria proposta",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_dia(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DiaRoteiroServico = Depends(obter_servico_de_dia),
) -> DiaRoteiroSaida:
    """Lê o dia quando a cadeia viagem e proposta é da conta do token."""

    return await servico.buscar(usuario.id, id_da_viagem, id_da_proposta, id_do_dia)


@roteador.patch(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}",
    response_model=DiaRoteiroSaida,
    summary="Alterar dia da própria proposta",
    responses=_RESPOSTAS_DE_CONFLITO,
)
async def atualizar_dia(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    dados: AtualizacaoDeDiaRoteiro,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DiaRoteiroServico = Depends(obter_servico_de_dia),
) -> DiaRoteiroSaida:
    """Grava os campos enviados e confere a data com o início da proposta."""

    return await servico.atualizar(usuario.id, id_da_viagem, id_da_proposta, id_do_dia, dados)


@roteador.delete(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}",
    status_code=204,
    summary="Excluir dia da própria proposta",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def excluir_dia(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DiaRoteiroServico = Depends(obter_servico_de_dia),
) -> None:
    """Apaga o dia. Os outros mantêm o número."""

    await servico.excluir(usuario.id, id_da_viagem, id_da_proposta, id_do_dia)


@roteador.post(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas",
    status_code=201,
    response_model=ParadaSaida,
    summary="Cadastrar parada do próprio dia",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def cadastrar_parada(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    dados: CadastroDeParada,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ParadaServico = Depends(obter_servico_de_parada),
) -> ParadaSaida:
    """Grava a parada quando o dia pertence à viagem do token."""

    return await servico.cadastrar(usuario.id, id_da_viagem, id_da_proposta, id_do_dia, dados)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas",
    response_model=list[ParadaSaida],
    summary="Listar paradas do próprio dia",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def listar_paradas(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: ParadaServico = Depends(obter_servico_de_parada),
) -> list[ParadaSaida]:
    """Devolve a página de paradas do dia da viagem do token."""

    return await servico.listar(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        id_do_dia,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_da_parada}",
    response_model=ParadaSaida,
    summary="Consultar parada do próprio dia",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_parada(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    id_da_parada: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ParadaServico = Depends(obter_servico_de_parada),
) -> ParadaSaida:
    """Lê a parada quando a cadeia até a viagem é da conta do token."""

    return await servico.buscar(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        id_do_dia,
        id_da_parada,
    )


@roteador.patch(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_da_parada}",
    response_model=ParadaSaida,
    summary="Alterar parada do próprio dia",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def atualizar_parada(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    id_da_parada: Identificador,
    dados: AtualizacaoDeParada,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ParadaServico = Depends(obter_servico_de_parada),
) -> ParadaSaida:
    """Grava os campos enviados. O dia não muda."""

    return await servico.atualizar(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        id_do_dia,
        id_da_parada,
        dados,
    )


@roteador.delete(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_da_parada}",
    status_code=204,
    summary="Excluir parada do próprio dia",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def excluir_parada(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    id_da_parada: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ParadaServico = Depends(obter_servico_de_parada),
) -> None:
    """Apaga a parada. As outras mantêm a ordem."""

    await servico.excluir(usuario.id, id_da_viagem, id_da_proposta, id_do_dia, id_da_parada)
