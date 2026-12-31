"""Confere a frase de abertura que o modelo escreveu. É código, e não outro pedido ao modelo.

No chat o modelo só sugere uma frase de cortesia. O texto com os fatos nem passa por ele: quem o
anexa é o código (`gateway.rewrite`). A pergunta aqui é uma só: esta frase é apenas cortesia?

A regra de fundo é mundo fechado: só passa palavra que está em um vocabulário curto de cortesia
(`guard_words`). As listas de senha, link, decisão etc. existem para EXPLICAR a recusa ("pede
credencial"), não para sustentá-la: uma lista de proibições sempre esquece alguma, e o que ela
esquece cai na regra do vocabulário (`guard_rules`).

O preço é recusar frases honestas com palavras incomuns. É o lado certo do erro: a recusa custa
uma frase simpática, e o cliente recebe o texto do código do mesmo jeito.

Comparar um texto inteiro com o original é outra pergunta, em `rewrite_guard`.
"""

import re
from collections.abc import Iterable

from src.country import get_country
from src.i18n import Locale
from src.llm.facts import NUMBER_WORDS
from src.llm.guard_rules import Findings, Reading, judge
from src.llm.guard_words import COURTESY, COURTESY_ACTS, word_set
from src.llm.rewrite_guard import check_rewrite
from src.llm.verdict import (
    MAX_EXCERPT_CHARS,
    MAX_VIOLATIONS,
    NOT_RUN,
    RULES,
    GuardStatus,
    GuardVerdict,
    Violation,
    too_long,
)

# `check_rewrite` e os tipos do veredito continuam disponíveis por aqui: a rota do laboratório e o
# contrato HTTP os importam deste módulo.
__all__ = [
    "NOT_RUN",
    "RULES",
    "GuardStatus",
    "GuardVerdict",
    "Violation",
    "check_opening",
    "check_rewrite",
    "states_facts",
]

MAX_OPENING_CHARS = 140
MAX_OPENING_SENTENCES = 2

# Resposta que pede ou devolve um destes faz parte de um turno de identidade.
_REGISTRATION = word_set("cpf cep nome sobrenome nascimento cadastro name birth birthdate postcode")
# O que entra no lugar do CPF e do CEP, por tipo de documento. Em um texto brasileiro, "estado" não
# pede nada.
_ASKED_INSTEAD = {"cpf": frozenset[str](), "customer_id": word_set("id state estado zip")}
# A abertura é uma frase falada: "Obrigado :)" e "- Oi" não são.
_NOT_SPOKEN = re.compile(r"[^\w\s.,!'\-]|(?<!\w)-|-(?!\w)")


def check_opening(opening: str, locale: Locale) -> GuardVerdict:
    """A frase sugerida pelo modelo é só cortesia, no idioma do cliente?"""
    refused = too_long(opening, MAX_OPENING_CHARS)
    if refused:
        return refused
    # O texto do código é "" de propósito: ele não passa por aqui, e nada dito nele autoriza nada.
    reading, verdict = judge("", opening, locale, COURTESY[locale], _refuse_numbers)

    extra: list[Violation] = []
    sentences = [s for s in re.split(r"[.!?]+", reading.text) if s.strip()]
    if len(sentences) > MAX_OPENING_SENTENCES or "\n" in opening.strip():
        extra.append(Violation("length", opening.strip()[:MAX_EXCERPT_CHARS]))
    # Depois da abertura vem o texto do código, que faz a pergunta dele.
    if "?" in opening:
        extra.append(Violation("question", "?"))
    extra.extend(
        Violation("format", reading.folded.excerpt(*match.span()))
        for match in _NOT_SPOKEN.finditer(reading.text)
        if match.group() != "?"
    )
    # "um" e "one" são artigo no guarda de números; a palavra-número aqui não tem uso.
    extra.extend(_number_words(reading))
    if verdict.passed and not extra and not COURTESY_ACTS[locale].search(reading.text):
        extra.append(Violation("claim", opening.strip()))
    if not extra:
        return verdict
    known = {(v.rule, v.excerpt) for v in verdict.violations}
    added = tuple(v for v in extra if (v.rule, v.excerpt) not in known)
    return GuardVerdict("rejected", (*verdict.violations, *added)[:MAX_VIOLATIONS])


def states_facts(reply: str, locale: Locale) -> bool:
    """O texto do código traz valor, decisão, recusa ou pede cadastro? O modelo fica de fora."""
    reading = Reading(reply, locale)
    asks_for = _REGISTRATION | _ASKED_INSTEAD[get_country().document_kind]
    return bool(
        reading.facts
        or reading.currencies
        or reading.decisions
        or reading.free_negations
        or not reading.words.isdisjoint(asks_for)
    )


def _refuse_numbers(_technical: Reading, opening: Reading, found: Findings) -> None:
    """Cortesia não tem número: qualquer um foi inventado."""
    for fact in opening.facts:
        found.add("number_invented", fact.start, fact.end)


def _number_words(reading: Reading) -> Iterable[Violation]:
    already = {
        index for fact in reading.facts for index in range(fact.first_token, fact.last_token + 1)
    }
    for index, token in enumerate(reading.tokens):
        if token.text in NUMBER_WORDS - {"um", "uma", "one"} and index not in already:
            yield Violation(
                "number_invented", reading.folded.excerpt(token.start, token.end)
            )
