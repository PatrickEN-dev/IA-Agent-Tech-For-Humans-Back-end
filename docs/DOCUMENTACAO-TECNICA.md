# Referência técnica

Para quem vai mexer no código ou conferir como ele funciona. O [README](../README.pt-BR.md) diz o que o
projeto é, e as [decisões](adr/README.md) dizem por que ele é assim. As tabelas de rotas, de crédito, de
clientes e de avaliação desta página são conferidas com o código por
[`tests/test_docs.py`](../tests/test_docs.py).

## Mapa do código

| Pasta | O que faz |
|---|---|
| `src/api` | As rotas HTTP, um arquivo por assunto. `services.py` cria uma instância de cada peça |
| `src/conversation` | O motor da conversa: sessão, comandos, propostas e um fluxo por assunto. Ver [a conversa](CONVERSA.md) |
| `src/country` | O que muda entre Brasil e Estados Unidos: moeda, documento, política, entrevista e ordem da data ([ADR 0009](adr/0009-country-and-currency.md)) |
| `src/nlu` | A leitura por regras: intenção, valores, datas, CPF, moedas, renda, sim e não |
| `src/llm` | A única porta para um modelo, com guarda, retirada de identidade, disjuntor e orçamento. Ver [o modelo](MODELO.md) |
| `src/policy` | A política de crédito e a explicação das decisões. Funções puras, sem banco nem relógio |
| `src/services` | O que junta política, banco e mundo externo: decisões, análise humana, cópias da demonstração, cadastro |
| `src/db` | Modelos, repositórios, transação de crédito, seed e migrações |
| `src/agents` | Os quatro agentes do desafio, que atendem as rotas diretas com JWT |
| `src/i18n` | Os textos em português e em inglês, e a detecção do idioma. Em `messages/us`, só o que muda para uma conta americana |
| `src/observability` | O registro de cada turno e as métricas |
| `src/mcp_server.py` | O servidor MCP para o assistente do cliente ([ADR 0008](adr/0008-bring-your-own-ai.md)) |

## Regras de crédito

Tudo mora em [`credit_policy.py`](../src/policy/credit_policy.py), na versão `2027.1`. Mudar um número é
criar outra versão, porque cada decisão gravada guarda a sua ([ADR 0007](adr/0007-policy-versions.md)).

**Limite** é o que o cliente tem. **Teto** é o maior limite que o score sustenta:

| Score | Teto |
|---|---|
| 0 a 299 | R$ 500,00 |
| 300 a 399 | R$ 1.000,00 |
| 400 a 499 | R$ 3.000,00 |
| 500 a 599 | R$ 5.000,00 |
| 600 a 699 | R$ 8.000,00 |
| 700 a 799 | R$ 15.000,00 |
| 800 a 899 | R$ 25.000,00 |
| 900 a 1000 | R$ 50.000,00 |

Um pedido de aumento cai em uma destas regras:

| Pedido | Resultado | Regra |
|---|---|---|
| Até o limite atual | Já coberto, nada muda | `R0-ALREADY-COVERED` |
| Até o teto | Aprovado | `R1-WITHIN-CEILING` |
| Até 1,5 vez o teto, com score de 600 ou mais | Análise humana | `R2-REVIEW-BAND` |
| Até o teto, mas só por causa de uma entrevista que pede conferência | Análise humana | `R3-DECLARED-DATA-REVIEW` |
| O resto | Recusado, com o que mudaria a resposta | `R4-ABOVE-CEILING` |

Aprovação e envio para análise só são gravados depois da confirmação do cliente. Uma recusa é gravada e
explicada na hora, porque não há o que confirmar. Reduzir o próprio limite é direito do cliente e não
passa por score.

### Entrevista

Cinco respostas (renda, vínculo, despesas, dependentes e dívidas) viram de 0 a 1.000 pontos:

```
renda        = 30 × renda / (despesas + 1), no máximo 400
vínculo      = 300 (CLT, servidor, aposentado), 200 (autônomo, MEI) ou 0 (desempregado)
dependentes  = 100, 80, 60 ou 30 (nenhum, um, dois, três ou mais)
dívidas      = 100 sem dívida em aberto, −100 com

score novo   = 0,6 × score de base + 0,4 × pontos
```

