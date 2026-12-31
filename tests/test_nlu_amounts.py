"""Valores em dinheiro. As tabelas trazem as entradas exatas que os revisores usaram.

O erro que este arquivo impede não é "não entendi": é ler o número errado com confiança,
aprovar e gravar.
"""

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from src.config import get_settings
from src.nlu.amounts import (
    UNSERVED_CURRENCY,
    extract_amount,
    find_amounts,
    parse_numeral,
    scan,
)
from src.nlu.text import compose
from src.utils.formatting import format_money
from tests.spoken_numbers import english, portuguese


def value_of(text: str) -> Decimal | None:
    amount = extract_amount(text)
    return amount.value if amount else None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Formato brasileiro
        ("R$ 1.234.567,89", "1234567.89"),
        ("1.500.000", "1500000"),
        ("1.000.000", "1000000"),
        ("R$ 1.000.000,00", "1000000"),
        ("R$ 1.200.000,00", "1200000"),
        ("quero limite de R$ 1.012.000,00", "1012000"),
        ("8.500,50", "8500.50"),
        ("12 000", "12000"),
        ("1.500", "1500"),
        # Formato inglês
        ("$10,000", "10000"),
        ("1,500.00", "1500"),
        ("50,000", "50000"),
        ("15,000", "15000"),
        ("1,000,000", "1000000"),
        ("R$ 15,000.00", "15000"),
        ("10,000.50", "10000.50"),
        ("increase my limit to 100,000", "100000"),
        ("raise to $15,000", "15000"),
        # Decimal antes do multiplicador
        ("1,5 mil", "1500"),
        ("10,5 mil", "10500"),
        ("2,5k", "2500"),
        ("2.5k", "2500"),
        ("1.5 million", "1500000"),
        ("R$ 5 mi", "5000000"),
        ("1M", "1000000"),
        ("15 thousand", "15000"),
        ("9 grand", "9000"),
        ("6mil", "6000"),
        # Algarismo com palavra
        ("15 mil e 500", "15500"),
        ("10 mil e meio", "10500"),
        ("5k e meio", "5500"),
        ("1 milhão e meio", "1500000"),
        ("5 milhões e 300 mil", "5300000"),
        # Sinal
        ("-900", "-900"),
        ("-5000", "-5000"),
        ("R$ -300", "-300"),
        ("-R$ 300", "-300"),
    ],
)
def test_digits(text: str, expected: str) -> None:
    assert value_of(text) == Decimal(expected)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("quinze mil e quinhentos", 15_500),
        ("doze mil e quinhentos", 12_500),
        ("dois mil e trezentos", 2_300),
        ("vinte e cinco mil", 25_000),
        ("quero aumentar meu limite para vinte e cinco mil", 25_000),
        ("trinta e cinco mil", 35_000),
        ("cento e vinte mil", 120_000),
        ("trinta mil", 30_000),
        ("cem mil", 100_000),
        ("quinhentos", 500),
        ("mil reais", 1_000),
        ("um mil", 1_000),
        ("dez mil e meio", 10_500),
        ("meio milhão", 500_000),
        ("um milhão de reais", 1_000_000),
        ("vinte cinco mil", 25_000),
        ("ten thousand", 10_000),
        ("five hundred", 500),
        ("two million", 2_000_000),
        ("twenty-five thousand five hundred", 25_500),
        ("twenty five thousand", 25_000),
        ("a hundred and twenty thousand", 120_000),
        ("two thousand, five hundred", 2_500),
        ("two and a half thousand", 2_500),
        ("half a million", 500_000),
        ("fifteen hundred", 1_500),
    ],
)
def test_number_words(text: str, expected: int) -> None:
    assert value_of(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "I'm 34",
        "tenho 34 anos",
        "tenho uma filha de 12 anos",
        "moro na rua das Flores, 120",
        "I live at 45 Oak Street",
        "moro no número 45",
        "my extension is 4021",
        "ramal 4021",
        "protocolo 88213",
        "meu protocolo é 20250012",
        "protocol number 88213",
        "mudei de endereço, meu cep agora é 13000-000",
        "(11) 98765-4321",
        "meu telefone é 11 98765-4321",
        "meu cpf é 526.859.556-31",
        "nasci em 15/05/1990",
        "born on May 15, 1990",
        "nasci em mil novecentos e noventa",
        "desde 2019",
        "às 15:30",
        "at 3pm",
        "meu score é 750",
        "is 650 a good score?",
        "tenho 2 cartões",
        "em 12x",
        "cartão final 1234",
        "a 2a via",
        "mil desculpas",
        "quero um aumento",
        "the first one please",
        "covid19",
        "não sei",
        "",
    ],
)
def test_numbers_that_are_not_money(text: str) -> None:
    assert find_amounts(text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("quero 12 mil de limite, meu cpf é 526.859.556-31", 12_000),
        ("tenho 34 anos e ganho 5 mil", 5_000),
        ("quero 5 mil, meu protocolo é 88213", 5_000),
        ("ganho 8 mil e 2 filhos", 8_000),
        ("ganho 8 mil e dois filhos", 8_000),
        ("I live at 45 Oak Street and want 5k", 5_000),
        ("quero 10 mil até dia 15", 10_000),
        ("limite de 10.000 reais em 12x", 10_000),
        ("em 2025 eu ganhava 4 mil", 4_000),
    ],
)
def test_the_amount_survives_other_numbers_in_the_sentence(text: str, expected: int) -> None:
    assert value_of(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("quero passar meu limite de 8 mil para 12 mil", 12_000),
        ("de 8 mil para 12 mil", 12_000),
        ("de 8 para 12 mil", 12_000),
        ("from 5k to 8k", 8_000),
        ("raise it from 5,000 to 8,000", 8_000),
        ("não 10 mil, 12 mil", 12_000),
        ("set my limit to 5k, not 10k", 5_000),
        ("5 mil, na verdade 7 mil", 7_000),
        ("5k, actually 7k", 7_000),
        ("5k, no, 7k", 7_000),
        ("meu limite é 8 mil, quero 12 mil", 12_000),
        ("quero 10.000 (dez mil)", 10_000),
    ],
)
def test_sentences_that_resolve_two_amounts(text: str, expected: int) -> None:
    assert value_of(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "quero 10 mil ou 12 mil de limite",
        "10 ou 12 mil",
        "entre 5 e 8 mil",
        "5-8 mil",
        "between 5k and 8k",
        "5k to 8k",
        "aluguel 1200, mercado 800 e luz 200",
        "1.500 mil",  # 1.500 ou 1,5 milhão
        "1 milhão e quinhentos",  # 1.000.500 ou 1,5 milhão
        "1.2.3",
        "12.500.00",
        "R$ 50 por hora",
        "nineteen ninety",
    ],
)
def test_ambiguous_means_none_never_a_partial_match(text: str) -> None:
    assert extract_amount(text) is None


