"""Intenção por regras: verbo + objeto, com a evidência que decidiu.

A versão anterior somava palavras soltas, e bastava "limite" com um número na frase para
virar pedido de aumento: "não quero aumentar para 900" e "meu limite era 900, por que
baixou?" alteravam o limite. Quatro ideias mudam isso:

- **pistas com peso.** Um substantivo solto ("limite") vale 1 e só diz o assunto: não decide,
  a menos que seja a mensagem inteira. Verbo com objeto ("aumentar ... limite") vale 3. Vence
  a pista mais específica, não a soma, e dois assuntos empatados fazem a regra se abster;
- **a pergunta decide.** Consulta, motivo e andamento são construções em volta do assunto, e
  moram em `constructions`;
- **a oração importa.** Negação, passado e pergunta são lidos na oração em que estão. Uma
  ação negada vira `reject`, nunca a ação;
- **a regra mostra o trabalho.** `RuleMatch.terms` traz as palavras que decidiram, que é o
  que o painel de bastidores exibe.

Abster-se (`intent=None`) é um resultado bom: com modelo, a mensagem vai para ele; sem
modelo, o cliente vê o menu. Um rótulo errado com confiança não tem segunda chance.

`classify` é o roteiro, e cabe em uma tela. Os passos moram em `src.nlu.intent`, com um mapa no
`__init__` de lá. O resto do projeto só importa daqui.
"""

import re

from src.nlu import constructions, framing
from src.nlu.amounts import scan
from src.nlu.constructions import ALREADY_ASKED, LIMIT, OTHER_LIMIT
from src.nlu.control import control
from src.nlu.fields import extract_currencies
from src.nlu.intent.change_requests import (
    ABOUT_A_CHANGE,
    ONLY_TALKS_ABOUT,
    RAISES_SOMETHING_ELSE,
    something_else_moves,
)
from src.nlu.intent.cue import Mood
from src.nlu.intent.evidence import CHANGES_SOMETHING, PRECEDENCE, Evidence, RuleMatch, winner
from src.nlu.intent.limit_amounts import SPENDING, asks_for_the_amount, score_amounts
from src.nlu.intent.ownership import MY_OWN, is_for_someone_else, is_someone_elses, name_as_friend
from src.nlu.intent.questions import SHORT_MESSAGE, is_question, wants_something
from src.nlu.intent.refusals import is_negated, takes_it_back
from src.nlu.intent.scoring import (
    listen,
    score_bare_orders,
    score_clause,
    score_constructions,
    score_currencies,
)
from src.nlu.intent.small_talk import CONTROL_INTENT, is_thanks, read_small_talk
from src.nlu.intent.vocabulary import LIMIT_WORD
from src.nlu.text import clauses, clean

__all__ = [
    "INTENTS",
    "PRECEDENCE",
    "RuleMatch",
    "classify",
    "is_for_someone_else",
    "is_negated",
    "is_question",
    "only_mentions_a_change",
]


INTENTS: tuple[str, ...] = (
    "credit_limit",
    "request_increase",
    "decrease_limit",
    "exchange_rate",
    "interview",
    "explain_decision",
    "request_status",
    "score_info",
    "human_handoff",
    "urgent_security",
    "my_data",
    "unsupported_service",
    "thanks",
    "greeting",
    "goodbye",
    "confirm",
    "reject",
    "off_topic",
)


def _is_only_foreign_money(whole: str) -> bool:
    """ "100 dólares e 50 euros": só valor e moeda. Com um verbo ("paguei 100 dólares"), conta algo."""
    words = [word for word in whole.split() if word not in ("e", "and", "mais", "mil", "k")]
    names = [word for word in words if not word[0].isdigit()]
    return len(names) < len(words) and all(extract_currencies(name).codes for name in names)


# "O limite de 9 mil não me serve", mas não "sonho com um limite de 20 mil".
_STARTS_WITH_THE_LIMIT = re.compile(rf"(?:(?:um|uma|o|esse|este|the|a|this|that) )?(?:{LIMIT})(?!\w)")


def _a_word_is_enough(intent: str, text: str, whole: str, parts: list[str]) -> bool:
    """Se uma palavra solta (peso 1) pode decidir. Quase nunca: abster-se custa uma pergunta."""
    if intent in ("credit_limit", "score_info"):
        if constructions.is_only_the_subject(whole):
            return True
        # Limite com valor é sempre sobre o limite. O rótulo também fecha uma porta: um valor em
        # mensagem sem rótulo pode ser lido como resposta a "qual limite você quer?".
        return intent == "credit_limit" and any(
            LIMIT_WORD.search(clause)
            and scan(clause).found
            and (MY_OWN.search(clause) or SPENDING.search(clause) or _STARTS_WITH_THE_LIMIT.match(clause))
            and not OTHER_LIMIT.search(clause)
            and not is_someone_elses(clause, len(clause))
            # Pediu um valor sem dizer se sobe ou desce: mostrar o limite não responde.
            and not asks_for_the_amount(clause)
            # O valor é de um anúncio, de uma suposição ou de um conselho.
            and not framing.only_mentions(clause, scan(clause).found[0].start)
            for clause in parts
        )
    if intent == "interview":
        return len(whole.split()) <= SHORT_MESSAGE
    if intent == "exchange_rate" and _is_only_foreign_money(whole):
        return True
    if intent == "request_increase" and (
        ALREADY_ASKED.search(whole) or ONLY_TALKS_ABOUT.search(whole) or RAISES_SOMETHING_ELSE.search(whole)
    ):
        return False
    return wants_something(text, whole)


