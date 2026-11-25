"""Orçamento de tempo do `POST /viagens/{id}/geracoes/roteiro` (Tarefa 9, correção A2).

A geração é síncrona: o BFF e o navegador esperam a resposta. Com a segunda tentativa de locais e a
associação ao Google, o tempo poderia passar do prazo do BFF e a pessoa veria erro numa geração que deu
certo. Estas constantes dão um teto conhecido, que o Frontend usa para ajustar o prazo do BFF.

Piso de contas (configuração padrão: `VIAGEN_OPENAI_TIMEOUT` até 180 s; o prazo da geração é o maior entre
ele e 180 s):

- 1ª chamada à OpenAI: até 180 s.
- 1ª associação ao Google: até `TETO_DA_ASSOCIACAO` (60 s). Depois do prazo não há consulta nova.
- A 2ª tentativa **só começa** se o que já passou, mais o prazo da 2ª chamada (60 s) e o teto da associação
  das substitutas (60 s), couber em `ORCAMENTO_TOTAL`. Senão a resposta traz um aviso e não há 2ª chamada.
- `MARGEM`: uma consulta ao Google já em voo quando o prazo vence, mais a gravação.

Resultado: o POST de geração leva no máximo `TEMPO_MAXIMO_DO_POST` (ORCAMENTO_TOTAL + MARGEM = 280 s).

Por que 250/280 e não mais: o `fetch` do Node usado pelo BFF corta a resposta aos 300 s
(`UND_ERR_HEADERS_TIMEOUT`, confirmado pela sonda `etapas/sonda-r2-headers-timeout.mjs`), qualquer que seja o
prazo configurado no BFF. O teto do BE precisa ficar abaixo disso, com folga para o BFF (290 s), o nginx
(295 s) e o navegador (305 s). Com a 1ª chamada à OpenAI de até 180 s e a associação de até 60 s, o 1º
trecho já pode chegar a 240 s: a 2ª tentativa (exige 60 + 60 s livres) é então **pulada**, com o aviso "O tempo
da geração não deixou espaço…". Ela só acontece quando o que já passou é ≤ 130 s (250 − 60 − 60).
Com `VIAGEN_OPENAI_TIMEOUT` acima de 180 s a 1ª chamada sozinha pode passar disso: o teto deixa de valer e
o prazo do BFF precisa acompanhar (ver docs/integracao-frontend.md §17).
"""

from app.servicos.identificacao_de_parada import TETO_DA_ASSOCIACAO_EM_SEGUNDOS  # noqa: E402,F401  (fonte única do teto)

ORCAMENTO_TOTAL_DA_GERACAO_EM_SEGUNDOS = 250.0
MARGEM_DO_POST_EM_SEGUNDOS = 30.0
TEMPO_MAXIMO_DO_POST_DE_GERACAO_EM_SEGUNDOS = (
    ORCAMENTO_TOTAL_DA_GERACAO_EM_SEGUNDOS + MARGEM_DO_POST_EM_SEGUNDOS
)
