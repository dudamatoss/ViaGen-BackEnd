# Mapeamento de dados pessoais e LGPD — ViaGen

> **Natureza deste documento.** Levantamento técnico feito a partir do **código** do backend (`ViaGen-BackEnd`, branch `main`, em 2026-11-17) e, só para cookies e cabeçalhos do navegador, de leitura do FrontEnd. Não é parecer jurídico. **Não afirma conformidade com a LGPD** (Lei 13.709/2018). As bases legais abaixo estão **a avaliar**, nenhuma foi decidida. O ViaGen é um projeto acadêmico de conclusão de curso; isso **não** presume dispensa da LGPD: enquanto houver cadastro e dados de pessoas reais, a lei se aplica ao tratamento. Nada aqui inventa CNPJ, razão social, endereço ou dado comercial. Itens marcados **[a definir]** dependem de decisão da responsável ou de revisão jurídica (lista final na seção 13).
>
> Onde o código não permite afirmar algo (hospedagem, backup, log do servidor web), o texto diz "não verificado" ou "a definir" em vez de supor.

## 1. Resumo

- O backend guarda, por conta: nome completo, e-mail, telefone, país onde mora, caminho/URL de foto, hash de senha e aceite de termos; mais preferências, viagens, roteiros, conversa com o assistente e confirmações. Os textos livres (observações da viagem, atrações, interesses, conversa) **podem conter dado pessoal ou sensível** escrito pela própria pessoa, e o sistema não tem como saber.
- À **OpenAI** vai o contexto da viagem, as preferências, a conversa e os textos livres, **sem nome, e-mail, telefone, país onde mora nem foto**. A chamada usa `store=False`, o que **não** é garantia de que a OpenAI não retenha o conteúdo (ver seção 7).
- **Busca na web (Tarefa 16, desligada por padrão):** quando ligada, só o assunto e o lugar da pergunta (ex.: "preço do ingresso do Museu do Louvre, Paris") saem para a OpenAI e para os sites que o provedor consulta, numa chamada isolada, sem histórico, sem dado da conta. Detalhes em `docs/ai/14-busca-web-do-assistente.md`.
- Ao **Google** vão termos de busca (digitados ou montados a partir do roteiro), coordenadas e identificadores de lugar. O SDK do Google Maps no navegador (FrontEnd) expõe o IP da pessoa ao Google.
- **Retenção atual: indefinida.** Não há rotina de descarte, expiração de conta inativa nem política de backup no código. A exclusão de conta existe e é em cascata.
- **Acesso e portabilidade**: não há exportação consolidada dos dados. Correção: existe pelo perfil. Exclusão: existe (com senha atual).
- Não existe recuperação de senha por e-mail nem envio de e-mail: o sistema **não usa provedor de e-mail** (decisão AUD-07).

## 2. Inventário de dados pessoais por tabela e coluna

Fonte: `db/esquema.sql`, `app/modelos/*.py`, `docs/database/data-dictionary.md`. "Direto" = identifica ou contata a pessoa. "Texto livre" = conteúdo escrito por ela, sem controle de teor. "Indireto" = só identifica em combinação com outros dados da mesma conta.