def test_shared_multiplier_is_visible_to_who_wants_the_range() -> None:
    assert [a.value for a in find_amounts("10 ou 12 mil")] == [10_000, 12_000]
    assert scan("1.500 mil").unclear is True


@pytest.mark.parametrize(
    ("text", "currency"),
    [
        ("R$ 900", "BRL"),
        ("rs 900", "BRL"),
        ("900 reais", "BRL"),
        ("1 real", "BRL"),
        ("1 milhão de reais", "BRL"),
        ("900 dollars", "USD"),
        ("US$ 900", "USD"),
        ("usd 900", "USD"),
        ("one dollar", "USD"),
        ("900 bucks", "USD"),
        ("800 euros", "EUR"),
        ("€800", "EUR"),
        ("£1,000", "GBP"),
        ("100 canadian dollars", "CAD"),
        ("50 pesos argentinos", "ARS"),
        ("ganho 3 mil em dólar", "USD"),
        ("quanto é 100 dólares em reais?", "USD"),
        ("quanto dá 500 reais em euro", "BRL"),
        ("900", None),
        ("$10,000", None),  # um app em reais: "$" sozinho não nomeia moeda
        # O país na frente do "$", ou o símbolo depois do número: em outra moeda, nunca na da conta.
        ("MX$ 900", "MXN"),
        ("Mex$900", "MXN"),
        ("AR$ 900", "ARS"),
        ("CAN$ 900", "CAD"),
        ("NZ$ 900", UNSERVED_CURRENCY),
        ("HK$900", UNSERVED_CURRENCY),
        ("S$ 900", UNSERVED_CURRENCY),
        ("NZD 900", UNSERVED_CURRENCY),
        ("RS$ 900", "BRL"),
        ("900 R$", "BRL"),
        ("900 US$", "USD"),
        ("9 mil US$", "USD"),
        ("900$", None),
        ("limits$900", None),
    ],
)
def test_currency(text: str, currency: str | None) -> None:
    amount = extract_amount(text)
    assert amount is not None and amount.currency == currency


