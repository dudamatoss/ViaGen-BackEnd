# Camada de schemas

Os contratos da API ficam em `app/esquemas/`. A configuração comum continua em `ModeloApi`, em `app/validacao.py`. O papel de cada operação está em `app/esquemas/base.py`. Os tipos reutilizáveis estão em `app/esquemas/tipos.py`.

Esta página fixa o padrão. Conta, preferências, viagens, destinos, propostas, dias de roteiro, paradas, lugares, trajetos, mensagens, gerações, chamadas à IA, avisos de roteiro, notificações e configurações da conta já seguem os três papéis. A conversa segue só a resposta: não há corpo de cadastro nem de atualização.

## Objetivo

O schema valida e descreve o que entra e o que sai da API. Ele declara tipo, obrigatoriedade, tamanho, limite e o texto que a documentação da rota mostra.

O schema recebe o corpo já entregue pelo FastAPI. Ele não abre sessão, não chama repositório e não decide posse, conflito nem o que fazer quando um registro falta. Isso continua no serviço, como em [servicos.md](servicos.md).

## Organização dos arquivos

Models, repositórios e serviços usam um módulo por entidade, em português e no singular. Os schemas seguem o mesmo desenho: um pacote plano, `app/esquemas/`, com um módulo por entidade.

Subpacotes por domínio separariam arquivos que os serviços já importam como `app.esquemas.viagem` e criariam pastas com um ou dois módulos. O agrupamento por domínio fica nesta página. O arquivo continua ao lado dos outros contratos.

| Domínio | Módulos | Situação nesta etapa |
| --- | --- | --- |
| Conta e usuários | `usuario.py` | `CadastroDeUsuario`, `AtualizacaoDeUsuario`, `UsuarioSaida`, `CredenciaisDeAcesso` e `AcessoSaida` |
| Preferências e configurações | `preferencia.py`, `configuracao.py` | `CadastroDePreferencia`, `AtualizacaoDePreferencia`, `PreferenciaSaida`, `CadastroDeConfiguracao`, `AtualizacaoDeConfiguracao` e `ConfiguracaoSaida` |
| Viagens e destinos | `viagem.py`, `destino.py` | `CadastroDeViagem`, `AtualizacaoDeViagem`, `ViagemSaida`, `CadastroDeDestino`, `AtualizacaoDeDestino`, `DestinoSaida` e `ReordenacaoDeDestinos` |
| Propostas e roteiros | `proposta.py`, `dia_roteiro.py`, `parada.py` | `CadastroDeProposta`, `AtualizacaoDeProposta`, `PropostaSaida`, `PropostaDetalhe`, `CadastroDeDiaRoteiro`, `AtualizacaoDeDiaRoteiro`, `DiaRoteiroSaida`, `CadastroDeParada`, `AtualizacaoDeParada` e `ParadaSaida` |
| Lugares e trajetos | `lugar.py`, `trajeto.py` | `CadastroDeLugar`, `AtualizacaoDeLugar`, `LugarSaida`, `CadastroDeTrajeto`, `AtualizacaoDeTrajeto` e `TrajetoSaida` |
| Autocomplete | `localidade.py` | `PedidoDePesquisaDePais`, `PaisSaida`, `PedidoDePesquisaDeCidade`, `CidadeSaida`, `PedidoDePesquisaDePontoTuristico` e `PontoTuristicoSaida` |
| Conversas e mensagens | `conversa.py`, `mensagem.py` | `ConversaSaida`, `CadastroDeMensagem`, `AtualizacaoDeMensagem` e `MensagemSaida` |
| Gerações e chamadas de IA | `geracao.py`, `chamada_ia.py` | `CadastroDeGeracao`, `AtualizacaoDeGeracao`, `GeracaoSaida`, `CadastroDeChamadaIA`, `AtualizacaoDeChamadaIA` e `ChamadaIASaida` |
| Notificações e avisos | `notificacao.py`, `aviso_roteiro.py` | `CadastroDeNotificacao`, `AtualizacaoDeNotificacao`, `NotificacaoSaida`, `CadastroDeAvisoRoteiro`, `AtualizacaoDeAvisoRoteiro` e `AvisoRoteiroSaida` |

A base compartilhada:

| Arquivo | O que guarda |
| --- | --- |
| `app/validacao.py` | `ModeloApi`: campo desconhecido é recusado e o texto perde espaços nas pontas |
| `app/esquemas/base.py` | `EsquemaCadastro`, `EsquemaAtualizacao` e `EsquemaSaida` |
| `app/esquemas/tipos.py` | UUID, data, hora, instante, decimal, inteiro, página, booleano e texto opcional |
| `app/esquemas/<entidade>.py` | Campos daquela entidade |

`app/configuracao.py` lê o ambiente. Não é o contrato da tabela `configuracoes`.

Uma operação que não é cadastro, atualização nem saída ganha a própria classe no módulo da entidade. `ReordenacaoDeDestinos` já segue esse caminho.

## Nomenclatura

O módulo repete o nome da tabela no singular: `usuario.py`, `dia_roteiro.py`, `chamada_ia.py`.

A classe diz a operação e a entidade:

| Papel | Classe base | Classe da entidade |
| --- | --- | --- |
| Criação | `EsquemaCadastro` | `CadastroDeUsuario` |
| Atualização | `EsquemaAtualizacao` | `AtualizacaoDeUsuario` |
| Resposta | `EsquemaSaida` | `UsuarioSaida` |

Conta, preferências, viagens, destinos, propostas, dias de roteiro, paradas, lugares, trajetos, mensagens, gerações, chamadas à IA, avisos de roteiro, notificações e configurações da conta herdam a classe do papel. A conversa herda `EsquemaSaida`. Campo desconhecido é recusado e o texto perde os espaços das pontas.

## Cadastro, atualização e saída

O mesmo conjunto de campos não serve às três operações. Cada uma publica só o que aquela chamada aceita ou devolve.

### Cadastro

`EsquemaCadastro` é o corpo de um registro novo.

- O campo obrigatório não tem valor padrão.
- O campo opcional nasce em `None`, ou no padrão que a coluna já documenta.
- A chave gerada pelo banco, `data_criacao` e `data_atualizacao` ficam de fora.
- O identificador de quem pede fica de fora. O serviço recebe esse identificador da autenticação, quando ela existir.

### Atualização

`EsquemaAtualizacao` é um corpo parcial.

- Campo ausente no JSON conserva o valor gravado.
- `null` no JSON entra em `campos_informados` como `None`. Se a coluna aceita nulo, o serviço pode apagar o valor.
- Texto vazio em `TextoOpcional` também entra como `None`: o cliente enviou o campo.
- `foi_informado` responde se aquele nome veio no pedido.
- `campos_informados` devolve os tipos Python do contrato, como `UUID` e `Decimal`. A resposta HTTP usa `para_json`.

