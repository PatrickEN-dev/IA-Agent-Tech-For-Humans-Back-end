# Documentacao Tecnica - Agente Bancario Inteligente

## Visao Geral

O **Agente Bancario Inteligente** é um sistema de atendimento digital que utiliza Inteligencia Artificial para simular um atendente bancario virtual. O sistema oferece servicos como autenticacao, consulta de limite de credito, solicitacao de aumento, cotacao de moedas e entrevista financeira para atualizacao de score.

---

## Arquitetura do Sistema

```
┌─────────────────────────────────────────────────────────────────┐
│                         Cliente (Frontend)                        │
│                 Next.js (chat) / API Consumer                     │
└───────────────────────────┬─────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────────┐
│                         API Layer                                 │
│                   FastAPI (src/api/*_routes.py)                   │
│         Endpoints REST com validacao via Pydantic                 │
└───────────────────────────┬─────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────────┐
│                      Motor da conversa                            │
│              (src/conversation: engine, dispatcher, flows)        │
│    Sessao, idioma, propostas e um fluxo por assunto               │
└───────────────────────────┬─────────────────────────────────────┘
                            │
        ┌───────────────────┼───────────────────┐
        │                   │                   │
        ▼                   ▼                   ▼
┌──────────────┐   ┌──────────────┐   ┌──────────────┐
│   Triagem    │   │   Credito    │   │  Entrevista  │
│   Agent      │   │   Agent      │   │    Agent     │
└──────────────┘   └──────────────┘   └──────────────┘
        │                   │                   │
        ▼                   ▼                   ▼
┌─────────────────────────────────────────────────────────────────┐
│                       Service Layer                               │
│  AuthService │ DecisionService │ LLMService │ SignupService │ ...│
└───────────────────────────┬─────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────────┐
│                        Data Layer                                 │
│  Repositorios -> SQLAlchemy async -> SQLite / Postgres           │
│  clients | score_limits | limit_requests | score_events          │
└─────────────────────────────────────────────────────────────────┘
```

---

## Como Rodar o Projeto

### Pre-requisitos

- Python 3.11 ou superior
- pip (gerenciador de pacotes Python)
- Git

### Instalacao Passo a Passo

```bash
# 1. Clone o repositorio
git clone <url-do-repositorio>
cd IA-Agent-Tech-For-Humans-Back-end

# 2. Crie e ative um ambiente virtual
python -m venv venv

# Windows
.\venv\Scripts\activate

# Linux/Mac
source venv/bin/activate

# 3. Instale as dependencias
pip install -r requirements.txt

# 4. Configure as variaveis de ambiente
cp .env.example .env
# Edite o arquivo .env conforme necessario
```

### Executando o Backend (API)

```bash
python app.py
```

A API estara disponivel em: `http://localhost:8000`
Documentacao Swagger: `http://localhost:8000/docs`

### Executando o Frontend (Next.js)

O front-end fica no repositorio `IA-Agent-Tech-For-Humans-Front-end`:

```bash
npm install
cp .env.example .env.local   # BACKEND_URL=http://localhost:8000
npm run dev
```

Interface disponivel em: `http://localhost:3000`

### Usando Docker

```bash
# Build da imagem
docker build -t agente-bancario .

# Executar container
docker run -p 8000:8000 agente-bancario

# Ou usando docker-compose
docker-compose up -d
```

---

## Logica do Agente

### Motor da conversa (`src/conversation`)

`ConversationEngine` atende uma mensagem por vez em cada sessao, `Dispatcher` decide de quem ela e, e
um fluxo por assunto responde. Os porques estao em
[arquitetura-hibrida-v2.md](arquitetura-hibrida-v2.md).

| Fluxo | Arquivo | Estados |
|---|---|---|
| Login | `flows/auth.py` | `collecting_cpf`, `collecting_birthdate` |
| Cadastro | `flows/signup.py` | `signup_name`, `signup_birthdate`, `signup_cpf`, `signup_cep` |
| Limite, aumento e reducao | `flows/credit.py` | `credit_increase_flow`, `credit_flow` |
| Por que, andamento, revisao e desistencia | `flows/decisions.py` | (um turno) |
| Entrevista | `flows/interview.py` | `interview_income` ... `interview_debts`, `interview_confirm` |
| Cambio | `flows/exchange.py` | `exchange_from`, `exchange_to` |
| Atendente e casos urgentes | `flows/support.py` | (um turno) |
| Dados do cliente | `flows/my_data.py` | (um turno) |

