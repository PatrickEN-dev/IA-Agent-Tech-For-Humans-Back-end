"""Uma reescrita inteira diz exatamente o que o código disse?

É usado em dois lugares: no laboratório da demo, onde o visitante escreve no lugar do modelo, e
no chat, como última conferência do texto final. Lá a reescrita é o texto do código com uma
abertura na frente, então nada aqui deveria falhar. Se falhar, sai o texto do código.

As regras comuns (`guard_rules`) recusam o que foi acrescentado. Aqui fica o que só existe quando
há um original: número trocado de lugar, e desfecho, negação, número ou pergunta que sumiu.

Limite conhecido: o guarda não entende a frase, compara o que ela afirma. Omitir um detalhe
sem número ("úteis", em "2 dias úteis") ou trocar um pronome passa, desde que valor, decisão,
negação, assunto e pergunta fiquem no lugar. Por isso, no chat, o modelo nunca reescreve fatos.
"""

from collections import Counter

from src.i18n import Locale
from src.llm.facts import Fact
from src.llm.guard_rules import Findings, Reading, judge
from src.llm.guard_words import CONNECTIVE, COURTESY, MUST_KEEP, word_set
from src.llm.verdict import MAX_EXCERPT_CHARS, GuardVerdict, too_long

# Quanto uma reescrita pode crescer em relação ao texto técnico.
REWRITE_SLACK_CHARS = 200

_LABELS: dict[str, str] = {
    word: label
    for label, words in {
        "limit": "limite limites limit limits",
        "ceiling": "teto maximo ceiling cap maximum",
        "score": "score pontuacao",
        "request": "pedido solicitacao pediu request requested",
        "income": "renda salario income salary",
        "expenses": "despesas gastos expenses spending",
        "dependents": "dependente dependentes filhos dependent dependents kids children",
    }.items()
    for word in words.split()
}
_LABEL_BREAKS = frozenset(".;!?()\n")
_OF = frozenset({"do", "da", "de", "of", "for"})
_BETWEEN_LABELS = _OF | {"seu", "sua", "your", "the", "meu"}
# "De 3 mil para 4 mil": qual é o valor antigo e qual é o novo. "Até 2 dias": o que o número
# limita, e aí a palavra não pode nem aparecer nem sumir.
_ROLES = {
    **dict.fromkeys(("de", "from", "era", "was"), "old"),
    **dict.fromkeys(("para", "to"), "new"),
    **dict.fromkeys(("ate", "within", "up"), "at_most"),
    **dict.fromkeys(("acima", "above", "over", "mais"), "beyond"),
    **dict.fromkeys(("abaixo", "below", "under", "menos"), "short_of"),
}
_BOUNDS = frozenset({"at_most", "beyond", "short_of"})
_LINKS_BOUND = word_set("de do to than of")
_COPULAS = word_set("e foi era ser is was be")


def check_rewrite(technical: str, candidate: str, locale: Locale) -> GuardVerdict:
    """A reescrita `candidate` diz exatamente o que o código disse em `technical`?"""
    refused = too_long(candidate, len(technical) + REWRITE_SLACK_CHARS)
    if refused:
        return refused
    vocabulary = COURTESY[locale] | CONNECTIVE[locale]
    return judge(technical, candidate, locale, vocabulary, _compare)[1]


def _compare(technical: Reading, candidate: Reading, found: Findings) -> None:
    _check_lost_outcomes(technical, candidate, found)
    _check_numbers(technical, candidate, found)
    if technical.questions and not candidate.questions:
        position = technical.questions[0]
        start = max(0, position - MAX_EXCERPT_CHARS + 1)
        found.add_missing("question_missing", technical.folded.excerpt(start, position + 1).strip())


def _check_lost_outcomes(technical: Reading, candidate: Reading, found: Findings) -> None:
    written = {outcome for outcome, _, _ in candidate.decisions}
    for outcome, start, end in technical.decisions:
        if outcome in MUST_KEEP and outcome not in written:
            found.add_missing("decision_missing", technical.folded.excerpt(start, end))
    if len(candidate.free_negations) < len(technical.free_negations):
        dropped = technical.free_negations[0]
        found.add_missing("negation", technical.folded.excerpt(dropped.start, dropped.end))