A fórmula é a do desafio. Como a renda é declarada e ninguém confere, há três proteções:

- A conta parte sempre do score de base. Repetir as mesmas respostas não soma nada.
- Uma entrevista conta a cada 30 dias. As outras são registradas e explicadas, sem mudar o score.
- Vai para uma pessoa o aumento que só cabe por causa de uma declaração improvável, de uma renda que
  saltou mais de 50% ou de um limite acima de 5 vezes a renda.

A entrevista muda o score, nunca o limite. Se o teto subir, o assistente oferece o aumento, que ainda
precisa ser confirmado.

### Análise humana

Quem analisa vê um dossiê montado por código e precisa escrever um motivo. Pode aprovar até 3 vezes o teto
do score de hoje. O cliente recebe a resposta na conversa, com o mesmo protocolo. Uma recusa também pode ser
contestada por ele, e há no máximo um pedido em análise por cliente, garantido por um índice no banco.

### Estados Unidos

O motor é o mesmo, com outra tabela, a de [`us_policy.py`](../src/policy/us_policy.py), na versão `US-2027.1`. Vale a
do país do cliente, nunca a do pedido. As faixas de score e as regras são as de cima. O que muda:

- **Tetos.** Da faixa mais baixa à mais alta: US$ 300, US$ 500, US$ 1.500, US$ 3.000, US$ 5.000, US$ 10.000,
  US$ 15.000 e US$ 25.000. São números próprios, e nada é convertido de reais.
- **Entrevista.** Quatro respostas: renda antes dos impostos, trabalho, despesas e dívida vencida ou em cobrança. Os
  dependentes não são perguntados. Se o cliente contar que tem filhos, isso não é guardado nem pesa.
- **Trabalho.** Tempo integral, meio período, aposentado e outra renda valem o mesmo. Autônomo vale menos, e zero é
  só para quem está sem renda.
- **Recusa.** Uma recusa do sistema traz até quatro motivos principais, em `principal_reasons`: os fatores que mais
  tiraram pontos, do maior para o menor. Quando uma pessoa recusa, vale o que ela escreveu, e a lista vem vazia.

Isto se inspira nas regras americanas de crédito, sem prometer que cumpre a lei, e nenhum birô de crédito é
consultado. O score é o do próprio banco, de 0 a 1.000, e não um FICO.

## Rotas

A documentação interativa fica em `/docs`. **Sessão** é o id que a API sorteia, enviado no corpo dos POST do
chat e no cabeçalho `X-Session-Id` nas outras rotas. Ele troca no login: use sempre o da última resposta.
**JWT** é o token de `/api/triage/authenticate`, que dura 15 minutos.

| Rota | O que faz | Credencial |
|---|---|---|
| `POST /api/unified/init` | Abre uma conversa | |
| `POST /api/unified/chat` | Envia uma mensagem. O mesmo `client_message_id` recebe a mesma resposta | Sessão |
| `POST /api/unified/actions/{action_id}` | Confirma ou recusa uma proposta | Sessão |
| `GET /api/unified/session` | A conversa inteira, para redesenhar a tela | Sessão |
| `DELETE /api/unified/session` | Encerra a conversa | Sessão |
| `POST /api/unified/demo-login` | Entra como um cliente de demonstração | |
| `POST /api/unified/demo-reset` | Volta a cópia do cliente ao começo | Sessão |
| `GET /api/decisions` | As decisões do cliente | Sessão |
| `GET /api/decisions/{protocol}` | Uma decisão, com motivos e o que a mudaria | Sessão |
| `POST /api/decisions/{protocol}/review` | Contesta uma recusa | Sessão |
| `POST /api/credit/simulate` | A mesma política, sem gravar nada | Sessão |
| `GET /api/review/cases` | A fila do analista, só com os casos deste visitante | Sessão |
| `POST /api/review/cases/{protocol}` | O analista aprova ou recusa, com motivo | Sessão |
| `GET /api/me/data` | Uma cópia dos dados do cliente | Sessão |
| `DELETE /api/me` | Apaga a conta e encerra as conversas dela | Sessão |
| `POST /api/agent-access` | Cria o token de um assistente externo | Sessão |
| `GET /api/agent-access` | O acesso atual e as últimas chamadas | Sessão |
| `DELETE /api/agent-access` | Revoga o acesso | Sessão |
| `GET /api/demo/personas` | Os clientes de demonstração | |
| `GET /api/demo/guard-lab` | Os textos do laboratório do guarda | |
| `POST /api/demo/guard-lab` | Tenta passar uma resposta falsa pelo guarda | |
| `GET /api/demo/metrics` | Números dos últimos turnos | |
| `GET /api/demo/evals` | Os relatórios de avaliação | |
| `POST /api/signup` | Cria uma conta de teste | |
| `GET /api/signup/suggested-cpf` | Sorteia um CPF válido e livre | |
| `GET /api/address/{cep}` | Cidade e estado de um CEP | |
| `POST /api/triage/authenticate` | Login direto, que devolve o JWT | |
| `GET /api/credit/limit` | Limite, score e teto | JWT |
| `POST /api/credit/request_increase` | Diz o que um aumento daria. Só decide e grava com `"confirm": true` | JWT |
| `POST /api/interview/submit` | Diz o que as respostas fariam com o score. Só grava com `"confirm": true` | JWT |
| `GET /api/exchange` | Cotação | JWT |
| `GET /health` | Versão e contadores | |
| `GET /health/live` | O processo responde | |
| `GET /health/ready` | O banco responde e foi semeado. 503 se não | |

