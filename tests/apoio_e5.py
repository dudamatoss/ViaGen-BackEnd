"""Apoio dos testes da Etapa 5: identificação de parada sem rede e sem banco."""

from unittest.mock import AsyncMock, MagicMock

from app.servicos.identificacao_de_parada import IdentificacaoDeParada


def identificacao_sem_google():
    """`IdentificacaoDeParada` com repositórios simulados; qualquer resolução de lugar é registrada em `chamadas`."""

    lugares, paradas, destinos, pontos = AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock()
    lugares.buscar_por_ids.return_value = []
    destinos.listar.return_value = []
    pontos.listar_dos_destinos.return_value = []
    identificacao = IdentificacaoDeParada(MagicMock(), lugares, paradas, destinos, pontos, MagicMock())
    chamadas: list = []

    async def resolver(*argumentos, **_nomes):
        chamadas.append(argumentos)
        return None

    identificacao._resolver_lugar = resolver
    identificacao._destinos_da_viagem = AsyncMock(return_value=[])
    return identificacao, chamadas


class SessaoComTransacao:
    """Sessão falsa que lembra se há transação aberta: qualquer acesso a repositório abre, `commit`/`rollback` fecham."""

    def __init__(self) -> None:
        self.aberta = False
        self.commits = 0

    def in_transaction(self) -> bool:
        return self.aberta

    def expire_all(self) -> None:  # T17: o cálculo recarrega a sessão antes de reler o plano depois do lock
        pass

    async def commit(self) -> None:
        self.aberta = False
        self.commits += 1

    async def rollback(self) -> None:
        self.aberta = False

    def expire(self, _objeto) -> None:
        pass

    async def refresh(self, _objeto) -> None:
        self.aberta = True

    def repositorio(self, **retornos):
        """AsyncMock cujos métodos abrem a transação desta sessão ao serem chamados."""

        repo = AsyncMock()

        def abrir(valor):
            async def chamada(*_a, **_k):
                self.aberta = True
                return valor

            return chamada

        for nome in ("buscar_por_ids", "buscar_por_id", "buscar_por_id_google", "listar", "listar_dos_destinos", "buscar_do_dia",
                     "pertence_ao_usuario", "pertence_a_viagem", "buscar_da_proposta", "buscar_do_usuario", "listar_por_saidas",
                     "adicionar", "atualizar", "ligar_lugar_se_igual", "id_do_lugar", "buscar_por_ids"):
            setattr(repo, nome, AsyncMock(side_effect=abrir(retornos.get(nome, [] if nome.startswith(("buscar_por_ids", "listar")) else True))))
        return repo
