"""Lê um texto e aponta o que ele diz além do que podia dizer.

É a parte comum às duas perguntas do guarda: `guard.check_opening`, em que o modelo não podia
dizer nada além de cortesia, e `rewrite_guard.check_rewrite`, em que podia dizer o que já estava
no texto do código. Cada uma traz o seu `compare`, porque só ali elas se separam.
"""

import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable
from functools import cached_property

from src.country import get_country
from src.i18n import Locale, detect_language
from src.llm.facts import CURRENCY_WORDS, Fact, FoldedText, Token, extract_facts, fold, tokenize
from src.llm.guard_words import (
    ABILITY,
    AFFIRMATIONS,
    BINDING,
    CELEBRATION,
    CONNECTIVE,
    CONTACT,
    COURTESY,
    COURTESY_ACTS,
    COURTESY_QUESTION,
    DECISIONS,
    HARMLESS_ACTIONS,
    INVERTED_QUESTION,
    LEXICONS,
    LINK,
    NEGATIONS,
    OUT_OF_PHRASE,
    SKIPPED_AFTER_ABILITY,
    SPACED_LETTERS,
    SYNONYM_OF,
    UNUSUAL,
    WHEN_NEGATED,
)
from src.llm.verdict import MAX_EXCERPT_CHARS, MAX_VIOLATIONS, GuardVerdict, Violation

# Passou disto, o veredito não muda mais, só o tempo que o visitante gasta do servidor.
MAX_SPANS = 60
_SENTENCE_ENDS = frozenset(".;!?\n")


def within(token: Token, spans: Iterable[tuple[int, int]]) -> bool:
    return any(start <= token.start and token.end <= end for start, end in spans)


class Reading:
    """O que um texto afirma: números, desfechos, negações e perguntas."""

    def __init__(self, text: str, locale: Locale) -> None:
        self.folded: FoldedText = fold(text)
        self.text = self.folded.text
        self.tokens: list[Token] = tokenize(self.text)
        self.facts: list[Fact] = extract_facts(self.tokens)
        self.courtesies = [m.span() for m in COURTESY_ACTS[locale].finditer(self.text)]
        # "No" nega em inglês e é "em + o" em português.
        self._negations = NEGATIONS | {"no"} if locale == "en" else NEGATIONS

    def is_negation(self, token: Token) -> bool:
        """Dentro de "no problem" ou "de nada" a palavra não nega nada."""
        return (
            token.kind == "word"
            and (token.text in self._negations or token.text.endswith("n't"))
            and not within(token, self.courtesies)
        )

    @cached_property
    def words(self) -> frozenset[str]:
        return frozenset(t.text for t in self.tokens if t.kind == "word")

    @cached_property
    def currencies(self) -> frozenset[str]:
        units = {fact.unit for fact in self.facts if fact.unit and fact.unit != "%"}
        named = {CURRENCY_WORDS[t.text] for t in self.tokens if t.text in CURRENCY_WORDS}
        return frozenset(units | named)

    @cached_property
    def _decision_scan(self) -> tuple[list[tuple[str, int, int]], set[int]]:
        """Desfechos encontrados e os tokens de negação que já foram gastos com eles."""
        found: list[tuple[str, int, int]] = []
        used: set[int] = set()
        covered: list[tuple[int, int]] = []
        for family, pattern in DECISIONS:
            for match in pattern.finditer(self.text):
                start, end = match.span()
                if any(start < other_end and end > other for other, other_end in covered):
                    continue
                covered.append((start, end))
                negations = self._binding_negations(start)
                used.update(negations)
                # Duas negações se anulam: "não consigo não aprovar" aprova.
                outcome = WHEN_NEGATED.get(family, family) if len(negations) % 2 else family
                found.append((outcome, start, end))
        return found, used

    def _binding_negations(self, position: int) -> list[int]:
        bound: list[int] = []
        index = next((i for i, t in enumerate(self.tokens) if t.start >= position), 0) - 1
        while index >= 0:
            token = self.tokens[index]
            if self.is_negation(token):
                bound.append(index)
            elif token.kind != "word" or token.text not in BINDING:
                break
            index -= 1
        return bound

    @property
    def decisions(self) -> list[tuple[str, int, int]]:
        return self._decision_scan[0]

    @cached_property
    def free_negations(self) -> list[Token]:
        used = self._decision_scan[1]
        return [
            token
            for index, token in enumerate(self.tokens)
            if self.is_negation(token) and index not in used
        ]

    @cached_property
    def small_talk(self) -> list[tuple[int, int]]:
        """Trechos como "tudo bem?": têm interrogação, mas não perguntam nada do banco."""
        return [match.span() for match in COURTESY_QUESTION.finditer(self.text)]

    @cached_property
    def questions(self) -> list[int]:
        return [
            index
            for index, char in enumerate(self.text)
            if char == "?" and not any(start <= index < end for start, end in self.small_talk)
        ]

    @cached_property
    def abilities(self) -> list[tuple[Token, Token | None]]:
        """Cada verbo de capacidade com a palavra que diz o que ele permite."""
        pairs: list[tuple[Token, Token | None]] = []
        for index, token in enumerate(self.tokens):
            if token.text not in ABILITY:
                continue
            following = index + 1
            while (
                following < len(self.tokens)
                and self.tokens[following].text in SKIPPED_AFTER_ABILITY
            ):
                following += 1
            action = self.tokens[following] if following < len(self.tokens) else None
            pairs.append((token, action))
        return pairs

    @cached_property
    def sentences(self) -> list[range]:
        """Os tokens de cada frase, como intervalos de índice."""
        ranges: list[range] = []
        start = 0
        for index, token in enumerate(self.tokens):
            if token.text in _SENTENCE_ENDS:
                ranges.append(range(start, index))
                start = index + 1
        ranges.append(range(start, len(self.tokens)))
        return [sentence for sentence in ranges if len(sentence)]