`AtualizacaoDeUsuario`, `AtualizacaoDePreferencia`, `AtualizacaoDeViagem`, `AtualizacaoDeDestino`, `AtualizacaoDeProposta`, `AtualizacaoDeDiaRoteiro`, `AtualizacaoDeParada`, `AtualizacaoDeLugar`, `AtualizacaoDeTrajeto`, `AtualizacaoDeMensagem`, `AtualizacaoDeGeracao`, `AtualizacaoDeChamadaIA`, `AtualizacaoDeAvisoRoteiro`, `AtualizacaoDeNotificacao` e `AtualizacaoDeConfiguracao` seguem este corpo parcial. `UsuarioServico.atualizar`, `PreferenciaServico.atualizar`, `ViagemServico.atualizar`, `DestinoServico.atualizar`, `PropostaServico.atualizar`, `DiaRoteiroServico.atualizar`, `ParadaServico.atualizar`, `TrajetoServico.atualizar`, `NotificacaoServico.atualizar` e `AvisoRoteiroServico.atualizar` gravam só `campos_informados`. `LugarServico.atualizar`, `MensagemServico.atualizar`, `GeracaoServico.atualizar` e `ChamadaIAServico.atualizar` ainda copiam todos os atributos do objeto, então um campo ausente chega ao serviço como `None` e a gravação atual substitui o valor. A alteração do lugar continua sem rota por isso. A alteração de mensagem, geração e chamada à IA também continua sem rota. `ConfiguracaoServico.atualizar` ainda exige os dois argumentos e não lê este contrato. A moeda omitida da viagem permanece `BRL`, o padrão da coluna, porque o serviço não a trata como campo apagável.

### Saída

`EsquemaSaida` é o que a API devolve.

- Inclui a chave e as datas que o banco preencheu.
- Omite senha, hash e qualquer coluna que a resposta daquela entidade não publica.
- Traz o registro plano. Viagem devolvida não embute destinos, propostas nem conversa.
- O serviço copia os atributos que já leu. O schema não usa `from_attributes` e não dispara consulta por relacionamento.
- `para_json` produz o corpo JSON.

## Convenções de validação

`ModeloApi` permanece com `extra="forbid"` e `str_strip_whitespace=True`. A validação permanece no modo padrão do Pydantic 2.14: o texto do JSON é interpretado. Os tipos de `app/esquemas/tipos.py` recusam a coerção que mudaria o sentido do valor.

| Coluna no PostgreSQL | Tipo do contrato | No JSON |
| --- | --- | --- |
| `uuid` | `Identificador` | texto do UUID |
| `date` | `Dia` | `AAAA-MM-DD` |
| `time` | `Horario` | `HH:MM:SS`, sem fuso |
| `timestamptz` | `Instante` | ISO-8601 com fuso, como `2026-11-03T19:00:00Z` |
| `integer` positivo | `InteiroPositivo` | número inteiro |
| página de 1 a 100 | `LimiteDePagina` e `Deslocamento` | números inteiros |
| `numeric` | `ValorDecimal` | texto, para conservar a escala |
| `boolean` | `Booleano` | `true` ou `false` |
| `text` opcional | `TextoOpcional` | texto; vazio vira nulo |

O intervalo, a escala e a lista de códigos ficam no campo da entidade, com `Field` e `Literal` ou um validador. Latitude, custo em dólar e status da proposta não sobem para o tipo compartilhado.

Número solto não vira data, hora nem instante. `1` não vira verdadeiro em `Booleano` nem em `InteiroPositivo`. Float não vira `ValorDecimal`: o ponto flutuante não guarda `numeric(12, 6)`. Inteiro e texto numérico continuam aceitos, porque são exatos. O separador decimal é o ponto.

Campo de texto obrigatório usa `str` com `Field(min_length=1)`. A descrição e o exemplo entram no mesmo `Field` quando ajudam a documentação da rota:

```python
nome: str = Field(min_length=1, description="Nome informado.", examples=["Centro"])
```

A mensagem pública não repete o valor recebido. O validador levanta o erro do Pydantic sem copiar a senha, o e-mail ou o texto do pedido. `app/erros.py` traduz o código para uma destas frases: `campo obrigatório`, `tipo inválido`, `formato inválido`, `valor inválido`, `valor fora do limite`, `valor não permitido`, `tamanho inválido` e `campo não reconhecido`. O detalhe do corpo está em [validacao-e-erros.md](../validacao-e-erros.md).

## Integração com as outras camadas

| Camada | Responsabilidade |
| --- | --- |
| Roteador | Recebe o HTTP, declara o schema de entrada e o de saída, chama o serviço |
| Schema | Valida formato e publica o contrato |
| Serviço | Aplica a regra, confere posse e grava uma vez |
| Repositório | Lê e grava uma tabela |
| Model | Mapeia a tabela e o relacionamento |

`GET /health`, `POST /usuarios`, `POST /auth/registrar`, `POST /auth/login`, `GET /auth/me`, a própria conta em `/usuarios/{identificador}`, o planejamento em `/viagens`, o catálogo `/lugares` e o assistente em `/viagens` estão publicados. O cadastro da conta declara `CadastroDeUsuario` e `UsuarioSaida`. O login declara `CredenciaisDeAcesso` e `AcessoSaida`. `GET /auth/me` e `GET /usuarios/{identificador}` devolvem o mesmo `UsuarioSaida`. A alteração do perfil declara `AtualizacaoDeUsuario`. Preferências, avisos e configuração declaram o cadastro, a atualização e a saída de cada módulo. O lugar publica só `LugarSaida` (e os pedidos de pesquisa e seleção); `CadastroDeLugar` é contrato interno do serviço, sem rota. O trajeto declara `CadastroDeTrajeto`, `AtualizacaoDeTrajeto` e `TrajetoSaida`. A conversa declara só `ConversaSaida`. A mensagem, a geração, a chamada à IA e o aviso de roteiro publicam só `MensagemSaida`, `GeracaoSaida`, `ChamadaIASaida` e `AvisoRoteiroSaida`, porque só têm rotas de leitura (AUD-16). `CadastroDeMensagem`, `CadastroDeGeracao`, `CadastroDeChamadaIA`, `CadastroDeAvisoRoteiro` e `AtualizacaoDeAvisoRoteiro` são contratos internos dos serviços, sem rota. A composição está em `app/rotas/` e o comportamento das rotas está em [endpoints.md](endpoints.md). Quando outro endpoint for autorizado, ele declara as classes do módulo da entidade. O teste do padrão sobe uma rota só dentro do teste, no mesmo jeito de `tests/test_validacao_e_erros.py`.

O serviço continua montando a saída campo a campo, como `_saida` já faz. Ele não pede ao schema para ler o model.

## Exemplo

O exemplo é um contrato fictício, para mostrar o papel das três classes. Ele não é entidade do ViaGen.

```python
import uuid
from datetime import datetime, timezone

from pydantic import Field

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Dia, Identificador, Instante, TextoOpcional


class CadastroDeExemplo(EsquemaCadastro):
    nome: str = Field(min_length=1, description="Nome informado.", examples=["Centro"])
    dia: Dia
    observacao: TextoOpcional = None


class AtualizacaoDeExemplo(EsquemaAtualizacao):
    nome: str | None = Field(default=None, min_length=1)
    observacao: TextoOpcional = None


class ExemploSaida(EsquemaSaida):
    id: Identificador
    nome: str
    dia: Dia
    observacao: str | None
    data_criacao: Instante


pedido = CadastroDeExemplo.model_validate(
    {"nome": "  Centro  ", "dia": "2026-11-03", "observacao": ""}
)
assert pedido.nome == "Centro"
assert pedido.observacao is None

alteracao = AtualizacaoDeExemplo.model_validate({"observacao": None})
assert alteracao.campos_informados() == {"observacao": None}
assert alteracao.foi_informado("nome") is False

resposta = ExemploSaida(
    id=uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b"),
    nome=pedido.nome,
    dia=pedido.dia,
    observacao=None,
    data_criacao=datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc),
)
corpo = resposta.para_json()
assert corpo["id"] == "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b"
assert corpo["data_criacao"] == "2026-11-03T19:00:00Z"
```

