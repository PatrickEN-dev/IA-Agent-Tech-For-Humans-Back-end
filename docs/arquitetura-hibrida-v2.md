# Arquitetura da conversa

O código decide, o modelo só ajuda a entender e a cumprimentar. Uma mensagem passa por quatro peças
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

## Quem decide o quê

| Momento | Quem | Por quê |
|---|---|---|
| CPF, data, valor, moeda, sim ou não | `src/nlu` | Leitura determinística, em 0 ms e testável |
| Intenção de uma frase clara | `src/nlu/rules.py` | Sem rede. Na dúvida, abstém |
| Intenção que as regras não leram | modelo, pelo `LLMGateway` | Só depois do login e fora de um fluxo |
| Limite, score, aprovação | `src/policy` e `src/services` | O modelo nunca vê nem escreve um número |
| Frase de abertura em saudação, agradecimento, despedida e menu | modelo, conferido pelo guarda | O resto do texto é do código, letra por letra |

O que sai para o provedor e o que o guarda confere está em
[llm-intent-architecture.md](llm-intent-architecture.md).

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

## Trocar de assunto

Perguntar o limite no meio da entrevista guarda as respostas em `session.paused`. Atendido o outro
assunto, a conversa oferece voltar, uma vez. Cada resposta termina com uma pergunta só, porque com
duas no ar o "sim" abriria a errada: o convite do outro assunto dá lugar à volta, e um cartão aberto
adia a volta para depois dele.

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
- `tests/test_chat_contract.py`: o que as telas esperam em cada resposta
- `tests/test_engine.py` e `tests/test_actions.py`: comandos, sessão, reenvio, propostas
- um arquivo `test_*_flow.py` por fluxo