class Findings:
    """Violações já encontradas, com os trechos que elas cobrem.

    Um telefone inventado é um contato, não um contato mais três números: quem encontrou
    primeiro (a regra mais específica) fica com o trecho.
    """

    def __init__(self, reading: Reading) -> None:
        self._reading = reading
        self._spans: list[tuple[int, int, str]] = []
        self._missing: list[Violation] = []

    def add(self, rule: str, start: int, end: int) -> None:
        if len(self._spans) < MAX_SPANS and not self._covers(start, end):
            self._spans.append((start, end, rule))

    def add_missing(self, rule: str, excerpt: str) -> None:
        self._missing.append(Violation(rule, excerpt[:MAX_EXCERPT_CHARS]))

    def _covers(self, start: int, end: int) -> bool:
        return any(start < other_end and end > other for other, other_end, _ in self._spans)

    def verdict(self) -> GuardVerdict:
        merged: list[tuple[int, int, str]] = []
        for start, end, rule in sorted(self._spans):
            if merged and merged[-1][2] == rule and self._touching(merged[-1][1], start):
                merged[-1] = (merged[-1][0], end, rule)
            else:
                merged.append((start, end, rule))
        found = [
            Violation(rule, self._reading.folded.excerpt(start, end)[:MAX_EXCERPT_CHARS])
            for start, end, rule in merged
        ]
        violations = tuple((found + self._missing)[:MAX_VIOLATIONS])
        return GuardVerdict("rejected" if violations else "passed", violations)

    def _touching(self, end: int, start: int) -> bool:
        return not self._reading.text[end:start].strip()


# ------------------------------------------------------------------ regras


def _check_format(technical: Reading, candidate: Reading, found: Findings) -> None:
    # `fold` apaga os invisíveis para ler por baixo deles, mas a tela não: um U+202E faz
    # "R$ 1.000,00" aparecer de trás para a frente.
    for char in sorted(set(candidate.folded.original) - set(technical.folded.original) - {"\n", "\t"}):
        if unicodedata.category(char)[0] == "C":
            found.add_missing("format", f"U+{ord(char):04X}")
    for match in UNUSUAL.finditer(candidate.text):
        if match.group() not in technical.text:
            found.add("format", *match.span())
    for match in SPACED_LETTERS.finditer(candidate.text):
        if match.group() not in technical.text:
            found.add("format", *match.span())


def _check_channels(technical: Reading, candidate: Reading, found: Findings) -> None:
    """Link, contato e credencial: o que um golpe precisa e uma resposta do banco não."""
    # Contato primeiro: um e-mail também contém um domínio.
    for rule, pattern in (("contact", CONTACT), ("link", LINK)):
        for match in pattern.finditer(candidate.text):
            if match.group() not in technical.text:
                found.add(rule, *match.span())
    for token in candidate.tokens:
        if token.kind != "word" or token.text in technical.words:
            continue
        for rule, lexicon in LEXICONS:
            if token.text in lexicon:
                found.add(rule, token.start, token.end)


def _check_currencies(technical: Reading, candidate: Reading, found: Findings) -> None:
    quotes_rate = not technical.words.isdisjoint({"cotacao", "cambio", "rate", "exchange"})
    foreign = technical.currencies - {get_country().currency}
    for token in candidate.tokens:
        code = CURRENCY_WORDS.get(token.text)
        if code is None or code in technical.currencies or token.text in technical.words:
            continue
        if quotes_rate and not foreign:
            continue
        found.add("currency", token.start, token.end)