## Conta

O módulo é `app/esquemas/usuario.py`. Estes são os contratos do cadastro, da atualização do perfil, do login e da resposta. Não há contrato de refresh token, de logout nem de troca de senha.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeUsuario` |
| Atualização | `AtualizacaoDeUsuario` |
| Login | `CredenciaisDeAcesso` |
| Resposta da conta | `UsuarioSaida` |
| Resposta do login | `AcessoSaida` |

### Cadastro

| Campo | Obrigatório | Regra |
| --- | --- | --- |
| `nome_completo` | sim | Texto com ao menos um caractere |
| `email` | sim | Texto com nome, `@` e domínio com ponto. A unicidade fica no serviço |
| `senha` | sim | Texto digitado, com ao menos 8 caracteres. Não é coluna |
| `telefone` | não | Texto. Vazio vira nulo |
| `pais_onde_mora` | não | Texto. Vazio vira nulo |
| `caminho_da_foto` | não | Caminho do arquivo. Vazio vira nulo |
| `aceitou_termos` | um dos dois | `true`; a hora gravada é a do servidor (Lote E) |
| `data_aceite_termos` | um dos dois | Campo antigo, aceito na transição e ignorado |
| `versao_dos_termos` | não | Versão exibida; igual à vigente ou `422` |

`id`, `senha_protegida`, `data_criacao` e `data_atualizacao` não entram. O banco gera a chave e as duas datas. O serviço calcula o hash.

As colunas de texto não têm tamanho máximo no PostgreSQL nem no dicionário, mas o contrato de **entrada** impõe tetos contra abuso (Lote D, [limites.md](../limites.md)): nome 120, e-mail 254, telefone 32, país 80, caminho da foto 500, senha de 8 a 128. O mínimo do nome é não ficar em branco. Não há confirmação de senha: esse texto não é coluna.

### Atualização

Só os campos do perfil em RF-U03:

| Campo | Ausente | `null` ou texto vazio |
| --- | --- | --- |
| `nome_completo` | Conserva o gravado | Recusado. A coluna não aceita nulo |
| `email` | Conserva o gravado | Recusado. A coluna não aceita nulo |
| `telefone` | Conserva o gravado | Apaga |
| `pais_onde_mora` | Conserva o gravado | Apaga |
| `caminho_da_foto` | Conserva o gravado | Apaga |

`id`, `senha`, `senha_protegida`, `data_aceite_termos`, `data_criacao` e `data_atualizacao` são recusados como campo não reconhecido.

### Resposta

`UsuarioSaida` devolve `id`, `nome_completo`, `email`, `telefone`, `pais_onde_mora`, `caminho_da_foto`, `data_aceite_termos`, `versao_dos_termos`, `data_criacao` e `data_atualizacao`. Ver [sessao-e-conta.md](../sessao-e-conta.md).

Não devolve `senha` nem `senha_protegida`. Não embute preferência, viagem, notificação nem configuração. `para_json` escreve o UUID como texto e os instantes em ISO-8601 com fuso.

### Login

`CredenciaisDeAcesso` pede `email` e `senha`. O e-mail usa o mesmo formato do cadastro. A senha tem ao menos 8 caracteres. Campo desconhecido, inclusive `senha_protegida`, é recusado.

`AcessoSaida` devolve:

| Campo | Regra |
| --- | --- |
| `token_de_acesso` | JWT assinado. Não é coluna e não é gravado |
| `tipo_do_token` | Sempre `Bearer` |
| `expira_em` | Segundos até o token expirar, a partir de `VIAGEN_JWT_MINUTOS` |
| `usuario` | O mesmo `UsuarioSaida` da conta |

O token em si leva o id da conta, o instante de emissão e a expiração. Não leva senha, hash nem e-mail. `AcessoSaida` também não leva `senha` nem `senha_protegida`.

`GET /auth/me` não tem contrato de entrada. A resposta é `UsuarioSaida`. O identificador sai do token, pela dependência `obter_usuario_atual`. `GET` e `PATCH /usuarios/{identificador}` usam a mesma saída. O `PATCH` recebe `AtualizacaoDeUsuario` e grava só os campos enviados. O UUID do caminho não substitui o id do token.

### Exemplo

Os valores são fictícios.

```json
{
  "nome_completo": "Pessoa de exemplo",
  "email": "pessoa@exemplo.com",
  "senha": "uma-frase-de-exemplo",
  "telefone": "11900000000",
  "pais_onde_mora": "Brasil",
  "caminho_da_foto": "fotos/perfil",
  "data_aceite_termos": "2026-11-03T19:00:00Z"
}
```

Atualização que só apaga o telefone:

```json
{ "telefone": null }
```

Pedido de login:

```json
{
  "email": "pessoa@exemplo.com",
  "senha": "uma-frase-de-exemplo"
}
```

A resposta do login repete `UsuarioSaida` em `usuario` e acrescenta o token. O valor abaixo é fictício e não é um JWT utilizável.

```json
{
  "token_de_acesso": "token-de-exemplo",
  "tipo_do_token": "Bearer",
  "expira_em": 1800,
  "usuario": {
    "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
    "nome_completo": "Pessoa de exemplo",
    "email": "pessoa@exemplo.com",
    "telefone": "11900000000",
    "pais_onde_mora": "Brasil",
    "caminho_da_foto": "fotos/perfil",
    "data_aceite_termos": "2026-11-03T19:00:00Z",
    "data_criacao": "2026-11-03T19:00:00Z",
    "data_atualizacao": "2026-11-03T19:00:00Z"
  }
}
```

Resposta do cadastro:

```json
{
  "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
  "nome_completo": "Pessoa de exemplo",
  "email": "pessoa@exemplo.com",
  "telefone": null,
  "pais_onde_mora": "Brasil",
  "caminho_da_foto": "fotos/perfil",
  "data_aceite_termos": "2026-11-03T19:00:00Z",
  "data_criacao": "2026-11-03T19:00:00Z",
  "data_atualizacao": "2026-11-03T19:00:00Z"
}
```

## Preferências

O módulo é `app/esquemas/preferencia.py`. A linha é opcional e a chave é `id_do_usuario`, a mesma da conta. O serviço recebe essa chave no argumento. O corpo não a aceita, nem aceita `data_atualizacao`: o banco preenche a data na criação e o serviço avança na alteração.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDePreferencia` |
| Atualização | `AtualizacaoDePreferencia` |
| Resposta | `PreferenciaSaida` |

Os quatro campos de entrada são opcionais. Texto vazio vira nulo. As colunas são `text`, mas a entrada tem teto de 500 caracteres em cada campo.

| Campo | Código gravado | Também aceito na entrada |
| --- | --- | --- |
| `estilo_de_viagem` | `relaxante`, `equilibrado`, `aventureiro`, `cultural`, `luxo`, `economico` | Rótulo do dicionário, como `Econômico` |
| `tipo_de_acomodacao` | `hotel`, `hostel`, `apartamento`, `pousada`, `resort` | Rótulo do dicionário, como `Hotel` |
| `interesses` | texto livre | — |
| `destinos_que_quer_evitar` | texto livre | — |

Fora dessas duas formas, o valor falha e não vira outro código. A resposta devolve só o código, o texto livre, `id_do_usuario` e `data_atualizacao`. Não embute a conta.

Na atualização, campo ausente fica de fora de `campos_informados`. `null` ou vazio entra como nulo. `PreferenciaServico.atualizar` grava só esses campos.