| Tabela | Coluna(s) | Classe | Observação |
|---|---|---|---|
| `usuarios` | `nome_completo` | Direto | `app/modelos/usuario.py` |
| | `email` | Direto | único; é o login; usado também como chave do limitador de login (em memória) |
| | `telefone` | Direto | opcional |
| | `pais_onde_mora` | Indireto | opcional |
| | `caminho_da_foto` | Direto/indireto | só o caminho relativo ou URL `https`; **o backend não recebe nem guarda o arquivo** (`caminho_da_foto_seguro`, `app/esquemas/tipos.py`). Se a foto estiver em outro serviço, ele é outro operador **[a definir]** |
| | `senha_protegida` | Credencial | só hash Argon2 (`app/senhas.py`); legado `scrypt$` aceito na verificação |
| | `data_aceite_termos`, `versao_dos_termos` | Registro de consentimento/aceite | hora do aceite é do servidor; versão vigente `2026-11-17.1` (decisão do Maestro, ver seção 16); contas antigas `legado` ou `2026-11-17` |
| | `versao_do_token` | Técnico | revoga sessões |
| | `data_criacao`, `data_atualizacao` | Metadado | |
| `preferencias` | `estilo_de_viagem`, `tipo_de_acomodacao` | Indireto (hábitos) | valores de lista fechada |
| | `interesses`, `destinos_que_quer_evitar` | **Texto livre** | podem revelar crença, saúde, orientação ou origem (dado sensível, art. 5º II) se a pessoa os escrever; **são enviados à OpenAI** |
| `notificacoes` | `avisa_roteiro`, `avisa_viagem`, `avisa_novidades` | Preferência de contato | hoje **nada é enviado** (sem provedor de e-mail); apenas guardado |
| `configuracoes` | `idioma`, `aparencia_da_tela`, `tamanho_da_fonte` | Preferência | |
| `viagens` | `local_de_partida` | **Texto livre** + local | pode ser endereço residencial; enviado à OpenAI |
| | `atracoes`, `observacoes` | **Texto livre** | enviados à OpenAI |
| | `resumo_do_roteiro` | Texto (gerado ou livre) | enviado à OpenAI |
| | `quantidade_de_viajantes`, `data_de_inicio`, `quantidade_de_dias`, `faixa_de_orcamento`, `orcamento_por_pessoa`, `moeda`, `meio_de_locomocao` e `evitar_pedagios` (obsoletas, sem uso), `link_da_imagem_de_capa`, `id_lugar_aeroporto_chegada`, `id_lugar_aeroporto_saida`, `hora_de_chegada`, `hora_de_saida`, `antecedencia_da_saida_em_minutos` | Indireto | itinerário e datas futuras de uma pessoa identificável pela conta (informação de localização futura) |
| | `id_do_usuario` | Vínculo | `ON DELETE CASCADE` |
| `destinos`, `pontos_destino` | `nome_destino`, `cidade`, `pais`, `nome`, `texto`, `local`, `id_google*` | Indireto / **texto livre** (`pontos_destino.texto`) | |
| `propostas`, `dias_roteiro`, `paradas` | `nome_da_parada`, `cidade`, `pais`, horários, `comentario`, `titulo_do_dia` | Indireto | `comentario` é texto livre; conteúdo gerado em parte pela IA |
| `trajetos`, `trechos_da_hospedagem` | distância, tempo, `transporte`, `servico`; nos trechos, também `papel`, `tipo_do_ponto` e a ligação à hospedagem ou ao aeroporto do dia | Indireto | a hospedagem escolhida revela onde a pessoa dormirá em datas futuras; `paradas.origem_da_hospedagem` marca se foi sugerida ou informada |
| `conversas`, `mensagens` | `texto_da_mensagem`, `quem_escreveu`, `data_envio` | **Texto livre** | histórico do assistente; **até 20 mensagens e 12 000 caracteres recentes vão à OpenAI a cada turno** (`viagen_limite_historico_*`, `app/configuracao.py`) |
| `geracoes` | `origem`, `status_geracao`, `codigo_erro`, datas, vínculos | Metadado | registra quando a pessoa pediu geração; usada na cota diária (24 h) |
| `chamadas_ia` | `fornecedor`, `modelo`, `motivo`, `resultado`, `custo_dolar`, `codigo_erro`, datas, **contagens** `texto_enviado_para_ia`, `texto_reusado`, `texto_resposta` | Metadado | **não guarda o texto enviado nem a resposta**: as três colunas são contagens inteiras (`app/modelos/chamada_ia.py:89-91`; a unidade exata, tokens ou caracteres, não foi confirmada aqui). Não é conteúdo pessoal, mas é perfil de uso |
| `avisos_roteiro` | `problema`, `mensagem`, `conferencia`, `decisao` | Texto gerado | pode citar o nome de paradas |
| `confirmacoes` | `nome_da_parada`, `nome_novo`, `cidade`, `pais`, `explicacao`, `justificativa`, horários, `estado` | Indireto / texto | pedidos de alteração propostos pelo assistente e confirmados pela pessoa |
| `lugares` | `id_google`, `nome_do_lugar`, `endereco_completo`, coordenadas, `tipo_busca`, `data_consulta` | **Não é dado da pessoa** | catálogo compartilhado de lugares públicos vindo do Google; **não é apagado** com a conta (FK `RESTRICT` das viagens). Retenção desse cache pode ter restrição dos termos do Google **[a verificar]** |

### 2.1 Fora do banco