@pytest.mark.parametrize(
    ("text", "period"),
    [
        ("ganho 60 mil por ano", "year"),
        ("$96k per year", "year"),
        ("96k a year", "year"),
        ("60k p.a.", "year"),
        ("renda anual de 60 mil", "year"),
        ("my annual salary is 96,000", "year"),
        ("5 mil por mês", "month"),
        ("5.000/mês", "month"),
        ("8,000 a month", "month"),
        ("500 por semana", "week"),
        ("1200 every week", "week"),
        ("R$ 300 por dia", "day"),
        ("150 a day", "day"),
        ("5 mil", None),
    ],
)
def test_period(text: str, period: str | None) -> None:
    amount = extract_amount(text)
    assert amount is not None and amount.period == period


def test_each_amount_keeps_its_own_period() -> None:
    income, expenses = find_amounts("I make 96k a year and spend 3k a month")
    assert (income.period, expenses.period) == ("year", "month")
    first, second = find_amounts("ganho 5 mil por mês e gasto 2 mil")
    assert (first.period, second.period) == ("month", None)


@pytest.mark.parametrize(
    ("text", "kind", "value"),
    [
        ("aumenta meu limite em mais 2 mil", "delta", 2_000),
        ("quero mais 2 mil", "delta", 2_000),
        ("quero 500 reais a mais", "delta", 500),
        ("2k more", "delta", 2_000),
        ("another 2k please", "delta", 2_000),
        ("increase my limit by 900", "delta", 900),
        ("reduzir meu limite em 2 mil", "delta", -2_000),
        ("lower it by 2k", "delta", -2_000),
        ("20%", "percent", 20),
        ("aumentar meu limite em 20 por cento", "percent", 20),
        ("diminuir 10%", "percent", -10),
        ("dobrar meu limite", "percent", 100),
        ("cortar meu limite pela metade", "percent", -50),
        ("increase my limit to 900", "absolute", 900),
        ("mais ou menos 5000", "absolute", 5_000),
        ("mais de 5 mil", "absolute", 5_000),
        ("pelo menos 5 mil", "absolute", 5_000),
        ("more than 5k", "absolute", 5_000),
    ],
)
def test_kind_carries_the_sign(text: str, kind: str, value: int) -> None:
    amount = extract_amount(text)
    assert amount is not None and (amount.kind, amount.value) == (kind, value)


def test_double_check_is_not_twice_the_limit() -> None:
    assert find_amounts("double check my limit") == []


def test_cents() -> None:
    assert value_of("50 mil reais e 30 centavos") == Decimal("50000.30")
    assert value_of("dois reais e cinquenta centavos") == Decimal("2.50")


