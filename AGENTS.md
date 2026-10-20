# ViaGen Backend

Este repositório ainda não tem aplicação. A base de inteligência artificial está em `docs/ai/`.

## Antes de implementar IA

1. Ler `docs/ai/README.md`.
2. Ler o estudo do assunto que for alterar.
3. Implementar somente decisões com status **aprovada** em `docs/ai/10-decisoes-arquiteturais.md`.
4. Se a mudança depender de `docs/ai/12-questoes-em-aberto.md`, parar e pedir decisão. Não escolher no lugar de quem mantém o produto.
5. Não instalar dependência que `docs/ai/09-comparacao-de-bibliotecas.md` deixa fora do conjunto mínimo, salvo nova decisão aprovada.
6. Não apresentar roteiro ao usuário sem a validação descrita em `docs/ai/05-geracao-e-validacao-de-roteiros.md`.
7. Confirmar identificadores de modelo, esforço aceito e preços na documentação oficial antes de fixá-los. O recorte de 19 de outubro de 2026 pode ter envelhecido.
8. Atualizar `docs/ai/` na mesma mudança que alterar uma decisão, um limite ou um fluxo.

## Fora desta fase até autorização explícita

- Frontend, inclusive o repositório `ViaGen-FrontEnd`
- Endpoints e outras funcionalidades de backend
- Tabelas de negócio, migrações e execução contra o banco
- Modelagem física do PostgreSQL

## Convenções

- Escrever documentação nova de IA em português, neste diretório.
- Não gravar chave, prompt real de usuário nem corpo integral de roteiro em documento ou exemplo commitado.
- Não tratar recomendação como aprovação.
