"""Os textos do domínio existem nos dois idiomas, com os mesmos parâmetros."""

import json
import re
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from src.i18n import use_locale
from src.policy import credit_policy
from src.policy.explanation import Reason
from src.utils import exceptions
from src.utils.exceptions import DomainError
from src.utils.formatting import format_date, format_datetime_here

MESSAGES = Path(__file__).parents[1] / "src" / "i18n" / "messages"
DOMAIN_SECTIONS = ("policy", "review", "insight", "error")


def flatten(node: dict, prefix: str = "") -> dict[str, str]:
    flat: dict[str, str] = {}
    for key, value in node.items():
        if isinstance(value, dict):
            flat |= flatten(value, f"{prefix}{key}.")
        else:
            flat[prefix + key] = value
    return flat


def catalogue(locale: str) -> dict[str, str]:
    return flatten(json.loads((MESSAGES / f"{locale}.json").read_text(encoding="utf-8")))


def params(text: str) -> set[str]:
    return set(re.findall(r"{(\w+)}", text))


def test_same_keys_and_parameters_in_both_languages() -> None:
    portuguese, english = catalogue("pt-BR"), catalogue("en")
    assert portuguese.keys() == english.keys()
    different = [k for k in portuguese if params(portuguese[k]) != params(english[k])]
    assert different == []


@pytest.mark.parametrize("locale", ["pt-BR", "en"])
def test_domain_copy_is_plain(locale) -> None:
    for key, text in catalogue(locale).items():
        if key.split(".")[0] in DOMAIN_SECTIONS:
            assert text.strip() == text and text, key
            assert "—" not in text, key


@pytest.mark.parametrize("locale", ["pt-BR", "en"])
def test_every_reason_code_has_a_text(locale) -> None:
    codes = {
        key.removeprefix("policy.reason.")
        for key in catalogue(locale)
        if key.startswith("policy.reason.")
    }
    flags = {v for k, v in vars(credit_policy).items() if k.startswith("FLAG_")}
    assert flags and flags <= codes


def _domain_errors() -> list[type[DomainError]]:
    return [
        cls
        for cls in vars(exceptions).values()
        if isinstance(cls, type) and issubclass(cls, DomainError) and cls is not DomainError
    ]


@pytest.mark.parametrize("error", _domain_errors(), ids=lambda cls: cls.__name__)
def test_every_domain_error_has_a_text(error) -> None:
    for locale in ("pt-BR", "en"):
        text = catalogue(locale)[f"error.{error.code}"]
        filled = error(**dict.fromkeys(params(text), "X"))
        with use_locale(locale):
            assert filled.message and "{" not in filled.message
        assert 400 <= filled.status_code < 600


@pytest.mark.parametrize(
    ("day", "pt", "en"),
    [
        # Em inglês, "05/02/2027" é 2 de maio em Nova York, e "30/12/2026" parece um erro.
        (date(2027, 2, 5), "05/02/2027", "5 Feb 2027"),
        (date(2027, 9, 12), "12/09/2027", "12 Sep 2027"),
        (date(2026, 12, 30), "30/12/2026", "30 Dec 2026"),
    ],
)
def test_date_cannot_be_read_as_another_one(day, pt, en) -> None:
    assert (format_date(day, "pt-BR"), format_date(day, "en")) == (pt, en)


def test_the_time_of_a_rate_follows_the_language() -> None:
    moment = datetime(2026, 12, 30, 0, 5, tzinfo=UTC)
    assert format_datetime_here(moment, "pt-BR") == "29/12/2026 21:05"
    assert format_datetime_here(moment, "en") == "29 Dec 2026, 21:05"


def test_english_calls_the_number_of_a_request_a_reference() -> None:
    """ "Protocol" em inglês é uma regra ou um documento, e não o número de um pedido."""
    texts = {key: re.sub(r"{\w+}", "", text) for key, text in catalogue("en").items()}
    assert [key for key, text in texts.items() if "protocol" in text.lower()] == []


def test_reason_is_written_in_the_language_of_who_asks() -> None:
    reason = Reason("CUSTOMER_LOWERED_LIMIT")
    with use_locale("pt-BR"):
        assert reason.text == "Você pediu para reduzir o seu limite."
    with use_locale("en"):
        assert reason.text == "You asked to lower your limit."