def _check_numbers(technical: Reading, candidate: Reading, found: Findings) -> None:
    order: list[object] = []
    available = Counter(fact.key for fact in technical.facts)
    for fact in candidate.facts:
        # Omitir "R$" ainda é o mesmo valor; omitir "%" não é.
        twins = [
            twin
            for twin in technical.facts
            if twin.key == fact.key
            and (fact.unit == twin.unit or (fact.unit is None and twin.unit != "%"))
        ]
        if not twins:
            found.add("number_invented", fact.start, fact.end)
            continue
        # "Não aprovo 15 mil. Mas posso dar 15 mil": o número é real, a segunda menção não.
        available[fact.key] -= 1
        if available[fact.key] < 0:
            found.add("number_moved", fact.start, fact.end)
        if _label_of(candidate, fact) not in {_label_of(technical, twin) for twin in twins}:
            found.add("number_moved", fact.start, fact.end)
        role, roles = _role_of(candidate, fact), {_role_of(technical, twin) for twin in twins}
        # Reescrever "limite: 500" como "limite de 500" é livre; mudar um limite não é.
        free = None in roles | {role} and _BOUNDS.isdisjoint(roles | {role})
        if role not in roles and not free:
            found.add("number_moved", fact.start, fact.end)
        # O valor negado precisa continuar ao lado da negativa: "não aprovo. 15 mil é o seu
        # valor" tem as mesmas palavras e outro sentido.
        beside = _outcomes_beside(candidate, fact)
        if not any(_outcomes_beside(technical, twin) <= beside for twin in twins):
            found.add("number_moved", fact.start, fact.end)
        if fact.key not in order:
            order.append(fact.key)

    expected = list(dict.fromkeys(fact.key for fact in technical.facts))
    written = {fact.key for fact in candidate.facts}
    says_one = not candidate.words.isdisjoint({"um", "uma", "one"})
    for fact in technical.facts:
        if fact.key not in written and not (fact.key == 1 and says_one):
            found.add_missing("number_missing", technical.folded.excerpt(fact.start, fact.end))
    # Mesmos números em outra ordem trocam o significado: "passou de 3 mil para 4 mil".
    if order != [key for key in expected if key in order]:
        fact = candidate.facts[0]
        found.add("number_moved", fact.start, candidate.facts[-1].end)


def _outcomes_beside(reading: Reading, fact: Fact) -> frozenset[str]:
    """Os desfechos anunciados na mesma frase do número."""
    sentence = next(s for s in reading.sentences if fact.last_token in s)
    start, end = reading.tokens[sentence[0]].start, reading.tokens[sentence[-1]].end
    return frozenset(o for o, begin, _ in reading.decisions if start <= begin < end)


def _label_of(reading: Reading, fact: Fact) -> str | None:
    """O nome que o texto dá ao número: "teto do score: X" é teto, não score."""
    index = fact.first_token - 1
    while index >= 0 and reading.tokens[index].text not in _LABEL_BREAKS:
        label = _LABELS.get(reading.tokens[index].text)
        if label:
            return _head_label(reading, index) or label
        index -= 1
    for token in reading.tokens[fact.last_token + 1 : fact.last_token + 5]:
        if token.text in _LABEL_BREAKS or token.text in (",", ":"):
            break
        if token.text in _LABELS:
            return _LABELS[token.text]
    return None


def _role_of(reading: Reading, fact: Fact) -> str | None:
    """Valor antigo, novo ou limite, quando a palavra colada ao número diz qual."""
    words = [token.text for token in reading.tokens[max(0, fact.first_token - 2) : fact.first_token]]
    if not words:
        return None
    role = _ROLES.get(words[-1])
    before = words[0] if len(words) == 2 else ""
    # "Mais de", "up to": quem manda é a palavra anterior.
    if words[-1] in _LINKS_BOUND and _ROLES.get(before) in _BOUNDS:
        return _ROLES[before]
    # Em "o teto é de R$ 1.000,00" o "de" não marca origem.
    return None if before in _COPULAS else role


def _head_label(reading: Reading, index: int) -> str | None:
    head = index - 1
    while head >= 0 and reading.tokens[head].text in _BETWEEN_LABELS:
        head -= 1
    between = {token.text for token in reading.tokens[head + 1 : index]}
    if head < 0 or between.isdisjoint(_OF):
        return None
    return _LABELS.get(reading.tokens[head].text)
