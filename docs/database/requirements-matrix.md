# Matriz de requisitos de persistência

Status usados:

- **confirmado**: há campo, ação ou texto de proposta que descreve o dado.
- **inferido tecnicamente**: o dado não tem tela própria, mas a função confirmada não se grava de forma consistente sem ele.
- **pendente de decisão**: a fonte é insuficiente ou contraditória. Não virou tabela.

## Usuários, autenticação e perfil

| ID | Funcionalidade | Descrição | Origem | Dados | Entidades | Relacionamentos | Status | Referência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RF-U01 | Cadastro | Nome, e-mail, senha e aceite dos termos | Frontend | Nome, e-mail, hash da senha, instante do aceite | `usuarios` | Conta é a raiz dos dados do viajante | Confirmado | `ViaGen-FrontEnd/src/tipos/autenticacao.tipos.ts` |
| RF-U02 | Login | Entrada por e-mail e senha | Frontend | E-mail único e hash. A senha digitada não é coluna | `usuarios` | — | Confirmado | `DadosFormularioLogin` |
| RF-U03 | Informações pessoais | Nome, e-mail, telefone, país e foto | Frontend | Os quatro textos e a referência do arquivo de foto | `usuarios` | 1 usuário, 1 perfil | Confirmado | `InformacoesPessoaisPerfil` |
| RF-U04 | Preferências de viagem | Estilo, acomodação, interesses e cidades evitadas | Frontend | Códigos controlados e dois textos livres | `preferencias` | 1:1 com `usuarios` | Confirmado | `PreferenciasViagemPerfil`, `OPCOES_ESTILO_VIAGEM`, `OPCOES_TIPO_ACOMODACAO` |
| RF-U05 | Notificações | Três interruptores de aviso | Frontend | Três respostas sim ou não | `notificacoes` | 1:1 com `usuarios` | Confirmado | `PreferenciasNotificacaoPerfil` |
| RF-U06 | Configurações | Idioma e aparência | Frontend | `pt-BR` e claro, escuro ou sistema | `configuracoes` | 1:1 com `usuarios` | Confirmado | `ConfiguracoesContaPerfil`. A aparência também usa `localStorage` em `tema.constantes.ts` |
| RF-U07 | Senha | Troca com mínimo de 8 caracteres | Frontend | Só o hash novo | `usuarios.senha_protegida` | — | Confirmado | `TAMANHO_MINIMO_NOVA_SENHA` |
| RF-U08 | Exclusão da conta | Remove dados e roteiros, sem desfazer | Frontend e proposta LGPD | Apagar a conta e os filhos | Todas as tabelas do usuário | Cascata a partir de `usuarios` | Confirmado | `ITENS_NAVEGACAO_PERFIL`, seção excluir conta. A ação na interface ainda responde que a exclusão não está disponível |
| RF-U09 | Sessão e revogação | Sair da conta | Frontend | O botão existe. Não há regra de token persistido | Nenhuma | — | Pendente | `lidarComSaidaDaConta.ts`. JWT stateless não exige tabela |
| RF-U10 | CPF, endereço e data de nascimento | Campos do backend .NET antigo | Backend .NET irmão | Não aparecem no frontend atual | Nenhuma | — | Pendente | `Back-End/Models/Entities/Usuario.cs`. Não confirmado para este modelo |

## Viagens e planejamento