| Onde | O quê | Fonte |
|---|---|---|
| Memória do processo (limitador) | e-mail (chave de login), **IP** do cliente (IPv6 agrupado por /64), contadores de falha, cota diária por conta. **Nada vai para disco**; zera ao reiniciar. Não há registro do IP em log por este código | `app/limitador.py`, `app/ip_do_cliente.py` |
| Logs da aplicação (`logging.basicConfig`, nível INFO, saída padrão) | nomes de eventos, códigos de erro, tipo de exceção, contagens e segundos. Eventos de segurança podem incluir o **UUID da conta** (não é identificação fora do banco). Regra explícita: sem e-mail, nome, senha, token, IP, texto do usuário nem id de viagem | `app/seguranca.py`, `app/registro.py`; `grep` dos `_registro.*` em `app/` |
| **Log de acesso do servidor web (uvicorn/proxy)** | **Verificado (Lote H, rodada 2):** o uvicorn instalado (0.54.0) tem `access_log=True` por padrão, e o comando documentado (README (Execução): `uvicorn app.main:criar_aplicacao --factory --reload`) não usa `--no-access-log`. Cada requisição à API é registrada com **IP da conexão, método, caminho (com UUIDs e query string) e status**. Atrás do FrontEnd (BFF), o IP da conexão é o do próprio BFF (por padrão `127.0.0.1`), não o da pessoa; o IP real da pessoa fica nos logs do BFF/proxy/hospedagem, que **não foram verificados** **[a definir]**. Fora do banco e sem rotação definida |
| Token de acesso (JWT) | `sub` (UUID da conta), `ver`, `iat`, `exp` (30 min), `iss`, `aud`, `jti`; sem e-mail nem nome | `app/tokens.py` |
| Navegador (FrontEnd, só leitura) | cookie `viagen-sessao` (httpOnly, `sameSite=lax`, `secure` conforme ambiente, 30 min — o token); cookie `viagen-csrf` (7 dias, confirmado em `cookie-de-sessao.ts`); `localStorage` do tema; `sessionStorage` do rascunho de planejamento | `ViaGen-FrontEnd/src/funcoes/api/cookie-de-sessao.ts`, `src/funcoes/tema/*`, `rascunhoPlanejamento.ts` |

## 3. Finalidades (levantadas do funcionamento)

| Finalidade | Dados | Onde no código |
|---|---|---|
| Criar e manter a conta, autenticar | nome, e-mail, hash, token | `app/servicos/usuario.py`, `app/rotas/conta.py` |
| Registrar o aceite dos termos | `data_aceite_termos`, `versao_dos_termos` | `app/servicos/usuario.py` (`cadastrar`) |
| Planejar a viagem e guardar roteiros | viagem, destinos, propostas, paradas, trajetos | `app/rotas/planejamento/` |
| Gerar roteiro e responder ao assistente (IA) | contexto da viagem, preferências, conversa | `app/ia/orquestrador.py`, `app/ia/assistente.py` |
| Identificar lugares e calcular deslocamentos | termos de busca, coordenadas | `app/mapas/*`, `app/servicos/identificacao_de_parada.py` |
| Personalizar roteiros | preferências | `app/servicos/contexto_da_viagem.py` |
| Segurança e prevenção de abuso | IP e e-mail em memória, cotas, eventos | `app/limitador.py`, `app/seguranca.py` |
| Controle de custo | `geracoes`, `chamadas_ia.custo_dolar` | `app/servicos/cota.py` |
| Preferências de contato | `notificacoes` | guardado; **sem envio hoje** |

## 4. Bases legais — A AVALIAR (nenhuma decidida)

Não decidi base legal. Para cada finalidade, as hipóteses plausíveis do art. 7º (e art. 11 se houver dado sensível) que a responsável/jurídico devem avaliar:

| Finalidade | Hipóteses a avaliar |
|---|---|
| Conta, autenticação, planejamento, guarda de viagens | execução de contrato ou de procedimentos preliminares (art. 7º V); consentimento (art. 7º I) |
| Aceite de termos | registro de ciência/consentimento; avaliar se serve como consentimento específico para tratamentos em separado |
| Envio de textos livres à OpenAI | consentimento específico e destacado vs. execução do serviço; **risco de dado sensível** nos textos livres (art. 11) — avaliar aviso na tela e/ou orientação para não inserir dado sensível |
| Envio ao Google (busca, rota) | execução do serviço; avaliar se há dado pessoal nos termos de busca |
| Segurança, antifraude e rate limit | legítimo interesse (art. 7º IX), com teste de proporcionalidade, ou obrigação (se aplicável); **[a definir]** |
| Controle de custo/cota | legítimo interesse **[a avaliar]** |
| Notificações de novidades | consentimento (hoje nada é enviado) |
| Retenção após exclusão de conta (se houver backup) | exercício regular de direitos, obrigação legal **[a avaliar]**; ver seção 11 |

## 5. Controladora, operadores e terceiros