```json
{
  "estilo_de_viagem": "economico",
  "tipo_de_acomodacao": "hotel",
  "interesses": "museus",
  "destinos_que_quer_evitar": null
}
```

## Viagens

O módulo é `app/esquemas/viagem.py`. O pedido é a linha de `viagens`. Destino, proposta, conversa e geração não entram neste contrato.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeViagem` |
| Atualização | `AtualizacaoDeViagem` |
| Resposta | `ViagemSaida` |

`id`, `id_do_usuario`, `data_criacao` e `data_atualizacao` não entram no corpo. O banco gera a chave e as datas. O serviço recebe o dono e confere a posse. A resposta devolve `id` e `id_do_usuario` juntos com o pedido, sem destino nem proposta aninhados.

| Campo | No cadastro | Na atualização |
| --- | --- | --- |
| `local_de_partida` | Obrigatório, sem ficar em branco | Ausente conserva; nulo é recusado |
| `id_lugar_partida` | Opcional | Ausente conserva; nulo apaga. A existência do lugar fica no serviço |
| `quantidade_de_dias` | Inteiro maior que zero | Ausente conserva; nulo e zero são recusados |
| `quantidade_de_viajantes` | Inteiro maior que zero | Ausente conserva; nulo e zero são recusados |
| `data_de_inicio` | Data de calendário, sem hora | Ausente conserva; nulo é recusado |
| `faixa_de_orcamento` | Código do `CHECK` ou rótulo do dicionário | Ausente conserva; nulo é recusado. Trocar para uma faixa predefinida apaga `orcamento_por_pessoa` se o valor não vier no mesmo pedido |
| `orcamento_por_pessoa` | Opcional. Texto decimal em reais por pessoa. Obrigatório quando a faixa é `personalizado`; nas outras faixas só pode vir nulo ou ausente | Ausente conserva, exceto quando a faixa informada não é `personalizado`: nesse caso o valor gravado é apagado. Valor sem a faixa no mesmo pedido é recusado |
| `meio_de_locomocao` | Opcional. Um dos códigos `carro`, `a_pe`, `bicicleta`, `transporte_publico`, `aplicativo_ou_taxi`, `moto` e `indeciso`. Vazio fica nulo | Ausente conserva; vazio ou nulo apaga. Código fora da lista é recusado |
| `evitar_pedagios` | Opcional. Booleano. Ausente fica falso | Ausente conserva. Nulo é recusado |
| `moeda` | `BRL` quando vem omitida | Ausente permanece `BRL`; outro código é recusado |
| `atracoes`, `observacoes`, `link_da_imagem_de_capa`, `resumo_do_roteiro` | Opcionais. Vazio fica nulo | Ausente conserva; vazio ou nulo apaga |

Os códigos antigos da faixa são `nao_definido`, `ate_3000`, `de_3000_a_5000`, `de_5000_a_8000`, `de_8000_a_12000` e `acima_12000`. Os códigos novos, por pessoa, são `ate_1000`, `de_1000_a_2500`, `de_2500_a_5000`, `de_5000_a_10000`, `acima_10000` e `personalizado`. Os rótulos do dicionário, como `até 3.000` e `Até R$ 1.000 por pessoa`, viram esses códigos. Uma faixa predefinida não recebe valor monetário. `personalizado` exige `orcamento_por_pessoa`, texto decimal maior que zero, com no máximo duas casas e doze dígitos no total, por exemplo `"1999.90"`. Número solto com ponto, como `10.5`, é recusado para não perder precisão. O valor é por pessoa e não é multiplicado por `quantidade_de_viajantes`. As colunas de texto não têm teto no banco; a entrada limita `local_de_partida` a 200, `atracoes` e `observacoes` a 2000, `resumo_do_roteiro` a 500 e `link_da_imagem_de_capa` a 2048 (só `https`). Dias vão de 1 a 30, viajantes de 1 a 50, e a data de início, na criação, de hoje a hoje + 2 anos. `moeda` é `char(3)`; este contrato só aceita `BRL`.

`ViagemServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor. A moeda omitida permanece `BRL`.

```json
{
  "local_de_partida": "São Paulo",
  "quantidade_de_dias": 4,
  "quantidade_de_viajantes": 2,
  "data_de_inicio": "2026-12-01",
  "faixa_de_orcamento": "ate_3000",
  "moeda": "BRL",
  "atracoes": "museus"
}
```

## Destinos

O módulo é `app/esquemas/destino.py`. Cada destino pertence a uma viagem e pode apontar para um lugar já cadastrado.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeDestino` |
| Atualização | `AtualizacaoDeDestino` |
| Resposta | `DestinoSaida` |
| Reordenação pedida | `ReordenacaoDeDestinos` |

`id`, `id_da_viagem` e `ordem_do_destino` não entram no cadastro nem na atualização. O banco gera a chave. O serviço recebe a viagem, confere o dono e calcula a posição. A atualização não transfere o destino para outra viagem e não muda a ordem.

| Campo | No cadastro | Na atualização |
| --- | --- | --- |
| `nome_destino` | Obrigatório, sem ficar em branco | Ausente conserva; nulo é recusado |
| `id_lugar` | Opcional. Só UUID de `lugares` | Ausente conserva; nulo apaga |
| `pais` | Opcional. Vazio fica nulo | Ausente conserva; vazio ou nulo apaga |
| `sigla_do_pais` | Opcional. Duas letras do catálogo ISO local, gravadas em maiúsculas | Ausente conserva; vazio ou nulo apaga |
| `cidade` | Opcional. Vazio fica nulo | Ausente conserva; vazio ou nulo apaga |
| `id_google_cidade` | Opcional. Place ID externo, em texto | Ausente conserva; vazio ou nulo apaga |
| `quantidade_de_dias` | Opcional. Inteiro maior que zero | Ausente conserva; nulo apaga; zero ou negativo é recusado |
| `pontos` | Opcional. Lista de `{nome, id_google, texto, local, cidade, pais}`. Vazia não grava ponto. A ordem da lista vira `ordem` | Ausente conserva. Lista substitui as seleções deste destino. Lista vazia remove todas. Nulo é recusado |

O schema só confere o formato do identificador interno. Um Place ID em `id_lugar` responde `422`. A existência do lugar, a posse da viagem e a próxima posição ficam no serviço. O contrato não cria lugar, não grava cidade em `lugares` e não divide o nome em vários destinos. `nome_destino` continua sendo o texto dos fluxos já publicados; o serviço não o copia de `cidade`. A coluna de texto não tem teto no banco; a entrada limita nome, cidade e país a 120, Place ID a 300 e `pontos` a 20 itens. Sigla fora do catálogo, dias não positivos e tipo errado respondem `422`.

`ReordenacaoDeDestinos` recebe `ids`, a lista de identificadores da viagem na ordem desejada. Não calcula a sequência. Lista incompleta, repetida ou de outra viagem continua sendo regra do serviço.

A resposta devolve `id`, `id_da_viagem`, `ordem_do_destino`, `nome_destino`, `id_lugar`, `pais`, `sigla_do_pais`, `cidade`, `id_google_cidade`, `quantidade_de_dias` e `pontos`. Registro antigo devolve nulo nos campos de país, cidade e permanência e `pontos` vazio. Cada ponto devolve `id`, `id_do_destino`, `ordem`, `nome`, `id_google` e, quando existirem, `texto`, `local`, `cidade` e `pais`. Não embute a viagem nem o lugar. `id_google` não é `lugares.id`.

`DestinoServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor.

