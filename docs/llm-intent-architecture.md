# Classificacao de Intencao: Regras + LLM

## Visao Geral

A classificacao de intencao (`LLMService.classify_intent`) e hibrida: **regras por palavra
inteira** respondem primeiro (0 ms, sem custo) e o **LLM** entra apenas quando as regras nao
tem resposta. Isso substitui o esquema anterior, em que o LLM era consultado primeiro para
tudo e as regras eram apenas fallback por substring.

## Motivacao

### Problemas anteriores
- Keywords por substring: "um" casava em "aumentar", "ha" em "tchau", "no" em "novo", "ia" em "dia"
- Nao existiam os intents `greeting`, `goodbye`, `confirm`, `reject`, `off_topic`; "sim"/"nao" eram
  tratados por listas separadas no orquestrador, tambem por substring
- Frases como "acho que nao precisa" nao eram reconhecidas como encerramento
- Cliente `ChatOpenAI` recriado a cada chamada e timeout de 8 s

### Resultado
- Regras resolvem a maioria das mensagens instantaneamente
- LLM cobre as frases sem palavra-chave, com timeout de 2 s e fallback
- Uma unica funcao (`classify_intent`) e usada pelo orquestrador e pelo agente de triagem

## Intents Suportados

| Intent | Descricao | Exemplos |
|--------|-----------|----------|
| `greeting` | Saudacao | "oi", "bom dia", "tudo bem" |
| `goodbye` | Encerrar conversa | "tchau", "era so isso", "pode encerrar" |
| `confirm` | Aceitar oferta | "sim", "pode ser", "vamos la", "beleza" |
| `reject` | Recusar oferta / cancelar | "nao", "depois", "agora nao", "cancelar" |
| `credit_limit` | Consultar limite/score | "qual meu limite", "quanto tenho disponivel" |
| `request_increase` | Solicitar aumento | "quero aumentar meu limite" |
| `exchange_rate` | Cotacao de moedas | "cotacao do dolar", "euro em reais", "USD" |
| `interview` | Atualizar perfil | "atualizar meus dados", "melhorar meu score" |
| `off_topic` | Assunto nao bancario: temas fechados por regra, conhecimento geral via LLM | "me conta uma piada", "quem descobriu o brasil" |
| `other` | Nao classificado (LLM) | - |

`classify_intent` retorna `None` quando nem regras nem LLM classificam; o orquestrador mostra o menu.

## Fluxo

```
mensagem
   |
   v
classify_with_rules()                          0 ms
   |  palavras-chave por intent bancario (palavra inteira, frases pesam 2)
   |  credit_limit + request_increase juntos -> request_increase
   |  um so intent com pontos -> retorna
   |  empate entre intents -> None (ambiguo)
   |  depois: goodbye -> reject/confirm -> greeting
   |
   |-- achou? -> retorna
   |
   v
LLMGateway.classify (src/llm/gateway.py)              ate 2 s por chamada, 3 s por turno
   |  cache por sha256 do texto inteiro + idioma + modelo + versao do prompt, com validade
   |  corte de tamanho -> retirada de identidade -> orcamento do dia -> disjuntor
   |  saida estruturada validada (IntentResult); fora do esquema, "other" ou duvida -> None
   |  falhou ou estourou o tempo -> provedor reserva, se houver chave -> None
   v
None
```

### Onde o LLM nao e consultado
- Dentro de fluxos de coleta (renda, valor, moeda, sim/nao): o dado e extraido por parser; se
  falhar, apenas regras decidem se o usuario quer sair ("cancelar", "tchau", outra intencao)
- Antes da autenticacao, no chat ou em `POST /triage/authenticate`: e onde se digita CPF, data e nome, entao nada desses turnos sai

## Prompts

Ficam em `src/llm/prompts.py` e sao constantes: nenhum dado do cliente entra no papel de sistema.
A mensagem vai no papel de usuario, como JSON, ja sem identidade. Mudou o texto de um prompt? Suba
`PROMPT_VERSION`, que faz parte da chave do cache.

## O que sai para o provedor

`src/llm/redaction.py` troca CPF, datas, CEP, e-mail, telefone, cartao, senha e nomes por etiquetas
com o tipo (`[CPF_1]`), nos dois idiomas. Depois dela nao sobra nenhum digito, nem o valor pedido.

E reducao de risco, nao garantia: um nome incomum, em minusculas e fora de contexto, passa. Por
isso os turnos de identidade nao chamam o modelo nem com os dados mascarados.

## Humanizacao: o modelo so escreve a abertura

O modelo sugere uma frase curta de cortesia no idioma do cliente, so para saudacao, agradecimento,
despedida e menu. Resposta com valor, decisao, recusa ou pergunta de cadastro nao chega ao modelo:
quem barra e o proprio gateway (`states_facts`), para nenhum chamador poder esquecer. O texto do
codigo e anexado letra por letra. `src/llm/guard.py` confere a frase:

- **Mundo fechado.** So passa palavra de um vocabulario curto de cortesia, e a frase precisa conter
  uma cortesia de fato ("obrigado", "de nada", "vamos ver"). As listas de senha, link,
  contato e decisao servem para explicar a recusa, nao para sustenta-la.
