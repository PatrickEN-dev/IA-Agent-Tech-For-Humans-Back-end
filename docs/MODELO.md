# O que o modelo pode fazer

O modelo de linguagem tem dois usos, e uma mensagem do cliente passa por um deles, no máximo:

1. **Ler a intenção**, quando as regras não entenderam. Ele escolhe um rótulo de uma lista fechada.
2. **Escrever uma frase de abertura**, em agradecimento, despedida e menu. O código põe o resto.

Ele não escolhe o próximo passo, não chama ferramenta e não escreve fato nenhum. Sem chave,
o assistente funciona inteiro com regras e textos prontos.

## Ler a mensagem

```
mensagem
   |
   v
contexto e regras (src/nlu/rules.py)       sem rede, e dizem quais palavras decidiram
   |-- entenderam --> segue
   |-- não entenderam, e a frase tem número --> menu
   v
modelo (src/llm/gateway.py)                até 3 s por leitura, 4 s por mensagem
   |-- rótulo válido e com confiança --> segue
   v
menu
```

As regras se calam quando há dúvida. Uma palavra solta como "limite" não decide: elas exigem uma construção
em volta, como um pedido, uma pergunta de valor ou um motivo ([`constructions.py`](../src/nlu/constructions.py)).
O quanto isso acerta está na [referência técnica](DOCUMENTACAO-TECNICA.md#avaliação).

O modelo não é consultado:

- antes do login e no cadastro, onde se digitam CPF, nascimento e nome;
- no meio de uma pergunta de dado (renda, valor, moeda, sim ou não), que tem leitor próprio;
- em frase com número que as regras não entenderam. Perguntar de novo é melhor que um palpite sobre dinheiro.

Um rótulo do modelo abre um fluxo e nada mais. Um pedido de aumento lido por ele passa pela mesma política e
pelo mesmo cartão. "Tchau" lido por ele não encerra a conversa, porque sair apaga a demonstração do visitante.

## O que sai para o provedor

[`redaction.py`](../src/llm/redaction.py) troca CPF, ID do cliente, número de Social Security, data, CEP, e-mail,
telefone, cartão, senha e nome por etiquetas com o tipo, como `[CPF_1]`. Nenhum algarismo sai: para saber a
intenção não é preciso saber quanto.

Isso diminui o risco e não o zera. Um valor por extenso ("quinze mil") passa, e um nome incomum, em minúsculas e
fora de contexto, também. É por isso que os turnos de login e cadastro não chamam o modelo nem com os dados
mascarados.

Os prompts ficam em [`prompts.py`](../src/llm/prompts.py) e são constantes. A mensagem do cliente vai como dado,
em JSON, no papel de usuário. Mudou o texto de um prompt? Suba `PROMPT_VERSION`, que faz parte da chave do cache.

## Conferir a abertura

[`guard.py`](../src/llm/guard.py) é código, e não outro pedido ao modelo. A frase só passa se cada palavra
estiver em uma lista curta de cortesia no idioma do cliente. As listas de senha, link, contato e decisão servem
para explicar a recusa na tela, porque uma lista de proibições sempre esquece alguma coisa.

Se a frase não passa, o cliente recebe o texto do código e o registro do turno guarda o motivo. Uma resposta com
valor, decisão ou dado de cadastro nem chega ao modelo, e quem barra é o próprio gateway, para nenhum chamador
poder esquecer.

Comparar um texto inteiro com o original é outra pergunta, em [`rewrite_guard.py`](../src/llm/rewrite_guard.py).
Quem a faz é o laboratório da página "Como funciona", onde o visitante escreve no lugar do modelo, e o próprio chat,
como última conferência do texto que vai para a tela. As duas usam as mesmas regras
([`guard_rules.py`](../src/llm/guard_rules.py)). No laboratório há um limite conhecido: o guarda compara valores,
decisões e negações, e não entende a frase. Tirar o "úteis" de "2 dias úteis" passa. No chat isso não acontece,
porque o modelo não reescreve respostas.

## Quando o provedor falha

| Situação | O que acontece |
|---|---|
| Uma leitura passa de 3 s, uma abertura passa de 2 s, ou a mensagem soma 4 s | Segue sem o modelo |
| Três falhas seguidas | O disjuntor abre por 30 s. Depois, uma chamada de teste |
| O preferido caiu e há chave do outro | O outro responde na mesma mensagem |
| Resposta fora do formato, ou rótulo fora da lista | Conta como "não entendi" |
| Mais de 60 chamadas no minuto, somando todos | Só regras até o minuto virar |
| Orçamento de tokens do dia gasto | Só regras até a meia-noite, no horário UTC |

Disjuntor, orçamento e cache vivem em memória e zeram quando o processo reinicia. `/health/ready` diz se o
modelo está ligado e, se não, por quê.

## Configuração

| Variável | Padrão | O que é |
|---|---|---|
| `LLM_ENABLED` | `false` | Liga o modelo, se houver chave. O nome antigo, `USE_LANGCHAIN`, continua valendo |
| `LLM_PROVIDER` | `openai` | O preferido. O outro vira reserva se tiver chave |
| `LLM_MODEL` | `gpt-6-luna` | Modelo da OpenAI |
| `ANTHROPIC_MODEL` | `claude-haiku-5-5` | Modelo da Anthropic |
| `LLM_INTENT_TIMEOUT_SECONDS` | `3.0` | Espera por uma leitura |
| `LLM_HUMANIZE_TIMEOUT_SECONDS` | `2.0` | Espera por uma abertura |
| `LLM_TURN_DEADLINE_SECONDS` | `4.0` | Espera somada em uma mensagem |
| `LLM_MIN_CONFIDENCE` | `0.5` | Abaixo disto conta como "não entendi". É a confiança que o modelo declara, e não uma medida |
| `LLM_MAX_INPUT_CHARS` | `2000` | Corte da mensagem, dentro do gateway |
| `LLM_CALLS_PER_MINUTE` | `60` | Chamadas por minuto, somando todos os visitantes |
| `LLM_DAILY_TOKEN_BUDGET` | `300000` | Tokens por dia. Ver [o custo](CUSTO-DO-MODELO.md) |
| `LLM_BREAKER_FAILURES` | `3` | Falhas seguidas que abrem o disjuntor |
| `LLM_BREAKER_COOLDOWN_SECONDS` | `30` | Pausa antes da chamada de teste |

Um modelo aposentado que ainda esteja configurado é trocado pelo substituto, com um aviso no log. A tabela é
`RETIRED_MODELS`, em [`providers.py`](../src/llm/providers.py).

## O que falta medir

O repositório prova o que um modelo hostil **não** consegue fazer. Ele não diz o quanto um modelo de verdade
entende as mensagens que sobram das regras, nem como soam as aberturas que ele escreve.

O primeiro se mede com um comando e uma chave, em `OPENAI_API_KEY` ou `ANTHROPIC_API_KEY`:
`python scripts/eval_intents.py --llm --max-usd 0.50`. Ele pergunta ao modelo as 1.670 frases dos conjuntos, roda as
conversas e os ataques com o mesmo juiz dos modelos hostis e grava, na pasta `model` dentro de `evals`, um relatório com
a data, o modelo, as chamadas, os tokens, o custo, a latência (p50 e p95) e os totais de cada conjunto, sem nenhuma
frase. O gasto para no teto, e uma medição interrompida continua de onde parou, sem pagar de novo. No GitHub, é o workflow
[`measure-model.yml`](../.github/workflows/measure-model.yml), que só roda quando alguém pede. **Ainda não existe
nenhum resultado:** até aqui o comando só rodou contra um servidor falso, em
[`test_model_eval.py`](../tests/test_model_eval.py), que confere a conta, o teto e a retomada, e não a qualidade de
modelo nenhum. As aberturas continuam sem medida: saber se elas soam bem depende de alguém ler.

## Onde isto é conferido

- `test_uma_mensagem_usa_o_modelo_uma_vez` e `test_cliente_recebe_so_o_texto_do_codigo`, em
  [`test_llm_in_chat.py`](../tests/test_llm_in_chat.py): a conversa inteira com um modelo falso no lugar do real
- [`test_llm_gateway.py`](../tests/test_llm_gateway.py): prazos, reserva, orçamento, cache e formato
- [`test_llm_guard.py`](../tests/test_llm_guard.py): todo furo já encontrado no guarda virou um caso
- [`test_model_eval.py`](../tests/test_model_eval.py): a medição com um modelo de verdade, menos o modelo
- [`test_llm_redaction.py`](../tests/test_llm_redaction.py): o que não pode sair
- `test_so_os_adaptadores_importam_um_sdk_de_modelo`, em
  [`test_llm_architecture.py`](../tests/test_llm_architecture.py): a porta é uma só