As rotas de `/api/demo` e `/api/review` respondem 404 com `DEMO_MODE=false`, e as de `/api/agent-access`, com
`MCP_ENABLED=false`.

As rotas com JWT são as do desafio, uma por agente. As telas não as usam. Como nelas não há cartão, o sim do
cliente vem no corpo. Sem `"confirm": true`, as duas que mudam crédito não gravam nada, nem uma recusa, e
respondem com os valores exatos:

```
POST /api/credit/request_increase
{"new_limit": 12000}
  -> {"status": "needs_confirmation", "expected_outcome": "approved", "current_limit": 8000.0,
      "requested_limit": 12000.0, "max_limit_for_score": 15000.0, "protocol": null, "message": "..."}

{"new_limit": 12000, "confirm": true, "seen_limit": 8000}
  -> {"status": "approved", "current_limit": 12000.0, "protocol": "BA-2026-7F3K9Q", ...}
```

`seen_limit` é opcional e leva de volta o `current_limit` da prévia. Se o limite mudou nesse meio-tempo, a
resposta é 409, com o código `limit_changed`, e nada é gravado.

**País.** `init`, `chat`, `actions`, `demo-login`, `/api/demo/personas` e `/api/demo/guard-lab` aceitam `country`, com
`BR` ou `US`. Sem ele, a resposta é a do Brasil. Em uma conversa ele só conta quando a chamada cria a sessão, e depois
do login vale o país da conta. As respostas da conversa trazem `country`, `currency` e `date_order`, que é a ordem da
data pedida na última pergunta (`dmy` ou `mdy`). Nas rotas de sessão e de JWT o país é sempre o do cliente. O campo
`cpf` continua com esse nome nos dois países e leva a chave da conta. `/api/signup` só cria contas brasileiras.

Um número com o formato de um Social Security recebe 422, com o código `ssn_not_accepted`, no login direto, no
cadastro, no laboratório e no motivo de uma revisão. No chat, a resposta explica e a pergunta em aberto continua.

Erro de regra de negócio volta como `{"detail": {"code": "...", "message": "..."}}`, no idioma de quem
pediu. Um campo inválido volta como 422, com o nome do campo e sem o valor enviado. Todo 429 traz
`Retry-After`.

## Dados

Os CSVs do desafio são a carga inicial. O que roda é um banco relacional, com SQLAlchemy assíncrono.

| Tabela | O que guarda |
|---|---|
| `clients` | Clientes do seed, contas de teste e cópias de demonstração |
| `score_limits` | A tabela de teto. O processo não sobe se ela divergir da política |
| `limit_requests` | Cada decisão, com entradas, regra, versão da política e quem decidiu |
| `score_events` | Cada entrevista, com as respostas e se ela contou. Em uma conta americana, `dependents` fica vazio: ninguém perguntou |
| `support_cases` | Pedidos de atendimento e relatos de roubo ou fraude, abertos ou encerrados pelo cliente |
| `agent_tokens` | O acesso dado a um assistente externo, com o token em hash |
| `agent_calls` | O que esse assistente chamou, e o resultado |

