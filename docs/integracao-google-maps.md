# Integração inicial com o Google Maps Platform

Data: **6 de novembro de 2026**. A etapa 114 preparou a chave, o cliente HTTP e o componente de mapa. A etapa 115 pesquisa lugares. Não calcula rota e não otimiza roteiro. A decisão D4 continua **recomendada**. As questões 12 a 17 continuam em aberto.

## APIs desta etapa

| Uso | API | Onde |
| --- | --- | --- |
| Exibir o mapa no navegador | [Maps JavaScript API](https://developers.google.com/maps/documentation/javascript/load-maps-js-api) | `ViaGen-FrontEnd`, componente `Mapa` |
| Pesquisar lugares | [Places API (New), Text Search](https://developers.google.com/maps/documentation/places/web-service/text-search) | `POST /lugares/pesquisa` |
| Gravar o lugar escolhido | [Places API (New), Place Details](https://developers.google.com/maps/documentation/places/web-service/place-details) | `POST /lugares/selecao` |
| Medir deslocamento | [Routes API, computeRoutes](https://developers.google.com/maps/documentation/routes/compute_routes) | `POST .../trajetos/trecho` e `POST .../trajetos/calculo` |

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
python -m pytest tests/test_configuracao.py tests/test_mapas.py tests/test_pesquisa_lugar.py -q
```

No frontend:

```bash
npm test
```

As suítes usam cliente e documento falsos. Nenhuma delas chama a rede do Google.

## Pesquisa de lugares

`POST /lugares/pesquisa` exige token. O corpo aceita texto, destino, categoria, coordenadas com raio e limite de 1 a 20. A chamada é `places:searchText`, com `languageCode` `pt-BR`. A máscara pede identificador, nome, endereço, componentes do endereço, coordenada, tipo principal, avaliação, quantidade de avaliações, faixa de preço, horário regular, telefone, site e referência de até cinco fotografias. O arquivo da foto não é baixado. Lista vazia responde `200` com `[]`.

A pesquisa não grava. Avaliação, horário, telefone, site, foto e categoria não cabem em `lugares`. Eles voltam só na resposta. `id_google` já existe e é único: cada resultado diz se esse código já está no catálogo.

`POST /lugares/selecao` recebe somente o `id_google`. Se a linha existe, a resposta reutiliza o cadastro e não chama o Google. Se não existe, Place Details lê nome, endereço, componentes e coordenada, grava `tipo_busca` `busca_de_texto_no_google` e devolve `criado` verdadeiro. Código desconhecido no Google responde `404`.

Não há cache. A questão 17 continua sem prazo aprovado, então a linha já gravada não é atualizada nesta etapa.

## Deslocamento

O cálculo usa `computeRoutes`, uma chamada por operação, com a ordem já gravada. Não usa `computeRouteMatrix` e não pede `optimizeWaypointOrder`. A máscara do dia pede distância e duração da rota e de cada trecho. A máscara do trecho único acrescenta a polilinha codificada. Ela volta na resposta e não é gravada: `trajetos` não tem coluna para o desenho.

Os meios aceitos são `carro`, `caminhada`, `bicicleta` e `transporte_publico`. Carro usa `TRAFFIC_UNAWARE` e pode evitar pedágio. Transporte público exige o instante de partida com fuso. Distância fica em metros e tempo em segundos, como as colunas do trajeto.

`POST .../trajetos/trecho` mede duas paradas seguidas e grava ou atualiza esse trajeto. `POST .../trajetos/calculo` mede o dia inteiro e, só depois da resposta válida, substitui os trajetos daquelas paradas num único commit. A consulta do que já foi gravado continua em `GET .../trajetos/{id}` e nas rotas de saída e chegada. A viagem precisa ser da conta do token.

## Uso do componente

O componente é de cliente e não está montado em nenhuma página. Uma tela futura passa as coordenadas:

```tsx
import { Mapa } from "@/componentes/mapas/Mapa";

<Mapa latitude={-23.55} longitude={-46.63} zoom={12} />
```

`zoom` é opcional e começa em 12. Latitude, longitude e zoom inválidos mostram erro e não carregam o script. O carregamento do SDK é único por chave enquanto a página estiver aberta.
