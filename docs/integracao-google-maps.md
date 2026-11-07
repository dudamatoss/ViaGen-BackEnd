# Integração inicial com o Google Maps Platform

Data: **6 de novembro de 2026**. Esta etapa prepara a chave, o cliente HTTP e o componente de mapa. Não pesquisa lugar, não calcula rota e não otimiza roteiro. A decisão D4 continua **recomendada**. As questões 12 a 17 continuam em aberto.

## APIs desta etapa

| Uso | API | Onde |
| --- | --- | --- |
| Exibir o mapa no navegador | [Maps JavaScript API](https://developers.google.com/maps/documentation/javascript/load-maps-js-api) | `ViaGen-FrontEnd`, componente `Mapa` |
| Reservar a comunicação do servidor | nenhuma chamada nesta etapa | `app/mapas/` |

Places API (New), Geocoding e Routes ficam para etapas posteriores. Não habilite essas APIs na chave enquanto elas não forem implementadas.

## Variáveis

| Variável | Processo | Finalidade |
| --- | --- | --- |
| `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY` | Next.js, visível no navegador | Carregar a Maps JavaScript API |
| `GOOGLE_MAPS_API_KEY` | FastAPI, só no servidor | Consultas futuras feitas pelo backend |
| `GOOGLE_MAPS_TIMEOUT` | FastAPI | Prazo, em segundos, de uma consulta futura. Padrão 10. Aceito de 1 a 60 |

A aplicação sobe com a chave do servidor vazia. A ausência só impede criar o cliente de mapas. A chave do navegador vazia impede o componente de inserir o script.

Os exemplos estão em `.env.example` deste repositório e em `.env.example` do frontend. Os valores são ilustrativos. O `.env` real não entra no Git.

## Como obter as chaves

1. Abra o Google Cloud Console e escolha o projeto do ViaGen.
2. Ative o faturamento exigido pelo Google Maps Platform.
3. Crie duas chaves.
4. Na chave do navegador, ative somente a Maps JavaScript API e restrinja por referenciador HTTP dos endereços locais e do domínio futuro.
5. Na chave do servidor, restrinja por endereço IP do backend. Deixe Places, Geocoding e Routes desligadas até a etapa que for usá-las.
6. Copie `.env.example` para `.env` em cada repositório e substitua os valores ilustrativos. Não grave a chave em código, documento ou log.

A chave `GOOGLE_MAPS_API_KEY` não é lida pelo frontend. A chave `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY` não é lida pelo backend.

## Como testar sem chamar o Google

No backend, com o ambiente virtual ativo:

```bash
python -m pytest tests/test_configuracao.py tests/test_mapas.py -q
```

No frontend:

```bash
npm test
```

As suítes usam cliente e documento falsos. Nenhuma delas chama a rede do Google.

## Uso do componente

O componente é de cliente e não está montado em nenhuma página. Uma tela futura passa as coordenadas:

```tsx
import { Mapa } from "@/componentes/mapas/Mapa";

<Mapa latitude={-23.55} longitude={-46.63} zoom={12} />
```

`zoom` é opcional e começa em 12. Latitude, longitude e zoom inválidos mostram erro e não carregam o script. O carregamento do SDK é único por chave enquanto a página estiver aberta.