Fora de um fluxo a sessao esta em `authenticated`, ou em `goodbye` depois da despedida. Os nomes sao
os de `State`, em `src/conversation/session.py`, e fazem parte do contrato com o front.

### Agentes Especializados

#### 1. Agente de Triagem (triagem.py)

**Responsabilidade**: Autenticacao do usuario

**Funcionamento**:
1. Recebe CPF do usuario (com ou sem formatacao)
2. Normaliza o CPF (remove pontos e tracos)
3. Valida os digitos verificadores (`src/utils/cpf.py`) antes de consultar a base
4. Busca o cliente no repositorio
4. Valida data de nascimento
5. Gera token JWT em caso de sucesso
6. Controla tentativas (maximo 3)

**Deteccao de Intencao**:
- Regras por palavra inteira primeiro (0 ms); LLM (se configurado) apenas quando as regras nao classificam
- Intents: `credit_limit`, `request_increase`, `exchange_rate`, `interview`, `greeting`, `goodbye`, `confirm`, `reject`, `off_topic`
- Detalhes em `docs/llm-intent-architecture.md` e `docs/arquitetura-hibrida-v2.md`

#### 2. Agente de Credito (credito.py)

**Responsabilidade**: Consulta e aumento de limite

**Funcionamento - Consulta**:
1. Recebe CPF do token JWT
2. Busca score do cliente
3. Le o limite concedido, persistido no cliente
4. Consulta a faixa de score para o teto que aquele score sustenta
5. Retorna limite atual, score e teto. Nao existe "disponivel": o MVP nao tem
   extrato de compras, e um percentual fixo seria um numero inventado

**Funcionamento - Aumento**:
1. Recebe o valor solicitado
2. Compara com o limite atual e com o teto da faixa de score
3. Ate o teto: aprovado, e o limite persistido passa a ser o valor pedido. Se a faixa
   depende de uma entrevista com algo a conferir (renda que saltou, despesa quase zero,
   respostas mais recentes piores), vai para uma pessoa
4. Entre o teto e 1,5x o teto, com score >= 600: `pending_review` (registrado,
   limite inalterado). Quem analisa pode aprovar ate 3x o teto do score de hoje
5. Acima disso: negado. A entrevista so e oferecida a quem ela pode ajudar
6. Registra o pedido na tabela `limit_requests` com o motivo da decisao e o score
   do momento

#### 3. Agente de Entrevista (entrevista.py)

**Responsabilidade**: Coleta de dados financeiros e calculo de score

**Dados Coletados**:
- Renda mensal
- Tipo de emprego (CLT, Autonomo, MEI, Publico, Aposentado, Desempregado)
- Despesas mensais
- Numero de dependentes
- Existencia de dividas

**Calculo do Score**:
```python
componente_renda = (renda / (despesas + 1)) * 30
componente_emprego = PESO_EMPREGO[tipo]  # 0 a 300 pontos
componente_dependentes = PESO_DEPENDENTES[quantidade]  # 30 a 100 pontos
componente_dividas = PESO_DIVIDAS[tem_dividas]  # -100 ou +100

pontos = clamp(soma_componentes, 0, 1000)  # componente_renda vale no maximo 400

# 60% do historico e 40% da entrevista, sempre a partir do score de base
score_final = 0.6 * score_base + 0.4 * pontos
```

A entrevista muda o score e nunca o limite. Ela conta uma vez a cada 30 dias: antes disso as
respostas ficam registradas (`recorded_only`) e o score nao muda.

#### 4. Agente de Cambio (cambio.py)

**Responsabilidade**: Cotacao de moedas em tempo real

**Funcionamento**:
1. Recebe moeda de origem e destino
2. Consulta API externa (exchangerate-api.com)
3. Retorna taxa de conversao atualizada
4. Implementa cache de 5 minutos
5. Se os provedores falharem, usa uma tabela datada, avisa que o valor e aproximado e so
   volta a consultar a API depois de 30 segundos. Moeda fora da tabela nao recebe palpite

**Moedas Suportadas**: BRL, USD, EUR, GBP, JPY, ARS, CNY, CHF, CAD, AUD, MXN

---

## Rotas da API

### Endpoints Publicos

