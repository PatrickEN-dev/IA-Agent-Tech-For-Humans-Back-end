"""Os textos do domínio existem nos dois idiomas, com os mesmos parâmetros."""

import json
import re
from pathlib import Path

import pytest

from src.i18n import use_locale
from src.policy import credit_policy
from src.policy.explanation import Reason
from src.utils import exceptions
from src.utils.exceptions import DomainError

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


def test_reason_is_written_in_the_language_of_who_asks() -> None:
    reason = Reason("CUSTOMER_LOWERED_LIMIT")
    with use_locale("pt-BR"):
        assert reason.text == "Você pediu para reduzir o seu limite."
    with use_locale("en"):
        assert reason.text == "You asked to lower your limit."
