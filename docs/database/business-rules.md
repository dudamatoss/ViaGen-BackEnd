# Regras de negócio e integridade

Cada regra diz onde vive: banco, aplicação ou os dois.

## Posse

| ID | Regra | Onde |
| --- | --- | --- |
| RN-01 | Toda viagem tem um `id_do_usuario`. Destino, versão, dia, atividade, conversa e tentativa chegam ao dono por chaves estrangeiras | Banco, pela cadeia de FKs |
| RN-02 | A consulta de produto filtra pelo usuário autenticado. A FK sozinha não esconde a linha de outra sessão | Aplicação |
| RN-03 | Lugar do Google não tem dono. A posse não se aplica a `lugares` | Banco |

## Viagem

| ID | Regra | Onde |
| --- | --- | --- |
| RN-04 | Quantidade de dias e quantidade de viajantes são inteiros maiores que zero | Banco, `CHECK` |
| RN-05 | Data de início é obrigatória | Banco, `NOT NULL` |
| RN-06 | A faixa de orçamento pertence à lista gravada: as seis faixas antigas, as cinco faixas novas por pessoa e `personalizado` | Banco, `CHECK` |
| RN-44 | `orcamento_por_pessoa` é o valor em reais por pessoa. É obrigatório e maior que zero quando a faixa é `personalizado`. Nas outras faixas fica nulo. Não representa o total da viagem e a aplicação não o multiplica pelos viajantes. Mais de duas casas decimais é recusado antes de gravar | Banco no `CHECK` e no `numeric(12, 2)`. Aplicação na escala, no zero, no negativo e na coerência com a faixa |
| RN-07 | Há ao menos um destino antes de publicar versão | Aplicação |
| RN-08 | `ordem_do_destino` é única e começa em 1 | Banco na unicidade. Aplicação no início em 1 e na sequência sem buraco |
| RN-09 | O texto “Paris, Londres” vira várias linhas. “Washington, D.C.” pode ser partido à toa. `nome_destino` guarda o trecho aceito. A regra de separação ainda está pendente | Aplicação |
| RN-10 | `resumo_do_roteiro` e `link_da_imagem_de_capa` alimentam o cartão atual. Podem ficar vazios | Banco, colunas nulas |
| RN-23 | País, sigla, cidade, Place ID da cidade e dias de permanência ficam no destino. A sigla, quando vem, tem duas letras maiúsculas; a aplicação exige o catálogo ISO local. Os dias, quando vêm, são inteiros maiores que zero. O Place ID não é chave de `lugares`. Registro antigo pode deixar esses campos vazios | Banco nos `CHECK` de sigla e de dias. Aplicação no catálogo e na separação do UUID |

## Proposta, dia e atividade

| ID | Regra | Onde |
| --- | --- | --- |
| RN-11 | `numero_da_proposta` é único na viagem e cresce a partir de 1 | Banco na unicidade. Aplicação no incremento |
| RN-12 | No máximo uma proposta com `atual` por viagem | Banco, índice único parcial |
| RN-13 | A proposta visível só pode estar `aprovado` ou `aprovado_com_ressalvas` | Banco, `CHECK` |
| RN-14 | `bloqueado` e `rascunho` não aparecem como roteiro pronto. `bloqueado` significa que a pessoa não pode ver. `rascunho` significa que ainda está em preparo | Aplicação, ao montar a lista e o detalhe |
| RN-15 | Proposta aprovada tem `quantidade_de_dias` dias, numerados de 1 até a duração, sem buraco | Aplicação |
| RN-16 | `data_dia = data_inicio + numero_do_dia - 1` | Aplicação. Um `CHECK` não lê a proposta pai |
| RN-17 | `numero_do_dia` e `data_dia` são únicos na proposta | Banco |
| RN-18 | Atividade tem ordem única no dia, nome da parada, cidade e país | Banco |
| RN-19 | Horários do mesmo dia não se sobrepõem | Aplicação |
| RN-20 | Se os dois horários existem e a atividade não cruza a meia-noite, o fim é posterior ao início. Travessia da meia-noite está pendente, então o banco não compara os horários | Aplicação |
| RN-21 | Atrações pedidas aparecem no roteiro ou a proposta traz um aviso `mostrar_com_aviso` dizendo que não couberam | Aplicação |
| RN-22 | Faixa que não é `personalizado`, inclusive `nao_definido`, não ganha valor monetário inventado. O valor personalizado é só o que a pessoa informou por pessoa | Aplicação e `CHECK` `viagens_orcamento` |

## Lugar e trajeto

| ID | Regra | Onde |
| --- | --- | --- |
| RN-23 | O código do lugar no Google é único no catálogo | Banco |
| RN-24 | Coordenada fora do intervalo é recusada | Banco, `CHECK` |
| RN-25 | Atividade pode existir sem lugar reconhecido. Publicar sem reconhecimento compatível com cidade e país é bloqueio | Aplicação |
| RN-26 | Um trajeto liga atividades diferentes | Banco, `CHECK` |
| RN-27 | Cada atividade tem no máximo um trajeto de saída e um de chegada | Banco, unicidade |
| RN-28 | O trajeto liga a ordem `n` à ordem `n + 1` do mesmo dia | Aplicação |
| RN-29 | Tempo do trajeto maior que a folga entre as atividades impede mostrar a proposta | Aplicação |
| RN-30 | Visita `fora_do_horario` impede mostrar a proposta sem aviso. `horario_desconhecido` permite `aprovado_com_ressalvas`, isto é, mostrar com aviso | Aplicação |
| RN-31 | Distância e tempo, quando presentes, são não negativos | Banco |

## Assistente e geração

| ID | Regra | Onde |
| --- | --- | --- |
| RN-32 | Uma conversa por viagem | Banco, `id_da_viagem` único |
| RN-33 | `quem_escreveu` é `usuario` ou `assistente` | Banco, `CHECK` |
| RN-34 | `ordem_da_mensagem` é única e crescente na conversa | Banco na unicidade. Aplicação no incremento |
| RN-35 | Ajuste do assistente só publica outra proposta depois da conferência | Aplicação |
| RN-36 | Tentativa `concluida` tem `id_proposta_gerada`. Tentativa `bloqueada` ou `falhou` não vira a proposta que a pessoa vê | Aplicação |
| RN-37 | `codigo_erro` não contém texto livre do usuário | Aplicação |
| RN-38 | A chamada registra o modelo usado. A política de qual modelo chamar não é restrição de banco | Aplicação, segundo `docs/ai/04` quando for aprovada |
| RN-39 | `texto_enviado_para_ia`, `texto_reusado`, `texto_resposta` e custo, quando presentes, são não negativos. Cada um conta pedaços, não guarda texto. Cada pedaço é um token, a unidade de cobrança da IA | Banco |

## Exclusão

| ID | Regra | Onde |
| --- | --- | --- |
| RN-40 | Apagar usuário remove conta, preferências, viagens, versões, conversas, tentativas, chamadas e resultados da validação | Banco, `CASCADE` |
| RN-41 | Apagar viagem remove o roteiro e a conversa exclusiva | Banco, `CASCADE` |
| RN-42 | Lugar compartilhado não é apagado por essas operações | Banco, `RESTRICT` |
| RN-43 | Não há lixeira | Banco, ausência de `data_hora_excluido` |

## O que o banco não tenta resolver

Sobreposição de horários, fidelidade aos destinos pedidos, qualidade do código do Google, meio de transporte padrão, teto de custo diário e texto de erro mostrado na tela. Esses pontos dependem de serviço externo ou de decisão ainda aberta. Um procedimento grande os tornaria opacos.
