"""O país da conta: o que muda entre o Brasil e os Estados Unidos, e o que nunca se guarda.

As listas do Social Security são as mesmas da interface, e todo número daqui é impossível: começa com
000 ou 666, ou é um ITIN com um grupo que não existe.
"""

import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from src.conversation.session import Session, SessionStore, State
from src.country import (
    BRAZIL,
    UNITED_STATES,
    country_for_version,
    get_country,
    policy_for,
    policy_for_version,
    use_country,
)
from src.country.document import (
    EXAMPLE_CUSTOMER_ID,
    document_key,
    find_document,
    format_document,
    hide_ssn,
    is_valid_document,
    looks_like_ssn,
    mask_document,
    new_document,
    only_nine_digits,
)
from src.i18n import SUPPORTED_LOCALES, t, use_locale
from src.i18n.catalog import load_catalog, load_country_texts
from src.llm.redaction import mask_identity, redact
from src.nlu.fields import extract_cpf, without_identity
from src.policy.credit_policy import CREDIT_POLICY, evaluate_increase
from src.utils import clock
from src.utils.formatting import format_currency, format_money
from src.utils.logging_config import mask_personal_data
from tests.test_domain_messages import flatten, params
from tests.us_customers import DENISE, GRACE, HELEN, LUIS, US_CUSTOMERS

SOURCE = Path(__file__).parents[1] / "src"

REFUSED_ANYWHERE = (
    "000-12-3456", "my ssn is 000-12-3456", "900 12 3456", "000.12.3456", "000\u201312\u20133456",
    "ssn 000123456", "the last four of my social is 6789", "ITIN: 900-12-3456",
    "social security number 666 12 3456", "000-12 3456", "000 - 12 - 3456", "000/12/3456",
    "\uff10\uff10\uff10-\uff11\uff12-\uff13\uff14\uff15\uff16", "0\u200b00-12-3456", "SSN: 3456",
    "ssn#000123456", "000-12-3456 04/18/1988", "social security 000123456",
    "meu social security é 000123456", "número do seguro social 000123456",
    "NÚMERO DO SEGURO SOCIAL 000123456", "my social is 000123456", "last 4 of my SSN: 3456",
    "John Smith 000-12-3456", "s.s.n. 000123456", "the ssn I want: 000123456",
)  # fmt: skip
REFUSED_IN_THE_US = (
    "000123456", "it's 666123456 ok", "000 123 456", "000-123456", "AG-000123456", "AG-0001-23456",
    "AG-000-12-3456",
)  # fmt: skip
WELCOME = (
    "97205-1234", "97205", "97205 1234", "503-555-0142", "(503) 555-0142", "+1 503 555 0142",
    "529.982.247-25", "52998224725", "529 982 247 25", "04/18/1988", "1988-04-18", "04181988",
    "AG-4827-1936", "AG48271936", "4827 1936", "R$ 1.234.567,89", "$123,456,789", "$123456789",
    "raise my limit to $12,000", "BA-2026-7F3K9Q", "I make 62,000 a year", "110 45 dollars",
    "social media 2024", "10 20 3000", "I get social security, $1850 a month",
    "social security, 1850 a month", "my social security is 1,850 a month",
    "Social Security benefits of 2400", "I live on social security, 22000 a year",
    "my social life costs 2000 a month", "recebo 1850 de social security",
    "aposentada pelo seguro social, 1621 por mês", "01310-100", "(11) 98765-4321", "11 98765-4321",
    "I don't have an SSN, I make 3000 a month", "why do you need my SSN? I want 5000",
    "I have no social security number. My income is 62000 a year", "não tenho SSN, quero 5000",
)  # fmt: skip
ONLY_NINE = ("00012-3456", "000.123.456", "000 12 3456", "AG-0001-23456", "000123456")
NOT_ONLY_NINE = (
    "529.982.247-25", "52998224725", "AG-4827-1936", "48271936", "4827-1936", "create account",
    "04/18/1988",
)  # fmt: skip