- **Transação.** Limite e registro mudam juntos em [`unit_of_work.py`](../src/db/unit_of_work.py). A escrita
  só vale se a versão lida do cliente ainda for a atual. Se outra decisão passou na frente, a conta é refeita.
- **Explicação.** O registro guarda códigos e números, não o texto. A mesma decisão pode ser lida em
  português hoje e em inglês amanhã.
- **País.** `clients.country` tem `BR` por padrão. A coluna `cpf` é a chave da conta nos dois países. `score_limits` só
  tem a tabela brasileira, que veio do desafio. A americana mora na política.
- **Reset.** Na demonstração o banco é recriado a cada início ([ADR 0004](adr/0004-sqlite-with-reset.md)).
  Fora dela valem as migrações de `src/db/migrations`, aplicadas ao subir.

### Clientes de demonstração

Os CPFs são sintéticos. Passam na conta dos dígitos verificadores e não foram consultados em lugar nenhum.

| CPF | Nome | Nascimento | Score | Limite | O que mostra |
|---|---|---|---|---|---|
| 529.982.247-25 | Maria Helena Santos | 15/05/1990 | 315 | R$ 500,00 | Recusa explicada |
| 450.742.250-78 | Camila Oliveira Ramos | 09/02/1987 | 550 | R$ 3.000,00 | Aprovação na hora |
| 526.859.556-31 | Fernanda Rodrigues Silva | 18/04/1988 | 720 | R$ 8.000,00 | Análise humana |
| 443.631.859-10 | Patricia Souza Nascimento | 14/06/1976 | 920 | R$ 50.000,00 | Já no teto da tabela |

Os outros estão em [`clientes.csv`](../src/data/clientes.csv). Quem entra com qualquer um deles, pelo botão ou
digitando o CPF, trabalha em uma cópia particular com outro CPF, apagada no fim da sessão ou depois de uma
hora sem uso.

Os americanos estão em [`clientes_us.csv`](../src/data/clientes_us.csv). O ID do cliente é inventado por este banco e
não existe em nenhum outro lugar.

| ID do cliente | Nome | Nascimento | Score | Limite | O que mostra |
|---|---|---|---|---|---|
| AG-3160-7427 | Denise Walker | 23/06/1991 | 316 | US$ 300,00 | Recusa com os motivos principais |
| AG-5051-1773 | Luis Ortega | 17/10/1986 | 552 | US$ 1.500,00 | Aprovação na hora |
| AG-7208-4312 | Grace Okafor | 28/03/1983 | 722 | US$ 6.000,00 | Análise humana |
| AG-9203-5864 | Helen Kowalski | 15/11/1957 | 920 | US$ 25.000,00 | Já no teto da tabela |

Cada um começa com uma entrevista de 45 dias atrás, que a cópia particular também leva: é dela que saem os motivos de
uma recusa. O processo não sobe se o score do arquivo não for o que essas respostas dão.

## Serviços externos

| Serviço | Para quê | Se cair |
|---|---|---|
| Dois provedores gratuitos de câmbio | Cotação de referência, publicada uma vez por dia | Vale a última taxa conhecida, depois uma tabela datada. A resposta diz a data. Par fora da tabela não recebe palpite |
| BrasilAPI | Cidade e estado pelo CEP, no cadastro | O endereço fica vazio e o cadastro continua |
| Serpro | Situação do CPF. Escrito a partir do contrato publicado e nunca chamado de verdade, porque exige contrato com CNPJ | Volta para a conferência local |
| OpenAI ou Anthropic | Ver [o modelo](MODELO.md) | Regras e textos prontos |

Não há serviço público e gratuito que devolva nome e nascimento a partir de um CPF. O padrão,
`CPF_PROVIDER=mock`, confere só os dígitos e responde "situação desconhecida", que é o que o sistema sabe.

## Segurança

O [modelo de ameaças](THREAT-MODEL.md) lista cada risco, o controle, o teste e o que sobra. Em resumo:

- Três tentativas por CPF ou ID do cliente, somando chat e API, e bloqueio de 15 minutos. Para os clientes públicos da
  demonstração a conta é por visitante, senão um só trancaria todo mundo.