| Papel | Quem | Observação |
|---|---|---|
| **Controladora** | **Eduarda dos Santos Matos**, pessoa natural, autora do projeto acadêmico (decisão da responsável em 17/11/2026). Sem CNPJ nem razão social | revisão jurídica recomendada (regime do trabalho de conclusão) |
| Encarregado (DPO) / canal de titulares | **eduarda.matos@rede.ulbra.br** (canal de privacidade publicado na Política e na página Contato) | art. 41 |
| **Operador** — OpenAI | recebe contexto, preferências, conversa e textos livres para gerar roteiros e respostas | contrato/termos da OpenAI **[a verificar]**: papel (operador vs. controlador próprio para certos usos) e política de retenção |
| **Operador** — Google (Maps Platform: Places, Routes) | recebe termos de busca, coordenadas, IDs de lugar | idem |
| **Operador** — hospedagem / banco PostgreSQL | **[a definir]**: hoje é banco local de desenvolvimento; produção não definida | afeta transferência internacional, backup, retenção |
| Provedor de e-mail | **inexistente** | não há envio |
| Provedor da foto | **[a definir]** se houver URL externa | |

## 6. Transferência internacional (art. 33)

- **OpenAI**: tratamento em infraestrutura fora do Brasil (a localização exata não está no código; **[a verificar]** com os termos da OpenAI).
- **Google Maps Platform**: idem.
- **Hospedagem/banco**: depende da escolha **[a definir]**.
- A base de transferência (art. 33: cláusulas-padrão, consentimento específico, etc.) **não foi escolhida**. Avaliar com revisão jurídica.

## 7. O que vai para a OpenAI

Fontes: `app/servicos/contexto_da_viagem.py` (recorte), `app/ia/prompts/comum.py` (`dados_do_contexto`, `montar_pedido`), `app/ia/cliente.py` (`store=False`, linhas 139 e 284), `app/ia/orquestrador.py` (`_entrada`).

**Enviado** (como JSON no primeiro trecho de entrada e como mensagens de papel usuário/assistente):
- Preferências: `estilo_de_viagem`, `tipo_de_acomodacao`, **`interesses`**, **`destinos_que_quer_evitar`**.
- Viagem: **`local_de_partida`**, dias, viajantes, datas, faixa e valor de orçamento, moeda, meio de locomoção, pedágios, **`atracoes`**, **`observacoes`**, `resumo_do_roteiro`.
- Destinos, pontos escolhidos (nome, texto, local, cidade, país), lugares do catálogo (nome, endereço, coordenadas).
- Proposta vigente: dias, paradas (nome, horários, `comentario`), trechos, avisos.
- **Conversa**: até 20 mensagens / 12 000 caracteres recentes + a mensagem atual (texto livre).
- Instruções do sistema (fixas do projeto).

**Não enviado** (por construção do recorte, que não tem esses campos): nome completo, e-mail, telefone, país onde mora, foto, hash de senha, UUIDs internos (substituídos por referências), `data_aceite_termos`. `PreferenciasDoContexto` documenta "sem e-mail, telefone nem senha".

**Riscos que o código não elimina:**
1. **Textos livres** (`observacoes`, `atracoes`, `interesses`, `destinos_que_quer_evitar`, `local_de_partida`, conversa) **podem conter dados pessoais ou sensíveis**, inclusive de terceiros (acompanhantes), e o BE os envia sem filtro de conteúdo.
2. `store=False` pede à API que **não armazene** a resposta para recuperação pelo recurso de respostas. **Não é garantia de ausência de retenção pela OpenAI** (por exemplo, para abuso, segurança ou obrigações legais, conforme os termos vigentes da OpenAI **[a verificar]**). A política pública não deve apresentá-lo como garantia.
3. Não há acordo de retenção zero configurado no código.

**Guardado localmente da chamada:** só metadados e contagens (`chamadas_ia`), não o texto.

## 8. O que vai para o Google

Fontes: `app/mapas/pesquisa.py`, `cidades.py`, `pontos.py`, `deslocamento.py`, `matriz.py`, `cliente.py`.
- **Places (texto)**: `textQuery` (texto digitado pela pessoa na pesquisa de lugares, cidades e pontos, **ou** o nome/cidade de uma parada montado a partir do roteiro), `languageCode=pt-BR`, `locationBias` (retângulo/ coordenadas do destino), máscara de campos.
- **Place Details**: `id_google` do lugar.
- **Routes / matriz**: coordenadas de origem e destino das paradas, modo de transporte, preferência de pedágio.
- Cabeçalho `X-Goog-Api-Key` (chave do projeto, **não** é dado da pessoa); **não há id de usuário nem e-mail** nas requisições. O Google vê o IP do **servidor**.
- **No navegador** (FrontEnd): o SDK JS do Google Maps carrega do Google e expõe o **IP da pessoa** e dados de navegador ao Google. Fora do alcance do backend.
- O que volta do Google é gravado no catálogo `lugares` (nome, endereço, coordenadas, `id_google`) sem prazo de expiração. **[a verificar]** limites de armazenamento (cache) nos termos da Google Maps Platform.

## 9. Segurança — o que já existe