@pytest.fixture(autouse=True)
def _reset_test_data() -> None:
    """Quase tudo aqui é texto e tabela: recriar o banco a cada linha custaria um minuto."""


# --------------------------------------------------------------- Social Security


@pytest.mark.parametrize("country", ["BR", "US"])
def test_a_social_security_number_is_recognised_in_both_countries(country) -> None:
    assert [text for text in REFUSED_ANYWHERE if not looks_like_ssn(text, country)] == []
    assert [text for text in WELCOME if looks_like_ssn(text, country)] == []


def test_nine_digits_together_only_mean_that_in_an_american_session() -> None:
    assert [text for text in REFUSED_IN_THE_US if not looks_like_ssn(text, "US")] == []
    assert [text for text in REFUSED_IN_THE_US if looks_like_ssn(text, "BR")] == []


def test_at_the_id_question_the_grouping_does_not_matter() -> None:
    """O campo do CPF reagrupa o que é digitado: 000-12-3456 sai dele como 00012-3456."""
    assert [text for text in ONLY_NINE if not only_nine_digits(text)] == []
    assert [text for text in NOT_ONLY_NINE if only_nine_digits(text)] == []


@pytest.mark.parametrize("text", [*REFUSED_ANYWHERE, *ONLY_NINE])
def test_the_number_is_in_no_history_trace_or_log(text) -> None:
    session = Session("s", "en")
    kept = session.add_message("user", text).content
    outgoing = redact(text)
    assert outgoing.has_identity
    for masked in (kept, mask_identity(text), mask_personal_data(text), outgoing.text):
        # A data de nascimento do exemplo que traz as duas coisas também some do histórico.
        left = masked.replace("SSN_1", "").replace("04/18/1988", "").replace("[DATE_1]", "")
        assert not any(char.isdigit() for char in left.replace("last 4 of", "")), masked


def test_the_rest_of_the_sentence_stays() -> None:
    assert mask_identity("my ssn is 000-12-3456, ok?") == "my ssn is [SSN_1], ok?"
    assert mask_personal_data("my ssn is 000-12-3456, ok?") == "my ssn is [ssn], ok?"
    untouched = "renda de\u00a0R$ 5.000,00 – ok"
    assert hide_ssn(untouched, "[ssn]") is untouched


# ------------------------------------------------------------------- a tabela


def test_without_a_country_everything_is_brazilian() -> None:
    assert get_country() is BRAZIL
    assert policy_for("BR") is CREDIT_POLICY
    assert Session("s", "en").country == "BR"
    with use_country("US"):
        assert get_country() is UNITED_STATES
    assert get_country() is BRAZIL


def test_a_decision_is_read_with_the_policy_that_made_it() -> None:
    for country in (BRAZIL, UNITED_STATES):
        assert country_for_version(country.policy.version) is country
        assert policy_for_version(country.policy.version) is country.policy
    # Uma versão que já saiu do código é de antes dos Estados Unidos.
    assert country_for_version("2026.3") is BRAZIL


def test_each_country_has_its_own_work_codes() -> None:
    for country in (BRAZIL, UNITED_STATES):
        assert set(country.employment_codes) == set(country.policy.employment_points)
        assert country.policy.asks_dependents == ("num_dependentes" in country.interview_fields)
    assert set(UNITED_STATES.employment_from_words) == set(BRAZIL.employment_codes)
    assert set(UNITED_STATES.employment_from_words.values()) <= set(UNITED_STATES.employment_codes)


def test_only_an_american_question_in_english_asks_for_the_month_first() -> None:
    asked = {(c.code, locale): c.date_order(locale) for c in (BRAZIL, UNITED_STATES) for locale in SUPPORTED_LOCALES}  # fmt: skip
    assert [key for key, order in asked.items() if order == "mdy"] == [("US", "en")]


@pytest.mark.parametrize("customer", US_CUSTOMERS, ids=lambda each: each.client.first_name)
def test_the_american_customers_have_the_score_their_answers_give(customer) -> None:
    policy, client = policy_for("US"), customer.client
    assert policy.score_after(client.base_score, customer.profile) == client.score
    assert policy.ceiling_for(client.score) == customer.ceiling
    assert is_valid_document(client.cpf)