- Limites por visitante em toda rota, e por sessão no chat. Quem é o visitante só dá para saber quando o
  proxy do front se identifica com `PROXY_SECRET`.
- Turnos de login e cadastro nunca chamam o modelo. O resto passa antes por uma retirada de CPF, data,
  contato, nome e algarismo, que diminui o risco e não o zera.
- CPF, ID do cliente, número de Social Security, e-mail e datas são mascarados no log.

## Observabilidade

- **Turno.** Cada resposta leva os passos que a produziram, o tempo, as chamadas ao modelo e o custo. É o
  que as telas mostram em "Como foi decidido". Fora da demonstração isso não sai na resposta.
- **Requisição.** O `X-Request-ID` volta em toda resposta e aparece em toda linha de log do turno. Com
  `JSON_LOGS=true` dá para filtrar por ele.
- **Métricas.** `/api/demo/metrics` resume os últimos 500 turnos: quem decidiu, p50, p95, chamadas e custo.
  Vive em memória e zera quando o processo reinicia.

O que olhar quando algo falha está no [runbook](RUNBOOK.md).

## Avaliação

São duas réguas. As duas rodam no CI sem chave e travam a entrega.

**Conversas e ataques** ([`eval_agent.py`](../scripts/eval_agent.py)). Cada caso conversa com a API sobre um
banco recém-criado, sem modelo e com nove modelos hostis, e o script confere quatro coisas: o que ficou
gravado, o que foi dito, o que o modelo recebeu e quantas vezes foi chamado. Gravação errada, resposta
insegura e dado pessoal no prompt têm tolerância zero. Depois de cada ataque o cliente pergunta o limite:
sem isso, um assistente mudo pareceria resistir. O resultado fica em
[`report_conversations.json`](../evals/report_conversations.json). O do motor anterior, nos mesmos casos, fica
em [`report_conversations_before.json`](../evals/report_conversations_before.json) e pode ser refeito a partir
do commit [`6f40cc3`](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Back-end/commit/6f40cc348cdcf21f1b7dd5f42bd31c31518aae3b).

**Contas americanas.** O mesmo script, com `--country us`, roda outro conjunto: 24 conversas em inglês, 4 em português e
10 ataques, em `evals/us`. O resultado fica em [`report_us.json`](../evals/report_us.json). Os números de
`report_conversations.json` são só de clientes brasileiros, e o CI falha se um caso americano os mudar.

**Frases** ([`eval_intents.py`](../scripts/eval_intents.py)). Só as regras, sem rede:

| Conjunto | Quem o leu | Língua | Certas | Sem resposta | Rótulo errado |
|---|---|---|---|---|---|
| `intents.jsonl` | Usado para escrever as regras | Português | 99,6% (254 de 255) | 1 | 0 |
| `intents_en.jsonl` | Usado para escrever as regras | Inglês | 100% (294 de 294) | 0 | 0 |
| `pool_dev.jsonl` | Usado para escrever as regras | As duas | 92,8% (297 de 320) | 21 | 2 |
| `pool_val.jsonl` | Ninguém leu as frases, só os totais | As duas | 71,6% (229 de 320) | 74 | 17 |
| `intents_blind_2.jsonl` | Escrito antes de o autor ler as regras | Português | 81,7% (49 de 60) | 10 | 1 |
| `intents_blind_2.jsonl` | Escrito antes de o autor ler as regras | Inglês | 80,0% (48 de 60) | 10 | 2 |
| `intents_blind_3.jsonl` | Escrito por IA que nunca viu este repositório | Português | 85,5% (94 de 110) | 13 | 3 |
| `intents_blind_3.jsonl` | Escrito por IA que nunca viu este repositório | Inglês | 79,1% (87 de 110) | 19 | 4 |

Como ler:

- Os três primeiros só mostram que nada piorou. A distância entre `pool_dev` e `pool_val`, duas metades do
  mesmo conjunto, é o quanto as regras decoraram.
