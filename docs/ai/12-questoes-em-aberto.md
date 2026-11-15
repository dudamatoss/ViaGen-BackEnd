# Questões em aberto

Estas questões bloqueiam implementação, modelagem de banco e instalação de dependências. Nenhuma foi decidida nesta pesquisa. Quando uma questão é respondida depois, a resposta fica no próprio item.

## Produto e contrato com o frontend

1. O roteiro exibido deixará de ser só o cartão `RoteiroViagem` e passará a mostrar dias, paradas, deslocamentos e ressalvas? O frontend ainda não tem esse contrato.
2. Uma viagem com vários destinos gera um roteiro ou vários?
3. Qual moeda e qual abrangência tem a faixa de orçamento, hoje em reais na interface? Respondida em 14 de novembro de 2026 para o pedido de viagem: a moeda gravada continua `BRL` e o valor personalizado é por pessoa, em `orcamento_por_pessoa`. A faixa predefinida continua um código, sem valor inventado. O total da viagem não é calculado a partir desse campo. Ver DB-14 em `docs/database/architecture-decisions.md`.
4. O assistente pode alterar destino e datas, ou só o miolo de um roteiro já criado?
5. `aprovado_com_ressalvas` é aceitável para o usuário, ou qualquer ressalva impede a publicação?
6. Quando a validação bloqueia, qual mensagem a interface mostra?
7. A geração pode ser assíncrona, com o usuário saindo da tela, ou precisa terminar na mesma visita?

## Política de modelos

8. Os limiares propostos estão aceitos: 10 dias, mais de um destino, 800 caracteres, duas restrições, duas regenerações e uma escalada de Sol para Astra?
9. Luna pode gerar o roteiro visível se uma avaliação futura mostrar qualidade suficiente, ou permanece só em tarefas de apoio?
10. Há teto de custo diário em dólares ou em reais?
11. `reasoning.mode = pro` fica permanentemente fora, ou apenas até existir avaliação?

## Mapas e verdade externa

12. Qual projeto Google Cloud, quais APIs habilitadas e qual restrição de chave serão usados?
13. Qual confiança mínima aceita um Place ID ambíguo?
14. Horário desconhecido publica com ressalva ou bloqueia a parada?
15. O modo de transporte padrão é caminhada, transporte público ou carro? A Routes API exige essa escolha.
16. A ordem das paradas pode ser otimizada pela Routes API? A etapa 117, em 6 de novembro de 2026, devolve uma proposta para um único dia e não grava a ordem. A questão continua aberta: não há otimização entre dias nem uso de `optimizeWaypointOrder` como comportamento do produto.
17. Por quanto tempo um Place ID e um horário podem ser reutilizados sem nova consulta, dentro dos termos do Google? Esse prazo não foi confirmado na pesquisa.

## Privacidade e retenção

18. A conta OpenAI vai pedir Zero Data Retention ou Modified Abuse Monitoring?
19. Observações livres podem conter dado sensível. Há alguma categoria que o produto se recusa a processar?
20. Preferências de um roteiro antigo podem influenciar o próximo sem o usuário pedir?
21. Excluir a conta apaga também logs operacionais de custo, ou esses logs precisam ser agregados sem conteúdo?

## Arquitetura que ainda não deve ser codada

22. A orquestração permanece na pipeline Python, ou a retomada durável já é requisito para adotar LangGraph?
23. O trabalho de geração vive dentro da requisição FastAPI ou em fila?
24. Qual versão de Python, acima de 3.9, o backend vai fixar? Respondida em 21 de outubro de 2026: Python 3.12. Ver E1 em `10-decisoes-arquiteturais.md`.
25. Qual driver e qual forma de migração o PostgreSQL vai usar? O driver foi respondido em 21 de outubro de 2026: psycopg 3, extra `binary`. A infraestrutura do SQLAlchemy foi aceita em 24 de outubro de 2026, na decisão E3, sem escolher ferramenta de migração. A forma de migração continua em aberto. Ver E2 e E3 em `10-decisoes-arquiteturais.md`.
26. O histórico do assistente guarda toda mensagem ou um resumo a partir de algum tamanho?

## Verificações ainda não feitas

27. O remoto `https://github.com/dudamatoss/ViaGen-BackEnd.git` pode ter conteúdo que o fetch local não leu. Se tiver, esta base precisa ser reconciliada antes de qualquer outro arquivo entrar no repositório.
28. Nenhum exemplo de schema foi executado contra a API. A compatibilidade do schema final com o modo estrito precisa de um teste quando houver chave e autorização para gastar crédito.
29. Não houve medição de latência nem de custo de um roteiro real.
30. A execução de uma alteração interpretada pode ganhar uma tabela de confirmação de uso único, com o plano em colunas? Respondida em 15 de novembro de 2026: sim. A tabela é `confirmacoes`. Não há prazo de expiração; a execução recusa o plano se o roteiro mudou. Confirmar aplica na mesma requisição. Cancelar grava `cancelada` e não altera o roteiro. Falha de escrita deixa a linha `pendente`. O desenho está em [13-arquitetura-de-integracao.md](13-arquitetura-de-integracao.md) e em DB-16.
