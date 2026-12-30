# Banco Ágil — Assistente Bancário Conversacional

[English](README.md) · **Português**

[![CI](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Back-end/actions/workflows/ci.yml/badge.svg)](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Back-end/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue)
![Cobertura](https://img.shields.io/badge/cobertura-84%25-brightgreen)
![Testes](https://img.shields.io/badge/testes-312-brightgreen)
![Licença](https://img.shields.io/badge/licen%C3%A7a-MIT-lightgrey)

Assistente virtual de um banco: autentica o cliente, consulta e altera limite de crédito,
cota moedas e conduz uma entrevista financeira que recalcula o score. A conversa é
conduzida por uma máquina de estados determinística; o modelo de linguagem entra só onde
agrega — e nunca decide um valor.

**API:** FastAPI · SQLAlchemy 2 (async) · **Front:** Next.js 14 · TypeScript · Tailwind

| | |
|---|---|
| Back-end | este repositório |
| Front-end | [`IA-Agent-Tech-For-Humans-Front-end`](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Front-end) |

---

## Teste em um minuto

Você **não precisa** conhecer nenhum CPF para usar o sistema. Há três caminhos:

1. **Entrar em um clique** — a tela inicial lista clientes de demonstração com score e
   limite visíveis. Um clique autentica.
2. **Criar sua conta de teste** — escreva `criar conta` no chat. O assistente pede nome e
   data de nascimento, e gera um CPF válido para você se quiser (`gera um pra mim`).
   O CEP é opcional e preenche cidade e estado via BrasilAPI.
3. **Usar um CPF da base** — a tabela de [dados de teste](#dados-de-teste) abaixo.

Depois de entrar, experimente:

| Escreva | O que acontece |
|---|---|
| `meu limite` | Limite concedido, score e o teto que o score sustenta |
| `quero aumentar para 15 mil` | Aprovado, análise manual ou negado — conforme o score |
| `quero 1 milhão` | Negado, com oferta de entrevista para reavaliar o score |
| `ganho 8 mil e sou CLT` | Entra na entrevista e recalcula o score. O limite só muda com um pedido seu |
| `quanto está o dólar?` | Cotação real, com taxa de contingência se a API cair |
| `cancelar` | Sai de qualquer fluxo e volta ao menu |

![Tela inicial no desktop](docs/screenshots/desktop-entrada.png)

<details>
<summary>Mais capturas (celular e consulta de limite)</summary>

![Consulta de limite](docs/screenshots/desktop-limite.png)
![Tela inicial no celular](docs/screenshots/mobile-entrada.png)

</details>

---

## Arquitetura

```mermaid
flowchart TB
    U[Cliente] --> FE[Next.js<br/>chat, personas, máscaras]
    FE -->|POST /api/unified/chat| ORC

    subgraph API[FastAPI]
        ORC[Motor da conversa<br/>um fluxo por assunto]
        ORC --> TRI[Triagem<br/>CPF + nascimento]
        ORC --> CRE[Crédito<br/>limite e aumento]
        ORC --> ENT[Entrevista<br/>recálculo de score]
        ORC --> CAM[Câmbio]
        ORC --> CAD[Cadastro]
    end

    ORC -.->|só se as regras<br/>não resolverem| LLM[LLM<br/>classificar e cumprimentar]

    TRI --> REPO[(Repositórios)]
    CRE --> REPO
    ENT --> REPO
    CAD --> REPO
    REPO --> DB[(SQLite / Postgres)]

    CAD -.-> CEP[BrasilAPI<br/>CEP]
    CAD -.-> CPF[Provedor de CPF<br/>mock / Serpro]
    CAM -.-> FX[API de câmbio]
```

### Por que híbrido, e não só LLM

Regras de palavra-chave classificam a intenção primeiro, em 0 ms e sem rede. O modelo só
é chamado quando elas se abstêm. Isso não é opinião — é medido:

**O número que vale** vem de [220 frases](evals/intents_blind_3.jsonl) de duas pessoas que nunca viram este repositório,
rotuladas de novo por um segundo leitor, que concordou com todas. Sem modelo, as regras acertaram 85,5% em
português (94/110) e 78,2% em inglês (86/110), em uma medição só. Erraram o rótulo 7 vezes em 220, e
nenhuma delas começaria uma ação. O resto elas não reconheceram, e perguntaram. Sem as frases parecidas
com as de desenvolvimento: 80,3% (53/66) e 70,6% (48/68).

| Só regras (0 ms, sem rede) | Desenvolvimento ([PT](evals/intents.jsonl), [EN](evals/intents_en.jsonl)) | [Conjunto cego](evals/intents_blind_2.jsonl) | Cego, sem frases parecidas com as de desenvolvimento |
|---|---|---|---|
| Português | 99,6% (254/255) | 81,7% (49/60) | 79,4% (27/34) |
| Inglês | 99,7% (293/294) | 80,0% (48/60) | 73,0% (27/37) |

A última coluna deixa de fora o que as regras podem ter decorado. O conjunto cego foi escrito antes de o autor ler as regras, e
os erros são contados, nunca impressos. Mas o autor conhecia os conjuntos antigos, e 49 das 120 frases
têm 40% ou mais das palavras em comum com uma de desenvolvimento: a última coluna deixa essas de fora. As regras foram escritas olhando os
conjuntos de desenvolvimento, então eles só mostram que nada regrediu.

Até a última coluna é otimista: a mesma pessoa escreveu o conjunto cego e depois melhorou as regras, e
com menos de 40 frases por língua a margem é de uns 15 pontos para cada lado.

Por isso há uma conferência maior. Um conjunto independente de 640 frases foi dividido pelo número da
linha: as ímpares foram lidas para melhorar as regras, as pares não. Na [metade não lida](evals/pool_val.jsonl)
as regras acertam 70,3% (225/320), abstêm-se em 24,4% e erram o rótulo em 5,3% (17), dois deles uma ação
sobre o limite. Na metade lida acertam 92,8% (297/320), e essa distância é o quanto elas decoraram. A metade
não lida ainda é um pouco otimista, porque os totais dela decidiram quais mudanças ficaram.

Nenhuma das metades tenta enganar as regras, então um revisor escreveu [frases que tentam](evals/hostile.jsonl):
condições, relatos, ironia, o limite de outra pessoa. Hoje as regras não agem em nenhuma, mas foram
consertadas olhando para elas. O número que vale vem dos dois últimos grupos, rodados uma vez antes de
qualquer conserto: 9 de 130 frases ganharam uma ação que ninguém pediu. Com as regras de antes da
revisão, eram 37.

Um rótulo errado custa mais que nenhum. Na dúvida as regras se abstêm, e a mensagem vai para o
modelo ou para o menu.

Conhecimento geral ("quem descobriu o Brasil?") fica para o LLM de propósito: nenhuma lista de
palavras cobre isso sem errar no resto.

O CI trava a acurácia em todos os conjuntos e também um piso por rótulo nos principais, porque a média esconde um
rótulo inteiro errado. A avaliação já encontrou bugs reais: "boa tarde" e "pode repetir?" eram
lidos como *aceitar a oferta pendente*.

### O LLM nunca decide um número

Valores, decisões de crédito e scores saem do código, e o texto que os conta também. O modelo só
sugere uma frase curta de abertura em saudação, agradecimento, despedida e menu, e o código anexa o
resto letra por letra. Como a mensagem do cliente entra nesse prompt, a abertura é um vetor de
*prompt injection*, e o guarda contra isso é determinístico, não mais uma instrução no prompt:
[`src/llm/guard.py`](src/llm/guard.py) só aceita a frase se cada palavra estiver em um vocabulário
curto de cortesia. Se não estiver, vale o texto do código. Um modelo hostil é testado contra a
conversa inteira em [`tests/test_llm_in_chat.py`](tests/test_llm_in_chat.py), sem chamar LLM nenhum.

### Nada muda sem um "sim"

Um pedido que mexe no limite ou no perfil abre uma proposta que diz o que vai mudar. Ela roda uma vez
só, pelo botão ou pelo "sim" digitado, e o id dela é a chave de idempotência. Como a conversa é
montada: [arquitetura da conversa](docs/arquitetura-hibrida-v2.md).

---

## Regras de crédito

Três coisas diferentes, que o sistema não confunde:

| Conceito | O que é |
|---|---|
| **Limite atual** | O que foi concedido ao cliente, persistido e alterável |
| **Teto do score** | O máximo que a faixa de score sustenta (`score_limite.csv`) |
| **Valor pedido** | O que o cliente pediu agora |

E três desfechos, que **todos acontecem de verdade**:

| Pedido | Score | Resultado |
|---|---|---|
| Até o teto | qualquer | **Aprovado** — o limite muda na hora |
| Entre o teto e 1,5× o teto | ≥ 600 | **Análise manual** — registrado, limite inalterado |
| Acima disso | qualquer | **Negado** — com oferta de entrevista |

A entrevista combina histórico e declaração com pesos fixos (`0,6 × atual + 0,4 ×
entrevista`) em vez de média cega, e a resposta diz quais fatores pesaram mais. Cada
mudança de score grava um evento em `score_events`, na mesma transação — decisão de
crédito que o banco não consegue justificar depois não serve.

Não existe campo "disponível": o MVP não tem extrato de compras, e inventar um percentual
seria mentir para o cliente.

---

## Sobre a consulta de CPF

Não existe API pública e gratuita que devolva nome e data de nascimento a partir de um CPF
no Brasil. As fontes legítimas (Serpro Consulta CPF / Datavalid, bureaus como BigDataCorp
ou Idwall) são pagas e exigem contrato com CNPJ. As "gratuitas" que aparecem em buscas são
bases vazadas, e usá-las viola a LGPD.

A solução aqui é a mesma que um time de produto adotaria antes de fechar o contrato: uma
porta (`CpfVerificationProvider`) com dois adaptadores.

```
CPF_PROVIDER=mock     # padrão: valida dígitos verificadores, offline, determinístico
CPF_PROVIDER=serpro   # adaptador Serpro, escrito contra o contrato publicado
```

O `mock` nunca afirma que um CPF existe: ele responde "sintaticamente válido, situação
cadastral desconhecida", que é exatamente o que o sistema sabe sem consultar a Receita.
Trocar pelo adaptador real é uma variável de ambiente, e qualquer falha de rede ou
autorização degrada para o local em vez de derrubar o cadastro. Ver
[`src/services/cpf_provider.py`](src/services/cpf_provider.py).

**O que é integração externa de verdade neste projeto:** BrasilAPI para CEP (pública,
gratuita, sem chave, sem dado pessoal — preenche cidade e estado no cadastro) e a API de
câmbio, com cache e taxas de contingência quando ela cai.

---

## Rodando

```bash
python -m venv venv
.\venv\Scripts\activate          # Windows
# source venv/bin/activate       # Linux/Mac

pip install -r requirements-dev.txt
cp .env.example .env             # os padrões funcionam sem nenhuma chave de API

python scripts/seed.py --reset   # cria o banco a partir dos CSVs
python app.py                    # http://localhost:8000  (Swagger em /docs)
```

O `lifespan` já roda o seed no boot, então o passo manual só é necessário para inspecionar
o banco antes de subir. Sem `OPENAI_API_KEY` o sistema funciona inteiro por regras e
templates — nada fica indisponível.

### Front-end

```bash
git clone https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Front-end
cd IA-Agent-Tech-For-Humans-Front-end
npm install
BACKEND_URL=http://localhost:8000 npm run dev    # http://localhost:3000
```

> `BACKEND_URL` é lido em **tempo de build**: o Next resolve os `rewrites()` e os grava no
> `routes-manifest.json`. Mudar a variável e reiniciar o `npm run start` não tem efeito —
> é preciso rebuildar.

### Docker

```bash
docker compose up -d      # http://localhost:8000
```

---

## Dados de teste

Os CPFs abaixo são sintéticos: passam no algoritmo de dígitos verificadores e não
pertencem a ninguém. A senha é a data de nascimento.

| CPF | Nome | Nascimento | Score | Limite | Demonstra |
|---|---|---|---|---|---|
| 529.982.247-25 | Maria Helena Santos | 15/05/1990 | 315 | R$ 500,00 | Aumentos grandes negados, leva à entrevista |
| 450.742.250-78 | Camila Oliveira Ramos | 09/02/1987 | 550 | R$ 3.000,00 | Aumento modesto aprovado |
| 526.859.556-31 | Fernanda Rodrigues Silva | 18/04/1988 | 720 | R$ 8.000,00 | Acima do teto vai para análise manual |
| 443.631.859-10 | Patricia Souza Nascimento | 14/06/1976 | 920 | R$ 50.000,00 | Já no topo da tabela |

Lista completa em [`src/data/clientes.csv`](src/data/clientes.csv). Os quatro acima são os
que aparecem como personas na interface — escolhidos pelo seed por faixa de score, não
codificados. Os testes usam uma base própria e isolada (`tests/conftest.py`).

Quem entra com qualquer CPF da lista, pelo chat ou pela API, trabalha em uma cópia particular, com
outro CPF: o que um visitante muda, nenhum outro vê.

---

## Endpoints

| Método | Rota | Descrição |
|---|---|---|
| `GET` | `/health` | Status, versão, modo demo e contadores de uso do LLM |
| `GET` | `/health/live` e `/health/ready` | O processo responde; o banco está pronto para atender (503 se não) |
| `POST` | `/api/unified/init` | Abre uma sessão de chat |
| `POST` | `/api/unified/chat` | Envia uma mensagem |
| `POST` | `/api/unified/actions/{id}` | Confirma ou recusa uma proposta do assistente |
| `GET` `DELETE` | `/api/unified/session` | Retoma a conversa após um F5 (404 se expirou), ou a encerra (sessão) |
| `GET` | `/api/demo/personas` | Clientes de demonstração (404 fora do modo demo) |
| `POST` | `/api/unified/demo-login` | Entra como uma persona, em uma chamada |
| `POST` | `/api/unified/demo-reset` | Volta a cópia da persona ao ponto de partida |
| `POST` | `/api/signup` | Cria uma conta de teste |
| `GET` | `/api/signup/suggested-cpf` | Gera um CPF válido e livre |
| `GET` | `/api/address/{cep}` | Consulta de CEP (BrasilAPI) |
| `POST` | `/api/triage/authenticate` | Autenticação direta (retorna JWT) |
| `GET` | `/api/credit/limit` | Consulta limite (JWT) |
| `POST` | `/api/credit/request_increase` | Solicita aumento (JWT) |
| `POST` | `/api/interview/submit` | Envia a entrevista financeira (JWT) |
| `GET` | `/api/exchange?from=USD&to=BRL` | Cotação (JWT) |
| `GET` | `/api/decisions` e `/api/decisions/{protocolo}` | Decisões do cliente, com motivos e o que as mudaria (sessão) |
| `POST` | `/api/decisions/{protocolo}/review` | Contesta uma recusa: uma pessoa analisa (sessão) |
| `POST` | `/api/credit/simulate` | E se? A mesma política, sem gravar nada (sessão) |
| `GET` | `/api/review/cases` | Casos em análise deste visitante (sessão) |
| `POST` | `/api/review/cases/{protocolo}` | O analista aprova ou recusa, com motivo (sessão) |
| `GET` `DELETE` | `/api/me/data` e `/api/me` | Leva uma cópia dos dados, ou apaga a conta (sessão) |
| `GET` `POST` | `/api/demo/guard-lab` | Tenta passar uma resposta falsa pelo guarda (20 por minuto) |
| `GET` | `/api/demo/metrics` e `/api/demo/evals` | Números ao vivo e o relatório de avaliação |

As rotas marcadas com "sessão" leem o cabeçalho `X-Session-Id` e só enxergam a conta daquela sessão.
Depois de `DELETE /api/me`, o CPF só abre outra conta quando a última sessão antiga já tiver vencido.
As marcadas com JWT expõem os agentes individualmente, e o front não as usa. Tudo está documentado
no Swagger.

---

## Testes

```bash
pytest                                    # 312 testes, sem nenhuma chamada de LLM
pytest --cov=src --cov-report=html        # cobertura (84%)
python scripts/eval_intents.py            # acurácia do classificador
python scripts/eval_intents.py --llm      # compara regras, LLM e híbrido
python scripts/fix_client_cpfs.py --check # valida os CPFs da base
```

A suíte cobre, entre outras coisas: o algoritmo de CPF contra o CSV de produção, os três
desfechos de crédito, o cadastro por endpoint e por conversa, o bloqueio por CPF entre
sessões, a retomada de sessão e o guarda contra prompt injection.

**A emenda com o front-end.** O front mora em outro repositório, então o contrato HTTP é um arquivo
versionado: `python scripts/export_openapi.py` escreve [`docs/openapi.json`](docs/openapi.json), e
`tests/test_contract.py` falha quando ele está velho. O mesmo teste repete cada roteiro da tela inicial
([`docs/scenarios.json`](docs/scenarios.json), cópia do arquivo do front) na API, nos dois idiomas. O CI do
front compara os dois arquivos com os dele, por isso publique este repositório primeiro.

No front-end: `npm test` (Vitest, 23 testes) e `npm run test:e2e` (Playwright, 5 testes
com a API mockada no browser — não dependem deste repositório).

---

## Segurança

- **CPF + data de nascimento não é autenticação forte.** É a restrição do desafio.
  Mitigado por: três tentativas por CPF (não por sessão — abrir aba nova não zera o
  contador), bloqueio com janela de expiração, rate limit por IP e dados fictícios. Nas
  personas da demonstração, que são públicas, a conta é por visitante.
- **Rate limit** em `/unified/chat` (60/min), `/triage/authenticate` (10/min) e `/signup`
  (5/min), desligável por configuração.
- **JWT** de 15 minutos para os endpoints diretos; a sessão de chat vive no servidor.
- **CPF mascarado em todo log** (`529.***.***-25`).
- **Cabeçalhos de segurança** no front (`X-Frame-Options`, `X-Content-Type-Options`,
  `Referrer-Policy`, `Permissions-Policy`).
- **Prompt injection** barrado por verificação determinística, não por instrução no prompt.

---

## Observabilidade

- `X-Request-ID` por requisição (gerado se ausente), propagado a todos os logs do turno
  via `contextvars` — é como se reconstrói uma conversa específica no meio do log.
- Logs em JSON com `JSON_LOGS=true`, filtráveis por `request_id`.
- `/health` expõe `turns_total`, `llm_turns_total` e `llm_turn_ratio`: a fração de turnos
  que custou uma chamada ao modelo, medida em produção. Em um percurso completo de
  demonstração (30 turnos, LLM ligado), 2 turnos chamaram o modelo — **6,7%**.

---

## Hibernação no Render

O plano gratuito hiberna o serviço após 15 minutos sem tráfego, e acordar leva cerca de um
minuto. O front avisa que o assistente está iniciando, mas a rede de segurança não
substitui a solução: um monitor externo (cron-job.org ou UptimeRobot) chamando
`GET /health` a cada 10 minutos mantém o serviço de pé.

O workspace tem 750 horas de instância por mês, e um serviço sempre ativo consome no
máximo 744 em um mês de 31 dias — cabe, desde que este seja o único serviço gratuito do
workspace. Se houver outro, restrinja o monitor a uma janela (por exemplo 8h às 22h).

---

## Persistência

Os CSVs do desafio deixaram de ser o banco e passaram a ser o **seed**. O que roda é
SQLAlchemy 2 async.

| Ambiente | `DATABASE_URL` | Reset no boot |
|---|---|---|
| Local | `sqlite+aiosqlite:///./data/banco_agil.db` | opcional |
| Demonstração (Render) | idem | **sim** — o disco do plano gratuito é efêmero |
| Produção | `postgresql+asyncpg://…` | não |

No plano gratuito do Render o disco volta ao estado do deploy a cada reinício. Para uma
demonstração isso é vantagem: `DEMO_RESET_ON_START=true` garante que todo visitante
encontra a mesma base limpa. Para produção, a resposta é Postgres externo — e as duas
configurações usam o mesmo código, porque os agentes falam com repositórios, não com ORM.

Tabelas: `clients`, `score_limits`, `limit_requests` (trilha de auditoria de cada decisão,
com o motivo) e `score_events` (histórico de score com a origem da mudança).

---

## Variáveis de ambiente

As principais; a lista completa e comentada está em [`.env.example`](.env.example).

| Variável | Descrição | Padrão |
|---|---|---|
| `DATABASE_URL` | SQLite local ou Postgres | `sqlite+aiosqlite:///./data/banco_agil.db` |
| `DEMO_RESET_ON_START` | Recria o banco pelo seed a cada boot | `true` |
| `DEMO_MODE` | Liga personas e auto-cadastro | `true` |
| `SIGNUP_ENABLED` | Permite criar conta de teste | `true` |
| `CPF_PROVIDER` | `mock` ou `serpro` | `mock` |
| `USE_LANGCHAIN` | Ativa classificação e humanização por LLM | `false` |
| `LLM_PROVIDER` / `OPENAI_API_KEY` | Provedor e chave | `openai` / — |
| `RATE_LIMIT_ENABLED` | Limite de requisições por IP | `true` |
| `JSON_LOGS` | Log estruturado em uma linha por evento | `false` |
| `MAX_AUTH_ATTEMPTS` / `AUTH_LOCKOUT_MINUTES` | Tentativas e janela de bloqueio por CPF | `3` / `15` |
| `JWT_SECRET_KEY` | Avisa no log se ficar no padrão | `dev-secret-key…` |

---

## Estrutura

```
├── app.py                      # Ponto de entrada (uvicorn)
├── evals/                      # frases rotuladas: desenvolvimento (102) e reservado (54)
├── scripts/
│   ├── seed.py                 # Carrega o banco a partir dos CSVs
│   ├── eval_intents.py         # Acurácia de regras, LLM e híbrido
│   ├── fix_client_cpfs.py      # Corrige/valida os CPFs da base (idempotente)
│   └── smoke_integration.py    # Roteiro manual da conversa, no mesmo processo
├── src/
│   ├── main.py                 # App, lifespan (seed), request id, rate limit, /health
│   ├── config.py               # Settings (pydantic-settings)
│   ├── api/routes.py           # Endpoints; instancia e injeta agentes e serviços
│   ├── conversation/           # Motor da conversa: sessão, propostas e um fluxo por assunto
│   ├── nlu/                    # Intenção por regras e leitura de valores, datas e nomes
│   ├── llm/                    # Gateway, retirada de identidade e guarda do modelo
│   ├── agents/                 # Endpoints diretos do desafio
│   │   ├── triagem.py          # Autenticação com limite de tentativas por CPF
│   │   ├── credito.py          # Limite e decisão de aumento
│   │   ├── entrevista.py       # Recálculo de score
│   │   └── cambio.py           # Cotações
│   ├── db/                     # Modelos, repositórios, sessão e seed
│   ├── services/               # auth, cadastro, personas, CPF, CEP, LLM, score,
│   │                           # rate limit, telemetria, tentativas de autenticação
│   ├── models/                 # Domínio (dataclasses) e schemas (Pydantic)
│   ├── utils/                  # CPF, normalização, extratores, formatação, log, erros
│   └── data/                   # CSVs de seed
└── tests/                      # 312 testes
```

---

## Documentação

- [Guia para avaliadores](README-RECRUTADOR.md)
- [Documentação técnica](docs/DOCUMENTACAO-TECNICA.md)
- [Arquitetura da conversa](docs/arquitetura-hibrida-v2.md)
- [Otimização de tokens](docs/otimizacao-tokens.md)
- [Plano de evolução](docs/PLANO-EVOLUCAO.md)

## Licença

MIT