def test_the_american_customers_show_one_result_each() -> None:
    asked = ((DENISE, 5000, "denied"), (LUIS, 2500, "approved"), (GRACE, 12000, "pending_review"))
    for customer, amount, outcome in asked:
        client = customer.client
        decided = evaluate_increase(
            client.score, client.limite_atual, Decimal(amount), policy=policy_for("US")
        )
        assert decided.outcome == outcome
    assert HELEN.client.limite_atual == HELEN.ceiling == policy_for("US").bands[-1].limit


def test_the_policy_comes_from_the_customer() -> None:
    """Quem importa a política brasileira pelo nome decide por ela para todo mundo."""
    allowed = {SOURCE / "policy", SOURCE / "country"}
    readers = [path for path in SOURCE.rglob("*.py") if "CREDIT_POLICY" in path.read_text("utf-8")]
    assert readers and [path for path in readers if path.parent not in allowed] == []


# ---------------------------------------------------------------- o documento


@pytest.mark.parametrize(
    ("typed", "key", "shown", "masked"),
    [
        ("529.982.247-25", "52998224725", "529.982.247-25", "529.***.***-25"),
        ("AG-4827-1936", "AG48271936", "AG-4827-1936", "AG-****-1936"),
        (" ag48271936 ", "AG48271936", "AG-4827-1936", "AG-****-1936"),
    ],
)
def test_one_function_for_both_documents(typed, key, shown, masked) -> None:
    assert document_key(typed) == key and is_valid_document(typed)
    assert (format_document(key), mask_document(key)) == (shown, masked)


def test_a_wrong_check_digit_is_noticed() -> None:
    assert not is_valid_document("AG-4827-1937")
    assert not is_valid_document("529.982.247-26")


def test_a_new_id_is_valid_and_never_the_example(monkeypatch) -> None:
    assert is_valid_document(new_document("BR"))
    drawn = {new_document("US") for _ in range(200)}
    assert all(is_valid_document(each) and len(each) == 10 for each in drawn)
    digits = iter([4, 8, 2, 7, 1, 9, 3, 5, 0, 0, 0, 0, 0, 0])
    monkeypatch.setattr("src.country.document.secrets.randbelow", lambda _: next(digits))
    assert new_document("US") != EXAMPLE_CUSTOMER_ID


def test_a_customer_id_inside_a_sentence() -> None:
    text = "my id is ag 3160 7427, born 06/23/1991"
    with use_country("US"):
        found = extract_cpf(text)
        assert found is not None and (found.value, found.valid) == ("AG31607427", True)
        assert "3160" not in without_identity(text) and "born" in without_identity(text)
        # Um CPF pode ser de uma conta daqui, então ele também é lido.
        assert find_document("529.982.247-25", "US") is not None
    # Em uma conversa brasileira, isto é uma agência e uma conta.
    assert extract_cpf(text) is None


# ------------------------------------------------------------- dinheiro e data


def test_the_currency_is_of_the_account_and_the_separators_of_the_language() -> None:
    written = {}
    for country in ("BR", "US"):
        for locale in SUPPORTED_LOCALES:
            with use_country(country), use_locale(locale):
                written[country, locale] = format_money(15000)
    assert written == {
        ("BR", "pt-BR"): "R$ 15.000,00",
        ("BR", "en"): "R$ 15,000.00",
        ("US", "pt-BR"): "US$ 15.000,00",
        ("US", "en"): "$15,000.00",
    }


def test_another_currency_is_named_by_its_code() -> None:
    with use_country("US"), use_locale("en"):
        assert format_currency(100, "USD") == "$100.00"
        assert format_currency(100, "BRL") == "100.00 BRL"
    with use_locale("en"):
        assert format_currency(100, "USD") == "100.00 USD"