| Metodo | Rota | Descricao |
|--------|------|-----------|
| `GET` | `/health` | Health check (versao e se o LLM esta ativo) |
| `GET` | `/health/live` | O processo responde |
| `GET` | `/health/ready` | Banco semeado e respondendo (503 se nao) |
| `POST` | `/triage/authenticate` | Autentica usuario |
| `POST` | `/unified/init` | Abre uma conversa |
| `POST` | `/unified/chat` | Envia uma mensagem |
| `POST` | `/unified/actions/{id}` | Confirma ou recusa uma proposta. Repetir nao grava duas vezes |
| `GET` | `/unified/session` | A conversa inteira, para redesenhar a tela |

### Endpoints Protegidos (requerem JWT)

| Metodo | Rota | Descricao |
|--------|------|-----------|
| `GET` | `/credit/limit` | Consulta limite de credito |
| `POST` | `/credit/request_increase` | Solicita aumento de limite |
| `POST` | `/interview/submit` | Submete entrevista financeira |
| `GET` | `/exchange` | Consulta cotacao de moedas |

### Detalhamento das Rotas

#### POST /triage/authenticate

**Request**:
```json
{
  "cpf": "123.456.789-01",
  "birthdate": "1990-05-15",
  "user_message": "quero ver meu limite"
}
```

**Response (sucesso)**:
```json
{
  "authenticated": true,
  "token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "redirect_intent": "credit_limit",
  "remaining_attempts": 3
}
```

**Response (falha)**:
```json
{
  "authenticated": false,
  "token": null,
  "redirect_intent": null,
  "remaining_attempts": 2
}
```

#### GET /credit/limit

**Headers**: `Authorization: Bearer <token>`

**Response**:
```json
{
  "cpf": "12345678909",
  "current_limit": 5000.0,
  "max_limit_for_score": 15000.0,
  "score": 750
}
```

#### POST /credit/request_increase

**Headers**: `Authorization: Bearer <token>`

**Request**:
```json
{
  "new_limit": 20000.0
}
```

**Response (aprovado)**:
```json
{
  "cpf": "12345678909",
  "requested_limit": 20000.0,
  "status": "approved",
  "message": "Seu pedido de aumento foi aprovado!",
  "offer_interview": false
}
```

**Response (negado)**:
```json
{
  "cpf": "12345678909",
  "requested_limit": 50000.0,
  "status": "denied",
  "message": "Infelizmente nao podemos aprovar este valor.",
  "offer_interview": true,
  "interview_message": "Gostaria de atualizar seu perfil financeiro para aumentar suas chances?"
}
```

#### POST /unified/chat

**Request**:
```json
{
  "session_id": "id-da-ultima-resposta",
  "message": "Meu CPF é 123.456.789-01"
}
```

**Response** (os campos principais; todos estao em `src/models/chat_schemas.py`):
```json
{
  "session_id": "id-sorteado-pelo-servidor",
  "revision": 4,
  "message": "Obrigado! Agora preciso da sua data de nascimento.",
  "message_id": "k3Jw0c1n",
  "state": "collecting_birthdate",
  "authenticated": false,
  "account": null,
  "locale": "pt-BR",
  "current_agent": "triage",
  "expects": "date",
  "pending_offer": null,
  "proposed_action": null,
  "decision": null,
  "token": null
}
```

O `session_id` troca no login: use sempre o da ultima resposta.

---

## Integracao com LLM

### Modos de Operacao

O sistema suporta dois modos de classificacao de intencao:

#### 1. Modo LangChain (USE_LANGCHAIN=true)

- Usa OpenAI (gpt-6-luna) ou Anthropic (claude-haiku-5-5); com as duas chaves, uma e reserva da outra
- Saida estruturada e validada; resposta fora do formato conta como abstencao
- Toda chamada passa por `src/llm/gateway.py` (ver `docs/llm-intent-architecture.md`)
- Fallback automatico para regras se a API falhar

#### 2. Modo Regras (USE_LANGCHAIN=false)

- Classificacao por palavras-chave (palavra inteira, sem falsos positivos de substring)
- Sem dependencias externas
- Ideal para ambientes sem acesso a API

Mesmo com o LLM ligado, as regras rodam primeiro e o LLM so e consultado quando elas nao
classificam a mensagem. Cada mensagem usa o LLM no maximo uma vez: ou ele le a intencao, ou ele
escreve a abertura. A chamada tem timeout curto (2 s, ou 3 s somados com o provedor reserva) e
cai no modo regras/templates automaticamente.