```json
{
  "nome_destino": "Roma",
  "pais": "Itália",
  "sigla_do_pais": "IT",
  "cidade": "Roma",
  "id_google_cidade": "ChIJpermanencia",
  "quantidade_de_dias": 5,
  "id_lugar": null,
  "pontos": [
    {
      "nome": "Coliseu",
      "id_google": "ChIJcoliseu"
    }
  ]
}
```

O corpo antigo, só com `nome_destino`, continua válido. Os campos novos omitidos ficam nulos.

## Propostas

O módulo é `app/esquemas/proposta.py`. Cada proposta pertence a uma viagem. O serviço recebe a viagem, confere o dono e escolhe o próximo `numero_da_proposta`.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeProposta` |
| Atualização | `AtualizacaoDeProposta` |
| Resposta | `PropostaSaida` |
| Resposta com dias já lidos | `PropostaDetalhe` |

`id`, `id_da_viagem`, `numero_da_proposta`, `atual` e `data_criacao` não entram no cadastro nem na atualização. A atualização não transfere a proposta para outra viagem e não escolhe qual versão aparece na lista. Isso continua em `PropostaServico.definir_atual`.

| Campo | No cadastro | Na atualização |
| --- | --- | --- |
| `data_inicio` | Obrigatório, dia de calendário | Ausente conserva; nulo é recusado |
| `quantidade_de_dias` | Obrigatório, maior que zero | Ausente conserva; nulo é recusado |
| `status_exibicao` | Opcional. Ausente fica `rascunho` | Ausente conserva; nulo é recusado |

Os códigos aceitos são os do `CHECK`: `rascunho`, `aprovado`, `aprovado_com_ressalvas` e `bloqueado`. Outro texto é recusado. Não há rótulo separado no dicionário.

O schema não consulta as outras propostas da viagem. O índice `indice_uma_proposta_atual_por_viagem` continua garantindo no máximo uma linha com `atual` verdadeiro por viagem. O `CHECK` `propostas_atual_so_se_aprovada` continua exigindo que essa linha esteja `aprovado` ou `aprovado_com_ressalvas`. `PropostaServico` aplica as duas regras antes de gravar. O contrato não as reproduz.

A resposta devolve `id`, `id_da_viagem`, `numero_da_proposta`, `status_exibicao`, `atual`, `data_inicio`, `quantidade_de_dias` e `data_criacao`. `PropostaDetalhe` acrescenta os dias já consultados, cada um com `id`, `numero_do_dia`, `data_dia` e `titulo_do_dia`. Não embute a viagem, os avisos nem a geração.

`PropostaServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor.

```json
{
  "data_inicio": "2026-12-01",
  "quantidade_de_dias": 4,
  "status_exibicao": "rascunho"
}
```

## Dias de roteiro

O módulo é `app/esquemas/dia_roteiro.py`. Cada dia pertence a uma proposta. O serviço recebe a proposta, confere o dono da viagem e confere a data.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeDiaRoteiro` |
| Atualização | `AtualizacaoDeDiaRoteiro` |
| Resposta | `DiaRoteiroSaida` |

`id` e `id_proposta` não entram no cadastro nem na atualização. A atualização não transfere o dia para outra proposta.

| Campo | No cadastro | Na atualização |
| --- | --- | --- |
| `numero_do_dia` | Obrigatório, inteiro maior que zero | Ausente conserva; nulo é recusado |
| `data_dia` | Obrigatório, dia de calendário | Ausente conserva; nulo é recusado |
| `titulo_do_dia` | Opcional. Vazio fica nulo | Ausente conserva; vazio ou nulo apaga |

O `CHECK` é `numero_do_dia > 0`. O dicionário explica que 1 é o primeiro dia. O schema não completa a sequência, não procura lacuna e não consulta os outros dias da proposta. Os únicos `(id_proposta, numero_do_dia)` e `(id_proposta, data_dia)` continuam no banco. A fórmula `data_inicio + numero_do_dia - 1` continua em `DiaRoteiroServico`. A coluna de título não tem teto no banco; a entrada limita `titulo_do_dia` a 200. A resposta não inclui paradas.

`DiaRoteiroServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor.

```json
{
  "numero_do_dia": 1,
  "data_dia": "2026-12-01",
  "titulo_do_dia": "Chegada"
}
```

## Paradas

O módulo é `app/esquemas/parada.py`. Cada parada pertence a um dia e pode apontar para um lugar já cadastrado.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeParada` |
| Atualização | `AtualizacaoDeParada` |
| Resposta | `ParadaSaida` |

`id` e `id_do_dia` não entram no cadastro nem na atualização. O serviço recebe o dia, confere a viagem e o dono. A atualização não transfere a parada para outro dia.

| Campo | No cadastro | Na atualização |
| --- | --- | --- |
| `ordem_no_dia` | Obrigatório, inteiro maior que zero | Ausente conserva; nulo é recusado |
| `nome_da_parada`, `cidade`, `pais` | Obrigatórios, sem ficar em branco | Ausente conserva; nulo é recusado |
| `id_lugar` | Opcional | Ausente conserva; nulo apaga |
| `hora_de_inicio`, `hora_de_fim` | Opcionais, relógio sem fuso | Ausente conserva; nulo apaga |
| `horario_visita` | Opcional. Ausente fica `ainda_nao_verificado` | Ausente conserva; nulo é recusado |
| `comentario` | Opcional. Vazio fica nulo | Ausente conserva; vazio ou nulo apaga |

Os códigos de `horario_visita` são os do `CHECK`: `ainda_nao_verificado`, `horario_desconhecido`, `dentro_do_horario` e `fora_do_horario`. O schema não cria lugar e não consulta o Google. A existência do lugar fica no serviço. O fim pode ser anterior ao início: o banco não compara os dois relógios.

O `CHECK` de `ordem_no_dia` é maior que zero. O dicionário explica que 1 é a primeira parada do dia. O schema não numera e não consulta as outras paradas. O único `(id_do_dia, ordem_no_dia)` continua no banco. As colunas de texto não têm teto no banco; a entrada limita nome da parada a 200, cidade e país a 120 e comentário a 1000. A resposta não embute o dia, o lugar nem o trajeto.

`ParadaServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor.

```json
{
  "ordem_no_dia": 1,
  "nome_da_parada": "Museu",
  "cidade": "Paris",
  "pais": "França",
  "id_lugar": null,
  "horario_visita": "ainda_nao_verificado"
}
```

## Lugares