def test_today_is_the_day_of_the_customer(monkeypatch) -> None:
    moment = datetime(2027, 1, 1, 4, 0, tzinfo=UTC)
    monkeypatch.setattr(clock, "now_utc", lambda: moment)
    assert clock.today_here() == date(2027, 1, 1)
    with use_country("US"):
        assert clock.today_here() == date(2026, 12, 31)


# ------------------------------------------------------------------ os textos


def test_the_american_texts_match_between_languages_and_with_the_catalogue() -> None:
    portuguese, english = load_country_texts("US", "pt-BR"), load_country_texts("US", "en")
    assert portuguese.keys() == english.keys()
    assert [key for key in english if params(english[key]) != params(portuguese[key])] == []
    # Quem chama manda os parâmetros do catálogo. Um a mais aqui seria um erro só para o americano.
    base = load_catalog("en")
    unknown = [key for key in english.keys() & base.keys() if params(english[key]) - params(base[key])]
    assert unknown == []


@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
def test_no_american_text_is_in_two_files(locale) -> None:
    """O segundo a ser lido apagaria o primeiro sem ninguém ver."""
    files = sorted((SOURCE / "i18n" / "messages" / "us").glob(f"*.{locale}.json"))
    assert [path.name.split(".")[0] for path in files] == ["credit", "identity", "surface"]
    keys = [key for path in files for key in flatten(json.loads(path.read_text("utf-8")))]
    assert len(keys) == len(set(keys))


# O que um americano não pode ler. "Dados reais" não é dinheiro.
_BRAZILIAN = re.compile(
    r"\b(?:CPF|CEP|CLT|MEI|Pix|Bras[ií]lia|Brazilian|dependent(?:e|es|s)?)\b|R\$|(?<!dados )\breais\b"
    r"|day/month|\d (?:January|February|March|April|May|June|July|August|September|October)\b",
    re.IGNORECASE,
)
# Passos e códigos que só existem em uma conta brasileira: nenhum americano chega a estes textos.
_NEVER_SHOWN = re.compile(
    r"(?:interview|parser|review|policy)\..*dependents.*|interview\.read_in_reais"
    r"|agent_access\.refused\.dependents_not_asked|(?:policy\.moved\.)?employment\.(?:CLT|MEI)"
    r"|signup\.(?:ask_cpf|ask_cep|ask_cep_again|cep_unreadable|cpf_\w+|suggested_cpf_notice|created_api)"
    r"|signup_error\..*|error\.cep_not_found"
)


@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
def test_no_american_reads_a_brazilian_word(locale) -> None:
    texts = {**load_catalog(locale), **load_country_texts("US", locale)}
    wrong = [
        key
        for key, text in sorted(texts.items())
        # O nome do parâmetro, como {cpf}, não aparece para ninguém.
        if _BRAZILIAN.search(re.sub(r"\{\w+\}", "", text)) and not _NEVER_SHOWN.fullmatch(key)
    ]
    assert wrong == []


def test_the_text_of_the_country_comes_first(monkeypatch) -> None:
    texts = {"US": {"session.expired": "american"}, "BR": {}}
    monkeypatch.setattr("src.i18n.catalog.load_country_texts", lambda country, _: texts[country])
    with use_locale("en"):
        brazilian = t("session.expired")
        with use_country("US"):
            assert t("session.expired") == "american"
            assert t("session.goodbye") == load_catalog("en")["session.goodbye"]
    assert brazilian == load_catalog("en")["session.expired"]


# ------------------------------------------------------------------ a sessão


def test_the_country_survives_the_goodbye_and_the_expiry() -> None:
    store = SessionStore()
    session = store.create("en", country="US")
    session.state = State.GOODBYE
    session.start_over()
    assert (session.country, session.sends_country) == ("US", True)
    store.remove(session)
    assert store.last_country(session.id) == "US"


def test_a_client_that_never_sent_a_country_is_remembered_as_such() -> None:
    store = SessionStore()
    session = store.create("en")
    assert (session.country, session.sends_country) == ("BR", False)
    store.remove(session)
    assert store.last_country(session.id) is None