- **Rejeitou?** O cliente recebe o texto do codigo e o trace registra a regra e o trecho.
- **`check_rewrite`** usa o mesmo motor para conferir uma reescrita inteira (laboratorio da demo):
  compara valores e nao strings, nos dois formatos, mais decisao, negacao, pergunta e idioma.

Limite conhecido: o guarda compara o que a frase afirma, nao a entende. Omitir um detalhe sem numero
("uteis", em "2 dias uteis") ou trocar um pronome passa no laboratorio. No chat isso nao acontece,
porque o modelo nunca reescreve fatos.

## Quando o provedor falha ou custa demais

| Situacao | O que acontece |
|----------|----------------|
| Uma chamada passa de 2 s, ou o turno soma 3 s | Desiste e segue com regras e textos prontos |
| 3 falhas seguidas | O disjuntor abre por 30 s; depois, uma chamada de teste |
| Provedor principal fora e chave do outro presente | O outro responde no mesmo turno |
| Resposta de erro do provedor | A reserva de tokens volta para o orcamento; so estouro de tempo a gasta |
| Orcamento de tokens do dia gasto | Modelo desligado ate a virada (UTC), dito em `status()` |

Disjuntor, orcamento e cache vivem em memoria: zeram quando o servidor gratuito dorme.

## Configuracoes

| Variavel | Padrao | Descricao |
|----------|--------|-----------|
| `USE_LANGCHAIN` | `false` | Liga o LLM (precisa de chave do provedor) |
| `LLM_PROVIDER` | `openai` | Provedor preferido; o outro vira reserva se tiver chave |
| `LLM_MODEL` | `gpt-6-luna` | Modelo OpenAI |
| `ANTHROPIC_MODEL` | `claude-haiku-5-5` | Modelo Anthropic |
| `LLM_INTENT_TIMEOUT_SECONDS` | `2.0` | Timeout por chamada de classificacao |
| `LLM_HUMANIZE_TIMEOUT_SECONDS` | `2.0` | Timeout por chamada de abertura |
| `LLM_TURN_DEADLINE_SECONDS` | `3.0` | Tempo somado de modelo em um turno |
| `LLM_MAX_INPUT_CHARS` | `2000` | Corte aplicado dentro do gateway |
| `LLM_DAILY_TOKEN_BUDGET` | `300000` | Teto de tokens por dia (UTC) |
| `LLM_MIN_CONFIDENCE` | `0.5` | Abaixo disto conta como abstencao |
| `LLM_BREAKER_FAILURES` | `3` | Falhas seguidas que abrem o disjuntor |
| `LLM_BREAKER_COOLDOWN_SECONDS` | `30` | Pausa antes da chamada de teste |
| `INTENT_CACHE_MAX_SIZE` | `500` | Entradas no cache de intencoes |
| `INTENT_CACHE_TTL_SECONDS` | `3600` | Validade de cada entrada |

O `gpt-4o-mini`, padrao antigo, sai do ar em 14/01/2027. Se ele (ou outro modelo aposentado) estiver
configurado, o app usa o substituto indicado pelo provedor e avisa no log.

## O Que Permanece Rule-Based

| Funcao | Arquivo | Motivo |
|--------|---------|--------|
| `extract_monetary_value()` | value_extractor.py | Regex e mais preciso para numeros |
| `extract_currency_codes()` | value_extractor.py | Codigos ISO finitos; preserva a ordem ("dolar para real") |
| `extract_employment_type()` | value_extractor.py | Vocabulario fechado |
| `parse_boolean_response()` | text_normalizer.py | Sim/nao com negacao prevalecendo |
| `parse_date_from_text()` | text_normalizer.py | Formatos estruturados |
| `extract_cpf_from_text()` | text_normalizer.py | 11 digitos |

Todas usam `contains_word()` (palavra inteira) em vez de substring.

## Custo

O custo de cada chamada e calculado com os tokens que o provedor informa e a tabela de precos de
`src/llm/providers.py`, e sai no trace do turno. Precos conferidos em 30/12/2026, por milhao de tokens:

| Modelo | Entrada | Saida |
|--------|---------|-------|
| gpt-6-luna | US$ 0,10 | US$ 0,50 |
| claude-haiku-5-5 | US$ 0,10 | US$ 0,50 |

Com o teto padrao de 300 mil tokens, o pior dia possivel custa US$ 0,15 (se todos fossem de saida).

## Testes

- `tests/test_intent_rules.py`: tabela de frases -> intent, prioridade bancaria sobre sim/nao,
  empate -> `None`, correcoes de fronteira de palavra
- `tests/test_conversation_ux.py`: cenarios de conversa ponta a ponta sem LLM
- `tests/test_natural_language.py`: extratores e parser
- `tests/test_llm_*.py`: gateway, guarda, retirada de identidade, disjuntor e adaptadores, sem rede
- `tests/test_llm_architecture.py`: so `src/llm/providers.py` importa um SDK de modelo