| Medida | Onde |
|---|---|
| Senhas com Argon2; política de força e lista de senhas comuns | `app/senhas.py`, `app/senhas_comuns.py` |
| JWT assinado, 30 min, claims `iss/aud/jti/ver`; revogação por versão (logout, troca de senha) | `app/tokens.py`, `app/autenticacao.py`, `docs/sessao-e-conta.md` |
| Cookie de sessão `httpOnly`, `sameSite=lax`, CSRF por duplo envio (FE) | FE `cookie-de-sessao.ts` |
| Segredos em variáveis de ambiente; `.env` fora do código | `app/configuracao.py`, `docs/arquitetura.md` (Variáveis de ambiente) |
| Rate limit de login/cadastro, cota diária de IA e de Google, geração simultânea | `app/limitador.py`, `docs/limites.md` |
| Autorização por dono em todos os recursos (404 para o alheio) | `app/servicos/*`, README (Camadas e padrões) |
| Limite de tamanho de corpo, validação estrita (`extra=forbid`) | `app/limite_de_corpo.py`, `app/esquemas/base.py` |
| Reautenticação com senha atual para trocar e-mail/senha e excluir conta | `app/rotas/reautenticacao.py` |
| Log sem dado pessoal por regra; eventos de segurança | `app/seguranca.py` |
| CORS por lista de origens | `app/main.py` |
| Cabeçalhos do navegador (nosniff, X-Frame-Options, Referrer-Policy, Permissions-Policy); **CSP em modo relatório por padrão** (`VIAGEN_CSP_MODO=bloquear` aplica) | FE `cabecalhos-de-seguranca.ts`, `src/proxy.ts` |
| Documentação da API desligada fora do ambiente local | `app/main.py` |

**HSTS:** o FE envia `Strict-Transport-Security` em produção sob HTTPS desde o Lote F (`ViaGen-FrontEnd/src/proxy.ts`).

**Lacunas** (não afirmar como existentes): sem criptografia em repouso definida (depende do banco/hospedagem **[a definir]**); sem 2FA; sem auditoria de acessos de administrador (não há administrador); contador do limitador zera ao reiniciar e não é compartilhado entre processos (`docs/limites.md` seção 3); sem backup desenhado (seção 17); CSP ainda em relatório; sem recuperação de senha.

## 10. Retenção atual, exclusão e cascata

- **Não há prazo de retenção implementado em nenhum dado.** Nenhuma rotina apaga dados antigos, contas inativas, gerações, mensagens ou logs. Retenção: **indefinida**.
- **Exclusão de conta**: `DELETE /usuarios/{id}` com `senha_atual` (`app/rotas/dados_da_conta.py`, `app/servicos/usuario.py::excluir`). Remove a linha de `usuarios` e, por `ON DELETE CASCADE`, as **17 tabelas dependentes** (19 tabelas no total, contando `usuarios` e o catálogo `lugares`, que não é dependente): `preferencias`, `notificacoes`, `configuracoes`, `viagens`, `destinos`, `pontos_destino`, `propostas`, `dias_roteiro`, `paradas`, `trajetos`, `trechos_da_hospedagem`, `conversas`, `mensagens`, `geracoes`, `chamadas_ia`, `avisos_roteiro`, `confirmacoes` (testado em `tests/test_conta_e_sessao_integracao.py`). **Não** apaga `lugares` (catálogo compartilhado, não é dado da pessoa). Efeito imediato e **irreversível** no banco.
- **Exclusão parcial**: o usuário pode apagar viagem, destino, proposta, dia, parada, trajeto, conversa e preferências/notificações pelas rotas `DELETE`.
- **Sessões**: expiram em 30 min; encerradas por logout/troca de senha/exclusão.
- **Backups, réplicas, dumps de desenvolvimento, logs do servidor web, e cópias na OpenAI e no Google**: **não controlados pelo código**; a exclusão da conta **não** os alcança. Há bancos de teste/auditoria com dados de teste (`viagen_auditoria`, `viagen_validacao`) **[confirmar que não contêm dados de pessoas reais]**.
- **Anonimização**: não existe (sem rotina que anonimize em vez de apagar).

## 11. Direitos dos titulares (art. 18) — como são atendidos hoje