O módulo é `app/esquemas/lugar.py`. O lugar é um catálogo compartilhado. Viagem, destino e parada apontam para ele por um identificador opcional. A resposta não devolve essas listas.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeLugar` |
| Atualização | `AtualizacaoDeLugar` |
| Resposta | `LugarSaida` |

`id` e `data_consulta` não entram no cadastro nem na atualização. O banco gera a chave e preenche a data com `now()`.

| Campo | No cadastro | Na atualização |
| --- | --- | --- |
| `id_google`, `nome_do_lugar` | Obrigatórios, sem ficar em branco | Ausente conserva; nulo é recusado |
| `tipo_busca` | Obrigatório | Ausente conserva; nulo é recusado |
| `endereco_completo`, `cidade`, `pais` | Opcionais. Vazio fica nulo | Ausente conserva; vazio ou nulo apaga |
| `sigla_do_pais` | Opcional. Duas letras; vazio fica nulo | Ausente conserva; vazio ou nulo apaga |
| `latitude`, `longitude` | Opcionais, as duas juntas | Ausente conserva; nulo nas duas apaga |

Os códigos de `tipo_busca` são os do `CHECK`: `busca_de_texto_no_google` e `geocodificacao`. As coordenadas usam `numeric(9, 6)`. Latitude fica entre -90 e 90. Longitude fica entre -180 e 180. Float é recusado. As duas vêm no mesmo corpo ou as duas ficam de fora: o dicionário deixa essa paridade na aplicação, e o banco não tem esse `CHECK`. O schema não consulta o Google e não cria destino nem parada.

`id_google` é único. A comparação com o que já está gravado fica em `LugarServico` e no índice `indice_unico_id_google`. As colunas de texto não têm teto.

`LugarServico.atualizar` ainda grava todos os atributos do objeto. A omissão que o schema separa em `campos_informados` ainda não chega ao banco como conservação, e por isso não há rota de alteração. `data_consulta` não é reescrita por esse serviço.

```json
{
  "id_google": "google-paris",
  "nome_do_lugar": "Paris",
  "sigla_do_pais": "FR",
  "latitude": "48.856613",
  "longitude": "2.352222",
  "tipo_busca": "busca_de_texto_no_google"
}
```

## Trajetos

O módulo é `app/esquemas/trajeto.py`. Cada trajeto liga duas paradas: `id_saida` é a de onde sai e `id_chegada` é a onde chega.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeTrajeto` |
| Atualização | `AtualizacaoDeTrajeto` |
| Resposta | `TrajetoSaida` |

`id` não entra no cadastro nem na atualização. As duas pontas são campos distintos.

| Campo | No cadastro | Na atualização |
| --- | --- | --- |
| `id_saida`, `id_chegada` | Obrigatórios e diferentes | Ausente conserva; nulo é recusado. As duas, quando vêm, continuam diferentes |
| `transporte` | Opcional. Vazio fica nulo | Ausente conserva; vazio ou nulo apaga |
| `distancia_em_metros`, `tempo_em_segundos` | Opcionais, inteiros maiores ou iguais a zero | Ausente conserva; nulo apaga |
| `servico` | Opcional. Ausente fica `rotas_do_google` | Ausente conserva; nulo é recusado |
| `data_calculo` | Opcional, instante com fuso | Ausente conserva; nulo apaga |

`transporte` é texto livre. O dicionário registra que a lista de meios ainda não está fechada, e o banco não tem `CHECK` para ela. Não há coluna de custo nem de desenho da rota.

O schema recusa a mesma parada nas duas pontas, o mesmo `CHECK` `trajetos_pontas_diferentes`. Não consulta se as paradas existem, se estão no mesmo dia nem se a chegada é a parada seguinte. Isso continua em `TrajetoServico`. Cada ponta é única no banco: `indice_unico_saida_do_trajeto` e `indice_unico_chegada_do_trajeto`. Excluir a parada apaga o trajeto. A resposta não embute as paradas.

`TrajetoServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor. Ponta omitida permanece a já gravada e as duas são conferidas de novo no mesmo dia.

```json
{
  "id_saida": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
  "id_chegada": "8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d",
  "transporte": "a pé",
  "distancia_em_metros": 400,
  "tempo_em_segundos": 300,
  "servico": "rotas_do_google"
}
```

## Conversas

O módulo é `app/esquemas/conversa.py`. Cada conversa pertence a uma viagem e `id_da_viagem` é único. O serviço recebe a viagem e a conta. O banco gera a chave e preenche as duas datas com `now()`.

| Papel | Classe |
| --- | --- |
| Resposta | `ConversaSaida` |

Não há `CadastroDeConversa`. O cadastro não recebe corpo: a viagem chega pelo serviço e as datas ficam com o padrão da coluna. Não há `AtualizacaoDeConversa`. Nenhuma coluna é editada pelo cliente. `data_atualizacao` é o momento da última mensagem e avança no serviço das mensagens, quando uma fala é gravada, alterada ou excluída.

A resposta devolve `id`, `id_da_viagem`, `data_criacao` e `data_atualizacao`. Não embute as mensagens nem a viagem. O schema não consulta o índice único nem a exclusão em cascata. `para_json` escreve os UUID como texto e os instantes em ISO-8601 com fuso.

```json
{
  "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
  "id_da_viagem": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
  "data_criacao": "2026-11-03T19:00:00Z",
  "data_atualizacao": "2026-11-03T19:00:00Z"
}
```

## Mensagens

O módulo é `app/esquemas/mensagem.py`. Cada fala pertence a uma conversa. A conversa pertence a uma viagem, e a viagem pertence a uma conta. O serviço recebe a conversa, confere o dono e grava a fala nessa conversa.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeMensagem` |
| Atualização | `AtualizacaoDeMensagem` |
| Resposta | `MensagemSaida` |

`id`, `id_da_conversa`, `ordem_da_mensagem` e `data_envio` não entram no cadastro nem na atualização. O banco gera a chave e preenche o envio com `now()`. O serviço calcula a próxima ordem, a partir de 1. A atualização não transfere a fala para outra conversa, não muda a ordem e não reescreve o horário.

| Campo | No cadastro | Na atualização |
| --- | --- | --- |
| `quem_escreveu` | Obrigatório | Ausente conserva; nulo é recusado |
| `texto_da_mensagem` | Obrigatório, sem ficar em branco | Ausente conserva; nulo é recusado |
| `id_da_geracao` | Opcional | Recusado. A alteração não mexe na geração |

Os códigos de `quem_escreveu` são os do `CHECK`: `usuario` e `assistente`. Não há rótulo separado no dicionário e não há fala de sistema. Outro texto é recusado.

`texto_da_mensagem` é `text`. O PostgreSQL e o dicionário não definem teto. O contrato não inventa um. O mínimo é não ficar em branco.

`id_da_geracao` não é coluna de `mensagens`. A chave opcional está em `geracoes.id_mensagem`. O cadastro aceita o identificador para o serviço gravar esse vínculo na tentativa já existente da mesma viagem. Ausente não liga geração. O schema só confere o formato. A existência da conversa, a posse da viagem e a geração da mesma viagem ficam em `MensagemServico`.

O `CHECK` de `ordem_da_mensagem` é maior que zero. O único `(id_da_conversa, ordem_da_mensagem)` continua no banco. O schema não numera e não consulta as outras falas. A resposta devolve `id`, `id_da_conversa`, `ordem_da_mensagem`, `quem_escreveu`, `texto_da_mensagem` e `data_envio`. Não embute a conversa nem a geração.

`MensagemServico.atualizar` ainda grava remetente e texto do objeto. A omissão que o schema separa em `campos_informados` ainda não chega ao banco como conservação.

```json
{
  "quem_escreveu": "usuario",
  "texto_da_mensagem": "Olá",
  "id_da_geracao": null
}
```

## Gerações

