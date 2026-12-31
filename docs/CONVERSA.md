# Como a conversa é montada

O código decide. O modelo ajuda a entender uma frase ou escreve uma cortesia. Uma mensagem passa por quatro peças
em `src/conversation`, sempre na mesma ordem:

```
POST /api/unified/chat  ou  /api/unified/actions/{id}
   |
   v
engine.py       acha a sessão, espera a vez dela, escolhe o idioma, abre o trace,
   |            devolve a mesma resposta a um reenvio e varre as sessões vencidas
   v
dispatcher.py   de quem é a mensagem: comando (cancelar, voltar, repete, tchau), pergunta
   |            aberta, proposta pendente, fluxo em curso ou assunto novo
   v
flows/*.py      um assunto por arquivo: login, cadastro, crédito, decisões, entrevista,
   |            câmbio, atendimento e dados do cliente. Devolve um `Reply`, sem tocar na sessão
   v
responses.py    escreve na sessão, junta os sinais da tela e monta a resposta. É o único
                lugar que faz isso, então a resposta e o F5 contam a mesma coisa
```

`src/api/services.py` cria uma instância de cada peça. Um fluxo novo é uma classe com `name`,
`intents`, `states` e `start`, mais uma linha nesse arquivo.

A tela nunca lê a frase para saber o que mostrar. Ela usa os campos da resposta: `state`, `expects`,
`pending_offer`, `proposed_action` e `available_actions`. Os estados são estes:

| Fluxo | Arquivo | Estados |
|---|---|---|
| Login | `src/conversation/flows/auth.py` | `collecting_cpf`, `collecting_birthdate` |
| Cadastro | `src/conversation/flows/signup.py` | `signup_name`, `signup_birthdate`, `signup_cpf`, `signup_cep` |
| Limite, aumento e redução | `src/conversation/flows/credit.py` | `credit_increase_flow`, `credit_flow` |
| Entrevista | `src/conversation/flows/interview.py` | `interview_income`, `interview_employment`, `interview_expenses`, `interview_dependents`, `interview_debts`, `interview_confirm` |
| Câmbio | `src/conversation/flows/exchange.py` | `exchange_from`, `exchange_to` |
| Por que, andamento, revisão, atendente e dados do cliente | `decisions.py`, `support.py` e `my_data.py`, na mesma pasta | Respondem em uma mensagem só |

Os estados têm o mesmo nome nos dois países, porque são passos e não textos. Em uma conta americana, `collecting_cpf`
pede o ID do cliente, `signup_cpf` não acontece, porque o banco dá o ID, `signup_cep` pede o estado, e
`interview_dependents` não acontece. O que a tela precisa saber vem em `expects`: `customer_id` ou `state`.

Fora de um fluxo a sessão está em `authenticated`, ou em `goodbye` depois da despedida.

## Quem decide o quê

| Momento | Quem | Por quê |
|---|---|---|
| CPF, data, valor, moeda, sim ou não | `src/nlu` | Sem rede, e a mesma frase dá sempre a mesma leitura |
| Intenção de uma frase clara | `src/nlu/rules.py` decide, com um passo por arquivo em `src/nlu/intent` | Sem rede. Na dúvida, abstém |
| Intenção que as regras não leram | modelo, pelo `LLMGateway` | Só depois do login e fora de um fluxo |
| Limite, score, aprovação | `src/policy` e `src/services` | O modelo não decide nem escreve um número |
| Frase de abertura em agradecimento, despedida e menu | modelo, conferido pelo guarda | O resto do texto é do código, letra por letra. Uma mensagem que já usou o modelo para a intenção não usa de novo |

O que sai para o provedor e o que o guarda confere está em
[MODELO.md](MODELO.md).

## O país da conta

O idioma é da tela, e o país é da conta ([ADR 0009](adr/0009-country-and-currency.md)). `src/country/table.py` tem uma
linha por país, e o motor abre o país da sessão em cada turno, como faz com o idioma. Um fluxo pergunta à linha o que
precisa e nunca compara o código do país. Os textos que mudam estão em `src/i18n/messages/us`.

- Uma sessão sem país é brasileira. O país vem do pedido que cria a sessão e, depois do login, da conta.
- Mudar o idioma nunca muda o país.
- A ordem da data é a da pergunta, e não a da resposta: `05/04/1990` não pode mudar de sentido porque a tela trocou de
  idioma no meio.