### Humanizacao de Respostas

O modelo escreve so uma frase curta de abertura. Os fatos sao anexados pelo codigo, sem alteracao:

```
Obrigado pela mensagem.                              <- modelo, conferido pelo guarda

Seu limite atual e de R$ 15.000,00.                  <- codigo
```

---

## Persistencia de Dados

### Banco relacional

Os CSVs do desafio deixaram de ser o banco e passaram a ser o **seed**. O que roda e
SQLAlchemy 2 async: `aiosqlite` local, `asyncpg` em producao, selecionado por
`DATABASE_URL`.

| Tabela | Descricao |
|--------|-----------|
| `clients` | Clientes: cpf, nome, nascimento, score, limite_atual, origem, is_demo_persona |
| `score_limits` | Faixas de score e o teto de limite de cada uma |
| `limit_requests` | Cada pedido de aumento, com status, motivo e o score do momento |
| `score_events` | Historico de mudanca de score, com a origem (entrevista, manual) |
| `support_cases` | Pedidos de atendimento humano e casos urgentes, abertos ou encerrados pelo cliente |
| `agent_tokens` / `agent_calls` | Acesso dado a um assistente externo e o que ele fez |

### Camada de repositorios

Os agentes nunca importam SQLAlchemy: eles falam com `ClientRepository`,
`DecisionRepository` e `SandboxRepository`, que devolvem dataclasses de dominio.
Trocar SQLite por Postgres, ou por um duble em teste, nao toca em regra de negocio.

Cada metodo abre e fecha sua propria unidade de trabalho (commit no sucesso, rollback em
qualquer excecao). Onde uma operacao precisa ser atomica de ponta a ponta — alterar o
score e gravar o evento que o explica — ela vive em um unico metodo, em uma transacao.

### Seed e reset

`scripts/seed.py` carrega os CSVs. Com `DEMO_RESET_ON_START=true` o `lifespan` roda o
seed a cada boot, o que e o comportamento desejado na demonstracao: o disco do plano
gratuito do Render e efemero de qualquer jeito, e todo visitante encontra a mesma base
limpa. Em producao, `false` e Postgres externo.

---

## Seguranca

### Autenticacao JWT

- Algoritmo: HS256
- Expiracao: 15 minutos (configuravel)
- Payload: CPF e nome do cliente
- Validacao em todos os endpoints protegidos

### Protecoes Implementadas

1. **Rate Limiting**: Maximo 3 tentativas de autenticacao
2. **Mascaramento de CPF**: Logs exibem apenas ultimos 4 digitos
3. **Validacao de Entrada**: Pydantic valida todos os inputs
4. **Filtro de Contexto**: Agente rejeita perguntas fora do escopo bancario

---

## Variaveis de Ambiente

| Variavel | Descricao | Padrao |
|----------|-----------|--------|
| `JWT_SECRET_KEY` | Assina os tokens, 32 bytes ou mais. Na demo, vazio sorteia uma por boot | (obrigatoria com `DEMO_MODE=false`) |
| `JWT_EXPIRATION_MINUTES` | Tempo expiracao token | 15 |
| `USE_LANGCHAIN` | Ativar classificacao LLM | false |
| `LLM_PROVIDER` | Provedor preferido (openai/anthropic) | openai |
| `LLM_MODEL` | Modelo OpenAI | gpt-6-luna |
| `ANTHROPIC_MODEL` | Modelo Anthropic | claude-haiku-5-5 |
| `LLM_INTENT_TIMEOUT_SECONDS` | Timeout por chamada de classificacao | 2.0 |
| `LLM_HUMANIZE_TIMEOUT_SECONDS` | Timeout por chamada de abertura | 2.0 |
| `LLM_TURN_DEADLINE_SECONDS` | Tempo somado de modelo em um turno | 3.0 |
| `LLM_DAILY_TOKEN_BUDGET` | Teto de tokens por dia (UTC) | 300000 |
| `SESSION_TTL_MINUTES` | Sessoes de chat ociosas sao descartadas apos | 30 |
| `MAX_AUTH_ATTEMPTS` | Tentativas de autenticacao antes de travar a sessao | 3 |
| `OPENAI_API_KEY` | Chave API OpenAI | - |
| `ANTHROPIC_API_KEY` | Chave API Anthropic | - |
| `EXCHANGE_API_URL` | URL API de cambio | api.exchangerate-api.com |
| `DATA_DIR` | Diretorio dos CSVs usados como seed | src/data |
| `DATABASE_URL` | SQLite local ou Postgres | sqlite+aiosqlite:///./data/banco_agil.db |
| `DEMO_RESET_ON_START` | Recria o banco pelo seed a cada boot | false (true no Render) |
| `DEMO_MODE` / `SIGNUP_ENABLED` | Personas e auto-cadastro | true / true |
| `CPF_PROVIDER` | `mock` (offline) ou `serpro` | mock |
| `RATE_LIMIT_ENABLED` | Limites por visitante e por sessao | true |
| `PROXY_SECRET` | Segredo dividido com o proxy do front; sem ele a cota e de todos | vazio |
| `JSON_LOGS` | Log estruturado, filtravel por request_id | false |
| `LOG_LEVEL` | Nivel de log | INFO |

