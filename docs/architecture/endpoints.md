# Camada de endpoints

A composição está em `app/rotas/`. `criar_aplicacao`, em `app/main.py`, chama `incluir_rotas`. Cada módulo registra as próprias rotas. O arquivo principal não declara operação.

A única operação publicada é `GET /health`. Ela não abre sessão e não consulta o banco. Os outros módulos reservam o domínio e a tag do OpenAPI. A primeira rota de negócio entra no módulo do domínio, quando essa rota for autorizada.

Não há prefixo `/v1`. A rota existente não usa versão, e esta etapa não cria uma.

## Onde cada rota fica

Um módulo por domínio, não um arquivo vazio por entidade. Entidades do mesmo fluxo compartilham o roteador. Se um módulo crescer, ele passa a incluir o roteador da entidade, sem mudar `incluir_rotas`.

| Módulo | Tag | O que reúne | Situação |
| --- | --- | --- | --- |
| `saude.py` | — | `GET /health` | publicada |
| `conta.py` | Conta | usuário, preferência, notificação e configuração da conta | sem rota |
| `viagem.py` | Viagem | viagem, destino, proposta, dia, parada e trajeto | sem rota |
| `lugar.py` | Lugar | catálogo de lugares | sem rota |
| `assistente.py` | Assistente | conversa, mensagem, geração, chamada à IA e aviso de roteiro | sem rota |

O trajeto liga paradas, então fica com a viagem. O lugar é o catálogo compartilhado e não tem dono. O aviso é resultado da validação do assistente, então fica com o assistente, mesmo apontando para proposta e parada.

O prefixo de URL de cada recurso entra na primeira rota autorizada desse recurso. Enquanto o módulo não tem rota, ele não publica caminho.

## Dependências

| Peça | Onde | O que faz |
| --- | --- | --- |
| Sessão | `obter_sessao`, em `app/persistencia.py` | Abre uma `AsyncSession` por pedido e a fecha no fim, também quando o pedido falha. Não grava sozinha |
| Serviço | `dependencia_do_servico`, em `app/servicos/base.py` | Monta o serviço com essa sessão |
| Página | `paginacao`, em `app/rotas/dependencias.py` | Lê `limite` e `deslocamento` da query |

Duas dependências de serviço no mesmo pedido recebem a mesma sessão: o FastAPI reutiliza `obter_sessao`. O teste substitui essa dependência sem abrir o banco. O roteador não cria `sessionmaker`, não instancia repositório e não chama `commit`. Quem grava é o serviço, com `concluir`.

`paginacao` devolve `Pagina`. O padrão da query é 20 linhas e deslocamento 0. O intervalo continua 1 a 100 e deslocamento a partir de 0, o mesmo de `LimiteDePagina` e `Deslocamento`. Fora dele, a resposta é `422`.

Ainda não há dependência de autenticação. `id_do_solicitante` não entra no corpo, na query nem no caminho. Os serviços que exigem esse identificador esperam a autenticação, que continua fora desta etapa.

## O que o roteador faz

O roteador é a borda HTTP. Ele declara o schema de entrada, o schema de saída, o método e o código de sucesso. Em seguida chama um método do serviço e devolve o objeto. Não valida de novo o que o schema já validou, não consulta tabela e não decide posse, conflito nem publicação de roteiro.

Formato de uma listagem, ainda não publicada:

```python
@roteador.get("/lugares", response_model=list[LugarSaida])
async def listar(
    pagina: Pagina = Depends(paginacao),
    servico: LugarServico = Depends(dependencia_do_servico(LugarServico)),
) -> list[LugarSaida]:
    return await servico.listar(limite=pagina.limite, deslocamento=pagina.deslocamento)
```

O caminho `/lugares` deste exemplo não está registrado.

Identificador no caminho usa `Identificador`. Corpo de criação usa a classe `CadastroDe*`. Corpo de alteração usa `AtualizacaoDe*` e só os campos enviados: a leitura da omissão é `campos_informados`. Resposta usa `*Saida` em `response_model`. O serviço monta esse objeto. O roteador não lê o model.

## Método e código de sucesso

| Operação | Método | Código | Corpo |
| --- | --- | --- | --- |
| Leitura | `GET` | 200 | schema de saída |
| Criação | `POST` | 201 | schema de saída |
| Alteração parcial | `PATCH` | 200 | schema de saída |
| Exclusão | `DELETE` | 204 | vazio |

Não há `PUT`. A alteração dos contratos é parcial. Lista usa `GET` e `paginacao` quando o serviço já lista.

## Erro

O corpo e os códigos continuam em [validacao-e-erros.md](../validacao-e-erros.md). O roteador não monta `JSONResponse` de erro. A exceção sobe para `registrar_tratadores`.

| Situação | HTTP | Código |
| --- | --- | --- |
| Corpo ou query fora do contrato | 422 | `dados_invalidos` |
| Rota ou registro ausente | 404 | `nao_encontrado` |
| Regra já gravada, como duplicidade | 409 | `conflito` |
| Banco indisponível | 503 | `dependencia_indisponivel` |
| Falha inesperada | 500 | `erro_interno` |

`GET /health` responde `200` com `{"status": "ok"}`. Com `VIAGEN_AMBIENTE=local`, `/docs` e `/openapi.json` ficam publicados. Fora desse ambiente, os dois respondem `404`.

## Como acrescentar uma rota

1. Confirmar que a operação está autorizada e que o serviço já devolve o schema de saída.
2. Declarar a função no módulo do domínio, com tag já definida nesse roteador.
3. Escolher o caminho nesse momento. Sem prefixo de versão.
4. Receber o serviço por `dependencia_do_servico`. Não abrir sessão na função.
5. Passar `id_do_solicitante` só quando existir a dependência de autenticação. Não aceitar esse identificador do cliente.
6. Cobrir a rota com `TestClient`, substituindo `obter_sessao` quando o teste não precisa do PostgreSQL.

## Fora desta etapa

- Publicar cadastro, viagem, lugar, roteiro ou assistente.
- Autenticação, login e troca de senha.
- Fazer o serviço gravar só `campos_informados`.
- Alterar model, repositório, esquema físico ou frontend.
