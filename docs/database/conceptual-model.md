# Modelo conceitual

O ViaGen guarda a conta do viajante, o pedido de viagem, as versões do roteiro diário, os lugares resolvidos, a conversa do assistente e o registro técnico das gerações. Favoritos, voos, hospedagem cotada e geometria da rota não entram neste modelo.

## Domínios

| Domínio | Responsabilidade | Tabelas |
| --- | --- | --- |
| Conta | Identidade, senha, perfil, preferências, avisos e aparência | 4 |
| Viagem | Pedido, destinos, pontos escolhidos e versões publicáveis do roteiro | 6, contando dias, atividades e pontos do destino |
| Lugar | Catálogo geográfico compartilhado e pernas entre atividades | 2, com atividades no domínio da viagem |
| Assistente e IA | Conversa visível, pedido de geração, chamada de modelo e achados | 5 |
| Favoritos | Sem persistência | 0 |

São 18 tabelas. `confirmacoes`, autorizada em DB-16, guarda o plano do assistente até a confirmação. `pontos_destino` guarda a seleção do questionário e não entra no catálogo de lugares. Atividades pertencem ao roteiro e também se ligam a lugares. O diagrama de geolocalização repete essa ponte de propósito, sem criar outra entidade.

## Por que viagem e versão são coisas diferentes

O frontend chama de roteiro tanto o cartão da lista quanto o planejamento. A proposta pede o itinerário organizado por dia. O assistente altera esse itinerário. A validação pode bloquear uma tentativa sem apagar a última versão boa.

Alternativas:

| Alternativa | Efeito |
| --- | --- |
| Uma linha só, substituída a cada geração | A lista fica simples. O histórico do assistente perde a versão que o usuário estava vendo |
| JSON único na viagem, como no backend .NET anterior | Cabe qualquer formato e esconde dias, ordem e lugar das restrições do banco |
| Viagem estável e versões filhas | O pedido permanece. Cada geração ou ajuste cria uma versão. Só uma versão aprovada fica corrente |

A terceira alternativa é a adotada. A viagem guarda o que a pessoa pediu. A versão guarda o que foi proposto e o status de publicação. Dias e atividades nascem na versão, não direto na viagem, para um ajuste não reescrever o passado.

Enquanto a geração não publica, a viagem existe sem versão corrente. A lista “meus roteiros” mostra viagens com versão corrente. Isso ainda precisa de confirmação de produto, porque a interface atual não tem estado de “gerando”.

## Dias, ordem e datas

Cada versão tem dias numerados a partir de 1. Cada dia tem atividades numeradas a partir de 1. A ordem de execução é essa posição, não a ordem física das linhas.

A data do dia é gravada na versão. Ela é a data de início planejada daquela versão somada ao número do dia. Guardar a data na linha do dia evita recalcular o passado se a pessoa mudar a data da viagem depois. A coerência entre `data_inicio`, `numero_do_dia` e `data_dia` é regra de aplicação, descrita em [business-rules.md](business-rules.md).

O horário da atividade é hora local, tipo `time`, sem fuso. Um `timestamptz` misturaria o fuso do servidor com o relógio do destino. O nome da cidade fica na atividade mesmo antes de existir Place ID.

## Lugares

O lugar reconhecido no Google é um catálogo. Duas viagens podem apontar para o mesmo código. A atividade continua existindo se o reconhecimento falhar: `id_lugar` é opcional e `nome_da_parada` é obrigatório.

Não há tabela de horário semanal. O Google pode não ter o horário, o dado envelhece e o SKU é mais caro. A atividade guarda só o resultado da checagem usada naquela versão: não verificada, desconhecida, dentro do horário ou fora do horário.

Coordenadas usam `numeric`. PostGIS não entra. A distância que o produto precisa vem da Routes API, não de uma consulta espacial no banco. Não há requisito de “lugares num raio”. A extensão aumentaria operação sem uma pergunta geográfica confirmada.

A polilinha da rota também não entra. A página do roteiro não desenha mapa, e o prazo de cache do Google continua em aberto.

## Preferências

Estilo e acomodação são listas fechadas na interface. Viram códigos em português, sem acento no identificador. O rótulo com acento continua só na tela.

Interesses e cidades evitadas são texto livre, separados por vírgula na dica da tela. Quebrar isso em tabelas filhas inventaria tokens. O texto digitado permanece em uma coluna.

As preferências do perfil não são copiadas para dentro de cada viagem. A geração futura lê o perfil corrente. A questão 20 de `docs/ai/12` continua aberta: o banco não infere preferência a partir de viagens antigas.

O orçamento do pedido é uma faixa por pessoa. Quando a pessoa escolhe um valor próprio, esse valor fica em `orcamento_por_pessoa` e não substitui a faixa por um total da viagem. Não há coluna de preço de voo ou hotel.

## Assistente e geração

Há uma conversa por viagem, criada quando o assistente é aberto. As mensagens são o que a pessoa vê. Sugestões da interface não são tabelas.

O pedido de geração registra a tentativa: formulário inicial ou ajuste do assistente, status e, se houver, a versão produzida. Cada chamada ao modelo é uma execução filha, com provedor e modelo em texto. Nada impede outro provedor no futuro, e nada grava o nome de uma biblioteca de orquestração.

Achados de validação pertencem à versão. Podem apontar a atividade e a execução, e sobrevivem sem elas se a execução for só técnica.

Não há tabela de checkpoint do LangGraph nem coluna de prompt.

## O que ficou de fora de propósito

- Favoritos. Não há requisito.
- Recomendação como tabela própria. A recomendação é a versão publicada.
- Voos, hospedagem e preço “a partir de”. Estão no texto da home e não estão no formulário nem na proposta de agosto.
- CPF, endereço e nascimento. Existem só no backend .NET antigo.
- PDF do roteiro. Existe no backend .NET e não nesta interface.
- Sessão persistida. Sair da conta pode ser só no cliente enquanto o token for stateless.
- Auditoria de administrador.

Esses itens estão na matriz como pendentes. Não receberam tabela “por via das dúvidas”.
