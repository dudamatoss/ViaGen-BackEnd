# Contexto do repositório

Data da inspeção: 19 de outubro de 2026.

Atualização de 4 de novembro de 2026: o backend descrito na seção seguinte já existe. A inspeção de 19 de outubro permanece como registro daquela data. O plano de integração está em [13-arquitetura-de-integracao.md](13-arquitetura-de-integracao.md). Na mesma data, o cliente de verificação da OpenAI passou a existir em `app/ia/`. A etapa 109 acrescentou `app/ia/prompts/`. A etapa 110 grava um rascunho em `POST /viagens/{id_da_viagem}/geracoes/roteiro`. A etapa 111 responde em `POST /viagens/{id_da_viagem}/assistente`. A etapa 112, na mesma rota, devolve um plano de alteração e não o executa. A etapa 113 não abriu endpoint de execução: as 16 tabelas não guardam a confirmação de uso único. A etapa 114 preparou `app/mapas/` e o componente de mapa no frontend. A etapa 115 pesquisa lugares e grava só o lugar escolhido. A etapa 116 calcula o deslocamento na ordem atual das paradas. A etapa 117 propõe uma nova ordem dentro de um dia e não grava parada nem trajeto. A etapa 118 consulta lugares, deslocamento ou essa proposta a partir do assistente e não grava o resultado. A publicação do roteiro continua fora.

## Backend

O repositório `ViaGen-BackEnd` foi inspecionado localmente.

- A branch local é `main`.
- Não há commits.
- Não há código de aplicação, `README`, `AGENTS.md` anterior, `docs/` anterior, manifesto Python, Dockerfile nem configuração de banco.
- O remote configurado é `https://github.com/dudamatoss/ViaGen-BackEnd.git`.
- `git fetch` falhou com `could not read Username for 'https://github.com'`. O conteúdo remoto, se existir, não foi lido.
- O status local indica `origin/main [gone]`. Isso não foi confirmado no GitHub porque a autenticação falhou.

Conclusão verificada: neste workspace não há arquitetura de backend implementada. FastAPI, PostgreSQL, Python e Google Maps aparecem aqui como tecnologias estudadas para uma arquitetura futura, não como dependências já adotadas no código.

Não havia documentação prévia de IA, Python, backend ou decisão arquitetural para preservar. Nenhum arquivo existente foi sobrescrito.

## Frontend observado, sem alteração

Para entender o produto, o repositório irmão `ViaGen-FrontEnd` foi apenas lido. Nenhum arquivo dele foi modificado.

Tecnologias declaradas em `package.json`:

- Next.js 16.3.5
- React 19.2.8
- TypeScript 5
- Tailwind CSS 4

O frontend ainda usa dados e respostas de assistente mockados. Não há cliente de API de IA.

### Contrato já visível para um roteiro

`RoteiroViagem` hoje contém: identificador, destino, país, duração em dias, quantidade de viajantes, imagem de capa e descrição. É um cartão-resumo. Não há dias, paradas, horários, deslocamentos nem identificadores de lugar.

### Pedido de planejamento já visível

O formulário coleta:

- local de partida
- um ou mais destinos em texto livre
- duração em dias
- quantidade de viajantes
- data de início
- faixa de orçamento, incluindo “ainda não defini”
- pontos turísticos desejados
- observações livres

O texto da interface diz que a ViaGen monta uma proposta e que cada roteiro depois pode ser ajustado por um assistente exclusivo.

### Assistente já visível

Cada roteiro tem um assistente em modal. As mensagens têm papel `usuario` ou `assistente` e conteúdo em texto. A resposta atual é fixa. Sugestões já definidas na interface:

- incluir mais atrações
- deixar o ritmo mais tranquilo
- reduzir o orçamento

O perfil também guarda preferências de viagem: estilo, acomodação, interesses e destinos evitados. Essas preferências ainda não alimentam um modelo.

## Consequência para a IA

O backend precisará produzir uma estrutura mais rica do que `RoteiroViagem` se o roteiro tiver dias e paradas verificáveis. Essa estrutura ainda não deve ser imposta ao frontend. A lacuna fica registrada em [12-questoes-em-aberto.md](12-questoes-em-aberto.md).

A validação precisa acontecer no backend antes de qualquer resposta ser tratada como roteiro pronto. O mock atual confirma a alteração sem verificar lugar, horário ou deslocamento.