def test_minimum_wage_comes_from_the_settings() -> None:
    wage = get_settings().minimum_wage
    for text, times in (
        ("2 salários mínimos", 2),
        ("dois salários", 2),
        ("um salário mínimo", 1),
        ("ganho salário mínimo", 1),
        ("I earn minimum wage", 1),
    ):
        amount = extract_amount(text)
        assert amount is not None, text
        assert (amount.value, amount.period, amount.currency) == (times * wage, "month", "BRL")
    assert value_of("tenho um salário de 5 mil") == 5_000


def test_text_is_the_span_the_customer_wrote() -> None:
    assert extract_amount("quero R$ 15.000,00 de limite").text == "R$ 15.000,00"
    assert extract_amount("Preciso de Três Mil Reais já").text == "Três Mil Reais"


# ------------------------------------------------------------------ propriedades

amounts = st.integers(min_value=1, max_value=999_999_999)


@given(amounts)
def test_spelled_out_in_portuguese(n: int) -> None:
    text = portuguese(n)
    if n == 1:
        return  # "um" sozinho é artigo
    if n >= 1_000_000 and 0 < n % 1_000_000 < 1_000:
        # "um milhão e quinhentos" é ambíguo na fala: não adivinhar é o esperado.
        assert value_of(text) in (None, n)
    else:
        assert value_of(text) == n


@given(amounts)
def test_spelled_out_in_english(n: int) -> None:
    text = english(n)
    if n == 1:
        return
    if n >= 1_000_000 and 0 < n % 1_000_000 < 1_000:
        assert value_of(text) in (None, n)
    else:
        assert value_of(text) == n


@given(st.integers(min_value=1, max_value=9_999_999_999), st.sampled_from(["pt-BR", "en"]))
def test_what_the_bot_prints_is_what_the_bot_reads(cents: int, locale: str) -> None:
    """Copiar da tela e colar no chat nunca pode mudar o valor, em nenhum dos dois idiomas."""
    value = Decimal(cents) / 100
    amount = extract_amount(f"quero {format_money(value, locale)} de limite")
    assert amount is not None
    assert (amount.value, amount.currency) == (value, "BRL")


@given(st.integers(min_value=0, max_value=999), st.integers(min_value=0, max_value=999))
def test_one_separator_and_three_digits_is_always_thousands(head: int, tail: int) -> None:
    expected = head * 1_000 + tail
    if head == 0:
        return
    assert parse_numeral(f"{head}.{tail:03d}") == parse_numeral(f"{head},{tail:03d}") == expected


@given(st.text(max_size=120))
def test_any_text_is_safe_to_scan(text: str) -> None:
    for item in scan(text).found:
        assert item.amount.value.is_finite()
        assert compose(text)[item.start : item.end].strip() == item.amount.text


@given(st.text(alphabet="0123456789., -/kmilRe$%", max_size=40))
def test_numeric_noise_never_raises(text: str) -> None:
    extract_amount(text)


# ------------------------------------------------------------------ entradas da revisão


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # O decimal dito em voz alta: antes sobrava só "five thousand"
        ("three point five thousand", 3_500),
        ("two point two five million", 2_250_000),
        ("três vírgula cinco mil", 3_500),
        ("dois ponto cinco milhões", 2_500_000),
        ("ten k", 10_000),
        ("dez k", 10_000),
        ("dois mi", 2_000_000),
        # O traço separa o rótulo; só é sinal quando está colado no valor
        ("limite - 5000", 5_000),
        ("renda - R$ 5.000", 5_000),
        ("quero -5000", -5_000),
        ("- R$ 5.000", -5_000),
        # Ter não é querer
        ("I have 5k and want 8k", 8_000),
        ("12 mil não, 10 mil", 10_000),
        ("it's 9k, not 8k", 9_000),
        ("apartamento de 50 m², quero 9 mil", 9_000),
        ("quero 9 mil, minha senha é 123456", 9_000),
        ("R$\u202f10\u202f000", 10_000),
        ("１０.０００", 10_000),
    ],
)
def test_ways_of_writing_that_were_misread(text: str, expected: int) -> None:
    assert value_of(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "10.0000",  # um zero a mais em 10.000, não dez reais
        "1,234.5678",
        "1e5",
        "12k5",
        "1O mil",  # a letra O
        ".5 mil",
        "10²",
        "2½ mil",
        "½ milhão",
        "2-3k",
        "12 mil não",
        "não é 5 mil",
        "2000 every two weeks",
        "2000 bi-weekly",
        "2000 bi weekly",
        "5000 a cada 15 dias",
        "9000 every 3 months",
        "9000 por trimestre",
        "1000 every other week",
        "10\u200b000",
    ],
)
def test_what_cannot_be_read_whole_is_not_read_in_part(text: str) -> None:
    assert extract_amount(text) is None


