# Quanto o modelo custa

A economia que importa é não chamar. As regras leem a maior parte das mensagens sem rede, e uma mensagem
chama o modelo para uma coisa só, no máximo: ler a intenção ou escrever a abertura
([o que o modelo pode fazer](MODELO.md)).

A conta de uma chamada é aberta: os tokens que o provedor informa vezes a tabela de preços de
[`providers.py`](../src/llm/providers.py). Ela aparece embaixo de cada resposta, em "Como foi decidido", e a soma
sai em `/api/demo/metrics`. Preços conferidos em 30/12/2026, em dólar por milhão de tokens:

| Modelo | Entrada | Saída |
|---|---|---|
| `gpt-6-luna` | 0,10 | 0,50 |
| `claude-haiku-5-5` | 0,10 | 0,50 |

## O que limita a conta

| Freio | Onde | Efeito |
|---|---|---|
| Cache da intenção | [`gateway.py`](../src/llm/gateway.py) | A mesma mensagem não é lida duas vezes em uma hora. A chave é um hash do texto inteiro |
| Corte da entrada | `LLM_MAX_INPUT_CHARS` | Nenhuma mensagem manda mais de 2.000 caracteres |
| Corte da saída | `MAX_OUTPUT_TOKENS` | 200 tokens, que sobram para um rótulo ou uma frase |
| Chamadas por minuto | `LLM_CALLS_PER_MINUTE` | 60, somando todos. Uma rajada não gasta o dia em minutos |
| Orçamento do dia | `LLM_DAILY_TOKEN_BUDGET` | 300.000 tokens. Depois disso, só regras até a meia-noite UTC |

Com esse orçamento, o pior dia custa US$ 0,15: é o preço se todos os tokens fossem de saída. O orçamento vive em
memória e recomeça quando o processo reinicia, então ele limita um descuido, não um ataque persistente.

Cada chamada reserva o seu máximo antes de sair e acerta a diferença na volta. Uma chamada que estourou o tempo
continua contada, porque o provedor pode ter cobrado por ela. Uma que voltou com erro é devolvida.

## Quanto custa medir um modelo

Medir um modelo de verdade ([como](MODELO.md#o-que-falta-medir)) são cerca de 1.700 chamadas. Com os preços acima e a
estimativa por cima que o gateway usa para reservar tokens, as frases custam no máximo US$ 0,30. É uma conta, e não
um gasto observado. Quem garante o limite é `--max-usd`: cada chamada reserva o seu máximo antes de sair, e a que
passaria do teto não é feita.

## O que a primeira versão fazia

Ela chamava o modelo para ler a intenção e outra vez para reescrever a resposta, e economizava encurtando o
prompt: "Cliente:" virava "U:". Isso poupava poucos tokens por chamada e deixava as instruções mais difíceis de ler.

Pôr as regras na frente e trocar a reescrita por uma frase de abertura, só em respostas sem valor nem decisão,
tirou chamadas em vez de encolhê-las. O motivo da segunda troca foi segurança
([ADR 0002](adr/0002-opening-line-only.md)). A economia veio junto.