| Direito | Atendido hoje? | Como / lacuna |
|---|---|---|
| Confirmação da existência de tratamento | Parcial | a pessoa vê seus dados nas telas; sem resposta formal |
| **Acesso** | Parcial | `GET /auth/me`, `/usuarios/{id}`, `/viagens...`, etc. entregam os dados por recurso; **não há relatório/exportação consolidada** |
| **Correção** | Sim | `PATCH /usuarios/{id}` (nome, telefone, país, foto; e-mail com senha atual) e demais PATCH |
| Anonimização, bloqueio ou eliminação de dados desnecessários | Parcial | eliminação por recurso; sem anonimização/bloqueio |
| **Portabilidade** | **Não** | sem exportação em formato estruturado |
| **Eliminação** (dados tratados com consentimento) | Sim, no banco | `DELETE /usuarios/{id}` + cascata; **não alcança backups/logs/terceiros** |
| Informação sobre compartilhamento | Não no produto | depende da Política de Privacidade (Lote H, FE) |
| Informação sobre a possibilidade de não consentir | Não | texto a definir |
| Revogação do consentimento | Parcial | exclusão da conta; sem revogação granular (ex.: do uso de IA) |
| Revisão de decisões automatizadas (art. 20) | Não aplicável diretamente | roteiros são sugestões geradas por IA, editáveis; avaliar menção |
| Canal e prazo de atendimento | e-mail **eduarda.matos@rede.ulbra.br** | prazos da LGPD (sem prazo próprio publicado) |

## 12. Processo de incidente (proposta; nada implementado)

1. **Detecção**: sinais já existentes — eventos `viagen.seguranca` (`cota_diaria_excedida`, `login_recusado`, `login_limitado`, `senha_atual_incorreta`, `ip_do_cliente_ignorado`), erros 5xx, falha de integridade.
2. **Contenção** (até 2 h): revogar sessões (subir `versao_do_token` das contas afetadas), trocar `VIAGEN_JWT_SEGREDO`, revogar chaves da OpenAI/Google, isolar o serviço.
3. **Avaliação** (até 24 h): quais tabelas/contas, tipo de dado (sensível?), probabilidade de dano.
4. **Comunicação**: se houver risco ou dano relevante, comunicar a ANPD e os titulares em prazo razoável (a ANPD indica **3 dias úteis** em regulamento; **[a confirmar com revisão jurídica]**), com a natureza dos dados, medidas e riscos.
5. **Registro**: relatório com linha do tempo, causa, medidas e lições; guardado junto à documentação.
6. **Papéis**: responsável pelo projeto decide e comunica; sem equipe de resposta formal **[a definir]**.

## 13. Registro das operações de tratamento (ROPA — rascunho)

| # | Operação | Titulares | Dados | Finalidade | Base (a avaliar) | Compartilhamento | Retenção atual | Retenção proposta |
|---|---|---|---|---|---|---|---|---|
| 1 | Cadastro e autenticação | usuários | nome, e-mail, telefone, país, foto, hash, aceite | conta | contrato/consentimento | — | indefinida | enquanto a conta existir |
| 2 | Registro do aceite de termos | usuários | data, versão | prova do aceite | a avaliar | — | indefinida | idem (ver seção 15) |
| 3 | Preferências e configurações | usuários | estilo, interesses (livre), configurações | personalizar | contrato/consentimento | OpenAI (preferências) | indefinida | enquanto a conta existir |
| 4 | Planejamento de viagem | usuários | viagens, destinos, propostas | serviço | contrato | Google (lugares); OpenAI (contexto) | indefinida | até exclusão pela pessoa ou inatividade (seção 15) |
| 5 | Geração de roteiro (IA) | usuários | contexto + textos livres | serviço | consentimento específico/contrato | OpenAI | indefinida local; **retenção na OpenAI a verificar** | metadados 12 meses |
| 6 | Assistente (conversa) | usuários | mensagens | serviço | idem | OpenAI | indefinida | mensagens até exclusão da viagem/conta |
| 7 | Busca de lugares e rotas | usuários | texto de busca, coordenadas | serviço | contrato | Google | não guardado (apenas o resultado em `lugares`) | catálogo a rever |
| 8 | Limitador/antiabuso | visitantes e usuários | IP, e-mail (memória) | segurança | legítimo interesse | — | até reiniciar/janelas (15 min a 24 h) | manter em memória |
| 9 | Logs da aplicação | usuários | eventos, UUID | segurança/diagnóstico | legítimo interesse | hospedagem (a definir) | indefinida | 90 dias |
| 10 | Controle de custo | usuários | `geracoes`, `chamadas_ia` | cota/custo | legítimo interesse | — | indefinida | 12 meses ou exclusão da conta |

## 14. Proposta de retenção e descarte (só proposta — nada implementado)

Prazos são **sugestões** para decisão da responsável e revisão jurídica.

