# Segurança e privacidade

A proposta de agosto cita segurança e LGPD. O frontend já pede exclusão irreversível da conta e dos roteiros. A base de IA recomenda não guardar prompt integral. Este modelo aplica isso na forma das tabelas. Não implementa controle de acesso.

## O que é privado

Pertence a um usuário, pela cadeia que começa em `viagens.id_do_usuario` ou direto em `usuarios`:

- perfil, telefone, foto, preferências e observações
- viagens, versões, dias e atividades
- conversa e mensagens
- pedidos, execuções e achados

`lugares` é catálogo de lugar público já reconhecido. Não recebe observação do viajante. O nome pedido na atividade fica na atividade, que é privada, e não de volta no catálogo.

## Acesso

Toda leitura e escrita de viagem, mensagem e execução parte do usuário autenticado e desce pela FK. Não há papel de administrador neste modelo. Não há política de row level security desenhada. RLS pode reforçar o filtro depois. A obrigação inicial é do backend, porque a sessão ainda nem tem tabela.

O identificador `uuid` reduz enumeração sequencial. Ele não substitui a autorização.

## Segredos e minimização

| Dado | Tratamento |
| --- | --- |
| Senha | Somente `senha_protegida`, que é o hash. Confirmação e senha atual não são colunas |
| Prompt e resposta bruta do modelo | Não há coluna |
| Mensagem do assistente | Texto que a interface mostra. É dado do usuário e sai na exclusão da conta |
| `codigo_erro` | Código estável, sem observação livre |
| `mensagem` | Frase segura para a interface, sem corpo do fornecedor |
| Tokens e custo | Números da execução. Não identificam o conteúdo |
| Chaves de API | Fora do banco |
| Foto | `caminho_da_foto` aponta para armazenamento de arquivo. A imagem em si não é coluna |

E-mail é identificador de login e dado pessoal. O índice único usa `lower(email)`.

## Retenção e exclusão

Apagar a conta é físico e em cascata, como a interface descreve. Apagar o roteiro remove a conversa daquele roteiro.

Execuções de custo caem junto com o pedido. A questão 21 de `docs/ai/12` pergunta se o custo deveria sobreviver anonimizado. Enquanto isso não for decidido, o modelo não deixa órfão com texto de mensagem. Também não cria agregado anônimo.

Lugares permanecem porque outros viajantes podem referenciá-los e porque não contêm dado da conta. Se um lugar tiver sido resolvido só para uma pessoa e o termo do Google exigir prazo curto, o prazo ainda não está documentado. A coluna `data_consulta` permite uma limpeza futura. A limpeza não faz parte desta etapa.

Não há soft delete, trilha de administrador nem cópia de backup desenhada aqui. Backup é operação de infraestrutura, não entidade.

## Terceiros

Nome de lugar, cidade e país saem para o Google na validação. O pedido de roteiro sai para o provedor de modelo, sem e-mail e sem telefone, conforme a recomendação D7. O banco não registra esse envio além dos metadados da execução.

`store: false` é configuração da chamada, não coluna. A API de conversas da OpenAI não é o histórico. O histórico é `mensagens`.
