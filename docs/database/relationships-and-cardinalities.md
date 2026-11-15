# Relacionamentos e cardinalidades

A cardinalidade abaixo é a do modelo lógico. Onde a aplicação é mais estrita do que o banco, a diferença está na última coluna.

| Origem | Destino | Cardinalidade | Opcionalidade | Observação |
| --- | --- | --- | --- | --- |
| `usuarios` | `preferencias` | 1 para 0..1 | Preferências podem não existir até a pessoa salvar a seção | PK compartilhada |
| `usuarios` | `notificacoes` | 1 para 1 | A linha nasce no cadastro | PK compartilhada |
| `usuarios` | `configuracoes` | 1 para 1 | A linha nasce no cadastro | PK compartilhada |
| `usuarios` | `viagens` | 1 para 0..N | Usuário novo não tem viagem | Posse |
| `viagens` | `lugares` pela partida | 0..N para 0..1 | A partida pode ficar só com o texto | `RESTRICT` |
| `viagens` | `destinos` | 1 para 1..N na aplicação, 0..N no banco | Banco não força o mínimo | `ordem_do_destino` ordena |
| `destinos` | `lugares` | 0..N para 0..1 | Reconhecimento posterior | `RESTRICT` |
| `destinos` | `pontos_destino` | 1 para 0..N | Destino antigo não tem seleção | `CASCADE`. Único `(id_do_destino, id_google)` e `(id_do_destino, ordem)` |
| `viagens` | `propostas` | 1 para 0..N | Zero enquanto a primeira geração não publica | No máximo uma `atual` |
| `propostas` | `dias_roteiro` | 1 para 0..N | Rascunho pode nascer vazio. Publicada exige um dia por `quantidade_de_dias` | `numero_do_dia` ordena |
| `dias_roteiro` | `paradas` | 1 para 0..N | Publicação exige ao menos uma atividade no dia | `ordem_no_dia` ordena |
| `paradas` | `lugares` | 0..N para 0..1 | O nome da parada permanece sem código do Google | `RESTRICT` |
| `paradas` | `trajetos` como saída | 1 para 0..1 | A última do dia não tem saída | `id_saida` único |
| `paradas` | `trajetos` como chegada | 1 para 0..1 | A primeira do dia não tem chegada | `id_chegada` único |
| `viagens` | `confirmacoes` | 1 para 0..N | Uma linha por plano que pode ser executado | `estado` recusa roteiro desatualizado |
| `viagens` | `conversas` | 1 para 0..1 | Nasce ao abrir o assistente | `id_da_viagem` único |
| `propostas` | `confirmacoes` | 1 para 0..N | A execução exige que a proposta continue vigente | — |
| `usuarios` | `confirmacoes` | 1 para 0..N | Outra conta não lê a linha | — |
| `geracoes` | `confirmacoes` | 0..1 para 0..N | O turno que apresentou o plano | `SET NULL` se a geração sumir |
| `conversas` | `mensagens` | 1 para 0..N | A mensagem inicial da interface pode ser a primeira linha | `ordem_da_mensagem` ordena |
| `viagens` | `geracoes` | 1 para 0..N | A tentativa precede a versão | Estado próprio |
| `geracoes` | `mensagens` | 0..N para 0..1 | Só o ajuste do assistente aponta mensagem | `SET NULL` se a mensagem sumir |
| `geracoes` | `propostas` | 0..1 para 0..1 | Tentativa bloqueada não tem versão gerada | `id_proposta_gerada` único |
| `geracoes` | `chamadas_ia` | 1 para 0..N | Zero antes da primeira chamada | `ordem_da_chamada` |
| `propostas` | `avisos_roteiro` | 1 para 0..N | Aprovado sem aviso pode ter zero resultados | — |
| `avisos_roteiro` | `paradas` | 0..N para 0..1 | Problema de forma pode não ter atividade | — |
| `avisos_roteiro` | `chamadas_ia` | 0..N para 0..1 | A checagem de mapa pode não ser uma chamada de modelo | — |

Não há relacionamento muitos-para-muitos. O lugar compartilhado é muitos-para-um a partir da atividade, do destino e da partida.

Não há ciclo obrigatório entre versão e tentativa. A tentativa aponta para a versão. A versão não aponta de volta.
