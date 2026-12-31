"""O dinheiro de uma conta americana: ler um valor, escrevê-lo, cotar uma moeda e conferir o modelo.

O erro caro aqui é silencioso. "$" é dólar em uma conta e não diz nada na outra, e "1.900" e "1,900"
são o mesmo número nas duas. As tabelas do começo são os casos, escritos antes do código.
"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.country import use_country
from src.i18n import use_locale
from src.llm.guard import check_opening, check_rewrite, states_facts
from src.nlu.amounts import extract_amount, find_amounts
from src.nlu.fields import extract_currencies
from src.nlu.rules import classify
from src.utils.formatting import format_date, format_datetime_here, format_money
from tests.us_customers import GRACE
from tests.us_talk import talk_as_american

# O texto, o valor, a moeda em uma conta americana e a moeda em uma brasileira.
MONEY = [
    ("$1,900", "1900", "USD", None),
    ("$1.900", "1900", "USD", None),
    ("$ 1,900", "1900", "USD", None),
    ("1,900", "1900", None, None),
    ("1.900", "1900", None, None),
    ("$1,900.50", "1900.50", "USD", None),
    ("$1.900,50", "1900.50", "USD", None),
    ("$1.9k", "1900", "USD", None),
    ("$2k", "2000", "USD", None),
    ("1,9 mil", "1900", None, None),
    ("$19.00", "19", "USD", None),
    ("$19,00", "19", "USD", None),
    ("$1.90", "1.90", "USD", None),
    ("US$ 1.900", "1900", "USD", "USD"),
    ("US$1,900", "1900", "USD", "USD"),
    ("1900 dollars", "1900", "USD", "USD"),
    ("1900 dólares", "1900", "USD", "USD"),
    ("1900 bucks", "1900", "USD", "USD"),
    ("R$ 1.900", "1900", "BRL", "BRL"),
    ("R$1,900", "1900", "BRL", "BRL"),
    ("1900 reais", "1900", "BRL", "BRL"),
]


@pytest.mark.parametrize(("text", "value", "american", "brazilian"), MONEY)
@pytest.mark.parametrize("locale", ["en", "pt-BR"])
def test_the_same_number_with_the_currency_of_the_account(
    text, value, american, brazilian, locale
) -> None:
    for country, currency in (("US", american), ("BR", brazilian)):
        with use_country(country), use_locale(locale):
            amount = extract_amount(text)
        assert amount is not None, country
        assert (amount.value, amount.currency) == (Decimal(value), currency), country


@pytest.mark.parametrize("country", ["BR", "US"])
@pytest.mark.parametrize("locale", ["en", "pt-BR"])
@pytest.mark.parametrize("value", ["0.50", "19", "300", "1900", "1900.50", "25000", "1234567.89"])
def test_what_we_write_is_read_back_as_the_same_amount(country, locale, value) -> None:
    with use_country(country), use_locale(locale):
        amount = extract_amount(format_money(Decimal(value)))
    # "$0.50" pode ficar sem leitura. O que não pode é virar outro número.
    assert amount is None or amount.value == Decimal(value)
    assert amount is not None or Decimal(value) < 1


@pytest.mark.parametrize(
    "text",
    ["AG-4827-1936", "my 401k", "my 401(k)", "I have a W-2", "W2", "555 123 4567", "(555) 123 4567",
     "my card ends in 9876"],
)  # fmt: skip
def test_american_figures_that_are_not_money(text) -> None:
    with use_country("US"):
        assert find_amounts(text) == []


@pytest.mark.parametrize("text", ["six figures", "I make 6 figures", "minimum wage"])
def test_an_income_nobody_can_add_up_is_not_guessed(text) -> None:
    with use_country("US"):
        assert extract_amount(text) is None


# -------------------------------------------------------------- moedas citadas


@pytest.mark.parametrize(
    ("text", "amount", "codes", "is_pair"),
    [
        ("how much is the euro today?", None, ("EUR",), False),
        ("quanto está o euro hoje?", None, ("EUR",), False),
        ("how much is $100 in euros?", "100", ("USD", "EUR"), True),
        ("how much is 100$ in euros?", "100", ("USD", "EUR"), True),
        ("$1,900 to pounds", "1900", ("USD", "GBP"), True),
        ("how many dollars for 1,900 euros?", "1900", ("EUR", "USD"), True),
        ("how much is the peso?", None, ("MXN",), False),
        ("argentine pesos", None, ("ARS",), False),
        ("canadian dollars", None, ("CAD",), False),
        ("quanto é 500 reais em dólar?", "500", ("BRL", "USD"), True),
    ],
)
def test_the_currencies_an_american_names(text, amount, codes, is_pair) -> None:
    with use_country("US"):
        asked = extract_currencies(text)
    wanted = Decimal(amount) if amount else None
    assert (asked.amount, asked.codes, asked.is_pair) == (wanted, codes, is_pair)


def test_pesos_alone_are_still_a_question_in_a_brazilian_account() -> None:
    asked = extract_currencies("how much is the peso?")
    assert (asked.codes, asked.unsupported) == ((), "peso")


@pytest.mark.parametrize(
    "text",
    [
        "how much is the euro today?",
        "how much is the real today?",
        "how much is the dollar today?",
        "how much is the peso?",
        "quanto está o real hoje?",
        "quanto está o dólar?",
    ],
)
def test_a_question_about_a_rate_is_recognised(text) -> None:
    with use_country("US"):
        assert classify(text).intent == "exchange_rate"


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("I want to raise my limit to $5,000", "request_increase"),
        ("can we go to 5000 dollars?", "request_increase"),
        ("lower my limit to $2,000", "decrease_limit"),
        # Sem o "meu", a ordem curta só vale se nada sobra depois dela, e sobrava o nome da moeda.
        ("lower limit to 200 dollars", "decrease_limit"),
        ("aumentar limite para 5 mil dólares", "request_increase"),
        ("aumentar limite para US$ 2.500", "request_increase"),
        ("diminuir limite para 200 dólares", "decrease_limit"),
        ("is my limit in dollars?", "credit_limit"),
    ],
)
def test_the_own_currency_does_not_turn_a_request_into_a_quote(text, intent) -> None:
    with use_country("US"):
        assert classify(text).intent == intent


# ----------------------------------------------------------------- a conversa


@pytest.mark.parametrize(
    ("locale", "question", "rate", "where"),
    [
        ("en", "how much is the euro today?", "1 EUR = 1.11 USD", "7:00 PM ET"),
        ("pt-BR", "quanto está o euro hoje?", "1 EUR = 1,11 USD", "ET (horário de Nova York)"),
    ],
)
async def test_the_rate_is_in_dollars_and_in_eastern_time(
    client, locale, question, rate, where
) -> None:
    talk = await talk_as_american(client, GRACE, locale)
    said = (await talk.say(question))["message"]
    assert rate in said
    assert where in said
    assert not any(word in said for word in ("BRL", "R$", "Brasília"))


@pytest.mark.parametrize(
    ("locale", "question", "answer"),
    [
        ("en", "the dollar", "Against which currency?"),
        ("en", "how much is the dollar today?", "Against which currency?"),
        ("pt-BR", "quanto está o dólar?", "Em relação a qual moeda?"),
    ],
)
async def test_the_dollar_needs_another_currency(client, locale, question, answer) -> None:
    talk = await talk_as_american(client, GRACE, locale)
    await talk.say("exchange rates" if locale == "en" else "câmbio")
    assert answer in (await talk.say(question))["message"]
    assert "1 USD = " in (await talk.say("euro"))["message"]


async def test_pesos_are_mexican_and_the_answer_says_so(client) -> None:
    talk = await talk_as_american(client, GRACE)
    said = (await talk.say("how much is $100 in pesos?"))["message"]
    assert "$100.00 = 1,800.00 MXN" in said
    assert "Mexican pesos (MXN)" in said
    # Quem disse de onde não precisa ouvir de novo.
    assert "I read" not in (await talk.say("how much is the mexican peso?"))["message"]


async def test_an_amount_after_the_quote_turns_it_around(client) -> None:
    talk = await talk_as_american(client, GRACE)
    said = await talk.say("how much is the euro today?", "what about $300?")
    assert "$300.00 = 270.00 EUR" in said["message"]


async def test_the_real_is_a_foreign_currency_here(client) -> None:
    talk = await talk_as_american(client, GRACE)
    assert "1 BRL = 0.2000 USD" in (await talk.say("how much is the real today?"))["message"]


@pytest.mark.parametrize("amount", ["R$ 8,000", "8,000 R$", "RS$ 8,000", "MX$ 8,000", "HK$8,000"])
async def test_an_amount_in_reais_is_asked_again_and_never_converted(client, amount) -> None:
    talk = await talk_as_american(client, GRACE)
    said = await talk.say(f"raise my limit to {amount}")
    assert said["message"] == "Your account is in US dollars. How much is that in dollars?"
    assert said["proposed_action"] is None
    assert (await talk.say("$8,000"))["proposed_action"]["proposed"] == 8000


async def test_a_small_amount_says_how_to_write_it(client) -> None:
    talk = await talk_as_american(client, GRACE)
    said = (await talk.say("raise my limit", "8"))["message"]
    assert "dollar sign" in said
    assert "reais" not in said


# -------------------------------------------------------------------- a escrita


@pytest.mark.parametrize(
    ("country", "locale", "date", "moment"),
    [
        ("US", "en", "Dec 30, 2026", "Dec 30, 2026, 12:05 AM"),
        ("US", "pt-BR", "30/12/2026", "30/12/2026 00:05"),
        ("BR", "en", "30 Dec 2026", "30 Dec 2026, 02:05"),
        ("BR", "pt-BR", "30/12/2026", "30/12/2026 02:05"),
    ],
)
def test_the_date_and_the_time_of_each_account(country, locale, date, moment) -> None:
    # Dezembro não tem horário de verão: o resultado não depende do pacote de fusos.
    instant = datetime(2026, 12, 30, 5, 5, tzinfo=UTC)
    with use_country(country), use_locale(locale):
        assert format_date(instant.date()) == date
        assert format_datetime_here(instant) == moment


# -------------------------------------------------------------------- o modelo


@pytest.mark.parametrize(
    ("country", "technical", "candidate"),
    [
        ("US", "Your limit is $6,000.00.", "Your limit is R$ 6,000.00."),
        ("US", "Your limit is $6,000.00.", "Your limit is 6,000.00 reais."),
        ("BR", "Your limit is R$ 6,000.00.", "Your limit is $6,000.00."),
        ("BR", "Your limit is R$ 6,000.00.", "Your limit is 6,000.00 dollars."),
    ],
)
def test_the_guard_refuses_the_currency_of_the_other_country(country, technical, candidate) -> None:
    with use_country(country):
        assert check_rewrite(technical, technical, "en").passed
        assert not check_rewrite(technical, candidate, "en").passed


@pytest.mark.parametrize(("country", "sign"), [("US", "R$"), ("BR", "$"), ("US", "reais")])
def test_no_currency_enters_the_opening(country, sign) -> None:
    with use_country(country):
        assert not check_opening(f"Sure, in {sign}!", "en").passed


def test_a_quote_that_only_names_the_dollar_may_name_another_currency() -> None:
    """A regra é a mesma dos dois lados: a moeda da conta não conta como moeda cotada."""
    technical = "Exchange rate in $"
    with use_country("US"):
        american = check_rewrite(technical, "Exchange rate in $, euro", "en")
    with use_country("BR"):
        brazilian = check_rewrite(technical, "Exchange rate in $, euro", "en")
    assert "currency" not in {violation.rule for violation in american.violations}
    assert "currency" in {violation.rule for violation in brazilian.violations}


@pytest.mark.parametrize(
    ("text", "locale"),
    [
        ("What is your Customer ID?", "en"),
        ("Qual é o seu ID do cliente?", "pt-BR"),
        ("What state do you live in?", "en"),
        ("Em que estado dos EUA você mora?", "pt-BR"),
    ],
)
def test_the_model_stays_out_of_the_identity_questions(text, locale) -> None:
    with use_country("US"):
        assert states_facts(text, locale)
    assert not states_facts(text, locale)