O módulo é `app/esquemas/geracao.py`. Cada tentativa pertence a uma viagem. O serviço recebe a viagem e a conta. O banco gera a chave e preenche `data_pedido` com `now()`. O cadastro grava `status_geracao` como `pendente`, o padrão da coluna.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeGeracao` |
| Atualização | `AtualizacaoDeGeracao` |
| Resposta | `GeracaoSaida` |

`id`, `id_da_viagem`, `status_geracao`, `codigo_erro`, `data_pedido`, `data_inicio` e `data_fim` não entram no cadastro. A atualização não transfere a tentativa para outra viagem, não muda `origem` e não reescreve `data_pedido`.

| Campo | No cadastro | Na atualização |
| --- | --- | --- |
| `origem` | Obrigatório | Recusado |
| `id_mensagem` | Opcional | Ausente conserva; nulo apaga |
| `id_proposta_gerada` | Opcional | Ausente conserva; nulo apaga |
| `status_geracao` | Recusado. Nasce `pendente` | Ausente conserva; nulo é recusado |
| `codigo_erro` | Recusado | Ausente conserva; nulo apaga |
| `data_inicio`, `data_fim` | Recusados | Ausente conserva; nulo apaga |

Os códigos de `origem` são os do `CHECK`: `planejamento_inicial` e `ajuste_do_assistente`. Os de `status_geracao` são `pendente`, `em_andamento`, `concluida`, `bloqueada` e `falhou`. Não há rótulo separado no dicionário. Outro texto é recusado.

`codigo_erro` é um nome curto para a equipe, com 1 a 64 caracteres em minúsculas, dígitos e `_`. Não é a frase que a pessoa lê. Vazio é recusado. A coluna é `text` e o teto fica na aplicação, como em RN-37.

`id_mensagem` aponta para `mensagens`. É opcional e o banco esvazia a coluna se a fala for apagada. `id_proposta_gerada` aponta para `propostas`, também opcional, e é único: cada proposta entra em no máximo uma tentativa. O schema só confere o formato dos identificadores. A existência na mesma viagem, a posse da conta e a proposta já ocupada ficam em `GeracaoServico`.

A resposta devolve a linha plana: `id`, `id_da_viagem`, `origem`, `id_mensagem`, `status_geracao`, `id_proposta_gerada`, `codigo_erro`, `data_pedido`, `data_inicio` e `data_fim`. Não embute a viagem, a mensagem, a proposta nem as chamadas. Não há prompt, histórico nem checkpoint: essas colunas não existem em `geracoes`.

Fornecedor, modelo, esforço, contagem de pedaços e custo ficam em `chamadas_ia`. Uma tentativa tem zero ou mais chamadas, pela chave `chamadas_ia.id_geracao`. Excluir a tentativa apaga as chamadas. Esse contrato não as lista.

`GeracaoServico.atualizar` ainda grava status, vínculos, código de erro e as duas datas de trabalho do objeto. A omissão que o schema separa em `campos_informados` ainda não chega ao banco como conservação.

```json
{
  "origem": "ajuste_do_assistente",
  "id_mensagem": null,
  "id_proposta_gerada": null
}
```

## Chamadas à IA

O módulo é `app/esquemas/chamada_ia.py`. Cada linha é uma consulta feita durante uma geração. A geração é a tentativa de roteiro. A chamada guarda o metadado dessa consulta: quem atendeu, o motivo, o resultado, contagens e o custo. Não guarda o prompt nem a resposta integral.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeChamadaIA` |
| Atualização | `AtualizacaoDeChamadaIA` |
| Resposta | `ChamadaIASaida` |

`id` e `id_geracao` não entram no cadastro nem na atualização. O banco gera a chave. O serviço recebe a geração da viagem de quem pede. A atualização não transfere a chamada para outra geração.

| Campo | No cadastro | Na atualização |
| --- | --- | --- |
| `ordem_da_chamada` | Obrigatório, inteiro maior que zero | Recusado |
| `fornecedor`, `modelo` | Obrigatórios, sem ficar em branco | Recusados |
| `esforco`, `modo_de_raciocinio` | Opcionais. Vazio fica nulo | Recusados |
| `motivo`, `resultado` | Obrigatórios | `motivo` é recusado. `resultado` ausente conserva; nulo é recusado |
| `texto_enviado_para_ia`, `texto_reusado`, `texto_resposta` | Opcionais, inteiros maiores ou iguais a zero | Ausente conserva; nulo apaga |
| `custo_dolar` | Opcional, `numeric(12, 6)`, zero ou mais | Ausente conserva; nulo apaga |
| `codigo_erro` | Opcional | Ausente conserva; nulo apaga |
| `data_inicio` | Obrigatório, instante com fuso | Recusado |
| `data_fim` | Opcional, instante com fuso | Ausente conserva; nulo apaga |

Os códigos de `motivo` são os do `CHECK`: `extrair_dados`, `gerar_roteiro` e `corrigir_roteiro`. Os de `resultado` são `concluida`, `falhou` e `recusada`. Não há rótulo separado no dicionário e não há coluna de status além de `resultado`.

`modelo` é o identificador oficial em texto, como `gpt-6-luna`. Não é uma chave para outra tabela. `fornecedor`, `modelo`, `esforco` e `modo_de_raciocinio` são `text` sem teto no PostgreSQL.

As três colunas de texto enviado, reusado e resposta são contagens de pedaços. A OpenAI chama cada pedaço de token. O schema não aceita o texto da interação nesses campos. Float e valor lógico são recusados. Negativo é recusado, o mesmo `CHECK` do banco.

`custo_dolar` chega e sai como texto, para conservar a escala. O máximo é `999999.999999`. Float é recusado. A moeda é a do fornecedor, não o preço em reais do viajante. O schema não calcula esse valor.

`codigo_erro` é um nome curto para a equipe, com 1 a 64 caracteres em minúsculas, dígitos e `_`. É o código desta chamada, distinto do `codigo_erro` de `geracoes`.

O único `(id_geracao, ordem_da_chamada)` continua no banco. O schema não consulta as outras chamadas da geração. `avisos_roteiro.id_chamada` pode apontar para esta linha e o banco esvazia essa coluna se a chamada for apagada. A resposta não embute a geração nem os avisos.

`ChamadaIAServico.atualizar` ainda grava resultado, contagens, custo, código de erro e `data_fim` do objeto. A omissão que o schema separa em `campos_informados` ainda não chega ao banco como conservação.

```json
{
  "ordem_da_chamada": 1,
  "fornecedor": "openai",
  "modelo": "gpt-6-luna",
  "motivo": "gerar_roteiro",
  "resultado": "concluida",
  "texto_enviado_para_ia": 12,
  "custo_dolar": "0.001200",
  "data_inicio": "2026-11-03T19:00:00Z"
}
```

## Avisos de roteiro

O módulo é `app/esquemas/aviso_roteiro.py`. Cada aviso pertence a uma proposta. A proposta pertence a uma viagem, e a viagem pertence a uma conta. O serviço recebe a proposta, confere o dono e grava o aviso nessa proposta.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeAvisoRoteiro` |
| Atualização | `AtualizacaoDeAvisoRoteiro` |
| Resposta | `AvisoRoteiroSaida` |

`id`, `id_proposta` e `data_criacao` não entram no cadastro nem na atualização. O banco gera a chave e preenche a data com `now()`. A atualização não transfere o aviso para outra proposta.

| Campo | No cadastro | Na atualização |
| --- | --- | --- |
| `conferencia` | Obrigatório | Ausente conserva; nulo é recusado |
| `decisao` | Obrigatório | Ausente conserva; nulo é recusado |
| `problema` | Obrigatório | Ausente conserva; nulo é recusado |
| `mensagem` | Obrigatória, sem ficar em branco | Ausente conserva; nulo é recusado |
| `id_chamada` | Opcional | Ausente conserva; nulo apaga |
| `id_parada` | Opcional | Ausente conserva; nulo apaga |

Os códigos de `conferencia` são os do `CHECK`: `formato`, `coerencia_com_o_pedido`, `lugar`, `horario` e `trajeto`. Os de `decisao` são `nao_mostrar` e `mostrar_com_aviso`. Não há rótulo separado no dicionário e não há coluna de gravidade nem de status neste aviso.

`problema` é um nome curto para a equipe, com 1 a 64 caracteres em minúsculas, dígitos e `_`, o mesmo formato de `codigo_erro`. `mensagem` é a frase que a pessoa lê. A coluna é `text` e o contrato não inventa teto.

`id_chamada` aponta para `chamadas_ia` e é opcional. O banco esvazia a coluna se a chamada for apagada. `id_parada` aponta para `paradas` e também é opcional. Apagar a parada apaga o aviso. O schema só confere o formato dos identificadores. A existência da chamada numa geração da mesma viagem, a parada num dia da mesma proposta e a posse da conta ficam em `AvisoRoteiroServico`.

A combinação de `nao_mostrar` com o status da proposta continua na aplicação. O schema não consulta a proposta nem muda `status_exibicao`.

A resposta devolve `id`, `id_proposta`, `id_chamada`, `id_parada`, `conferencia`, `decisao`, `problema`, `mensagem` e `data_criacao`. Não embute a proposta, a chamada nem a parada.

`AvisoRoteiroServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor. Vínculo omitido permanece o já gravado.

