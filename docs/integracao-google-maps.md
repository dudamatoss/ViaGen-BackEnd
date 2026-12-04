# Integração inicial com o Google Maps Platform

> Revisado na Tarefa 14 (25/11/2026): as datas de cada seção abaixo são o registro de quando cada etapa foi escrita. O estado vigente — rotas, cotas e variáveis — está no [arquitetura.md](arquitetura.md#integrações-externas) e em [limites.md](limites.md). Este arquivo mantém o que não cabe lá: APIs e chaves do Google, como obter as chaves, custo e o script operacional `scripts/re_resolver_lugares.py`.

Data: **6 de novembro de 2026**. A etapa 114 preparou a chave, o cliente HTTP e o componente de mapa. A etapa 115 pesquisa lugares. A etapa 116 mede o deslocamento consecutivo. A etapa 117 propõe a ordem de um dia e não a grava. A decisão D4 continua **recomendada**. D14 continua **adiada**. As questões 12 a 17 continuam em aberto.

## APIs desta etapa

| Uso | API | Onde |
| --- | --- | --- |
| Exibir o mapa no navegador | [Maps JavaScript API](https://developers.google.com/maps/documentation/javascript/load-maps-js-api) | `ViaGen-FrontEnd`, componente `Mapa` |
| Sugerir cidades | [Places API (New), Autocomplete](https://developers.google.com/maps/documentation/places/web-service/place-autocomplete) | `POST /cidades/pesquisa` |
| Sugerir pontos turísticos | [Places API (New), Autocomplete](https://developers.google.com/maps/documentation/places/web-service/place-autocomplete) | `POST /pontos-turisticos/pesquisa` |
| Medir deslocamento | [Routes API, computeRoutes](https://developers.google.com/maps/documentation/routes/compute_routes) | `POST .../trajetos/calculo` |
| Comparar a ordem de um dia | [Routes API, computeRouteMatrix](https://developers.google.com/maps/documentation/routes/compute_route_matrix) | Só a consulta `propor_ordem` do assistente (o `POST .../otimizacao` foi removido na Etapa 3 da Tarefa 12) |

Geocoding continua fora. A chave do servidor precisa da Places API (New) e da Routes API. A chave do navegador continua só com a Maps JavaScript API.

## Variáveis

| Variável | Processo | Finalidade |
| --- | --- | --- |
| `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY` | Next.js, visível no navegador | Carregar a Maps JavaScript API |
| `GOOGLE_MAPS_API_KEY` | FastAPI, só no servidor | Places API (New) chamada pelo backend |
| `GOOGLE_MAPS_TIMEOUT` | FastAPI | Prazo, em segundos, de uma consulta ao Google. Padrão 10. Aceito de 1 a 60 |

A aplicação sobe com a chave do servidor vazia. A ausência só impede criar o cliente de mapas. A chave do navegador vazia impede o componente de inserir o script.

Os exemplos estão em `.env.example` deste repositório e em `.env.example` do frontend. Os valores são ilustrativos. O `.env` real não entra no Git.

## Como obter as chaves

1. Abra o Google Cloud Console e escolha o projeto do ViaGen.
2. Ative o faturamento exigido pelo Google Maps Platform.
3. Crie duas chaves.
4. Na chave do navegador, ative somente a Maps JavaScript API e restrinja por referenciador HTTP dos endereços locais e do domínio futuro.
5. Na chave do servidor, restrinja por endereço IP do backend e habilite a Places API (New) e a Routes API. Deixe Geocoding desligada.
6. Copie `.env.example` para `.env` em cada repositório e substitua os valores ilustrativos. Não grave a chave em código, documento ou log.

A chave `GOOGLE_MAPS_API_KEY` não é lida pelo frontend. A chave `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY` não é lida pelo backend.

## Como testar sem chamar o Google

No backend, com o ambiente virtual ativo:

```bash
python -m pytest tests/test_configuracao.py tests/test_mapas.py tests/test_pesquisa_lugar.py tests/test_pesquisa_localidade.py tests/test_pesquisa_pontos.py -q
```

No frontend:

```bash
npm test
```

As suítes usam cliente e documento falsos. Nenhuma delas chama a rede do Google.

## Pesquisa de lugares

Desde a pós-entrega da Tarefa 14 não há rota pública de pesquisa de lugares (`POST /lugares/pesquisa` e `POST /lugares/selecao` foram aposentadas: sem tela e sem consumidor). A função `pesquisar_no_google` (`app/mapas/pesquisa.py`) continua, usada pelo assistente (`para_assistente`) e pela identificação de paradas (`para_identificacao`); a finalidade é obrigatória, e a máscara completa da pesquisa do usuário foi removida, com o pedido `PedidoDePesquisa`: texto, destino, categoria, coordenadas com raio e limite de 1 a 20. A categoria é `restaurante`, `cafeteria`, `bar`, `balada`, `museu`, `parque`, `compras`, `hospedagem`, `ponto_turistico`, `atracao`, `atividade` ou `outros` e **não** vai ao Google como `includedType`: o `textQuery` leva o rótulo da categoria com a cidade e o **servidor filtra** o resultado pela família de tipos da categoria (`primaryType`/`types`, que já estão na máscara), só quando a busca é por categoria e não pelo nome de um lugar. Motivo (prova real da Tarefa 10, B4.4): o `includedType` do Text Search só aceita tipos da Tabela A e compara com o tipo **principal**; o Museu Nacional do Azulejo tem `museum` em `types`, mas o principal é `art_museum` (Tabela B), e `includedType=museum` devolvia zero resultado. Famílias aceitas: `museu` (`museum`, `art_museum`, `history_museum`, `*_museum`), `bar` (`bar`, `pub`, `wine_bar`, `cocktail_bar`, `irish_pub`…), `balada` (`night_club`, `dance_hall`, `karaoke`…), `restaurante` (`restaurant`, `*_restaurant`…), `cafeteria`, `parque`, `compras`, `hospedagem`. `ponto_turistico`, `atracao`, `atividade` e `outros` não filtram por tipo. Hospedagem só aparece quando a categoria é `hospedagem`. Busca por nome (texto com nome próprio, como "Museu do Azulejo") não é filtrada. Resultado sem nenhum tipo informado não é descartado. Se o filtro esvaziar tudo, a resposta é lista vazia (o assistente diz que não encontrou). A chamada é `places:searchText`, com `languageCode` `pt-BR`. A máscara pede identificador, nome, endereço, componentes do endereço, coordenada, tipo principal, avaliação, quantidade de avaliações, faixa de preço, horário regular, telefone, site e referência de até cinco fotografias. O arquivo da foto não é baixado. Lista vazia responde `200` com `[]`.

A pesquisa não grava. Avaliação, horário, telefone, site, foto e categoria não cabem em `lugares`. Eles voltam só na resposta.

O catálogo `lugares` só é gravado pela identificação de parada (Place Details lê nome, endereço, componentes e coordenada; grava `tipo_busca` `busca_de_texto_no_google`). Quando o componente de país traz a sigla ISO, o nome gravado é o do catálogo em português: `BR` vira `Brasil`. A antiga seleção manual (`POST /lugares/selecao`) foi aposentada.

Não há cache. A questão 17 continua sem prazo aprovado, então a linha já gravada não é atualizada nesta etapa.

## Países e cidades

Data: **12 de novembro de 2026**. D4 continua **recomendada**. As questões 12 a 17 continuam em aberto. Esta leitura não aprova D4 e não cria cache de conteúdo do Google.

`POST /paises/pesquisa` exige token. O corpo é `{"termo": "ita"}`. A fonte é local: os 249 códigos ISO 3166-1 alpha-2 oficialmente atribuídos, com o nome em português do Unicode CLDR, locale `pt`. A cópia está em `app/localidades/catalogo_de_paises.py`, datada de 12 de novembro de 2026. Não há tabela e não há chamada ao Google. A comparação ignora maiúsculas e acentos. Nome que começa pelo termo vem antes do nome que apenas o contém. O máximo é 10. Sigla repetida não entra. Termo vazio responde `422`. Lista vazia responde `200` com `[]`.

Cada país devolve `nome` e `sigla`. A sigla é o alpha-2, como `IT`.

`POST /cidades/pesquisa` exige token. O corpo é `{"termo": "Rom", "sigla_do_pais": "IT"}`. A sigla precisa existir na mesma lista; minúsculas são aceitas e seguem maiúsculas no contrato. Sigla desconhecida ou termo vazio responde `422` e não chama o Google.

A chamada é `places:autocomplete`, no cliente `httpx` já usado por `app/mapas/`. O corpo pede `includedPrimaryTypes` `["(cities)"]`, `includedRegionCodes` com o alpha-2 em minúsculas, `languageCode` `pt-BR` e `input` só com o termo. O nome do país não é acrescentado ao texto. A máscara pede o Place ID, o texto completo e o nome principal. O Google devolve no máximo cinco previsões de lugar. Não há `sessionToken` nem cache: a questão 17 continua sem prazo.

Cada cidade devolve `nome`, `id_google` e `texto`. `id_google` é o `placeId`. `texto` é a descrição completa, quando o Google a envia. Previsão sem nome ou sem identificador fica de fora. Identificador repetido fica de fora. Lista vazia responde `200` com `[]`.

Chave ausente responde `503` `mapas_nao_configurado`. Prazo esgotado responde `504` `mapas_prazo`. Indisponibilidade responde `503` `mapas_indisponivel`. Resposta inesperada responde `502` `mapas_resposta`. A chave não entra na resposta nem no log. A busca e a gravação de estabelecimentos ficam na identificação de paradas (as rotas `POST /lugares/pesquisa` e `POST /lugares/selecao` foram aposentadas). A Geocoding API continua fora.

## Pontos turísticos

Data: **14 de novembro de 2026**. D4 continua **recomendada**. As questões 12 a 17 continuam em aberto. Esta leitura não aprova D4, não cria cache e não grava `lugares`.

A pesquisa por texto (`pesquisar_no_google`) continua em `places:searchText`. Essa busca devolve o lugar já encontrado, com endereço, avaliação e foto, e não é o autocomplete de quem ainda está digitando. `POST /pontos-turisticos/pesquisa` é a sugestão, e só corre depois que o país e a cidade já foram escolhidos.

O corpo é `{"termo": "Pão", "sigla_do_pais": "BR", "cidade": "Rio de Janeiro", "id_google_cidade": "ChIJrio"}`. `termo` é o que a pessoa está digitando. `sigla_do_pais` é o alpha-2 do país selecionado; minúsculas são aceitas e seguem maiúsculas no contrato. `cidade` é o nome escolhido em `POST /cidades/pesquisa`. `id_google_cidade` é o `id_google` dessa mesma sugestão. Os quatro são obrigatórios. Sigla desconhecida, cidade vazia, Place ID com barra ou espaço, termo vazio, de um caractere, só com pontuação, ou acima de 120 caracteres respondem `422` e não chamam o Google. Campo vazio não devolve uma lista genérica.

Há duas leituras no mesmo cliente `httpx`, e só quando o termo passou na validação. A primeira é Place Details do `id_google_cidade`, com máscara `viewport`. Cidade desconhecida responde `404` e a segunda leitura não acontece. Viewport ausente ou incompleto responde `502` e a segunda leitura também não acontece. A segunda é `places:autocomplete`. O `input` é só o termo: o nome da cidade e o do país não entram nele. `includedRegionCodes` recebe o alpha-2 em minúsculas. `locationRestriction` recebe o retângulo do viewport, então um ponto de São Paulo ou do Paraná fica fora da área do Rio de Janeiro. `languageCode` é `pt-BR`. `includedPrimaryTypes` leva cinco tipos: `tourist_attraction`, `museum`, `park`, `historical_landmark` e `point_of_interest`. A API aceita no máximo cinco e exclui o lugar cujo tipo primário não esteja na lista. Por isso a consulta não usa só `tourist_attraction`: museu, parque, marco histórico e local de interesse sem categoria mais específica continuam elegíveis. Igreja, praia, zoológico, monumento, praça e parque nacional ficam de fora quando o tipo primário é outro, porque a sexta entrada seria recusada. A máscara pede o Place ID, o texto completo, o nome principal e a linha de localização. O Google devolve no máximo cinco previsões. A resposta também corta na quinta. Se nada nessa cidade corresponder ao termo, a lista vem vazia. Não há `sessionToken`, `includeQueryPredictions`, `locationBias` nem cache. A frequência das consultas fica no frontend, com debounce; cada `POST` é independente e não espera Enter.

Cada sugestão devolve `nome`, `id_google`, `texto`, `local`, `cidade` e `pais`. `nome` e `id_google` vêm sempre. `id_google` é o `placeId` e não é o UUID de `lugares.id`. `texto` é a descrição completa. `local` é a linha sem o nome do ponto. `cidade` só entra quando essa linha tem exatamente dois trechos e o último é um país do catálogo local, em português e sem distinguir acento. `pais` entra nesse caso e também quando a linha tem mais trechos e o último trecho é um país conhecido. Trecho que não está no catálogo, como `EUA` ou `Lazio`, deixa `pais` nulo. Previsão sem nome ou sem identificador fica de fora. Identificador repetido fica de fora. Previsão de consulta, sem lugar, fica de fora. Lista vazia responde `200` com `[]`.

A rota não grava. Escolher uma sugestão não grava nada e não cria linha em `lugares`. Os mesmos códigos de falha de `POST /cidades/pesquisa` valem aqui.

## Deslocamento

O cálculo usa `computeRoutes`, uma chamada por operação, com a ordem já gravada. Esse cálculo não usa `computeRouteMatrix` e não pede `optimizeWaypointOrder`. A máscara pede distância e duração da rota e de cada trecho, e `routes.legs.polyline.encodedPolyline`: a polilinha codificada (precisão 5) de cada perna, devolvida em `trechos[i].polilinha` no cálculo do dia e do trecho (nulo se o Google não devolver a da perna; nunca se reaproveita a da rota inteira em várias pernas). Ela volta na resposta e não é gravada: `trajetos` não tem coluna para o desenho. A consulta da IA (`app/ia/consulta.py`) não pede linha. Custo: a página de cobrança do Compute Routes não lista campo de polilinha entre os gatilhos de Pro ou Enterprise (só "traffic information on polylines", recurso distinto, que não é usado), então pedir a linha não muda o SKU pelo que está documentado; o que muda é o tamanho da resposta. Dias com 11 a 25 paradas intermediárias já são cobrados como Pro por conta dos waypoints, com ou sem linha.

O meio enviado à Routes API é sempre `carro` (`DRIVE`), fixado em `app/servicos/locomocao_da_viagem.py` (`TRANSPORTE_PADRAO`). O wrapper em `app/mapas` ainda sabe montar `WALK`, `BICYCLE` e `TRANSIT`, mas nenhum serviço os usa. Carro usa `TRAFFIC_UNAWARE`. Distância fica em metros e tempo em segundos, como as colunas do trajeto.

`POST .../trajetos/calculo` mede cada sequência seguida em que as duas pontas têm coordenada e, só depois da resposta válida, substitui os trajetos daquelas paradas pelos trechos confirmados. Trecho sem localização não recebe distância. A consulta do que já foi gravado continua em `GET .../trajetos/{id}` e nas rotas de saída e chegada. A viagem precisa ser da conta do token.

## Coordenadas e meio da viagem

Data: **18 de novembro de 2026** (Tarefa 9). A preferência de locomoção e a de evitar pedágio foram descontinuadas. O cálculo e a proposta de ordem usam **sempre carro**, sem ler `viagens.meio_de_locomocao` nem `viagens.evitar_pedagios` (colunas obsoletas, mantidas no banco sem uso). `transporte`, `evitar_pedagios` e `partida` enviados no pedido são aceitos e ignorados. Viagem antiga com meio nulo, `indeciso`, `moto`, `aplicativo_ou_taxi` ou qualquer outro código calcula em carro; antes respondia `422` com `calculo_recusado`. Trajeto antigo gravado em outro meio permanece como está até o próximo cálculo. A decisão de mudar de modalidade é do usuário, no Google Maps, depois de abrir a rota do dia.

Parada que já tem lugar com latitude e longitude usa esse par e não chama o Google de novo. Sem coordenada, a identificação usa o Place ID do ponto escolhido no destino, ou uma busca textual, e só grava quando o resultado fica na cidade da parada. Nome igual, nome contido no outro com ao menos quatro caracteres, ou os tokens específicos do nome menor presentes no maior, são correspondência. Desde 18 de novembro de 2026, quem decide se a atividade pede lugar é o `tipo_da_parada`: `atracao`, `restaurante` e `hospedagem` sempre são pesquisadas (mesmo com nome de refeição); `deslocamento`, `chegada` e `livre` nunca recebem lugar. Só a parada sem tipo (anterior à Tarefa 9) segue a regra antiga: atividade genérica, como almoço ou caminhada pela orla, não consulta o Google e não recebe o primeiro resultado. Além do nome, da cidade e do resultado único, o Google precisa classificar o lugar no tipo pedido (`restaurant`/`food`/`*_restaurant`, `lodging`, e uma lista de tipos de atração como `tourist_attraction`, `museum`, `park`); só `point_of_interest` ou `establishment` não bastam para atração. A busca da identificação usa a máscara reduzida (id, nome, endereço, componentes, localização, tipos): a pesquisa manual do usuário e a do assistente seguem com a máscara completa. Cota ou falha do Google na geração é registrada e avisada, não engolida.

**Endurecimento da geração paga 2 (18/11/2026).** (1) Para `atracao` e `restaurante` são recusados os resultados cujo `types` ou `primaryType` indiquem **residência, imóvel ou endereço** (`apartment_building`, `apartment_complex`, `condominium_complex`, `housing_complex`, `real_estate*`, `premise`, `subpremise`, `street_address`, `street_number`, `route`, `intersection`, `plus_code`) ou **hospedagem** (`lodging`, `*_hotel`…), mesmo que também tragam `tourist_attraction`: foi assim que "Lago Negro" virou um apartamento em condomínio a ~2 km do lago. (2) **Homônimos não se escolhem:** se mais de um Place ID da cidade tem o nome da parada, nenhum é confirmado, e a contagem é feita **antes** do filtro de tipo (senão o único "aceito" seria escolhido por eliminação). Só contam como homônimos os candidatos com **nome normalizado igual** ao da parada que sejam do tipo da parada **ou** residência/hospedagem; "Pousada/Estacionamento/Café do Lago Negro" só contêm o nome e não tornam o lago ambíguo. Sem homônimo exato, vale o único lugar que passa em tudo. Áreas administrativas não contam. (G1/G2) `premise`, `subpremise`, `route`, `street_address`, `intersection` e `plus_code` só vetam quando são o `primaryType` (rua turística e marco com `tourist_attraction` são confirmados); em `types` só vetam os tipos claramente residenciais (`apartment_*`, `condominium_complex`, `housing_complex`, `real_estate*`). O Place ID que a **pessoa escolheu** em `pontos_destino` nunca é vetado por tipo: valem só área, país e cidade. (G7) Esse desvio só vale para parada de **atração (ou sem tipo) com nome normalizado IGUAL** ao do ponto; restaurante e hospedagem nunca o recebem, ainda que o nome contenha o do ponto ("Café do Lago Negro", "Pousada Lago Negro"), e seguem a identificação normal com tipo compatível. Uma sigla ou nome abreviado ("MASP" para "MASP - Museu de Arte de São Paulo") deixa de usar o atalho e passa pela busca (uma consulta a mais). (3) Auditoria: cada aceitação e recusa vai ao log (`viagen.identificacao`, INFO) com o motivo, o tipo da parada, o `primaryType` e os `types` do Google, **sem nome nem endereço**. O `primaryType` agora também vem do Place Details e de `ResultadoDePesquisa`, mas **não é gravado** em `lugares` (guardá-lo exige migration: pendência). O retângulo vem do Place ID da cidade, quando ele existe. Resultado de outra cidade, mais de um Place ID compatível ou coordenada ausente não entram no cálculo: a resposta nomeia a parada e não inventa ponto, distância nem duração. Lugar e vínculo identificados são gravados antes da Routes API, para uma nova tentativa não repetir a consulta que já deu certo. A ordem das paradas não muda nessa gravação. Depois de gravar o rascunho, a geração tenta a mesma identificação; falha de mapa não apaga a proposta. O Place ID do Google não vira o UUID interno.

## Proposta de ordem

O endpoint `POST .../dias/{id}/otimizacao` foi removido na Etapa 3 da Tarefa 12 (23/11/2026). A comparação de ordem continua só como **consulta de leitura do assistente** (`propor_ordem`): não altera `ordem_no_dia`, não grava trajeto e não grava confirmação. D14 permanece adiada e a questão 16 permanece aberta.

A chamada é uma `computeRouteMatrix`. A máscara pede `originIndex`, `destinationIndex`, `distanceMeters`, `duration` e `condition`. O meio é sempre carro, com `TRAFFIC_UNAWARE`, e aceita até 625 elementos, isto é, 25 paradas. Dia com menos de duas paradas não chama o Google. Os totais dessa resposta ficam nulos.

A busca exata vale até 8 paradas. Acima disso, a ordem sai de uma inserção seguida de 2-opt e pode ficar acima do mínimo global. O critério é o menor tempo e, no empate, a menor distância. Horário de início marcado conserva a sequência cronológica. Horários que se cruzam recusam a proposta antes da chamada. Quando o fim e o início permitem medir o vão e o deslocamento não cabe, a proposta também é recusada. Duração só existe quando a parada tem os dois relógios e o fim não precede o início. Horário de funcionamento não está em `lugares`. `horario_visita` não é uma grade. Preferência de estilo, acomodação, interesses e destinos a evitar não vira restrição de ordem. Não há parada de hospedagem para fixar a origem ou o destino.

A matriz não é armazenada. A resposta traz as duas sequências e os totais delas. O preço oficial é por elemento e muda por SKU; a tabela não foi copiada para cá. Um dia de 8 paradas pede 64 elementos numa única chamada. A referência está em [Routes API Usage and Billing](https://developers.google.com/maps/documentation/routes/usage-and-billing).

## Leitura pedida pelo assistente

No turno `POST /viagens/{id}/assistente`, o modelo pode pedir uma leitura em `consulta`. O backend executa no máximo uma por turno, fora do prompt, pelos módulos já usados na pesquisa, no deslocamento e na proposta de ordem. A fala gravada, nesse caso, é o texto verificado. Lugar, trajeto e ordem não são gravados.

A pesquisa pede até 5 resultados e, quando a parada de referência tem coordenada, um raio de 2000 metros. A medida do dia reutiliza distância e tempo já gravados no mesmo meio e só chama `computeRoutes` quando esse total não existe. A proposta de ordem chama uma matriz e não grava. Transporte público fica de fora deste turno. Falha ou resposta sem nome utilizável não vira estabelecimento confirmado. O log registra a operação e se houve chamada, sem chave e sem corpo.

## Uso do componente

O componente é de cliente e não está montado em nenhuma página. Uma tela futura passa as coordenadas:

```tsx
import { Mapa } from "@/componentes/mapas/Mapa";

<Mapa latitude={-23.55} longitude={-46.63} zoom={12} />
```

`zoom` é opcional e começa em 12. Latitude, longitude e zoom inválidos mostram erro e não carregam o script. O carregamento do SDK é único por chave enquanto a página estiver aberta.


## Pesquisa do assistente: máscara e custo (Tarefa 10, B2)

A pesquisa que o assistente faz pelas ferramentas usa uma máscara própria (`_MASCARA_DO_ASSISTENTE` em `app/mapas/pesquisa.py`): identificador, nome, endereço, componentes do endereço, coordenada, tipos, tipo principal, nome do tipo, `rating`, `userRatingCount`, `priceLevel`, `regularOpeningHours` e, desde a Tarefa 16 (aceito pelo Maestro), `websiteUri` (link oficial que o assistente indica quando não confirma um preço; **conferir na tabela oficial de SKUs do Google, antes de produção, que `websiteUri` segue na mesma faixa Enterprise**; `priceRange` não é pedido). **Não pede telefone nem foto.** A decisão da responsável (18/11) foi exibir avaliação, faixa de preço e horário de funcionamento, aceitando o custo maior.

- **Custo.** Nota, número de avaliações, faixa de preço e horário estão na faixa Enterprise do Text Search (Places API New). O nível cobrado é o do campo mais caro pedido: a busca do assistente deixa de ser da faixa de identificação (Pro). Telefone e site, que a antiga máscara completa da pesquisa do usuário (removida junto com a rota) também pedia, estão no mesmo nível, então o ganho da máscara própria é menos dado trafegado, não outra faixa. Os valores em dólar dependem da tabela oficial do Google na data da cobrança e **não são calculados aqui**; confirmar antes de estimar um orçamento.
- **Limites de uso.** Até 2 pesquisas por turno do assistente; a cota diária de turnos (`VIAGEN_LIMITE_ASSISTENTE_TURNOS_DIA`) continua valendo. A identificação de parada segue com a máscara mínima.
- **O que é exibido.** Só o que a API devolveu; campo ausente não aparece. Faixa de preço desconhecida não é exibida.

## Resolução de lugares das paradas (Tarefa 13, E1)

Data: **24 de novembro de 2026**. A identificação de paradas (`IdentificacaoDeParada`) deixou de fazer uma única busca `"{nome} em {cidade}, {país}"` e passou a seguir tentativas progressivas, com contexto geográfico. Sem migration e **sem mudança de contrato com o Frontend** (nenhum campo novo na API; `nome_local` é interno entre o backend e a OpenAI).

- **Contexto da cidade** (`app/mapas/pontos.py::retangulo_da_cidade`): a mesma leitura do Place ID da cidade passou a pedir `viewport,location,addressComponents` (campos Essentials, mesma faixa) e guarda centro, estado e país por até 6 h no processo. Falha dessa leitura vale para a associação inteira (antes cada parada repetia a chamada).
- **Tentativas** (`app/mapas/resolucao.py`, máximo de 4 consultas por parada, com um fundo de 2 extras por parada que exige lugar): 1) nome + cidade + estado + país, `languageCode` pt-BR, `regionCode` do país do destino e `locationBias` circular de 30 km no centro da cidade; 2) variante limpa (sem prefixo de atividade como "Almoço"/"Flutuação no", sem sufixo "e entorno"); 3) `nome_local` da IA (ou o nome original) no idioma do país; 4) autocomplete com viés e detalhe do melhor candidato. Nenhuma tentativa roda depois de resultado ambíguo (dois lugares com o mesmo nome).
- **Aceite** (`app/mapas/identificacao.py`): o nome do Google vale se bater pela regra antiga OU por similaridade >= 0,8 entre idiomas/grafias (`app/mapas/texto.py`: palavras sem artigos, equivalências Coliseu/Colosseo/Colosseum, Fontana/Fountain, tolerância a erro de digitação). Uma passada final mais branda (0,7) só aceita candidato único, de tipo conhecido e dentro da cidade ou do raio. Homônimo exato na cidade continua sendo ambíguo e nenhum é escolhido. Os vetos de residência/endereço/área e o tipo do Google continuam valendo.
- **Fora do município (M4):** atração com tipo natural/turístico (`app/mapas/tipos.py::NATURAIS_E_TURISTICOS`) é aceita fora do viewport urbano até 60 km do centro da cidade; o `cidade` gravado em `lugares` é o município real do Google (ex.: Rio da Prata, "Jardim"). Restaurante e hospedagem seguem presos à cidade. O ponto que a pessoa escolheu em `pontos_destino` vale dentro do raio sem exigir tipo.
- **Cota (U2):** o viewport da cidade e o autocomplete da resolução rodam em `consulta_interna()` (`app/mapas/uso.py`) e **não gastam** o limite diário de chamadas da pessoa. As buscas de texto da identificação **continuam contando** (cada uma é uma busca paga).
- **Bares/baladas (M1):** o prompt orienta tipo `restaurante` para bar, pub e balada; no backend, parada `livre` com nome de bar/balada vira `restaurante` na criação (`app/mapas/resolucao.py::tipo_corrigido`). Sem novo tipo no contrato.
- **2ª rodada da IA (M3, opção A):** `app/servicos/alternativas_reais.py` busca, uma vez por (cidade, tipo), nomes reais confirmados pelo Google e os entrega à IA como `candidatos_reais` da vaga.
- **Viagens existentes:** `scripts/re_resolver_lugares.py` preenche só paradas com `id_lugar` nulo, só na proposta atual de cada viagem. É idempotente e não apaga nada. Três modos, exatamente como o parser os exige (rode da raiz do repositório, com `PYTHONPATH=.`):

| Modo | Efeito | Flags obrigatórias |
| --- | --- | --- |
| `--simular` | Só lê o banco e estima o custo. **Não** chama o Google e **não** grava. Com `--propostas arq.json` mostra também parada → lugar proposto | nenhuma |
| `--propor` | **Chama o Google (custo)** e escreve as propostas em `--propostas arq.json`; a transação é desfeita, não grava no banco | `--propostas ARQ`, `--confirmo-custo`, `--teto-de-paradas N` (recusa se houver mais paradas) e `--teto-de-custo USD` (> 0; o script para antes da chamada que o ultrapassaria) |
| `--executar` | Grava **somente** o que está no arquivo de propostas, sem chamar o Google (custo zero). Pula parada que deixou de estar pendente | `--propostas ARQ` e `--confirmo-gravacao` |

Opcionais: `--banco NOME` (padrão: o do `.env`; ex.: `viagen_auditoria`) e `--viagem UUID`. Sem as flags obrigatórias o script termina com erro antes de qualquer chamada.

```bash
PYTHONPATH=. .venv/bin/python scripts/re_resolver_lugares.py --simular --banco viagen_auditoria
PYTHONPATH=. .venv/bin/python scripts/re_resolver_lugares.py --propor --propostas p.json --confirmo-custo --teto-de-paradas 20 --teto-de-custo 1.00
PYTHONPATH=. .venv/bin/python scripts/re_resolver_lugares.py --executar --propostas p.json --confirmo-gravacao
```

Contra o banco `viagen` (desenvolvimento), `--propor` e `--executar` só com aprovação da responsável.
- **Normalização e tipos:** fonte única em `app/mapas/texto.py` (acento, `menciona_cidade`, similaridade) e `app/mapas/tipos.py` (hospedagem). Continuam duas tabelas de tipos por categoria (`pesquisa._FAMILIAS` para a pesquisa e `identificacao._TIPOS_DE_*` para a identificação): unificá-las muda o que a pesquisa filtra e fica para outra etapa.


## Identificação de lugares da geração: paralelo, repetição, cache, orçamento e medição (T18, BE-A1)

- **Paralelo.** `IdentificacaoDeParada._pre_buscar` faz a espera de rede das paradas pendentes em paralelo (`VIAGEN_GOOGLE_CONCORRENCIA`, padrão 5), na ordem: contexto de cada cidade, depois buscas/detalhes sem repetir a mesma consulta. A **primeira consulta sai sozinha** (sonda): se a cota acabou, a chave foi recusada ou o Google caiu, o lote não sai em rajada. A sessão do banco **não é usada** durante a espera (a transação é fechada antes e o planejamento do que consultar termina antes da primeira consulta). Depois, cada parada é resolvida **em sequência, na ordem original**, só com o banco e com as respostas já guardadas: o resultado é o mesmo da execução sequencial (concorrência 1). Falha de uma consulta paralela é guardada e repetida na fase em sequência, onde é contada e classificada como sempre.
- **`nao_consultada` × `recusada`.** `ResultadoDaAssociacao` traz `nao_consultadas` (cota, timeout, 5xx, prazo: vale tentar de novo), `recusadas` (o Google respondeu e não confirmou) e `motivos` por parada (`nao_encontrado`, `ambiguo`, `fora_da_cidade`, `google_indisponivel`, `cota`, `tempo`). `nao_confirmadas` continua sendo a soma.
- **Repetição.** `mapas/cliente.py::enviar`: até 2 repetições, backoff exponencial com jitter (0,4 s base, teto 3 s, respeita `Retry-After`), só para timeout, falha de conexão, 5xx e 429 **do Google**. Nunca para 4xx, credencial recusada, cota do ViaGen (`CotaDoGoogleExcedida`), resposta inválida ou recusa de negócio. Vale para busca de texto da **identificação**, autocomplete, detalhe e viewport; a pesquisa do assistente e as rotas (Routes) não repetem. Cada repetição é uma requisição real: passa pelo gancho de cota/orçamento e é contada.
- **Cache.** `mapas/cache.py`, **só em memória do processo**, validade padrão 6 h (`VIAGEN_GOOGLE_CACHE_SEGUNDOS`): resolução de lugar **já aceita** (nome, nome local, cidade, país, tipo e viewport da cidade) e detalhe por Place ID; o viewport da cidade já guardado (`pontos.py`) agora também evita a consulta. O resultado em cache passa de novo pela mesma validação. Recusa nunca é guardada. Nada novo é gravado em disco ou banco; o que já se persiste (`lugares`) segue a regra de antes. **Antes de produção, conferir os termos do Google Maps Platform sobre armazenamento temporário de conteúdo do Places** (Place ID pode ser guardado; latitude/longitude e demais campos têm prazo): se necessário, reduza a validade ou desligue (`0`).
- **Orçamento da geração.** Durante `POST /geracoes/roteiro`, depois de validado o candidato, o tráfego cobrado ao Google gasta `VIAGEN_ORCAMENTO_GOOGLE_POR_PARADA × paradas que exigem lugar + 20` (`mapas/uso.py::OrcamentoDaGeracao`) e o teto diário `google_geracao`, **não** a cota de 100/dia da pessoa. Esgotado, levanta `CotaDoGoogleExcedida` (a geração já trata: aviso de limite e paradas não consultadas). `geracoes_dia` não muda. Consultas internas (viewport, autocomplete) continuam sem gastar cota, mas são contadas na medição.
- **Máscara com horário (R2).** Só a identificação feita pela geração (`com_horario=True`: associação e rodada de recuperação) pede também `places.regularOpeningHours` (`_MASCARA_DA_GERACAO`): a busca passa da faixa **Pro** para **Enterprise**. Confirmação, cálculo de deslocamento e demais identificações seguem com a máscara mínima. Valores em dólar: tabela oficial do Google na data da cobrança; não são calculados aqui.
- **Medição.** `mapas/medicao.py`: por geração, requisições por tipo (`places_texto`, `places_detalhe`, `places_autocomplete`, `places_regiao`, `routes`, mais as `internas`), repetições, reaproveitadas do cache, chamadas de IA e segundos por fase (`ia`, `associacao`, `recuperacao`, `total`). Saem em duas linhas de log (`geracao medicao …`, `geracao associacao …`), só números e códigos. Não faz parte do contrato HTTP desta etapa.