| ID | Funcionalidade | Descrição | Origem | Dados | Entidades | Relacionamentos | Status | Referência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RF-V01 | Pedido de planejamento | Partida, destinos, dias, viajantes, data, orçamento, atrações e observações | Frontend | Um pedido por envio do formulário | `viagens`, `destinos` | Viagem pertence a um usuário. Destinos são filhos ordenados | Confirmado | `DadosFormularioPlanejamentoViagem` |
| RF-V02 | Vários destinos | O campo aceita mais de um destino | Frontend | Nomes ordenados. Cada destino pode guardar país, sigla, cidade, Place ID, dias e os pontos escolhidos. O meio de locomoção fica na viagem | `destinos`, `pontos_destino`, `viagens.meio_de_locomocao` | 1 viagem para 1..N destinos. 1 destino para 0..N pontos | Confirmado | `CAMPO_DESTINOS_VIAGEM.mensagemDica` |
| RF-V03 | Cartão do roteiro | Destino, país, dias, viajantes, capa e descrição | Frontend | O cartão hoje é singular. País e permanência do destino saem em `GET .../destinos`, não em `ViagemSaida` | Projeção de `viagens` e do primeiro destino, mais `resumo_do_roteiro` e `link_da_imagem_de_capa` | — | Confirmado no cartão. A convivência com vários destinos está pendente | `RoteiroViagem`, `roteiros-viagem-mockados.ts` |
| RF-V04 | Lista, detalhe e exclusão | Abrir e apagar um roteiro | Frontend | Identificador estável e exclusão física | `viagens` | Excluir a viagem remove versões, dias, atividades, conversa e tentativas | Confirmado | `excluirRoteiroViagem.ts`, `DialogoExcluirRoteiro` |
| RF-V05 | Roteiro por dia | Organização diária do itinerário | Proposta e texto da home | Dias ligados a uma versão | `dias_roteiro` | 1 versão para 0..N dias. Versão publicada exige N igual à duração | Confirmado na proposta e na home. A página de detalhe ainda não mostra os dias | Proposta, seção 3. `inicio.constantes.ts`, etapa 2 |
| RF-V06 | Versões | Guardar a proposta atual e o histórico de alterações | Documentação de IA e assistente | Número da versão, situação e indicador de versão atual | `propostas` | 1 viagem para 0..N versões, no máximo uma atual | Inferido | `docs/ai/05-geracao-e-validacao-de-roteiros.md`, `docs/ai/07` |
| RF-V07 | Orçamento por pessoa | Faixas predefinidas por pessoa, opção personalizada e as faixas antigas já gravadas | Frontend | Código da faixa. Valor decimal só em `personalizado`. Moeda `BRL` | `viagens.faixa_de_orcamento`, `viagens.orcamento_por_pessoa`, `viagens.moeda` | — | Confirmado em DB-14, em 14 de novembro de 2026. A tela ainda não envia o valor personalizado | `OPCOES_ORCAMENTO_VIAGEM`. Questão 3 de `docs/ai/12` |
| RF-V08 | Voos, hospedagem e preço de pacote | Texto da home promete voos, hospedagem e valor estimado | Home | Não há campo no formulário nem na proposta de agosto | Nenhuma | — | Pendente | `inicio.constantes.ts` e `rodape.constantes.ts`. A proposta de agosto não detalha cotação |
| RF-V09 | Roteiros populares da home | Paris, Rio e Roma com preço estático | Frontend | Conteúdo fixo de interface | Nenhuma | — | Confirmado como conteúdo estático, sem persistência | `ROTEIROS_ESTRUTURADOS_INICIO` |

## Locais, deslocamento e rotas

| ID | Funcionalidade | Descrição | Origem | Dados | Entidades | Relacionamentos | Status | Referência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RF-G01 | Atividade em um lugar | Parada com nome, cidade, país e horário local | Documentação de IA, necessária ao roteiro diário da proposta | Atividade ordenada e lugar opcional já reconhecido | `paradas`, `lugares` | Atividade 0..1 lugar. Lugar é catálogo compartilhado | Inferido | `docs/ai/05` e `docs/ai/07` |
| RF-G02 | Identificador do Google | A aplicação grava o identificador do Google, não o modelo | Documentação de IA | `id_google`, nome, endereço, coordenadas e forma como foi encontrado | `lugares` | Vários destinos, partidas e atividades podem apontar para o mesmo lugar | Inferido | `docs/ai/05`, camada 2 |
| RF-G03 | Trajeto entre paradas | Duração e distância verificadas por dia | Documentação de IA e proposta de rotas | Um trajeto entre atividades consecutivas | `trajetos` | Cada atividade tem no máximo uma saída e uma chegada | Inferido | `docs/ai/05`, camada 3. Proposta, seção 3 |
| RF-G04 | Otimizar a ordem | A Routes API pode reordenar paradas | Documentação de IA | A ordem persistida é `ordem_no_dia`. Não há tabela de otimização | `paradas.ordem_no_dia` | — | Pendente como função automática | `docs/ai/10`, D14 |
| RF-G05 | Horário de funcionamento | Horário ausente vira aviso. Horário incompatível bloqueia | Documentação de IA | Resultado da checagem na atividade. A grade semanal do Google não é copiada | `paradas.horario_visita` | — | Inferido | `docs/ai/05`. Prazo de cache do Google continua em aberto |
| RF-G06 | Polilinha da rota | Geometria desenhável do trajeto | Não há mapa na interface | Nenhuma coluna | Nenhuma | — | Pendente | Página do roteiro só mostra capa, resumo e descrição |

