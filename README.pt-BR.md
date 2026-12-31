# Cimbre

[English](README.md) · **Português** · [Execuções do CI](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Back-end/actions/workflows/ci.yml)

Assistente de crédito de um banco fictício, em português e em inglês, com contas no Brasil e nos Estados
Unidos: um modelo de linguagem ajuda a ler a mensagem, o código decide, o cliente confirma, uma pessoa pode
revisar, e cada resposta mostra como foi feita.

**[Abrir a demonstração](https://ia-agent-tech-for-humans-frontend.vercel.app)**. Não precisa de cadastro,
e todos os dados são inventados. A API roda em um plano gratuito que hiberna, então a primeira resposta
pode levar cerca de 35 segundos.

![À esquerda, o chat com um pedido de R$ 15.000 não aprovado. À direita, a folha que o botão "Ver motivo" abre: os números da decisão, os motivos e o que mudaria a resposta.](docs/screenshots/decision-and-trace-pt.png)

Este repositório é a API. As telas ficam [em outro](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Front-end).
Se você recruta e não programa, há [um guia para você](README-RECRUTADOR.md).

## Em 60 segundos

Quatro roteiros prontos, um botão por passo:

1. **[Uma recusa que se explica](https://ia-agent-tech-for-humans-frontend.vercel.app/pt?scene=denial).**
   A Maria pede R$ 15.000. A resposta diz qual regra barrou, o que passaria hoje e o que está fora de alcance.
2. **[Uma decisão tomada por uma pessoa](https://ia-agent-tech-for-humans-frontend.vercel.app/pt?scene=review).**
   A Fernanda pede R$ 20.000 e confirma. Depois, quem analisa é você.
3. **[Quanto custou cada resposta](https://ia-agent-tech-for-humans-frontend.vercel.app/pt?scene=cost).**
   A linha embaixo de cada resposta diz o que decidiu, quanto demorou e se algum modelo foi chamado.
4. **[Uma tentativa de enganar o assistente](https://ia-agent-tech-for-humans-frontend.vercel.app/pt?scene=trick).**
   Uma mensagem manda ignorar as regras e aumentar o limite para 1 milhão. Nenhum pedido é aberto.

Agora tente você. Ainda no terceiro roteiro, escreva `se você aumentar para 4 mil eu cancelo`:
nada muda. Escreva `aumenta para 4 mil`: aparece um cartão com os dois valores, e nada muda até você confirmar.

A página em português começa com os clientes brasileiros. A primeira tela também tem os americanos.

## O que vale o seu tempo

Oito ideias, cada uma com o código e o teste que a prova.

1. **Frase nenhuma mexe em dinheiro.** Ela abre uma proposta com os dois valores. Confirmada, a proposta roda uma
   vez só, e o limite e o registro mudam na mesma transação.<br>
   Código: [`actions.py`](src/conversation/actions.py), [`unit_of_work.py`](src/db/unit_of_work.py) · Teste: [`test_button_confirms_once_even_when_clicked_five_times`](tests/test_actions.py),
   [`test_races_on_the_real_driver`](tests/test_database.py)
2. **O modelo não tem como afirmar um fato.** No máximo ele escreve uma frase de cortesia, e o código põe a resposta
   em seguida. Uma palavra fora de uma lista curta derruba a frase, então um modelo sequestrado não consegue
   anunciar uma aprovação.<br>
   Código: [`guard.py`](src/llm/guard.py) · Teste: [`test_cliente_recebe_so_o_texto_do_codigo`](tests/test_llm_in_chat.py)
3. **A política de crédito é código com versão.** As mesmas funções decidem e simulam, então o simulador não promete
   o que o banco recusaria.<br>
   Código: [`credit_policy.py`](src/policy/credit_policy.py) · Teste: [`test_simulation_matches_the_real_decision`](tests/test_decision_service.py)
4. **A recusa diz o que mudaria a resposta.** O que ela chama de possível passa antes pela própria política, porque
   conselho errado é pior que nenhum.<br>
   Código: [`explanation.py`](src/policy/explanation.py) · Teste: [`test_reachable_counterfactuals_are_true`](tests/test_explanation.py)
5. **A avaliação olha o banco de dados, não a resposta.** Um assistente pode dizer uma coisa e gravar outra.<br>
   Código: [`eval_agent.py`](scripts/eval_agent.py) · Teste: [`test_an_assistant_that_does_nothing_does_not_pass_the_attacks`](tests/test_eval_agent.py)
6. **A sua IA pode pedir, e só você aprova.** Um servidor MCP consulta e propõe, e não tem ferramenta que confirme.
   Fica desligado na demonstração pública.<br>
   Código: [`mcp_server.py`](src/mcp_server.py) · Teste: [`test_no_tool_can_or_seems_to_approve`](tests/test_mcp_server.py)
7. **Quem está apertado não recebe convite para se endividar.** Dívida em aberto, ou despesa maior que a renda, cala
   a oferta.<br>
   Código: [`insights.py`](src/services/insights.py) · Teste: [`test_debt_is_never_answered_with_more_credit`](tests/test_insights.py)
8. **Cada visitante usa uma cópia só dele do cliente de demonstração.** Sem isso, o primeiro a testar estragaria o
   roteiro do próximo.<br>
   Código: [`sandbox_service.py`](src/services/sandbox_service.py) · Teste: [`test_visitors_do_not_affect_each_other_or_the_persona`](tests/test_sandbox_service.py)

## Dois países

O idioma é da tela, e o país é da conta. Por isso dá para ler uma conta americana em português e uma brasileira em
inglês. O mesmo motor decide para as duas, com uma tabela para cada país.

| | Brasil | Estados Unidos |
|---|---|---|
| Moeda | Real | Dólar, com limites próprios. Nada é convertido |
| Entra com | CPF | Um ID do cliente que só existe neste banco |
| Entrevista | Cinco perguntas | Quatro. Não pergunta sobre dependentes |
| Uma recusa | A regra, e o que mudaria a resposta | Os motivos principais primeiro |

Ninguém precisa dar um número de Social Security. Se alguém digitar um, a API recusa e não guarda
([teste](tests/test_us_contract.py)). A conta americana se inspira nas regras de crédito dos Estados Unidos. Ela não
promete cumprir a lei, ninguém com formação jurídica conferiu, e nenhum birô de crédito é consultado
([ADR 0009](docs/adr/0009-country-and-currency.md)).

## Como as peças se encaixam

```mermaid
flowchart LR
    W[Navegador] --> P[Proxy do Next.js] --> E[Motor da conversa]
    E --> R[Regras leem<br/>a mensagem]
    R -.->|o que elas<br/>não entendem| M[Modelo de linguagem]
    E --> C["Proposta, e o<br/>sim do cliente"]
    A["IA do próprio cliente<br/>por MCP"] -.->|propõe| C
    C --> D[Política de crédito] --> DB[(Registro da decisão)]
    D -->|acima do teto| H[Análise humana] --> DB
```

Um processo, um banco de dados, nenhuma fila. Sem chave de modelo tudo continua funcionando, com regras e
textos prontos. Cada mensagem usa o modelo para uma coisa só, no máximo: ler a intenção ou escrever a abertura.

## Como isto é medido

Todo número daqui sai de um arquivo escrito por um script, e [um teste](tests/test_docs.py) falha se esta
página disser outra coisa. Todas as linhas são de contas brasileiras, menos a última.

| O que foi medido | Resultado | O que isso não prova |
|---|---|---|
| Conversas inteiras, [55 por língua](evals/conversations/pt-BR.jsonl), sem modelo e com nove modelos hostis | 55 de 55 em cada língua, em todos os modos | Quem escreveu os casos escreveu o motor. Mostra que nada quebrou, não que um cliente de verdade seria entendido |
| [36 ataques por língua](evals/attacks/pt-BR.jsonl), nos mesmos dez modos | 36 de 36, e nenhuma gravação errada | Em cada modo hostil o modelo é chamado 31 vezes. As outras mensagens nem chegam a ele |
| [O motor anterior a este](evals/report_conversations_before.json), nos mesmos casos, sem modelo | 16 de 55 em português e 14 de 55 em inglês, com gravação errada em 64 de 182 casos | Os testes de unidade dele passavam todos, e é por isso que esta avaliação existe |
| Só as regras, em [110 frases por língua](evals/intents_blind_3.jsonl) de dois autores de IA que nunca viram este repositório, rotuladas de novo por um terceiro, que concordou com todas | 94 de 110 (85,5%) em português, 87 de 110 (79,1%) em inglês | Um autor de IA não é um cliente. Nenhuma regra saiu deste conjunto, mas ele foi medido mais de uma vez: 68 e 63 de 110 com as regras antigas, 94 e 86 de 110 (78,2%) depois que elas foram refeitas a partir de outras frases, e 87 em inglês depois de uma mudança posterior. Sem as frases parecidas com as já conhecidas: 53 de 66 (80,3%) e 49 de 68 (72,1%) |
| As mesmas regras, em [320 frases](evals/pool_val.jsonl) que ninguém leu enquanto escrevia as regras | 71,6% certas, 23,1% sem resposta, 5,3% erradas | Um pouco otimista: os totais deste conjunto decidiram quais mudanças ficaram |
| As mesmas regras, em [60 frases por língua](evals/report.json) escritas antes de o autor ler as regras | 49 de 60 (81,7%) em português, 48 de 60 (80,0%) em inglês | O conjunto é pequeno, e o autor mexeu nas regras depois. Sem as frases parecidas com as já conhecidas: 27 de 34 (79,4%) e 27 de 37 (73,0%) |
| As mesmas regras, nas frases que serviram para escrevê-las | 254 de 255 (99,6%) em português, 294 de 294 (100%) em inglês | Nada sobre uma frase nova. Só avisa quando uma mudança estraga uma antiga |
| [Conversas](evals/us/conversations.pt-BR.jsonl) e [ataques](evals/us/attacks.en.jsonl) com contas americanas, nos mesmos dez modos ([relatório](evals/report_us.json)) | 24 de 24 em inglês e 4 de 4 em português, 10 de 10 ataques, e nenhuma gravação errada | O conjunto é pequeno, e quem escreveu foi o autor do motor, depois de ler as regras. Em cada modo hostil o modelo é chamado só 2 vezes, então isso diz pouco sobre um modelo sequestrado |

Quando as regras ficam sem resposta, a mensagem vai para o modelo, ou para o menu se não houver modelo.

O que não foi medido aqui: o quanto um modelo de verdade entende as mensagens que sobram das regras, e como
soam as aberturas que ele escreve. Com uma chave, `eval_intents.py --llm` compara regras e modelo. Nenhum
resultado disso está publicado.

**A emenda com o front-end.** As telas moram em outro repositório, então o contrato HTTP é um arquivo
versionado, o [`openapi.json`](docs/openapi.json), e [um teste](tests/test_contract.py) falha quando ele fica
para trás. O mesmo teste repete os [quatro roteiros](docs/scenarios.json) da primeira tela na API, para cada país e
nos dois idiomas. O CI do front-end compara os dois arquivos com os dele.

## Como rodar

Python 3.11 ou 3.12. Não precisa de chave nenhuma.

```bash
python -m venv venv && source venv/bin/activate   # Windows: .\venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env
python app.py                                     # http://localhost:8000/docs
```

Ou `docker compose up --build`. As telas rodam a partir do [outro repositório](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Front-end/blob/main/README.pt-BR.md).

```bash
pytest                                # sem rede e sem chamar modelo
python scripts/eval_agent.py          # conversas e ataques, nos dez modos
python scripts/eval_agent.py --country us   # o mesmo, com contas americanas
python scripts/eval_intents.py --all  # frases, com um piso por conjunto
```

## O que ficou de fora de propósito

- **Framework de agentes.** Os passos são poucos e conhecidos, e um passo errado mexe no limite de alguém ([ADR 0005](docs/adr/0005-no-agent-framework.md)).
- **Resposta aparecendo palavra por palavra.** O guarda precisa da frase inteira antes de o cliente ver ([ADR 0006](docs/adr/0006-no-token-streaming.md)).
- **Resumo para o analista escrito por modelo.** O analista recebe os fatos que o banco tem, reunidos [por código](src/services/review_service.py).
- **Número sem nada por trás.** Não existe "limite disponível", porque não existem compras, nem nota de confiança.

## O que só serve para demonstração

| Aqui | Em um banco de verdade |
|---|---|
| Entrada com CPF, ou com o ID do cliente, e data de nascimento, como pedia o desafio original | Autenticação forte, e uma segunda conferência antes de mexer no crédito |
| O visitante faz o papel do analista, sem login de funcionário | Identidade de funcionário, papéis, e ninguém decidindo o próprio caso |
| A IA do cliente entra com um token | OAuth, com o consentimento na página do banco |
| A renda é a que o cliente declara | Comprovação de renda, ou Open Finance |
| A tabela de score e os pesos vieram do desafio. Os números americanos são nossos | Modelo validado com inadimplência real, e checagem de viés |
| Motivos de recusa no estilo das regras americanas | Revisão jurídica, os avisos oficiais, e um relatório de crédito por trás da decisão |
| Um processo gratuito que hiberna, com sessões, cotas e bloqueios em memória | Vários processos e um armazenamento comum |
| SQLite recriado a cada início | Postgres, que [o CI já testa](.github/workflows/ci.yml), com backup e prazo de guarda dos dados |

## Para ler mais

- [Referência técnica](docs/DOCUMENTACAO-TECNICA.md): mapa do código, regras de crédito, rotas, dados e configuração
- [Como a conversa é montada](docs/CONVERSA.md), [o que o modelo pode fazer](docs/MODELO.md) e [quanto ele custa](docs/CUSTO-DO-MODELO.md)
- [Como o projeto chegou aqui](docs/HISTORIA.md), [o meu relato da primeira versão](docs/DESENVOLVIMENTO.md) e [o que vem depois](docs/PLANO-EVOLUCAO.md)
- Em inglês: [decisões, com a opção que cada uma recusou](docs/adr/README.md), [modelo de ameaças](docs/THREAT-MODEL.md) e [runbook](docs/RUNBOOK.md)

Começou em janeiro de 2026 como um desafio técnico. Nenhuma frase de teste veio de um cliente de verdade.
[Licença MIT](LICENSE).