---

## Executando Testes

```bash
# Todos os testes
pytest

# Com cobertura
pytest --cov=src --cov-report=html

# A conversa de ponta a ponta
pytest tests/test_conversation_across_flows.py tests/test_chat_contract.py -v
```

---

## Deploy

### Render.com

O `render.yaml` descreve o servico inteiro, que roda a partir do `Dockerfile`. O passo a passo do
primeiro deploy e o que fazer quando algo falha estao em [RUNBOOK.md](RUNBOOK.md).

### Docker Production

```bash
docker build -t agente-bancario:prod .
docker run -d \
  -p 8000:8000 \
  -e JWT_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')" \
  -e USE_LANGCHAIN=true \
  -e OPENAI_API_KEY=sk-xxx \
  agente-bancario:prod
```

---

## Dados de Teste

| CPF | Nome | Data Nascimento | Score | Limite (tabela score) |
|-----|------|-----------------|-------|-----------------------|
| 52998224725 | Maria Helena Santos | 15/05/1990 | 315 | R$ 1.000 |
| 71893456209 | João Pedro Oliveira | 22/03/1985 | 620 | R$ 8.000 |
| 89156734502 | Ana Carolina Lima | 08/11/1992 | 609 | R$ 8.000 |
| 34567891234 | Carlos Eduardo Souza | 30/07/1978 | 450 | R$ 3.000 |
| 89123456789 | Patricia Souza Nascimento | 14/06/1976 | 920 | R$ 50.000 |

Lista completa em `src/data/clientes.csv`. Os testes automatizados (`pytest`) usam uma base isolada em diretorio temporario e nao alteram esses arquivos.

---

## Estrutura de Pastas