## Favoritos e recomendações

| ID | Funcionalidade | Descrição | Origem | Dados | Entidades | Relacionamentos | Status | Referência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RF-R01 | Recomendação inteligente | A proposta personalizada é o próprio roteiro | Proposta | A versão publicada | `propostas` | Não há entidade paralela de recomendação | Confirmado como resultado da geração | Proposta, seção 3 |
| RF-R02 | Favoritos | Marcar lugar ou viagem | Não encontrado | Nenhum | Nenhuma | — | Pendente. Não há tela, tipo nem texto de proposta | Busca no frontend por favorito não retornou persistência |

## Assistente e inteligência artificial

| ID | Funcionalidade | Descrição | Origem | Dados | Entidades | Relacionamentos | Status | Referência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RF-A01 | Assistente do roteiro | Conversa exclusiva de cada roteiro | Frontend e proposta | Uma conversa por viagem e mensagens visíveis | `conversas`, `mensagens` | Viagem 0..1 conversa. Conversa 0..N mensagens | Confirmado | `MensagemAssistente`, `CONTEUDO_PAGINA_ROTEIROS.descricaoAssistenteRoteiro` |
| RF-A02 | Quem escreveu a mensagem | Usuário ou assistente | Frontend | `quem_escreveu` e o texto exibido | `mensagens` | Ordem por `ordem_da_mensagem` | Confirmado | `PapelMensagemAssistente` |
| RF-A03 | Sugestões prontas | Incluir atrações, ritmo calmo, reduzir orçamento | Frontend | Textos fixos da interface. Não são linhas | Nenhuma | Ao serem enviadas, viram mensagem do usuário | Confirmado como conteúdo estático | `SUGESTOES_ASSISTENTE_ROTEIRO` |
| RF-A04 | Tentativa de gerar o roteiro | Formulário inicial ou ajuste do assistente | Frontend e documentação de IA | O que disparou, estado, erro curto e versão gerada | `geracoes` | N tentativas por viagem. 0..1 versão gerada | Inferido | `docs/ai/05` e `docs/ai/06` |
| RF-A05 | Chamada ao modelo | Fornecedor, modelo, esforço, tokens, custo e duração | Documentação de IA | Metadados da chamada, sem prompt e sem resposta integral | `chamadas_ia` | 0..N chamadas por tentativa | Inferido | `docs/ai/04` e `docs/ai/08` |
| RF-A06 | Validação | Estado publicado e resultados que impedem ou avisam | Documentação de IA | Situação da versão e linhas de resultado | `propostas`, `avisos_roteiro` | Resultado pertence à versão e pode apontar atividade e chamada | Inferido | `docs/ai/05` |
| RF-A07 | Prompt completo e checkpoint de LangGraph | Memória técnica de biblioteca | Documentação de IA | Não persistir | Nenhuma | — | Rejeitado para este modelo | `docs/ai/03`, `docs/ai/08`, D9 e D15 |

## Auditoria, segurança e privacidade

| ID | Funcionalidade | Descrição | Origem | Dados | Entidades | Relacionamentos | Status | Referência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RF-S01 | Dado privado por viajante | Um usuário não lê a viagem de outro | Frontend autenticado e proposta LGPD | `viagens.id_do_usuario` como raiz de posse | `viagens` | Filhos herdam a posse pela cadeia de chaves | Confirmado | Páginas de roteiro e perfil exigem o fluxo autenticado na interface |
| RF-S02 | Minimização | Não gravar prompt, senha pura nem corpo integral do modelo | Documentação de IA | Mensagem visível, hash, códigos de erro e contagem de tokens | Várias | — | Inferido | `docs/ai/08` |
| RF-S03 | Trilha de auditoria administrativa | Quem alterou o quê, além do histórico do roteiro | Não encontrado | Nenhuma | Nenhuma | — | Pendente | Não há tela nem requisito explícito de log de administrador |
| RF-S04 | Páginas institucionais | Sobre, contato, termos e privacidade | Frontend | Sem formulário | Nenhuma | — | Confirmado como páginas estáticas | `src/app/contato/page.tsx` e rotas irmãs |