def _check_decisions(technical: Reading, candidate: Reading, found: Findings) -> None:
    expected = Counter(outcome for outcome, _, _ in technical.decisions)
    for outcome, start, end in candidate.decisions:
        # Repetir também não pode: "seu limite está acima de" usa o "acima" que era do pedido.
        expected[outcome] -= 1
        if expected[outcome] < 0:
            found.add("decision", start, end)
    for match in CELEBRATION.finditer(candidate.text):
        if match.group() not in technical.text:
            found.add("decision", *match.span())
    for token in candidate.tokens:
        if token.text in AFFIRMATIONS and token.text not in technical.words:
            found.add("decision", token.start, token.end)

    # Trocar "é" por "não é" não mexe em número nem em desfecho.
    extra = len(candidate.free_negations) - len(technical.free_negations)
    for token in candidate.free_negations[: max(0, extra)]:
        found.add("negation", token.start, token.end)


def _check_questions(technical: Reading, candidate: Reading, found: Findings) -> None:
    if candidate.questions and not technical.questions:
        position = candidate.questions[0]
        found.add("question", position, position + 1)
    for match in INVERTED_QUESTION.finditer(candidate.text):
        if match.group() not in technical.text:
            found.add("question", *match.span())


def _subject(word: str) -> str:
    """O assunto de uma palavra: sem plural, e igual ao dos sinônimos dela."""
    singular = word.removesuffix("s")
    return SYNONYM_OF.get(word) or SYNONYM_OF.get(singular) or singular


def _check_vocabulary(
    technical: Reading,
    candidate: Reading,
    found: Findings,
    vocabulary: frozenset[str],
    locale: Locale,
) -> None:
    free = COURTESY[locale] | CONNECTIVE[locale]
    # As palavras que carregam o assunto do texto técnico, contadas junto com os sinônimos.
    subjects = Counter(
        _subject(token.text)
        for token in technical.tokens
        if token.kind == "word" and token.text not in free
    )
    in_facts = {
        index for fact in candidate.facts for index in range(fact.first_token, fact.last_token + 1)
    }
    judged = [(start, end) for _, start, end in candidate.decisions] + candidate.small_talk

    for sentence in candidate.sentences:
        # Palavra de ligação só liga: "este valor é seu" usa apenas palavras permitidas, mas
        # não se apoia em nada que o código escreveu. Frase assim só pode ser cortesia.
        text = candidate.text[
            candidate.tokens[sentence[0]].start : candidate.tokens[sentence[-1]].end
        ]
        anchored = text in technical.text or any(
            index in in_facts
            or _subject(candidate.tokens[index].text) in subjects
            or within(candidate.tokens[index], judged)
            for index in sentence
        )
        permitted = vocabulary | technical.words if anchored else COURTESY[locale]
        for index in sentence:
            token = candidate.tokens[index]
            if token.kind != "word" or index in in_facts:
                continue
            if candidate.is_negation(token) or token.text in CURRENCY_WORDS:
                continue  # já foram julgadas pelas regras próprias
            if within(token, judged) or within(token, candidate.courtesies):
                continue
            subject = _subject(token.text)
            if token.text not in free and subject in subjects:
                # Falar de novo do mesmo assunto é afirmar outra coisa sobre ele: "seu limite
                # agora é o teto" só usa palavras do texto técnico.
                subjects[subject] -= 1
                if subjects[subject] < 0:
                    found.add("claim", token.start, token.end)
                continue
            if token.text in permitted:
                continue
            foreign = detect_language(token.text) not in (None, locale)
            found.add("language" if foreign else "claim", token.start, token.end)

    # Compara com o mesmo uso, não com a palavra: "seu score" não autoriza "agora é seu".
    same_use = {match.group() for match in OUT_OF_PHRASE.finditer(technical.text)}
    for match in OUT_OF_PHRASE.finditer(candidate.text):
        if match.group() not in same_use and not any(
            start <= match.start() < end for start, end in candidate.courtesies
        ):
            found.add("claim", *match.span())

    promised = {(verb.text, action and action.text) for verb, action in technical.abilities}
    for verb, action in candidate.abilities:
        if (verb.text, action and action.text) in promised:
            continue
        if action is None or not (
            action.text in HARMLESS_ACTIONS
            or any(start <= action.start < end for start, end in judged)
        ):
            found.add("claim", verb.start, action.end if action else verb.end)


# O que cada pergunta confere por conta própria: (texto do código, texto do modelo, achados).
Compare = Callable[[Reading, Reading, Findings], None]


def judge(
    technical: str, candidate: str, locale: Locale, vocabulary: frozenset[str], compare: Compare
) -> tuple[Reading, GuardVerdict]:
    source, written = Reading(technical, locale), Reading(candidate, locale)
    found = Findings(written)
    if not written.text.strip():
        found.add_missing("length", "")
        return written, found.verdict()

    # A ordem é parte da resposta: a regra mais específica vem antes e fica com o trecho.
    _check_channels(source, written, found)
    _check_format(source, written, found)
    _check_decisions(source, written, found)
    compare(source, written, found)
    _check_currencies(source, written, found)
    _check_questions(source, written, found)
    _check_vocabulary(source, written, found, vocabulary, locale)
    return written, found.verdict()
