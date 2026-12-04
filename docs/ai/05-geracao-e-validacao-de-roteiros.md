# Geração e validação de roteiros

O roteiro apresentado ao usuário é o que sobrou depois da validação. O texto do modelo é um candidato.

## Por que as duas fases existem

Structured Outputs faz o candidato obedecer ao schema. A documentação da OpenAI descreve essa garantia como adesão ao schema, não como veracidade. Um JSON válido pode conter um museu inexistente, dois compromissos no mesmo horário ou um deslocamento impossível.

O assistente mockado do frontend responde que vai considerar a alteração sem nenhuma checagem. A arquitetura alvo inverte isso: a interface só recebe um roteiro em estado `aprovado` ou `aprovado_com_ressalvas`.

## Candidato

O gerador recebe o que a viagem já tem gravado: partida, destinos na ordem, país, sigla, cidade, permanência de cada destino, pontos escolhidos, dias, viajantes, data de início, faixa de orçamento, `orcamento_por_pessoa` quando existir, atrações pedidas, observações e preferências relevantes do perfil. Não recebe e-mail, telefone nem UUID interno. Desde 15 de novembro de 2026, `orcamento_por_pessoa` entra no recorte como valor por pessoa, sem ser multiplicado pelos viajantes. O candidato continua repetindo só o código de `faixa_de_orcamento`. O Place ID da cidade e o de cada ponto vão como `place_id_da_cidade` e `place_id`. A chave `id_google` e os UUID internos continuam fora do texto. Meio de locomoção e evitar pedágio não entram no recorte desde 18/11/2026: os deslocamentos são sempre de carro.

A resposta do gerador usa `responses.parse` ou `text.format` estrito, com objeto raiz. Forma recomendada do candidato, ainda sem virar tabela:

- metadados repetidos do pedido, para a validação conferir fidelidade
- lista de dias
- em cada dia, lista ordenada de paradas
- cada parada com nome informado pelo modelo, cidade, país e janela horária local
- deslocamento declarado entre paradas consecutivas, como estimativa do modelo, nunca como fato
- avisos que o próprio modelo queira marcar, sem valor de aprovação

Campos que o modelo não sabe devem ser nulos no schema, não inventados. Identificador de lugar do Google não é saída confiável do modelo: a aplicação é quem resolve o lugar e grava o identificador.