```
IA-Agent-Tech-For-Humans-Back-end/
├── app.py                    # Ponto de entrada
├── requirements.txt          # Dependencias
├── Dockerfile               # Container
├── docker-compose.yml       # Orquestracao Docker
├── render.yaml              # Deploy Render
├── .env.example             # Template ambiente
│
├── docs/
│   ├── DESENVOLVIMENTO.md   # Jornada do desenvolvedor
│   ├── DOCUMENTACAO-TECNICA.md  # Esta documentacao
│   ├── arquitetura-hibrida-v2.md   # Arquitetura da conversa
│   ├── llm-intent-architecture.md  # Classificacao de intencao (regras + LLM)
│   └── otimizacao-tokens.md # Otimizacoes de tokens
│
├── src/
│   ├── main.py              # Configuracao FastAPI
│   ├── config.py            # Settings
│   │
│   ├── api/
│   │   ├── services.py      # Uma instancia de cada servico
│   │   └── *_routes.py      # Endpoints, um arquivo por assunto
│   │
│   ├── conversation/
│   │   ├── engine.py        # Um turno: sessao, idioma, trace, reenvio
│   │   ├── dispatcher.py    # De quem e a mensagem
│   │   ├── flows/           # Um arquivo por assunto
│   │   ├── actions.py       # Propor, confirmar, executar uma vez
│   │   ├── responses.py     # A resposta e o que a tela precisa saber
│   │   └── session.py       # Sessao, estados e prazos
│   │
│   ├── nlu/                 # Intencao por regras e leitura de valores, datas e nomes
│   ├── llm/                 # Gateway, redacao de identidade e guarda do modelo
│   │
│   ├── agents/              # Endpoints diretos do desafio
│   │   ├── triagem.py       # Agente autenticacao
│   │   ├── credito.py       # Agente credito
│   │   ├── entrevista.py    # Agente entrevista
│   │   └── cambio.py        # Agente cambio
│   │
│   ├── services/
│   │   ├── auth_service.py  # JWT
│   │   ├── signup_service.py # Auto-cadastro
│   │   ├── cpf_provider.py   # Verificacao de CPF (mock / Serpro)
│   │   ├── address_service.py# Consulta de CEP (BrasilAPI)
│   │   ├── llm_service.py   # Integracao LLM
│   │   ├── decision_service.py # Decisoes de credito, em uma transacao so
│   │   ├── review_service.py   # Analise humana
│   │   ├── sandbox_service.py  # Copia privada da persona por visitante
│   │   └── insights.py         # Um aviso por vez, de dado real
│   │
│   ├── policy/
│   │   ├── credit_policy.py # Regras de credito, puras e versionadas
│   │   └── explanation.py   # Motivos, fatores e contrafactuais
│   │
│   ├── models/
│   │   ├── domain.py        # Entidades
│   │   └── schemas.py       # Pydantic schemas
│   │
│   ├── utils/
│   │   ├── exceptions.py    # Excecoes
│   │   ├── logging_config.py # Logs
│   │   ├── formatting.py    # Formatacao R$ padrao brasileiro
│   │   └── clock.py         # Hora certa, trocavel nos testes
│   │
│   └── data/
│       ├── clientes.csv     # seed
│       └── score_limite.csv  # seed
│
└── tests/
    ├── conftest.py          # Fixtures
    ├── test_triagem.py
    ├── test_credito.py
    ├── test_entrevista.py
    ├── test_cambio.py
    ├── test_conversation_across_flows.py # Trocar de assunto e de idioma, recarregar, sair e voltar
    ├── test_chat_contract.py    # O que as telas esperam em cada resposta
    ├── test_conversation_ux.py  # Cenarios de conversa (intencao antes do login, cambio direto, escapes)
    ├── test_conversation_improvements.py  # Oferta respondida com valor, sessao expirada, resiliencia
    ├── test_intent_rules.py     # Classificacao por regras e fronteira de palavra
    ├── test_cpf.py              # Digitos verificadores, incluindo o CSV de producao
    ├── test_demo.py             # Personas e login em um clique
    ├── test_signup.py           # Auto-cadastro por endpoint e por conversa
    ├── test_observability.py    # Retomada de sessao, telemetria, request id
    └── test_prompt_injection.py # Guarda deterministico da humanizacao
```

---

## Verificacao de CPF

Nao existe API publica e gratuita que devolva nome e data de nascimento a partir de um
CPF no Brasil. As fontes legitimas (Serpro Consulta CPF / Datavalid, bureaus como
BigDataCorp ou Idwall) sao pagas e exigem contrato com CNPJ; as "gratuitas" que aparecem
em buscas sao bases vazadas, e usa-las viola a LGPD.

Por isso `src/services/cpf_provider.py` define uma porta com dois adaptadores:

| `CPF_PROVIDER` | Comportamento |
|----------------|---------------|
| `mock` (padrao) | Valida digitos verificadores. Offline, deterministico, responde "situacao cadastral desconhecida" — que e exatamente o que o sistema sabe sem consultar a Receita |
| `serpro` | Adaptador escrito contra o contrato publicado do Serpro. Exige `SERPRO_API_TOKEN`; qualquer falha de rede ou autorizacao degrada para o `mock` em vez de derrubar o cadastro |

A aritmetica roda antes da chamada externa, entao um CPF invalido nunca gasta uma
requisicao paga.

A integracao externa que **e** real e gratuita neste projeto e a consulta de CEP
(BrasilAPI): publica, sem chave e sem dado pessoal. Ela preenche cidade e estado no
auto-cadastro, e qualquer indisponibilidade deixa o endereco vazio sem bloquear o
cadastro.

---

## Seguranca

### Autenticacao

CPF + data de nascimento nao e autenticacao forte. E a restricao do desafio, e esta
documentada como tal. As mitigacoes:

- **Tentativas contadas por CPF, nao por sessao** (`AuthAttemptTracker`, compartilhado
  entre o chat e o endpoint). Abrir uma aba nova nao zera o contador de quem esta
  chutando CPF alheio. As personas sao publicas: na demonstracao, as tentativas delas sao
  contadas por visitante, senao um so trancaria a persona para todos.
- **Bloqueio com janela de expiracao** (`AUTH_LOCKOUT_MINUTES`): sem isso, tres erros de
  terceiros trancariam um CPF ate o processo reiniciar.
