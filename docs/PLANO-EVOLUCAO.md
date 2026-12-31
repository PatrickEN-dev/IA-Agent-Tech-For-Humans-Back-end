# O que vem depois

O plano de setembro de 2026 foi executado, e parte dele foi refeita em dezembro. O que mudou e por quê está em
[como o projeto chegou aqui](HISTORIA.md). Esta página diz o que falta, em ordem, e o que decide se vale a
pena.

## Antes de mais funções: medir o que ainda é suposição

| O quê | Por quê | Pronto quando |
|---|---|---|
| Um conjunto de frases de gente de verdade, medido uma vez só | Os conjuntos de hoje foram escritos por IA ou por quem mexeu nas regras | O número está no relatório, com o conjunto que ninguém releu |
| O modelo de verdade nas mensagens que sobram das regras | Os testes provam o que um modelo hostil não consegue fazer, não o que um bom consegue | `eval_intents.py --llm` tem um resultado datado, com o nome do modelo |
| Um assistente de verdade ligado ao servidor MCP | Só o cliente do SDK foi usado até agora | Alguém fez um pedido por um programa de mesa e confirmou no chat |

## Para um segundo processo

Sessões, cotas, bloqueios de CPF, orçamento e disjuntor vivem na memória. Isso é suficiente para uma demonstração
e impede de rodar duas cópias da API.

1. Guardar sessões e contadores em um armazenamento comum, com validade.
2. Trocar a trava de cada sessão, que hoje é do processo, por uma que os dois enxerguem.
3. Repetir os testes de corrida com dois processos.

O crédito não depende disso: limite e registro já são protegidos pelo banco, e o CI confere em Postgres.

## Para dinheiro de verdade

Cada linha aqui bloqueia as seguintes. Nenhuma faz sentido com dados inventados.

1. **Autenticação.** CPF e nascimento não provam quem a pessoa é. Um banco usaria o próprio aplicativo ou chave de
   acesso, e pediria outra confirmação antes de mudar o crédito.
2. **Funcionários.** Login, papéis, fila de todos os clientes e a regra de ninguém decidir o próprio caso.
3. **Consentimento para assistentes externos.** OAuth na página do banco, no lugar do token.
4. **Renda.** Comprovada, e não declarada. As proteções da entrevista existem porque ela não é.
5. **Política de crédito.** A tabela e os pesos brasileiros são do desafio, e os americanos foram inventados aqui.
   Precisariam de validação com inadimplência real, de checagem de viés e de acompanhamento depois de entrar em uso.
6. **Guarda de dados.** Por quanto tempo cada decisão fica, quem lê, e o que apagar quando o cliente pede.
7. **Operação.** Métricas e registros fora do processo, com alerta. Hoje eles somem quando ele reinicia.

## O que não está no plano

- Um framework de agentes ([ADR 0005](adr/0005-no-agent-framework.md)) ou ferramentas para o modelo chamar.
- Resposta aparecendo palavra por palavra ([ADR 0006](adr/0006-no-token-streaming.md)).
- Regras de crédito editáveis em uma tela ([ADR 0007](adr/0007-policy-versions.md)).