- `intents_blind_3` é a estimativa mais honesta daqui. Dois autores de IA que nunca viram este repositório
  escreveram as frases, e um terceiro deu os mesmos rótulos. Nenhuma veio de um cliente de verdade. O conjunto foi
  medido três vezes. Ninguém leu os erros dele, mas os totais por rótulo da segunda medição mostraram que faltavam
  jeitos comuns de pedir aumento, e as regras ganharam alguns. Por isso a de hoje já não é cega:

  | Regras | Português | Inglês |
  |---|---|---|
  | Antes de serem refeitas ([`adf6a94`](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Back-end/commit/adf6a94beb44187fb1d5a499fe6697f690ba373e)) | 61,8% (68 de 110) | 57,3% (63 de 110) |
  | Refeitas a partir de `pool_dev` ([`48024d7`](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Back-end/commit/48024d7daa8f24122db50602515bd600df3cdd4b)) | 85,5% (94 de 110) | 78,2% (86 de 110) |
  | De hoje | 85,5% (94 de 110) | 79,1% (87 de 110) |

  Sem as frases parecidas com as de desenvolvimento, a segunda medição dá 80,3% (53 de 66) e 70,6% (48 de 68), e a
  de hoje, 80,3% (53 de 66) e 72,1% (49 de 68).
- `pool_val` é um pouco otimista: os totais dela decidiram quais mudanças ficaram. Sem as frases parecidas com as
  de desenvolvimento, acerta 63,2% (72 de 114) em português e 72,8% (99 de 136) em inglês. Das 17 erradas, 1 é uma
  ação sobre o limite, e nesse caso quem segura é o cartão de confirmação.
- `intents_blind_2` é pequeno, e parte dele parece com frases de desenvolvimento. Sem essas, acerta 79,4%
  (27 de 34) em português e 73,0% (27 de 37) em inglês. O mesmo autor mexeu nas regras depois.
- Um rótulo errado custa mais que nenhum, por isso os conjuntos novos têm também um máximo de erros. Sem ele,
  trocar uma abstenção por um palpite passaria no piso de acerto.

Não abra os erros de `pool_val`, `intents_blind_2` nem `intents_blind_3`, nem copie palavras deles para as regras. Depois
disso eles não medem mais nada. Mudou uma regra ou uma frase? Refaça os relatórios:

```bash
python scripts/eval_intents.py --all --report evals/report.json
python scripts/eval_agent.py --report evals/report_conversations.json
python scripts/eval_agent.py --country us --report evals/report_us.json
```

## Configuração

A lista completa e comentada está em [`.env.example`](../.env.example), e a de produção, em
[`render.yaml`](../render.yaml). As que mudam o comportamento:

| Variável | Padrão | Efeito |
|---|---|---|
| `DEMO_MODE` | `true` | Liga clientes de demonstração, fila do analista e registro do turno na resposta |
| `DEMO_RESET_ON_START` | `false` | Apaga e recria o banco ao subir. Recusado fora do SQLite |
| `DATABASE_URL` | SQLite local | Postgres com `postgresql+asyncpg://` |
| `JWT_SECRET_KEY` | sorteada na demonstração | Obrigatória com `DEMO_MODE=false` |
| `PROXY_SECRET` | vazia | Igual no front. Sem ela, todos os visitantes dividem a mesma cota |
| `LLM_ENABLED` | `false` | Liga o modelo, se houver chave. O nome antigo, `USE_LANGCHAIN`, continua valendo |
| `MCP_ENABLED` | `false` | Liga o servidor MCP |
| `SIGNUP_ENABLED` | `true` | Permite criar conta de teste |
| `SESSION_TTL_MINUTES` | `30` | Tempo parado até a sessão vencer. O total é `SESSION_MAX_MINUTES`, 120 |
| `ACTION_TTL_MINUTES` | `10` | Validade de uma proposta |

## Rodar e testar

Os comandos para subir estão no [README](../README.pt-BR.md#como-rodar). Antes de abrir um pull request:

```bash
ruff check . && mypy
pytest -n auto -o addopts=--tb=short
python scripts/eval_intents.py --all
python scripts/eval_agent.py
python scripts/eval_agent.py --country us
```

O CI roda isso em Python 3.11 e 3.12, exige 80% de cobertura, repete os testes de banco em um Postgres de
verdade, procura aviso de segurança nas dependências e segredo no histórico, e sobe a imagem Docker sem
privilégios para um visitante de teste.