| Tipo de dado | Proposta | Observação |
|---|---|---|
| Conta, perfil, preferências, viagens, roteiros, conversas | Mantidos enquanto a conta existir; **exclusão imediata** no banco quando a pessoa excluir | já implementado (cascata) |
| Conta inativa | Avisar e excluir após **24 meses** sem login **[a decidir; precisa de e-mail ou aviso na tela; hoje não há provedor de e-mail]** | exigiria rotina nova e coluna de último acesso (migration) |
| Registro do aceite de termos (`data_aceite_termos`, `versao_dos_termos`) | Acompanha a conta; ao excluir a conta, apagar junto, salvo decisão jurídica de guardar prova do aceite (mínimo necessário, sem dado de perfil) | **[decisão jurídica]** |
| Gerações e chamadas à IA (metadados) | **12 meses**, depois apagar ou agregar custo sem vínculo à conta | cota diária só usa 24 h |
| Mensagens do assistente | Até excluir a viagem/conversa/conta; avaliar teto (ex.: 12 meses desde a última mensagem) | texto livre sensível |
| Rascunhos no `sessionStorage` e tema no `localStorage` | Já efêmeros no navegador (rascunho: sessão; planejado TTL 24 h no Lote I) | FE |
| Cookie de sessão / CSRF | 30 min / 7 dias | já assim |
| Logs da aplicação (sem dado pessoal, com UUID da conta) | **90 dias** | exige rotação na hospedagem **[a definir]** |
| Log de acesso do servidor web (IP, caminho) | **30 a 90 dias**, com rotação | **[a verificar]** configuração do uvicorn/proxy |
| Memória do limitador (IP, e-mail) | Já efêmera (zera ao reiniciar; janelas de 15 min a 24 h) | |
| **Backups do banco** | Cópia cifrada, **retenção máxima de 30 dias**, rotativa; **no pedido de exclusão, o dado sai do banco ativo na hora e dos backups em até 30 dias**; restauração não pode reintroduzir contas excluídas (reaplicar a lista de exclusões) | backup hoje não existe **[a definir]** |
| Catálogo `lugares` (cache do Google) | Rever prazo máximo de cache conforme os termos do Google; não contém dado da pessoa | **[a verificar]** |
| Dados na OpenAI / Google | Seguem a política deles; o ViaGen não controla. Informar na política pública | **[a verificar]** termos |
| Bancos de teste/auditoria | Só dados sintéticos; apagar quando o projeto terminar | |
| Fim do projeto acadêmico | Plano de encerramento: avisar usuários, exportar/descartar o banco, revogar chaves, encerrar a hospedagem | **[a definir]** |

## 15. Pontos para decisão da responsável ou revisão jurídica

1. **Quem é a controladora** (pessoa natural, a instituição de ensino ou outro arranjo) e quem é o encarregado/canal de contato para titulares; prazo de resposta.
2. **Bases legais** da seção 4, em especial para envio de textos livres à OpenAI e para os logs/limitador.
3. **Dados sensíveis em texto livre**: manter campos livres? aviso na tela? orientação para não inserir dado sensível ou de terceiros? consentimento específico antes do uso de IA?
4. **OpenAI**: papel (operador/controlador), retenção real, treinamento, localização do tratamento; se `store=False` é suficiente ou se é preciso contrato/zero retention; **como o texto público fala disso** (sem prometer ausência de retenção).
5. **Transferência internacional** (OpenAI, Google, hospedagem): mecanismo do art. 33.
6. **Google**: termos sobre armazenar resultados (`lugares`), SDK no navegador expondo o IP; aviso e, se necessário, consentimento/banner.
7. **Hospedagem, banco, backup e logs**: onde ficará, cifragem em repouso, retenção de backups, log do servidor web (IP).
8. **Retenção**: aprovar ou ajustar a tabela da seção 14, incluindo conta inativa e fim do projeto; autorizar migration para "último acesso" se quiser.
9. **Portabilidade/acesso consolidado**: implementar exportação dos dados da conta (JSON)? (hoje não existe; mudança de backend)
10. **Anonimização** em vez de exclusão para algum dado? Guardar prova do aceite após a exclusão?
11. **Menores de idade**: ~~decidir idade mínima~~ **decidido: 16 anos** (seção 16). O sistema continua sem coletar data de nascimento nem barrar menores; a confirmação de idade mínima na prática e o tratamento de dados de menores (art. 14) seguem para a revisão jurídica.
12. **Notificações**: `avisa_novidades` guarda preferência mas nada é enviado; decidir se o campo continua e, se um dia houver e-mail, base legal e descadastro.
13. **Foto**: guarda só o caminho; se houver upload ou serviço externo, novo operador.
14. **Incidentes**: prazo e quem comunica (seção 12), contato da ANPD.
15. **Foto, e-mail e telefone em bancos de auditoria/validação**: confirmar que não são dados reais e definir o descarte.
16. **Textos públicos** (Política de Privacidade, Termos): revisão jurídica antes de publicar; evitar "em conformidade com a LGPD".