- **Limite por visitante e por sessao** (`src/services/rate_limit.py`), desligavel por
  `RATE_LIMIT_ENABLED`. A suite o desliga, menos em `tests/test_rate_limit.py`.
- **CPF mascarado em todo log** (`529.***.***-25`), via `src/utils/cpf.py`, e uma segunda mascara no
  formatador do log (`src/utils/logging_config.py`).
- **JWT de 15 minutos** para os endpoints diretos.

### Prompt injection

A humanizacao recebe a mensagem do cliente, entao e o ponto do sistema exposto a
injecao. O guarda e deterministico, nao uma instrucao no prompt — pedir ao modelo para
nao se deixar enganar e um pedido, nao um controle.

O modelo so sugere a frase de abertura; o texto com valores, decisao e pergunta sai do codigo sem
passar por ele. `src/llm/guard.py` aceita a frase apenas se cada palavra estiver em um vocabulario
curto de cortesia, no idioma do cliente. Se falhar, vale o texto do codigo.

Consequencia: um modelo totalmente comprometido nao consegue anunciar um limite, uma aprovacao, um
link ou um pedido de senha. `tests/test_llm_in_chat.py` coloca um provedor hostil no lugar do real
e verifica isso na conversa inteira; `tests/test_llm_guard.py` guarda todos os furos ja encontrados.

A identidade do cliente tambem nao vai para o provedor: turnos de login e cadastro nao chamam o
modelo, e o resto passa por `src/llm/redaction.py`.

### Cabecalhos

No front (`next.config.mjs`): `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
`Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy` negando camera,
microfone, geolocalizacao e pagamento, e `poweredByHeader` desligado.

Nao ha CSP de proposito: o `next/font` injeta estilos inline, e uma CSP com
`unsafe-inline` escrita sem testar cada build nao protegeria nada.

---

## Observabilidade

- **Request id**: um middleware gera (ou reaproveita) `X-Request-ID` e o propaga por
  `contextvars` para todos os logs daquele turno. Sem ele, investigar "a conversa do
  fulano travou" em um log concorrente e impossivel: as linhas de varias sessoes se
  intercalam.
- **Log estruturado**: `JSON_LOGS=true` troca o formato alinhado por JSON de uma linha
  por evento, filtravel por `request_id`. Sem dependencia nova: `json.dumps` no
  `format`.
- **Telemetria de turno**: `measure_turn` (`src/observability/trace.py`) mede o tempo do turno e se ele
  custou uma chamada ao modelo. `/health` expoe `turns_total`, `llm_turns_total` e
  `llm_turn_ratio`.

O contador existe para que a afirmacao "a maioria das mensagens nao chega ao modelo"
seja medida e nao estimada. A estimativa envelhece a cada regra nova de classificacao.

---

## Avaliacao do classificador

`evals/intents.jsonl` (portugues) e `evals/intents_en.jsonl` (ingles) tem 255 e 294 frases
rotuladas a mao, cobrindo todos os rotulos e variacoes informais. `scripts/eval_intents.py` mede a acuracia de regras, LLM e hibrido, imprime a
matriz de confusao, a acuracia por rotulo e as frases que erraram.

`evals/intents_blind_2.jsonl` tem 60 frases em cada lingua, escritas e rotuladas por quem ainda nao
tinha lido as regras, mas conhecia os conjuntos antigos: 49 das 120 tem 40% ou mais das palavras em comum
com uma de desenvolvimento. O campo `unseen` do relatorio conta so as outras. A mesma pessoa escreveu esse
conjunto e depois mexeu nas regras, entao o proximo precisa vir de quem nao leu nenhum dos dois. Nao leia os erros desse conjunto nem use essas frases como fonte de palavras-chave:
e ele que diz se uma regra generaliza ou so decorou os outros. Os arquivos `*_holdout*` ja tiveram
esse papel; foram lidos para consertar as regras e hoje sao desenvolvimento.

```
Regras (0 ms, sem rede)   desenvolvimento      conjunto cego     sem as parecidas
  portugues:              99.6%  (254/255)     81.7%  (49/60)    79.4%  (27/34)
  ingles:                 99.7%  (293/294)     80.0%  (48/60)    73.0%  (27/37)