@pytest.mark.parametrize("text", ["2-3k", "2k-3k", "R$ 2 mil-3 mil"])
def test_a_range_has_no_negative_end(text: str) -> None:
    assert [amount.value for amount in find_amounts(text)] == [2_000, 3_000]


@pytest.mark.parametrize(
    "text",
    [
        "senha 1234",
        "my password is 4455",
        "cvv 123",
        "meu protocolo é o 98765",
        "my score went from 500 to 700",
        "o score subiu para 700",
    ],
)
def test_secrets_ids_and_scores_are_not_money(text: str) -> None:
    assert find_amounts(text) == []


@pytest.mark.parametrize(
    ("text", "currency"),
    [
        ("5000€", "EUR"),
        ("5.000 €", "EUR"),
        ("5000£", "GBP"),
        ("5 mil pesos argentinos", "ARS"),
        ("5 mil pesos", UNSERVED_CURRENCY),
        ("5 mil pesos chilenos", UNSERVED_CURRENCY),
        ("2 bitcoins", UNSERVED_CURRENCY),
        ("₹5000", UNSERVED_CURRENCY),
    ],
)
def test_a_foreign_amount_never_passes_for_reais(text: str, currency: str) -> None:
    amount = extract_amount(text)
    assert amount is not None and amount.currency == currency


@pytest.mark.parametrize(
    ("text", "times"),
    [
        ("1 salário e meio", "1.5"),
        ("um salário e meio", "1.5"),
        ("2 salários mínimos e meio", "2.5"),
    ],
)
def test_half_a_minimum_wage_is_not_dropped(text: str, times: str) -> None:
    assert value_of(text) == Decimal(times) * get_settings().minimum_wage


def test_percent_is_recognised_however_it_is_spelled() -> None:
    for text in ("10 porcento", "10 por cento", "10%", "ten percent"):
        amount = extract_amount(text)
        assert amount is not None and (amount.kind, amount.value) == ("percent", 10), text


def test_a_day_of_the_month_is_not_a_daily_income() -> None:
    [amount] = find_amounts("todo dia 5 recebo 3 mil")
    assert (amount.value, amount.period) == (3_000, None)


@given(st.integers(min_value=1, max_value=99), st.integers(min_value=1, max_value=9))
def test_a_spoken_decimal_is_the_written_one(whole: int, tenth: int) -> None:
    written = extract_amount(f"{whole}.{tenth} thousand")
    for spoken in (
        f"{english(whole)} point {english(tenth)} thousand",
        f"{portuguese(whole)} vírgula {portuguese(tenth)} mil",
    ):
        assert value_of(spoken) == written.value, spoken


@pytest.mark.parametrize("piece", ["1 ", "1/", "1 de ", "mil ", "R$ ", "1/1/2000 ", "5k, "])
def test_a_message_full_of_numbers_is_cheap(piece: str) -> None:
    """Um processo só atende todo mundo. O que limita o custo é parar de procurar."""
    message = piece * (get_settings().max_message_length // len(piece))
    result = scan(message)
    assert len(result.found) <= 30
    assert extract_amount(message) is None
