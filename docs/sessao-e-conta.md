# Sessão, senha, e-mail, exclusão e termos (Lote E)

Contrato do BackEnd para o FrontEnd. Código em `app/tokens.py`, `app/autenticacao.py`, `app/servicos/usuario.py`, `app/rotas/conta.py`, `app/rotas/dados_da_conta.py` e `app/rotas/reautenticacao.py`. Banco: `usuarios.versao_do_token` e `usuarios.versao_dos_termos` (migrations `db/migracoes/2026-11-17-usuarios-*.sql`).

## 1. Token

Claims: `sub` (id da conta), `iat`, `exp`, **`ver`** (versão da sessão da conta), **`iss`**, **`aud`** e **`jti`** (identifica a emissão). Falta de qualquer um, emissor ou audiência diferentes, ou `ver` que não seja inteiro: 401.

- A versão fica em `usuarios.versao_do_token`. A mesma consulta que lê a conta em cada requisição compara `ver`; **sem consulta extra**. Diferente: `401 nao_autenticado`.
- **Revogação é por versão da conta, não por token.** Não há lista de tokens: o `jti` só serve ao diagnóstico. Sair e trocar a senha derrubam **todas** as sessões da conta.
- Token emitido antes deste lote não tem os claims novos: **todas as sessões caem uma vez**, e basta entrar de novo.
- `VIAGEN_JWT_EMISSOR` (`viagen-api`) e `VIAGEN_JWT_AUDIENCIA` (`viagen-bff`).

## 2. Rotas

| Rota | Entrada | Sucesso | Erros |
| --- | --- | --- | --- |
| `POST /auth/logout` | token | `204`, sem corpo. Sobe a versão: todas as sessões caem | `401` (token já inválido) |
| `POST /auth/senha` | `{senha_atual, senha_nova}` | `200 AcessoSaida` com **token novo** (a sessão atual continua; as outras caem) | `403 senha_atual_incorreta`; `422` (`campos[].campo` = `senha_nova` se fraca, comum ou igual à atual); `429` + `Retry-After`; `401` |
| `PATCH /usuarios/{id}` | `email` novo exige `senha_atual`; demais campos como antes | `200 UsuarioAtualizado` (`UsuarioSaida` + `token_de_acesso`, `tipo_do_token`, `expira_em`, **nulos** se o e-mail não mudou) | `422` (`senha_atual` ausente); `403 senha_atual_incorreta`; `409 conflito` (só **depois** da senha); `429`; `404` (id alheio) |
| `DELETE /usuarios/{id}` | corpo JSON `{senha_atual}` | `204`, sem corpo | `422` (corpo ausente); `403 senha_atual_incorreta`; `429`; **`404` para id alheio** (sem conferir senha); `401` |

- **`403 senha_atual_incorreta` não é sessão inválida.** O FE não deve apagar o cookie por ele; `401` continua sendo "sessão inválida ou revogada".
- `senha_nova`: 8 a 128 caracteres, mesma política do cadastro (senha comum ou igual ao e-mail/nome: `422`), diferente da atual.
- E-mail igual ao atual (sem diferença de caixa) não pede senha e não gera `409`. A troca de e-mail **derruba as outras sessões** (T14-38): sobe `usuarios.versao_do_token` na mesma transação, como a troca de senha, e a resposta traz o **token novo da sessão atual**, que o cliente deve guardar no lugar do antigo (o antigo passa a dar `401`). Sem troca de e-mail (só perfil) a versão não muda e os três campos do token vêm nulos.
- `senha_atual` nunca é gravada nem devolvida. Falha de `senha_atual` conta no limitador do login (ver `docs/limites.md`, 1.6).
- `DELETE`: exclusão **física** em cascata pelo banco (16 tabelas dependentes: preferências, avisos, configurações, viagens, destinos, pontos, propostas, dias, paradas, trajetos, conversas, mensagens, gerações, chamadas à IA, avisos de roteiro, confirmações). O catálogo `lugares` (compartilhado) fica intacto. Não alcança cópias de segurança já feitas. Depois dele o token deixa de valer (`401`); o FE apaga o cookie e volta à landing.
- Logs de segurança (sem PII): `sessoes_encerradas`, `senha_alterada`, `senha_atual_incorreta`, `email_alterado`, `conta_excluida`.

## 3. Termos

- `POST /auth/registrar` (e `POST /usuarios`): `aceitou_termos: true` **ou**, na transição, `data_aceite_termos` (campo antigo; valor **ignorado**). Sem os dois, ou com `aceitou_termos: false`: `422` com `campos: [{campo: "aceitou_termos"}]`.
- A hora do aceite é **sempre a do servidor**.
- `versao_dos_termos` (opcional na transição): a versão que a pessoa viu. Precisa ser igual à vigente (`VIAGEN_VERSAO_DOS_TERMOS`, hoje `2026-11-17.1`), senão `422 dados_invalidos` com `campos: [{campo: "versao_dos_termos"}]` (o FE recarrega a página dos termos). Ausente: grava a vigente. Formato: `^[0-9A-Za-z._-]{1,40}$`.
- `UsuarioSaida` devolve `versao_dos_termos` (contas antigas: `legado`) e continua devolvendo `data_aceite_termos`.
- Cadastro novo **nunca** grava `legado` (teste). O `DEFAULT 'legado'` do banco existe só para contas antigas e para o código antigo; `DROP DEFAULT` e a remoção de `data_aceite_termos` do corpo ficam para o Lote H.

## 4. Fora do escopo

- **Recuperação de senha (AUD-07):** sem provedor de e-mail, **nenhum endpoint**. "Esqueceu a senha?" fica oculto; quem esquece a senha perde o acesso (quem a lembra troca em `POST /auth/senha`). Com um provedor, entraria uma tabela de redefinições (nova migration) e o e-mail passaria a derrubar as outras sessões ao ser trocado.
- "Sair só neste aparelho" (exigiria lista de tokens) e renovação silenciosa do token (AUD-21).