## 16. Decisões já tomadas e pendências (Lote H, rodada 2)

**Decisões registradas** (do Maestro/responsável; não são parecer jurídico):

| Decisão | Registro |
|---|---|
| **Idade mínima: 16 anos** | vale para os Termos e a Política; o sistema não verifica a idade (não há data de nascimento) |
| **Retenção descrita como ela é hoje** | "indefinida, sem prazo nem rotina de descarte"; a tabela da seção 14 continua **só proposta**, sem prometer prazos que o sistema não cumpre |
| **Versão dos termos publicados: `2026-11-17.1`** | `VERSAO_DOS_TERMOS_PADRAO` e `VIAGEN_VERSAO_DOS_TERMOS` do BE e a constante do FE devem ser iguais. A versão `2026-11-17` foi gravada quando as páginas estavam vazias, só por contas de teste. O CHECK do banco (`^[0-9A-Za-z._-]{1,40}$`) aceita o ponto |
| **Vigência** | continua **17 de novembro de 2026** |
| **Reaceite** das contas `legado` e `2026-11-17` | **pendência registrada, não implementada.** O BE já devolve `versao_dos_termos` em `UsuarioSaida`, o que permite um aviso ou reaceite no futuro |

**Decididos pela responsável em 17/11/2026:** controladora **Eduarda dos Santos Matos** (pessoa natural); canal de privacidade **eduarda.matos@rede.ulbra.br**; resposta dentro dos prazos da LGPD.

**Pendências com a responsável:**
- Revisão jurídica dos textos públicos e dos itens da seção 15.

**Fatos conferidos nesta rodada:** HSTS no FE existe desde o Lote F; são **17 tabelas dependentes** de `usuarios` (mais `usuarios` e o catálogo `lugares`, 19 no total; corrigido na Tarefa 14, quando `trechos_da_hospedagem` entrou na contagem); IP e e-mail ficam **só em memória** no limitador (`app/limitador.py`, `app/ip_do_cliente.py`) e o **log de acesso do uvicorn registra IP da conexão e caminho** (seção 2.1).

## 17. Segurança e privacidade do modelo de dados

Complementa as seções 2, 9 e 10 com o que o desenho do banco determina. Não implementa controle de acesso.

**Posse.** Tudo o que é privado desce de `usuarios` ou de `viagens.id_do_usuario` pela cadeia de chaves estrangeiras: perfil, preferências, viagens, propostas, dias, paradas, trechos, conversa, mensagens, tentativas, chamadas, avisos e confirmações. `lugares` é catálogo público sem dono e não recebe observação do viajante; o nome pedido na parada fica na parada (privada), não no catálogo.

**Acesso.** Toda leitura e escrita parte do usuário autenticado e desce pela FK; não há papel de administrador nem política de row level security. O banco não impede uma consulta sem o filtro de dono, então a obrigação é do backend. O `uuid` reduz enumeração sequencial e não substitui a autorização. RLS pode reforçar depois e não é requisito desta fase.

**Minimização no esquema.**

| Dado | Tratamento |
| --- | --- |
| Senha | Só `senha_protegida` (hash). Senha atual e confirmação não são colunas |
| Prompt e resposta bruta do modelo | Sem coluna. `chamadas_ia` guarda só metadados e contagens |
| `codigo_erro` | Código estável, sem texto livre |
| `avisos_roteiro.mensagem` | Frase segura para a interface, sem corpo do fornecedor |
| Chaves de API | Fora do banco |
| Foto | `caminho_da_foto` aponta para armazenamento de arquivo; a imagem não é coluna |
| E-mail | Identificador de login e dado pessoal; índice único em `lower(email)` |

**Retenção e exclusão no modelo.** Apagar conta e apagar roteiro são físicos e em cascata (seção 10); não há soft delete, trilha de administrador nem backup desenhado (backup é operação de infraestrutura). Registros de custo (`geracoes`, `chamadas_ia`) caem junto com a viagem: se deveriam sobreviver anonimizados é pendência aberta (questão 21 de `docs/ai/README.md#questões-em-aberto`, e item 10 da seção 15), e o modelo não deixa órfão com texto de mensagem nem cria agregado anônimo. `lugares.data_consulta` permite uma limpeza futura do cache do Google, fora desta etapa.

**Terceiros.** O pedido de roteiro vai ao provedor de modelo sem e-mail nem telefone (seção 7), e nome de lugar, cidade e país vão ao Google (seção 8). O banco não registra esse envio além dos metadados de `chamadas_ia`. `store=False` é parâmetro da chamada, não coluna, e a API de conversas da OpenAI não é o histórico: o histórico é `mensagens`.