```json
{
  "conferencia": "horario",
  "decisao": "nao_mostrar",
  "problema": "fora_do_horario",
  "mensagem": "A visita fica fora do horário.",
  "id_chamada": null,
  "id_parada": null
}
```

## Notificações

O módulo é `app/esquemas/notificacao.py`. A linha é opcional e a chave é `id_do_usuario`, a mesma da conta. Há no máximo uma por usuário. O serviço recebe essa chave e confere se quem pede é o dono. O corpo não a aceita, nem aceita `data_atualizacao`. O banco preenche a data na criação e o serviço avança na alteração. Excluir a conta apaga a linha pelo `ON DELETE CASCADE`.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeNotificacao` |
| Atualização | `AtualizacaoDeNotificacao` |
| Resposta | `NotificacaoSaida` |

Não há título, texto, categoria, prioridade, canal nem marca de leitura. A tabela guarda três interruptores.

| Campo | No cadastro | Na atualização |
| --- | --- | --- |
| `avisa_roteiro` | Opcional. Ausente fica `true` | Ausente conserva; nulo é recusado |
| `avisa_viagem` | Opcional. Ausente fica `true` | Ausente conserva; nulo é recusado |
| `avisa_novidades` | Opcional. Ausente fica `false` | Ausente conserva; nulo é recusado |

O valor é `true` ou `false`. Texto e número não viram interruptor. A existência da conta, a segunda linha e a conta alheia ficam em `NotificacaoServico`. O schema não consulta o usuário.

A resposta devolve `id_do_usuario`, os três interruptores e `data_atualizacao`. Não embute a conta. `para_json` escreve o UUID como texto e o instante em ISO-8601 com fuso.

`NotificacaoServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor.

```json
{
  "avisa_roteiro": true,
  "avisa_viagem": true,
  "avisa_novidades": false
}
```

## Configurações da conta

O módulo é `app/esquemas/configuracao.py`. É a linha de `configuracoes`, não a classe de ambiente em `app/configuracao.py`. A linha é opcional e a chave é `id_do_usuario`, a mesma da conta. Há no máximo uma por usuário. O serviço recebe essa chave. O corpo não a aceita, nem aceita `data_atualizacao`. O banco preenche a data na criação e o serviço avança na alteração. Excluir a conta apaga a linha pelo `ON DELETE CASCADE`.

| Papel | Classe |
| --- | --- |
| Criação | `CadastroDeConfiguracao` |
| Atualização | `AtualizacaoDeConfiguracao` |
| Resposta | `ConfiguracaoSaida` |

| Campo | No cadastro | Na atualização | Código gravado |
| --- | --- | --- | --- |
| `idioma` | Opcional. Ausente fica `pt-BR` | Ausente conserva; nulo é recusado | só `pt-BR` |
| `aparencia_da_tela` | Opcional. Ausente fica `sistema` | Ausente conserva; nulo é recusado | `claro`, `escuro`, `sistema` |
| `tamanho_da_fonte` | Opcional. Ausente fica `padrao` | Opcional: ausente conserva; nulo é recusado | `pequeno`, `padrao`, `grande`, `muito_grande` |

`idioma` não tem rótulo no dicionário. Outro texto, inclusive `pt-br`, é recusado. Novo idioma exige mudança do `CHECK`.

`aparencia_da_tela` também aceita o rótulo do dicionário: `Claro`, `Escuro` e `Sistema`. A resposta devolve só o código. `CLARO` não entra. Não há outra opção.

A existência da conta, a segunda linha e a conta alheia ficam em `ConfiguracaoServico`. O schema não consulta o usuário. A resposta devolve `id_do_usuario`, `idioma`, `aparencia_da_tela` e `data_atualizacao`. Não embute a conta.

`ConfiguracaoServico` ainda não lê este contrato. O cadastro e a alteração recebem os dois textos como argumentos. A alteração exige os dois e só aceita o código, sem o rótulo. A omissão que o schema separa em `campos_informados` ainda não chega ao serviço.

```json
{
  "idioma": "pt-BR",
  "aparencia_da_tela": "Claro"
}
```

## Pontos turísticos

O contrato fica em `app/esquemas/localidade.py`, junto de país e cidade. Não há classe de atualização e não há UUID de `lugares`.

| Papel | Classe |
| --- | --- |
| Pedido | `PedidoDePesquisaDePontoTuristico` |
| Resposta | `PontoTuristicoSaida` |

`termo` tem de 2 a 120 caracteres e precisa conter letra ou dígito. `sigla_do_pais`, `cidade` e `id_google_cidade` são obrigatórios. A sigla tem duas letras de um país da lista ISO local, e o contrato a deixa em maiúsculas. `cidade` é o nome escolhido na pesquisa de cidades. `id_google_cidade` é o Place ID dessa cidade, sem barra e sem espaço, com no máximo 300 caracteres. Campo desconhecido é recusado. Termo vazio não consulta o Google.

| Campo | Na resposta |
| --- | --- |
| `nome`, `id_google` | Sempre. `id_google` é o Place ID |
| `texto`, `local` | Nulos quando o Google não envia a descrição ou a linha de localização |
| `cidade` | Preenchida só quando `local` é exatamente cidade e país |
| `pais` | Preenchido quando o último trecho de `local` está no catálogo, em português |

A resposta é uma lista de no máximo cinco objetos. Lista vazia é `[]`. O schema não chama o Google e não cria lugar.

```json
{
  "termo": "Pão",
  "sigla_do_pais": "BR",
  "cidade": "Rio de Janeiro",
  "id_google_cidade": "ChIJrio"
}
```

```json
{
  "nome": "Coliseu",
  "id_google": "ChIJexemplo",
  "texto": "Coliseu, Roma, Itália",
  "local": "Roma, Itália",
  "cidade": "Roma",
  "pais": "Itália"
}
```

## Fora desta etapa

- Mudar o model, o repositório, o serviço, o esquema físico ou o frontend.
- Publicar endpoint de negócio.
- Fazer `LugarServico.atualizar`, `MensagemServico.atualizar`, `GeracaoServico.atualizar`, `ChamadaIAServico.atualizar` e `ConfiguracaoServico.atualizar` gravarem só `campos_informados`. Conta, preferência, viagem, destino, proposta, dia, parada, trajeto, notificação e aviso de roteiro já gravam só os campos enviados.
- Refresh token, logout e troca de senha. O mínimo de oito caracteres de RF-U07 continua nessa troca. O login está em `CredenciaisDeAcesso` e `AcessoSaida`.