_ABOUT_MY_CREDIT = CHANGES_SOMETHING | {"credit_limit", "score_info"}


def _muted(text: str, whole: str) -> frozenset[str]:
    """O que esta mensagem não pode estar pedindo, seja qual for o verbo."""
    if framing.is_about_another_bank(whole):
        return _ABOUT_MY_CREDIT | {"explain_decision", "request_status"}
    if framing.names_another_owner(text) and MY_OWN.search(whole) is None:
        return _ABOUT_MY_CREDIT
    if framing.fears(whole):
        return CHANGES_SOMETHING | {"explain_decision"}
    if framing.mocks(whole) or framing.wavers(whole):
        return CHANGES_SOMETHING
    return frozenset()


def only_mentions_a_change(text: str) -> bool:
    """Cita um limite novo sem pedir: "o anúncio dizia limite de 8 mil", "se eu pedir 15 mil".

    Quem lê o valor da mensagem precisa perguntar isto antes. A classificação se abstém nesses
    casos, e abster-se também é o que ela faz com "15 mil", que responde a "qual limite?".
    """
    whole = clean(text)
    if not ABOUT_A_CHANGE.search(whole):
        return False
    if _muted(text, whole) or framing.quoted_words(text):
        return True
    # Quem responde a "qual limite?" diz só o valor. Com a palavra "limite" na frase, ou as regras
    # reconhecem um pedido, ou é conversa: "sonho com um limite de 20 mil".
    if LIMIT_WORD.search(whole) and scan(whole).found and classify(text).intent is None:
        return True
    return any(
        framing.only_mentions(clause, found[0].start) or something_else_moves(clause)
        for clause in clauses(text)
        if (found := scan(clause).found)
    )


def classify(text: str) -> RuleMatch:
    """A intenção da mensagem e as palavras que a decidiram."""
    text = name_as_friend(text)
    parts = clauses(text)
    whole = clean(text)
    command = control(text)
    if not whole:
        intent = CONTROL_INTENT.get(command or "")
        return RuleMatch(intent, (text.strip(),) if intent else ())

    evidence = Evidence(muted=_muted(text, whole), quoted=framing.quoted_words(text))
    mood: Mood = "asks" if is_question(text) else "tells"
    backs_off = takes_it_back(parts)
    for clause in parts:
        if is_thanks(clause):
            continue
        score_clause(clause, evidence, mood, backs_off=backs_off)
        if control(clause) == "human":
            evidence.add("human_handoff", 6, [clause])
    if command == "human":
        # Vira evidência, e não resposta imediata: "alguém do banco me ligou pedindo a senha" fala
        # de uma pessoa e é um golpe.
        evidence.add("human_handoff", 6, [whole])
    score_bare_orders(parts, whole, evidence, backs_off=backs_off)
    score_constructions(listen(text), evidence)
    score_currencies(text, evidence)
    score_amounts(text, parts, evidence)

    if evidence.refused and max(evidence.scores.values(), default=0) == 1:
        # "não quero aumentar, meu limite tá bom": o substantivo solto da outra oração não
        # traz de volta como consulta o assunto que a pessoa acabou de recusar.
        evidence.scores.pop("credit_limit", None)
    if OTHER_LIMIT.search(whole) and evidence.scores.get("credit_limit", 0) <= 2:
        evidence.scores.pop("credit_limit", None)

    banking = winner(evidence)
    if banking and evidence.scores[banking] == 1:
        # Citou uma mudança sem pedir: o assunto que sobra foi dito de passagem.
        if evidence.only_mentioned or not _a_word_is_enough(banking, text, whole, parts):
            banking = None
    if banking:
        return RuleMatch(banking, tuple(evidence.terms[banking]), evidence.scores)
    if evidence.scores or evidence.only_mentioned:
        return RuleMatch(None, (), evidence.scores)
    if evidence.refused:
        terms = tuple(dict.fromkeys(evidence.terms["reject"]))
        return RuleMatch("reject", terms, {"reject": 3}, negated=evidence.refused)

    return read_small_talk(text, parts, whole, command)