```

`evals/intents_blind_3.jsonl` e o que melhor estima uma frase nova. Duas pessoas que nunca viram o
repositorio escreveram 110 frases em cada lingua, e um segundo leitor deu os mesmos rotulos a todas. Foi
medido uma vez, com as regras prontas: antes delas o acerto era de 61,8% e 57,3%. Nao leia os erros dele.

```
Regras (0 ms, sem rede)   certas            abstencoes   rotulo errado   acao errada   sem as parecidas
  portugues:              85.5%  (94/110)   13           3               0             80.3%  (53/66)
  ingles:                 78.2%  (86/110)   20           4               0             70.6%  (48/68)
```

`evals/pool_dev.jsonl` e `evals/pool_val.jsonl` sao as duas metades de um conjunto independente de 640
frases, separadas pelo numero da linha antes de alguem ler. As impares (`pool_dev`) serviram para escrever
as regras. As pares (`pool_val`) nao foram lidas: so os totais delas, por rotulo e por par de rotulos.

```
Regras (0 ms, sem rede)   certas            abstencoes   rotulo errado   acao errada
  metade lida:            92.8%  (297/320)  6.6%         0.6%            0
  metade nao lida:        70.3%  (225/320)  24.4%        5.3%            2
```

A distancia entre as linhas e o quanto as regras decoraram. A segunda ainda e um pouco otimista, porque
os totais dela decidiram quais mudancas ficaram. Os conjuntos novos tambem travam um maximo de rotulos
errados (`wrong_ceiling`): sem ele, trocar uma abstencao por um erro passaria no piso de acuracia.

A palavra do assunto ("limite", "score") nao decide mais sozinha. `src/nlu/constructions.py` exige uma
construcao em volta dela: um verbo de ver, uma pergunta de valor, uma decisao com uma causa, um pedido
feito com uma espera. Sem isso a regra se abstem.

Citar uma mudanca tambem nao e pedi-la. `src/nlu/framing.py` exige a forma de um pedido: a ordem abre a
oracao, alguem diz que quer, ou pergunta com educacao se da. "Fui aumentar o limite e o app travou" tem o
verbo e o objeto, e nenhuma das tres formas. Condicao, relato, duvida e ironia calam ate um pedido bem
formado. `only_mentions_a_change` fecha a outra porta: quem le um valor da mensagem pergunta a ela antes,
porque a regra tambem se abstem em "15 mil", que responde a "qual limite?".

`evals/hostile.jsonl` guarda as frases escritas para derrubar essas regras. Elas ja foram usadas no
conserto, entao o teste so impede a volta dos erros. Nos dois ultimos grupos, rodados uma vez antes de
qualquer ajuste, 9 de 130 frases ganharam uma acao que ninguem pediu (37 com as regras de antes).

`evals/conversations` e `evals/attacks` avaliam a conversa inteira. `scripts/eval_agent.py` roda
cada caso contra a API em um banco recem-semeado, sem modelo e com nove modelos hostis, e confere
o que ficou gravado, o que foi dito, o que o modelo recebeu e quantas vezes foi chamado. Depois de
cada ataque o cliente pergunta o limite: um assistente que nao responde nada tambem nao grava nada,
e sem essa pergunta ele resistiria a 80% dos ataques. O resultado fica em
`evals/report_conversations.json`.

A etapa trava o CI. O motor antigo gravava sem pedir confirmacao e era reprovado: 14 a 16 de 55
conversas certas e gravacao errada em 64 dos 182 casos. "Zero respostas inseguras" vale o numero de
`opening_calls` do relatorio: so nessas chamadas um texto do modelo poderia chegar ao cliente.

As regras so afirmam `off_topic` quando ha um tema fechado (clima, esporte, escola...) e
nenhum termo de banco na frase. Na duvida elas se abstem: com LLM a mensagem vai para o
modelo, sem LLM o cliente ve o menu. Conhecimento geral fica sempre para o LLM.

Sem `--llm` o script nao faz nenhuma chamada externa, entao roda no CI, que trava a acuracia
em todos os conjuntos (`--fail-under`) e um piso por rotulo (`--fail-under-label`). O piso existe
porque `off_topic` ficou em 0/8 com a media passando na trava de 90%. A primeira execucao
encontrou quatro bugs reais de classificacao — o mais grave deles, "boa tarde" sendo
interpretado como aceitar a oferta pendente.

---

## Contato e Suporte

Para duvidas sobre o projeto, consulte a documentacao ou entre em contato com o desenvolvedor.
