"""Regras da conta. O login confere a senha e emite o token. Não abre outra sessão."""

import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.configuracao import VERSAO_DOS_TERMOS_PADRAO, Configuracao
from app.erros import (
    Conflito,
    CredenciaisInvalidas,
    DadosInvalidos,
    NaoAutenticado,
    RecursoNaoEncontrado,
    SenhaAtualIncorreta,
)
from app.esquemas.usuario import (
    AcessoSaida,
    AlteracaoDeSenha,
    AtualizacaoDeUsuario,
    CadastroDeUsuario,
    CredenciaisDeAcesso,
    UsuarioAtualizado,
    UsuarioSaida,
)
from app.modelos.usuario import Usuario
from app.repositorios.usuario import UsuarioRepository
from app.seguranca import registrar_evento
from app.senhas import conferir_senha, em_executor_de_senhas, proteger_senha
from app.senhas_comuns import senha_aceita_no_cadastro
from app.servicos.base import Servico, dependencia_do_servico
from app.tokens import criar_token_de_acesso

_hash_de_ausencia: str | None = None


class UsuarioServico(Servico):
    """Cadastro, login, consulta, atualização e exclusão da própria conta.

    A sessão chega pronta. O repositório é o `UsuarioRepository` dessa sessão.
    Gravação chama `concluir` uma vez. Leitura não grava. Não há listagem:
    o modelo não tem papel de administrador.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._usuarios = self.na_sessao(UsuarioRepository)

    async def cadastrar(
        self,
        dados: CadastroDeUsuario,
        configuracao: Configuracao | None = None,
    ) -> UsuarioSaida:
        """Abre a conta. A hora do aceite é a do servidor; a versão dos termos é a vigente (R2)."""

        vigente = configuracao.viagen_versao_dos_termos if configuracao else VERSAO_DOS_TERMOS_PADRAO
        if dados.versao_dos_termos is not None and dados.versao_dos_termos != vigente:
            raise DadosInvalidos("versao_dos_termos", "A versão dos termos está desatualizada.")
        if await self._usuarios.existe_email(dados.email):
            raise Conflito()
        usuario = Usuario(
            nome_completo=dados.nome_completo,
            email=dados.email,
            telefone=dados.telefone,
            pais_onde_mora=dados.pais_onde_mora,
            caminho_da_foto=dados.caminho_da_foto,
            senha_protegida=await em_executor_de_senhas(proteger_senha, dados.senha),  # Argon2 é CPU: fora do laço
            data_aceite_termos=datetime.now(timezone.utc),
            versao_dos_termos=vigente,
        )
        await self._usuarios.adicionar(usuario)
        await self.concluir()
        return _saida(usuario)

    async def autenticar(
        self,
        dados: CredenciaisDeAcesso,
        configuracao: Configuracao,
    ) -> AcessoSaida:
        """Confere e-mail e senha e devolve o token. Não grava o token nem a sessão."""

        _exigir_emissao_de_token(configuracao)
        usuario = await self._usuarios.buscar_por_email(dados.email)
        if usuario is None:
            await _ocupar_conferencia(dados.senha)
            raise CredenciaisInvalidas()
        if not await em_executor_de_senhas(conferir_senha, dados.senha, usuario.senha_protegida):
            raise CredenciaisInvalidas()
        token = criar_token_de_acesso(usuario.id, configuracao, versao=usuario.versao_do_token)
        return AcessoSaida(
            token_de_acesso=token,
            tipo_do_token="Bearer",
            expira_em=configuracao.viagen_jwt_minutos * 60,
            usuario=_saida(usuario),
        )

    async def buscar_autenticado(self, identificador: uuid.UUID) -> UsuarioSaida:
        """Lê a conta do id assinado. Uma consulta. Ausência falha como autenticação."""

        usuario = await self._usuarios.buscar_por_id(identificador)
        if usuario is None:
            raise NaoAutenticado()
        return _saida(usuario)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        identificador: uuid.UUID,
    ) -> UsuarioSaida:
        _exigir_a_propria_conta(id_do_solicitante, identificador)
        usuario = await self._usuarios.buscar_por_id(identificador)
        if usuario is None:
            raise RecursoNaoEncontrado()
        return _saida(usuario)

    async def buscar_por_email(
        self,
        id_do_solicitante: uuid.UUID,
        email: str,
    ) -> UsuarioSaida:
        identificador = await self._usuarios.buscar_id_por_email(email)
        if identificador is None or identificador != id_do_solicitante:
            raise RecursoNaoEncontrado()
        usuario = await self._usuarios.buscar_por_id(identificador)
        if usuario is None:
            raise RecursoNaoEncontrado()
        return _saida(usuario)

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        identificador: uuid.UUID,
        dados: AtualizacaoDeUsuario,
        configuracao: Configuracao | None = None,
    ) -> UsuarioSaida:
        """Atualiza a própria conta. Trocar o e-mail derruba as outras sessões (T14-38).

        Como na troca de senha, a versão do token sobe no mesmo `UPDATE...RETURNING` da transação e a sessão atual
        recebe um token novo (`UsuarioAtualizado`). Sem `configuracao` (uso interno/testes) a versão sobe, mas não há
        como emitir o token novo.
        """

        _exigir_a_propria_conta(id_do_solicitante, identificador)
        usuario = await self._usuarios.buscar_por_id(identificador)
        if usuario is None:
            raise RecursoNaoEncontrado()
        troca_o_email = dados.foi_informado("email") and dados.email.lower() != usuario.email.lower()
        if troca_o_email:
            # R5: a senha vem antes da unicidade; quem só tem o token não descobre e-mails em uso.
            if not dados.senha_atual:
                raise DadosInvalidos("senha_atual", "Informe a senha atual para trocar o e-mail.")
            await _exigir_a_senha_atual(dados.senha_atual, usuario)
        if troca_o_email and configuracao is not None:
            _exigir_emissao_de_token(configuracao)  # segredo inutilizável falha antes de gravar
        if dados.foi_informado("email"):
            ocupante = await self._usuarios.buscar_id_por_email(dados.email)
            if ocupante is not None and ocupante != usuario.id:
                raise Conflito()
        alteracoes = dados.campos_informados()
        alteracoes.pop("senha_atual", None)  # só confere; nunca é gravada
        if not alteracoes:
            return _saida(usuario)
        for campo, valor in alteracoes.items():
            setattr(usuario, campo, valor)
        usuario.data_atualizacao = datetime.now(timezone.utc)
        await self._usuarios.atualizar(usuario)
        versao = await self._usuarios.incrementar_versao_do_token(usuario.id) if troca_o_email else None
        await self.concluir()
        if not troca_o_email:
            return _saida(usuario)
        registrar_evento("email_alterado")
        registrar_evento("sessoes_encerradas")
        if configuracao is None or versao is None:
            return _saida(usuario)
        return UsuarioAtualizado(
            **_saida(usuario).model_dump(),
            token_de_acesso=criar_token_de_acesso(usuario.id, configuracao, versao=versao),
            tipo_do_token="Bearer",
            expira_em=configuracao.viagen_jwt_minutos * 60,
        )

    async def alterar_senha(
        self,
        id_da_conta: uuid.UUID,
        dados: AlteracaoDeSenha,
        configuracao: Configuracao,
    ) -> AcessoSaida:
        """Troca a senha, derruba as outras sessões e devolve um token novo para esta (AUD-04).

        O token novo usa a versão do `RETURNING` do mesmo UPDATE que gravou a senha.
        """

        _exigir_emissao_de_token(configuracao)
        usuario = await self._usuarios.buscar_por_id(id_da_conta)
        if usuario is None:
            raise NaoAutenticado()
        await _exigir_a_senha_atual(dados.senha_atual, usuario)
        if not senha_aceita_no_cadastro(dados.senha_nova, usuario.email, usuario.nome_completo):
            raise DadosInvalidos("senha_nova", "senha muito comum ou previsível")
        if dados.senha_nova == dados.senha_atual:
            raise DadosInvalidos("senha_nova", "A senha nova precisa ser diferente da atual.")
        versao = await self._usuarios.incrementar_versao_do_token(
            usuario.id,
            senha_protegida=await em_executor_de_senhas(proteger_senha, dados.senha_nova),
            data_atualizacao=datetime.now(timezone.utc),
        )
        await self.concluir()
        await self._sessao.refresh(usuario)
        registrar_evento("senha_alterada")
        return AcessoSaida(
            token_de_acesso=criar_token_de_acesso(usuario.id, configuracao, versao=versao),
            tipo_do_token="Bearer",
            expira_em=configuracao.viagen_jwt_minutos * 60,
            usuario=_saida(usuario),
        )

    async def encerrar_sessoes(self, id_da_conta: uuid.UUID) -> None:
        """Sai (AUD-06): sobe a versão e todas as sessões da conta caem."""

        if await self._usuarios.incrementar_versao_do_token(id_da_conta) is None:
            raise NaoAutenticado()
        await self.concluir()
        registrar_evento("sessoes_encerradas")

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        identificador: uuid.UUID,
        senha_atual: str,
    ) -> None:
        """Exclui a própria conta, com a senha atual (AUD-33). O banco leva os dados em cascata."""

        _exigir_a_propria_conta(id_do_solicitante, identificador)
        usuario = await self._usuarios.buscar_por_id(identificador)
        if usuario is None:
            raise RecursoNaoEncontrado()
        await _exigir_a_senha_atual(senha_atual, usuario)
        await self._usuarios.excluir(identificador)
        await self.concluir()
        registrar_evento("conta_excluida")

    async def existe(
        self,
        id_do_solicitante: uuid.UUID,
        identificador: uuid.UUID,
    ) -> bool:
        if id_do_solicitante != identificador:
            return False
        return await self._usuarios.existe(identificador)


def _exigir_emissao_de_token(configuracao: Configuracao) -> None:
    """Descarta um token de prova. Segredo inutilizável falha antes da consulta."""

    criar_token_de_acesso(uuid.UUID(int=0), configuracao)


async def _ocupar_conferencia(senha: str) -> None:
    """Confere um hash descartável quando a conta não existe. O resultado não autentica."""

    global _hash_de_ausencia
    if _hash_de_ausencia is None:
        _hash_de_ausencia = await em_executor_de_senhas(proteger_senha, "ausencia-de-conta")
    await em_executor_de_senhas(conferir_senha, senha, _hash_de_ausencia)


async def _exigir_a_senha_atual(senha: str, usuario: Usuario) -> None:
    if not await em_executor_de_senhas(conferir_senha, senha, usuario.senha_protegida):
        raise SenhaAtualIncorreta()


def _exigir_a_propria_conta(id_do_solicitante: uuid.UUID, identificador: uuid.UUID) -> None:
    if id_do_solicitante != identificador:
        raise RecursoNaoEncontrado()


def _saida(usuario: Usuario) -> UsuarioSaida:
    return UsuarioSaida(
        id=usuario.id,
        nome_completo=usuario.nome_completo,
        email=usuario.email,
        telefone=usuario.telefone,
        pais_onde_mora=usuario.pais_onde_mora,
        caminho_da_foto=usuario.caminho_da_foto,
        data_aceite_termos=usuario.data_aceite_termos,
        versao_dos_termos=usuario.versao_dos_termos,
        data_criacao=usuario.data_criacao,
        data_atualizacao=usuario.data_atualizacao,
        versao_do_token=usuario.versao_do_token,
    )


obter_servico_de_usuario = dependencia_do_servico(UsuarioServico)