Recusa do modelo não vira roteiro. Erro de schema também não. Os dois encerram a tentativa ou entram no reparo, conforme o teto de [política de modelos](README.md#política-de-modelos).

## Validação em camadas

As camadas rodam nesta ordem. Uma falha bloqueante impede chamar a camada seguinte que tenha custo externo.

### 1. Forma e pedido

Código determinístico, sem modelo e sem mapa:

- o schema foi aceito
- a quantidade de dias do candidato é a duração pedida
- as datas avançam a partir da data de início, sem buraco e sem repetição
- os destinos pedidos aparecem e nenhum destino extra foi introduzido sem estar nas observações
- a quantidade de viajantes permanece a do pedido
- se o orçamento é “ainda não defini”, o candidato não inventa um total como se fosse fato
- atrações escolhidas no questionário aparecem no destino e nos dias daquela cidade, ou o candidato traz um aviso com problema `ponto_nao_incluido` e o nome do ponto
- quando todos os destinos têm permanência e a soma é a duração da viagem, cada parada fica nos dias daquela cidade; soma diferente bloqueia a geração antes da chamada, com `permanencia_incoerente`
- horários de um mesmo dia não se sobrepõem
- toda parada tem cidade e país

A conferência atual compara o nome da parada com o ponto e a cidade do destino. Ela não consulta a Places API e não cria linha em `lugares`.

Falha nesta camada é bloqueante e pode ir para reparo com a lista de erros.

### 2. Lugar

Para cada parada, resolver o nome contra a Google Maps Platform.

Ordem recomendada, porque a documentação de Routes pede Place ID de preferência a endereço ou coordenada:

1. Text Search da Places API (New), restrito à cidade e ao país quando a parada já os tiver.
2. Geocoding API quando o que se tem é um endereço estático, não um estabelecimento.
3. Guardar o Place ID somente se o resultado for único o bastante e estiver na região pedida.

Resultados:

- um lugar compatível com a cidade e o país: seguir
- vários lugares plausíveis: bloqueante, pedir reparo para desambiguar
- nenhum lugar: bloqueante
- lugar em outra cidade ou país: bloqueante

A máscara de campos deve pedir só o que a etapa usa. A Places API (New) cobra por campo e rejeita pedido sem máscara. `displayName`, `formattedAddress`, `addressComponents` e o identificador bastam nesta etapa. Horário fica para a camada seguinte e sobe o SKU: `regularOpeningHours` e `currentOpeningHours` estão na faixa Enterprise da tabela de campos.

### 3. Tempo e deslocamento

Para cada dia, consultar a Routes API `computeRoutes` entre paradas consecutivas, com Place ID e o modo de transporte assumido.

Limites documentados que a geração precisa respeitar:

- até 25 waypoints intermediários por requisição
- requisições com mais de 10 waypoints intermediários são mais caras do que as de 1 a 10

Por isso a checagem é por dia, não numa rota única da viagem inteira. Um dia com muitas paradas que estoure o limite é falha de planejamento, não motivo para partir a validação em silêncio.

Comparar a duração devolvida pela Routes API com a folga entre o fim de uma parada e o início da próxima. Se o deslocamento não cabe, a falha é bloqueante.

Horário de funcionamento só entra quando a parada tem hora marcada e o campo de horário voltou preenchido. A documentação de Place Details diz que descrições de horário podem vir vazias quando o horário é desconhecido. Horário ausente vira ressalva, não bloqueio. Horário presente e visita fora da janela vira bloqueio.

`openNow` descreve o momento da consulta, não a data futura da viagem. Para uma viagem futura, a decisão usa os períodos regulares ou os horários correntes que cubram a data, não o booleano de “aberto agora”.

### 4. Ressalvas que não bloqueiam

Seguem para `aprovado_com_ressalvas`, visíveis para o usuário:

- horário de funcionamento desconhecido
- orçamento não verificado, porque esta pesquisa não encontrou uma API do Google que confirme preço de ingresso ou de hospedagem
- atração pedida que não coube, desde que o candidato diga isso
- Place ID resolvido com confiança limitada, se no futuro a regra de desambiguação permitir seguir com aviso

Preço, clima, visto, segurança do destino e disponibilidade de ingresso ficam de fora da validação automática. O roteiro não deve afirmá-los como confirmados.

## Tipo, conteúdo e segunda tentativa (18 de novembro de 2026)

O candidato ganhou, por parada, `tipo_da_parada`, `atividade_principal`, `descricao`, `destaques` e `dicas`. Na geração, tipo e atividade principal são obrigatórios (`tipo_ausente`, `atividade_ausente` bloqueiam); na alteração do assistente continuam opcionais. O texto passa por `app/ia/texto_gerado.py`: omite trecho com valor monetário, telefone, CEP, nota ou URL, apara o excesso (descrição 500, atividade 160, destaque 110 × 4, dica 150 × 3) e devolve um aviso. Os limites ficam no backend, não no JSON Schema enviado à OpenAI, para não descartar a resposta inteira por poucos caracteres. Depois de gravar, as atividades `atracao`/`restaurante`/`hospedagem` sem lugar confirmado voltam à OpenAI **uma vez** (`app/ia/prompts/substituicao.py`, até 8 vagas, `motivo = corrigir_roteiro`); a sugestão só vale se for do mesmo tipo, não repetir nome já usado e for confirmada pelo Places. Senão a atividade original fica sem lugar.

## Reparo

O reparo é uma nova geração com o candidato anterior e a lista estruturada de falhas. Não é um pedido para o modelo “tentar de novo” sem diagnóstico.

- quem escala modelo e esforço é a política de [política de modelos](README.md#política-de-modelos)
- o teto de reparos encerra o ciclo
- ao estourar o teto, o estado é `bloqueado`
- `bloqueado` não é exibido como roteiro pronto
- a aplicação pode mostrar que não foi possível montar uma proposta verificável, sem inventar as paradas que falharam

Um segundo modelo no papel de crítico não substitui mapa nem regra. Ele tem o mesmo tipo de alucinação do gerador. Por isso não entra na primeira versão.

## Estados

| Estado | Pode aparecer como roteiro |
| --- | --- |
| `rascunho` | Não. Ainda em geração ou validação |
| `aprovado` | Sim |
| `aprovado_com_ressalvas` | Sim, com as ressalvas junto do conteúdo |
| `bloqueado` | Não |

Não há estado intermediário em que o JSON do modelo seja mostrado “por enquanto”.

O rascunho gravado pela geração volta em `GeracaoDeRoteiroSaida` e, quando não há proposta vigente, entra no contexto do assistente. Ele permanece com `atual` falso. Não substitui a proposta vigente e não é exibido como roteiro aprovado.

## O que a validação não promete

- Que o lugar estará aberto na data se o Google não tiver o horário.
- Que o preço cabe na faixa escolhida. A faixa do formulário é preferência, não cotação.
- Que a ordem é a melhor possível. A Routes API documenta otimização de paradas, mas usá-la muda o roteiro e precisa ser uma decisão própria, ainda em aberto.
- Que o conteúdo do frontend atual, limitado a destino, país, dias, viajantes, imagem e descrição, consegue exibir dias e ressalvas. O contrato visual ainda não foi estendido.

## Fluxo

A seleção de modelo por regras é recomendação (D2) ainda sem código: hoje há um único modelo, `OPENAI_MODEL`. As camadas de lugar e deslocamento rodam como identificação de parada e cálculo de trajeto (`app/mapas/`), conforme [13-arquitetura-de-integracao.md](13-arquitetura-de-integracao.md).

```text
pedido
  -> regras de seleção do modelo (recomendado, não implementado)
  -> candidato em schema estrito
  -> validação de forma e fidelidade ao pedido
  -> resolução de Place ID
  -> duração de deslocamento e horário, quando houver
  -> aprovado | aprovado com ressalvas | reparo | bloqueado
```

Nenhuma seta chega ao usuário a partir do candidato bruto.

## Identificação de lugares da geração: paralela, com repetição e orçamento próprio (1º de dezembro de 2026, T18 BE-A1)

A associação de lugares depois da chamada à OpenAI passou a consultar o Google em paralelo (padrão 5 consultas simultâneas, primeira consulta sozinha como sonda), repetir até 2 vezes a falha transitória (timeout, conexão, 5xx, 429 do Google; nunca 4xx, cota ou recusa), reaproveitar resoluções já aceitas em memória (6 h) e gastar um **orçamento próprio da geração** (4 requisições por parada que exige lugar + 20) em vez da cota diária de 100 da pessoa, com teto diário próprio de 1500 para o tráfego da geração. A identificação da geração pede também `regularOpeningHours` (faixa Enterprise; decisão R2 da responsável). O resultado distingue paradas **não consultadas** (vale tentar de novo) de **recusadas** (o Google respondeu e não confirmou). O fluxo de decisão, as regras de aceite e a segunda rodada **não mudaram**; a recuperação em laço, o fim com `bloqueada`/`locais_nao_confirmados` e a garantia dos pontos obrigatórios são a etapa BE-A2. Detalhes, variáveis e cuidados com os termos do Google em `docs/integracao-google-maps.md`.

## Geração ancorada em lugares reais, obrigatórios e fim honesto (1º de dezembro de 2026, T18 BE-A2)

- **Âncoras.** Antes da chamada à OpenAI o servidor busca, por cidade do destino e categoria (atração, restaurante, hospedagem), lugares reais já validados (`app/ia/ancoras.py`) e dá a cada um uma ref (`a1…`, `r1…`, `h1…`). O prompt manda **escolher** da lista (`ref_do_lugar`); a ref só vale se a cidade e o tipo da parada conferem. Falha de busca nunca derruba a geração (a cidade segue sem âncora).
- **Obrigatórios.** Só os pontos selecionados em "Pontos turísticos" (`pontos_destino`); `atracoes`/`observacoes` em texto livre são preferência. O prompt os recebe como `pontos_obrigatorios` (`p1…`) e a parada devolve `ref_do_ponto`; o lugar é ligado direto ao `Lugar` do ponto (sem Google). Depois da IA e do saneamento o servidor **garante** cada ponto: janela livre → entra; senão uma sugestão cede a janela (informada em `ajustes`); senão `conflito sem_janela` e a geração termina bloqueada (`ponto_obrigatorio_sem_janela`). Nunca sobrepõe horário nem fica sem horário. `ponto_nao_incluido` deixou de existir na geração.
- **Recuperação.** Até 3 rodadas por geração, sem o teto de 8 vagas e sem ser desligada por falha do Google: as paradas **não consultadas** (cota, timeout, prazo) são reassociadas sem IA; as **recusadas** (o Google respondeu e não confirmou), se não obrigatórias, recebem uma chamada de IA em lote com lugares reais distintos e sem repetir o que já falhou.
- **Fim honesto.** `concluida` só com todos os locais confirmados e todos os obrigatórios incluídos; senão `bloqueada` (`locais_nao_confirmados` ou `ponto_obrigatorio_sem_janela`) com o rascunho gravado, pendências e conflitos em `avisos_roteiro` e na resposta. Não há "Local não confirmado" entregue como pronto.
- **Aeroporto.** Só `chegada`/`deslocamento` falam de aeroporto, sem nome próprio, a menos que a viagem tenha aeroporto informado; atração/restaurante/hospedagem com nome de aeroporto é retirada no saneamento.
- **Retomada.** `POST /geracoes/roteiro` com `{"retomar_pendencias": true}` retoma o rascunho bloqueado na MESMA linha de `geracoes` (código `retomando_<origem>` enquanto roda; se o processo cair, a janela devolve a tentativa a `bloqueada`), sem refazer o roteiro; 409 `nada_a_retomar` sem geração elegível; teto de 3 por rascunho em 24 h.
- **Conflito de distância.** `distancia` é emitido para ponto obrigatório a mais de `VIAGEN_DISTANCIA_EM_LINHA_RETA_KM` (80) em **linha reta** de outro local do dia com coordenada validada. Não usa Routes e nunca é tempo de viagem. `tempo` não existe: falta de tempo é `sem_janela`.
