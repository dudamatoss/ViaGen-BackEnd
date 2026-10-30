"""Contratos da conta. Não incluem o hash da senha."""

import uuid
from datetime import datetime

from pydantic import Field

from app.validacao import ModeloApi


class CadastroDeUsuario(ModeloApi):
    """Dados para abrir a conta. `senha` é o texto digitado e não é coluna."""

    nome_completo: str = Field(min_length=1)
    email: str = Field(min_length=1)
    senha: str = Field(min_length=1)
    telefone: str | None = None
    pais_onde_mora: str | None = None
    caminho_da_foto: str | None = None
    data_aceite_termos: datetime


class AtualizacaoDeUsuario(ModeloApi):
    """Dados cadastrais que a pessoa pode alterar. Sem senha e sem id."""

    nome_completo: str = Field(min_length=1)
    email: str = Field(min_length=1)
    telefone: str | None = None
    pais_onde_mora: str | None = None
    caminho_da_foto: str | None = None


class UsuarioSaida(ModeloApi):
    """Conta devolvida pela aplicação. Não há campo de senha nem de hash."""

    id: uuid.UUID
    nome_completo: str
    email: str
    telefone: str | None
    pais_onde_mora: str | None
    caminho_da_foto: str | None
    data_aceite_termos: datetime
    data_criacao: datetime
    data_atualizacao: datetime
