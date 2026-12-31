"""O léxico na forma que os comparadores esperam.

Uma entrada com acento, hífen ou contração nunca casa com um texto passado por `clean`, e
nada avisa: a frase só deixa de funcionar. Era o caso de "don't" em um dos comparadores.
"""

import re

import pytest

from src.i18n import detect_language
from src.nlu import lexicon
from src.nlu.text import fold

PATTERNS = {
    name: value
    for name, value in vars(lexicon).items()
    if name.isupper() and isinstance(value, str)
}
# O que cada país acrescenta segue a mesma forma.
PATTERNS |= {
    f"{country}.{name}": value
    for country, words in lexicon.DIALECTS.items()
    for name, value in vars(words).items()
    if isinstance(value, str) and name not in ("bare_dollar", "bare_peso")
}
PATTERNS |= {
    f"{country}.{name}.{index}": pattern
    for country, words in lexicon.DIALECTS.items()
    for name in ("pay_periods", "employment", "employment_answers")
    for index, (_, pattern) in enumerate(getattr(words, name))
}

# Um nome precisa manter a grafia ("O'Brien"), então estes rodam sobre o texto só dobrado,
# em que "my name's" ainda tem o apóstrofo.
MATCHED_ON_RAW_TEXT = {"NAME_LEAD_INS"}


@pytest.mark.parametrize("name", sorted(PATTERNS))
def test_entries_are_in_the_form_the_matchers_see(name: str) -> None:
    literal = re.sub(r"\\.", " ", PATTERNS[name])
    assert literal == fold(literal), "acento ou maiúscula no padrão"
    if name not in MATCHED_ON_RAW_TEXT:
        assert "'" not in literal, "contração não expandida"


@pytest.mark.parametrize("name", sorted(PATTERNS))
def test_entries_compile_and_never_match_nothing(name: str) -> None:
    assert lexicon.alternatives(PATTERNS[name]).search("") is None


def test_every_employment_type_can_be_recognised() -> None:
    from typing import get_args

    known = {kind for kind, _ in lexicon.EMPLOYMENT_PATTERNS}
    known |= set(lexicon.EMPLOYMENT_WHOLE_ANSWER.values())
    assert set(get_args(lexicon.EmploymentType)) <= known


def test_brazil_adds_nothing_to_the_shared_lists() -> None:
    """É o que garante que uma conta brasileira lê o mesmo de sempre."""
    assert lexicon.DIALECTS["BR"] == lexicon.Dialect()


def test_every_american_period_has_its_payments_a_year() -> None:
    american = lexicon.DIALECTS["US"]
    periods = {period for period, _ in american.pay_periods}
    # Por hora não há conta: ninguém disse quantas horas trabalha.
    assert periods - set(american.payments_a_year) == {"hour"}


@pytest.mark.parametrize("word", sorted(lexicon.HOMOGRAPHS - {"sim"}))
def test_a_homograph_does_not_name_a_language(word: str) -> None:
    """ "sim" fica de fora: sozinho é português. No meio de uma frase inglesa ("my SIM card
    was cloned") ele perde na contagem."""
    assert detect_language(word) is None


def test_the_one_strong_homograph_loses_to_the_sentence() -> None:
    assert detect_language("my SIM card was cloned") == "en"