- Um valor na outra moeda é perguntado de novo. Nada é convertido.
- Um número com o formato de um Social Security é recusado antes de tudo: antes do idioma, do histórico e do modelo.
  O histórico guarda só que havia um número, nenhuma tentativa de login é gasta, e a mesma pergunta volta.

## Propor e confirmar

Nada muda o limite ou o perfil sem um "sim" a uma pergunta que diz o que vai mudar. O fluxo abre uma
proposta em `actions.py`, a tela mostra o cartão, e a confirmação chega pelo botão ou pelo texto.

- Uma proposta vale dez minutos e só uma fica aberta. Pedir outro valor troca a anterior.
- O id da proposta é a chave da gravação: cinco cliques gravam uma vez, e o clique repetido recebe a
  mesma decisão.
- Se o limite mudou nesse meio tempo, nada é gravado e a conta é refeita.
- Um assistente externo ([ADR 0008](adr/0008-bring-your-own-ai.md)) só propõe. Quem confirma é o
  cliente, no chat.
- Recusa certa não vira cartão: não há o que confirmar, então o motivo sai na hora.

O site mostra o cartão no lugar do primeiro parágrafo da resposta, que só o leitor de tela lê. Por isso, quando ela
traz `decision` ou um `proposed_action` com valor, o primeiro parágrafo são os fatos do cartão, e os seguintes são só o
próximo passo. Uma frase a mais entra com `Reply.saying`, logo depois dos fatos. Se o cartão ficou aberto e a resposta
fala de outra coisa, o `Responder` põe os fatos dele antes.

## Trocar de assunto

Perguntar o limite no meio da entrevista guarda as respostas em `session.paused`. Atendido o outro
assunto, a conversa oferece voltar, uma vez. Cada resposta termina com uma pergunta só, porque com
duas no ar o "sim" abriria a errada: o convite do outro assunto dá lugar à volta, e um cartão aberto
adia a volta para depois dele.

Uma pergunta com assunto claro não aceita nem recusa o que está aberto. "Por que só isso?", "essa é a resposta
final?" e "resume o que eu fiz hoje" são reconhecidas em `questions.py` e respondidas em `flows/situation.py`, com os
números gravados. A conversa fiada tem uma linha em `small_talk.py`. Depois da resposta, a mesma oferta ou o mesmo
cartão volta, sem mudar.

"Voltar" refaz a pergunta anterior. "Cancelar" sai do fluxo sem gravar. Depois de duas respostas não
entendidas, a ajuda lembra que dá para cancelar.

## A sessão

- O id é sorteado pelo servidor, com 256 bits, e troca no login. O antigo não abre mais nada. Ele só
  devolve a mesma resposta ao reenvio que perdeu a rede, e isso acaba quando o cliente sai.
- As mensagens de uma sessão são atendidas uma por vez. As de sessões diferentes não se esperam.
- Tem prazo ocioso e prazo absoluto. Vencida, a próxima mensagem abre outra e diz por quê.
- O histórico é guardado sem CPF e sem data de nascimento.
- Sair refaz o objeto inteiro, então um campo novo é esquecido por padrão.
- Apagar a conta encerra também as outras abas do cliente.

Tudo isso vive na memória do processo. Reiniciar encerra as conversas, e duas instâncias não as
dividem: escalar para os lados pede um armazenamento comum.

## Quando algo falha

Uma regra de negócio (`DomainError`) vira a frase dela. Um erro inesperado vira "tive um problema
técnico", com a sessão preservada e o traceback no log. Sem modelo, ou com ele lento ou fora do ar, a
conversa segue com as regras e os textos prontos.

## Onde isto é conferido

- `tests/test_conversation_across_flows.py`: trocar de assunto, de idioma, recarregar, disputar, sair
  e voltar
- `tests/test_questions_in_the_middle.py`: perguntas feitas com uma oferta, um cartão ou a entrevista aberta
- `tests/test_chat_contract.py`: o que as telas esperam em cada resposta
- `tests/test_engine.py` e `tests/test_actions.py`: comandos, sessão, reenvio, propostas
- `tests/test_country_session.py` e `tests/test_us_contract.py`: o país da sessão, da conta e de cada resposta
- um arquivo `test_*_flow.py` por fluxo
