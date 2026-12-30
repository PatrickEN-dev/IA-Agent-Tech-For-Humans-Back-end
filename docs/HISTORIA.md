# Como o projeto chegou aqui

O README mostra o resultado. Esta página conta o que estava errado no caminho, porque é daí que vieram as
decisões.

## Janeiro de 2026: o desafio

Um desafio técnico pediu um banco com quatro agentes (triagem, crédito, entrevista e câmbio), entrada por CPF e
data de nascimento, dados em CSV e uma fórmula de score. Tudo isso continua no projeto: as rotas diretas são os
quatro agentes, os CSVs são a carga inicial e a fórmula está intacta dentro da política de crédito.

Na primeira versão, o modelo lia a intenção de cada mensagem e uma busca por pedaços de palavra ficava de reserva.
Depois ele reescrevia cada resposta em um tom mais simpático.

## Setembro de 2026: uma demonstração que outra pessoa consegue usar

O primeiro problema era de quem abria o site. Ele pedia um CPF que o visitante não tinha, e quem digitava o
próprio era bloqueado depois de três tentativas. Vieram os clientes de demonstração, o cadastro de teste e o
banco de dados no lugar dos CSVs. Vieram também o CI, o primeiro conjunto de frases rotuladas e as
regras na frente do modelo ([ADR 0001](adr/0001-rules-before-model.md)).

Ao conferir os dados, 19 dos 20 CPFs da base não passavam na conta dos dígitos verificadores. Foram trocados por
CPFs sintéticos válidos, e [um script](../scripts/fix_client_cpfs.py) confere isso no CI.

## Dezembro de 2026: testes verdes e um assistente que errava

O projeto foi atacado de propósito, com a pergunta "como eu faço isto gravar uma coisa que o cliente não pediu?".
Era fácil:

| O que acontecia | O que mudou |
|---|---|
| "Não aumenta para 10 mil" e "meu limite era 5 mil antes?" aumentavam o limite | Nada é gravado sem um cartão confirmado ([ADR 0003](adr/0003-propose-and-confirm.md)) |
| Uma resposta reescrita podia dizer "aprovado" em cima de uma recusa, sem trocar número nenhum | O modelo só escreve uma frase de abertura ([ADR 0002](adr/0002-opening-line-only.md)) |
| Repetir a mesma entrevista subia o score a cada vez | A conta parte do score de base, e uma entrevista conta a cada 30 dias |
| O limite mudava em uma transação e o registro em outra | As duas escritas vivem em uma só |
| "Encaminhei para análise" não levava a ninguém | Existe a fila, com uma pessoa que decide e escreve o motivo |
| Um visitante aprovava o aumento e o seguinte já não via o roteiro | Cada visitante usa uma cópia |
| Um cliente que escrevia em inglês recebia português | Os textos existem nas duas línguas, e a conversa segue a do cliente |

Os testes passavam porque conferiam a resposta de cada função. Ninguém olhava o fim da conversa. A avaliação de
conversas nasceu daí: ela lê o banco depois de cada caso. O motor antigo, medido por ela sem modelo, acertou 16 de
55 conversas em português e 14 de 55 em inglês, e gravou errado em 64 de 182 casos
([relatório](../evals/report_conversations_before.json)).

## O que ficou de lição

- **Um número alto pode não querer dizer nada.** As regras acertam 99,6% das frases de português que serviram para
  escrevê-las e 71,6% das que ninguém leu. O primeiro número só serve para avisar que algo quebrou.
- **Conferir o texto não basta.** O guarda antigo comparava os números antes e depois da reescrita. Era a pergunta
  errada, e só trocar o que o modelo podia escrever resolveu.
- **Pedir ao modelo que se comporte não é um controle.** O que importa está em código, com um teste ao lado.
- **Um framework não era o que faltava.** Uma máquina de estados pequena deu conta, e dá para testar cada passo
  ([ADR 0005](adr/0005-no-agent-framework.md)).

## Como isto é conferido

O que está nesta documentação foi conferido no código e, onde dá, é conferido de novo a cada mudança por
[`tests/test_docs.py`](../tests/test_docs.py). Como o projeto foi escrito, com que ajuda e com que revisão, está
em [o relato da primeira versão](DESENVOLVIMENTO.md).
