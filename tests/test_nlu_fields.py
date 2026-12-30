"""Um campo por vez: CPF, vínculo, dependentes, dívidas, sim/não e moedas.

As tabelas têm as respostas que os críticos deram e que viravam outra coisa: "tenho 2
filhos e não tenho dívidas" era zero filhos, "sim, não paguei o cartão" era sem dívidas.
"""

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from src.nlu.fields import (
    CpfMatch,
    extract_boolean,
    extract_cpf,
    extract_currencies,
    extract_debts,
    extract_dependents,
    extract_employment,
)
from src.utils.cpf import generate_valid_cpf

EMPLOYMENT: dict[str | None, list[str]] = {
    "CLT": [
        "CLT",
        "carteira assinada",
        "trabalho registrado",
        "sou funcionário",
        "employed",
        "full-time",
        "I'm employed",
        "employee",
        "empregado",
        "sou contratado",
        "carteira",
        "part-time employee",
    ],
    "PUBLICO": [
        "servidor público",
        "funcionário público",
        "concursado",
        "trabalho no governo",
        "civil servant",
        "government employee",
        "sou servidor publico federal",
        "I work for the government",
        "federal",
        "public servant",
        "trabalho na prefeitura",
    ],
    "AUTONOMO": [
        "autônomo",
        "trabalho por conta própria",
        "sou freelancer",
        "profissional liberal",
        "trabalho como PJ",
        "self-employed",
        "self employed",
        "freelance",
        "contractor",
        "motorista de uber",
        "trabalho por conta",
        "uber driver",
        "I'm a freelancer",
        "entregador",
    ],
    "MEI": [
        "MEI",
        "microempreendedor",
        "sou mei",
        "tenho um MEI",
        "business owner",
        "I own a small business",
        "small-business owner (MEI)",
        "empresário",
    ],
    "DESEMPREGADO": [
        "desempregado",
        "sem emprego",
        "não trabalho",
        "unemployed",
        "jobless",
        "I'm not employed",
        "I lost my job",
        "between jobs",
        "tô desempregado",
        "estou parado",
        "out of work",
    ],
    "APOSENTADO": [
        "sou aposentada",
        "aposentado",
        "aposentadoria do inss",
        "retired",
        "I'm retired",
        "pensionista",
        "recebo do INSS",
    ],
    "FORMAL": [
        "trabalho em empresa privada",
    ],
    None: [
        "não sei",
        "trabalhando",
        "trabalho meio período",
        "liberal arts teacher",
        "federal express driver",
        "ganho 5 mil, meu marido tá desempregado",
        "my husband is unemployed",
        "my wife is a freelancer",
        "perdi minha carteira",
        "moro no estado de SP",
        "não sou CLT",
        "I was hired by nobody",
        "a cor é real",
    ],
}

DEPENDENTS: list[tuple[str, int | None]] = [
    ("2", 2),
    ("dois", 2),
    ("três", 3),
    ("zero", 0),
    ("tenho 3 filhos", 3),
    ("são dois dependentes", 2),
    ("nenhum", 0),
    ("não tenho", 0),
    ("sem dependentes", 0),
    ("não sei", None),
    ("vários", None),
    ("tenho 2 filhos e não tenho dívidas", 2),
    ("dois, sem dívidas", 2),
    ("tenho uma filha de 12 anos", 1),
    ("two", 2),
    ("none", 0),
    ("no kids", 0),
    ("just me", 0),
    ("I have a son", 1),
    ("two kids, 5 and 7", 2),
    ("I'm 34 and have 2 kids", 2),
    ("3 no total", 3),
    ("tenho 2 no momento", 2),
    ("na verdade ganho 7 mil", None),
    ("não tenho dívidas", None),
    ("um filho e uma filha", 2),
    ("a son and a daughter", 2),
    ("tenho dois filhos e uma filha", 3),
    ("minha esposa e dois filhos", 3),
    ("são três pessoas", 3),
    ("toda semana são 2", 2),
    ("tenho um filho", 1),
    ("só eu mesmo", 0),
    ("moro sozinho", 0),
    ("no", 0),
    ("não", 0),
    ("meu filho", 1),
    ("my two kids", 2),
    ("no one", 0),
    ("não, só 2", 2),
    ("25", 25),
    ("-2", -2),
    ("7 mil", None),
    ("I'm 34", None),
    ("gêmeos", 2),
    ("dois filhos pequenos", 2),
    ("tenho 34 anos e 2 filhos", 2),
    ("quero um aumento", None),
    ("I don't have any children", 0),
    ("one", 1),
    ("um", 1),
    ("filhos: 2", 2),
    ("meu filho tem 12 anos", 1),
    ("sem filhos", 0),
    ("a couple of kids", 2),
    ("I have no kids", 0),
    ("nobody", 0),
    ("moro com minha esposa e 2 filhos", 2),
    ("just my wife", 1),
    ("meus pais", 2),
    ("my wife and two kids", 3),
    ("minha mãe, meu pai e um filho", 3),
]

DEBTS: list[tuple[str, bool | None]] = [
    ("sim", True),
    ("não", False),
    ("no", False),
    ("nope", False),
    ("I have no debts", False),
    ("no debts", False),
    ("yes", True),
    ("sim, não paguei o cartão", True),
    ("devo sim, ainda não quitei o empréstimo", True),
    ("tenho sim, nada grave", True),
    ("tenho sim, no cartão", True),
    ("sim, no banco", True),
    ("tenho dívida no serasa", True),
    ("tenho no nubank", True),
    ("não tenho dívidas", False),
    ("nao tenho", False),
    ("tudo pago", False),
    ("estou limpo", False),
    ("infelizmente sim", True),
    ("sim, tenho algumas", True),
    ("tenho cartao atrasado", True),
    ("não sei", None),
    ("não lembro", None),
    ("talvez", None),
    ("não tenho dívidas, tudo pago", False),
    ("estou negativado", True),
    ("nome sujo", True),
    ("I owe 3k on my card", True),
    ("I don't owe anything", False),
    ("yes, a car loan", True),
    ("debt free", False),
    ("I haven't paid my card", True),
    ("s", True),
    ("n", False),
    ("zero", False),
    ("nenhuma", False),
    ("none", False),
    ("quitei tudo", False),
    ("já quitei", False),
    ("a sim card", None),
    ("banana", None),
    ("não, já paguei tudo", False),
    ("not sure", None),
    ("I don't have any debt", False),
    ("I have a loan", True),
    ("sem dívidas", False),
    ("devo nada", False),
    ("tenho nada", False),
    ("I owe nothing", False),
    ("I still owe some money", True),
    ("cartão de crédito atrasado", True),
    ("fatura do cartão atrasada", True),
    ("devo informar algo?", None),
    ("uma no cartão", None),
    ("sim, uma no cartão", True),
    ("negativo", False),
    ("não devo nada", False),
    ("my husband owes money, I don't", None),
]

BOOLEANS: list[tuple[str, bool | None]] = [
    ("that's wrong", False),
    ("that's not right", False),
    ("there's a mistake", False),
    ("let's fix it", None),
    ("my income's wrong", None),
    ("it's", None),
    ("sim, mas a renda é 7 mil", None),
    ("ok", True),
    ("confirmo", True),
    ("pode gravar", True),
    ("tudo certo", True),
    ("não, a renda é 7 mil", False),
    ("cancelar", None),
    ("no, that's ok", False),
]

CPFS: list[tuple[str, tuple[str, bool] | None]] = [
    ("nasci em 15/05/1990 e meu cpf é 529.982.247-25", ("52998224725", True)),
    ("quero 12 mil de limite, meu cpf é 526.859.556-31", ("52685955631", True)),
    ("52998224725 15/05/1990", ("52998224725", True)),
    ("529982247250", None),
    ("123 456 789 09", ("12345678909", True)),
    ("12345", None),
    ("529.982.247-26", ("52998224726", False)),
    ("meu tel 11987654321 e cpf 529.982.247-25", ("52998224725", True)),
    ("15 05 1990 529 982 247 25", ("52998224725", True)),
    ("1990-05-15 52998224725", ("52998224725", True)),
    ("529-982-247-25", ("52998224725", True)),
]

CURRENCIES: list[tuple[str, tuple[int | None, tuple[str, ...], bool]]] = [
    ("quanto é 100 dólares em reais?", (100, ("USD", "BRL"), True)),
    ("quanto da 500 reais em euro", (500, ("BRL", "EUR"), True)),
    ("quanto tá o dólar e o euro?", (None, ("USD", "EUR"), False)),
    ("dólar para real", (None, ("USD", "BRL"), True)),
    ("dólar canadense", (None, ("CAD",), False)),
    ("exchange rate for the canadian dollar", (None, ("CAD",), False)),
    ("exchange rate in real time for the euro", (None, ("EUR",), False)),
    ("exchange rate dollars to reais", (None, ("USD", "BRL"), True)),
    ("pounds", (None, ("GBP",), False)),
    ("dollars", (None, ("USD",), False)),
    ("Argentine peso", (None, ("ARS",), False)),
    ("mexican peso", (None, ("MXN",), False)),
    ("pounds to dollars", (None, ("GBP", "USD"), True)),
    ("is it for real?", (None, (), False)),
    ("USD para BRL", (None, ("USD", "BRL"), True)),
    ("dollar to real", (None, ("USD", "BRL"), True)),
    ("how many reais for 250 pounds?", (250, ("GBP", "BRL"), True)),
    ("quantos dólares eu compro com 500 reais", (500, ("BRL", "USD"), True)),
    ("cotação do real", (None, ("BRL",), False)),
    ("tempo real", (None, (), False)),
    ("the real reason", (None, (), False)),
    ("cotação em tempo real do euro", (None, ("EUR",), False)),
    ("swiss franc", (None, ("CHF",), False)),
    ("dólar, euro e libra", (None, ("USD", "EUR", "GBP"), False)),
    ("cotação", (None, (), False)),
    ("moeda", (None, (), False)),
    ("me paga em real", (None, ("BRL",), False)),
    ("usd/brl", (None, ("USD", "BRL"), True)),
    ("eur brl", (None, ("EUR", "BRL"), True)),
    ("real", (None, ("BRL",), False)),
    ("are you a real person?", (None, (), False)),
    ("quanto vale 1 dólar em reais", (1, ("USD", "BRL"), True)),
    ("US$ 200 em reais", (200, ("USD", "BRL"), True)),
    ("converter 50 euros", (50, ("EUR",), False)),
    ("o real motivo", (None, (), False)),
    ("how is the dollar against the real", (None, ("USD", "BRL"), True)),
    ("quanto tá o euro em reais", (None, ("EUR", "BRL"), True)),
    ("convert 300 to euros", (300, ("EUR",), False)),
    ("euro and pound", (None, ("EUR", "GBP"), False)),
    ("quero ver o dólar", (None, ("USD",), False)),
    ("$100 to reais", (100, ("USD", "BRL"), True)),
    ("R$ 500 to $", (500, ("BRL", "USD"), True)),
    ("de $3000 para R$ 5000", (5000, ("BRL",), False)),
]


@pytest.mark.parametrize(
    ("message", "expected"),
    [(message, kind) for kind, messages in EMPLOYMENT.items() for message in messages],
)
def test_employment(message: str, expected: str | None) -> None:
    assert extract_employment(message) == expected


def test_only_the_customer_counts_for_employment() -> None:
    assert extract_employment("ganho 5 mil, meu marido tá desempregado, sou CLT") == "CLT"


@pytest.mark.parametrize(("message", "expected"), DEPENDENTS)
def test_dependents(message: str, expected: int | None) -> None:
    assert extract_dependents(message) == expected


@pytest.mark.parametrize(("message", "expected"), DEBTS)
def test_debts(message: str, expected: bool | None) -> None:
    assert extract_debts(message) is expected


@pytest.mark.parametrize(("message", "expected"), BOOLEANS)
def test_boolean(message: str, expected: bool | None) -> None:
    assert extract_boolean(message) is expected


@pytest.mark.parametrize(("message", "expected"), CPFS)
def test_cpf(message: str, expected: tuple[str, bool] | None) -> None:
    assert extract_cpf(message) == (CpfMatch(*expected) if expected else None)


@pytest.mark.parametrize(("message", "expected"), CURRENCIES)
def test_currencies(message: str, expected: tuple[int | None, tuple[str, ...], bool]) -> None:
    amount, codes, is_pair = expected
    request = extract_currencies(message)
    assert request.codes == codes
    assert request.is_pair is is_pair
    assert request.amount == (None if amount is None else Decimal(amount))


@pytest.mark.parametrize(
    ("message", "name"),
    [
        ("new zealand dollar", "new zealand dollar"),
        ("bitcoin", "bitcoin"),
        ("hong kong dollars", "hong kong dollars"),
        ("cotação do peso", "peso"),
    ],
)
def test_an_unsupported_currency_is_named_instead_of_guessed(message: str, name: str) -> None:
    """Antes, "new zealand dollar" respondia a cotação do dólar americano."""
    request = extract_currencies(message)
    assert request.codes == ()
    assert request.unsupported == name


@given(
    st.integers(min_value=0, max_value=10**8),
    st.sampled_from([".", "-", " ", ""]),
    st.sampled_from(["meu cpf é {}", "my CPF is {}", "{}", "nasci em 15/05/1990, cpf {}"]),
)
def test_a_valid_cpf_is_read_back_in_any_format(seed: int, separator: str, sentence: str) -> None:
    cpf = generate_valid_cpf(seed)
    parts = (cpf[:3], cpf[3:6], cpf[6:9], cpf[9:])
    written = separator.join(parts[:3]) + ("-" if separator == "." else separator) + parts[3]
    assert extract_cpf(sentence.format(written)) == CpfMatch(cpf, True)


@given(st.integers(min_value=0, max_value=12))
def test_children_and_debts_do_not_change_each_other(children: int) -> None:
    message = f"tenho {children} filhos e não tenho dívidas"
    assert extract_dependents(message) == children
    assert extract_debts(message) is False


# ------------------------------------------------------------------ entradas da revisão


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # "I don't" começa com "I do", e valia 200 pontos de score para o lado errado
        ("I don't", False),
        ("I haven't", False),
        ("I have none", False),
        ("I do", True),
        ("I have some", True),
        # A negação vem antes da dívida
        ("não estou no serasa", False),
        ("não tenho nome sujo", False),
        ("I'm not in debt", False),
        ("estou no serasa", True),
        # "no" português
        ("no momento sim", True),
        ("no momento não", False),
        ("no cartão de crédito", None),
        # Nega e admite na mesma resposta
        ("não, só o financiamento do carro", None),
        ("nenhuma dívida, só o cartão", None),
        ("no, just my mortgage", None),
        ("não tenho dívidas, só quero aumentar o limite", False),
        # Respostas sem verbo
        ("student loans", True),
        ("a mortgage", True),
        ("algumas", True),
        ("tenho não", False),
        ("not at the moment", False),
        ("sim, mas já quitei", False),
    ],
)
def test_debt_answers_that_came_out_inverted(message: str, expected: bool | None) -> None:
    assert extract_debts(message) is expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("meu filho e minha filha", 2),
        ("my son and my daughter", 2),
        ("não tenho filhos, mas sustento meus pais", 2),
        ("nenhum filho, mas sustento minha mãe", 1),
        ("no kids, but I support my mother", 1),
        ("três: esposa e dois filhos", 3),
        ("three, my wife and two kids", 3),
        ("2 crianças e 1 idoso", 3),
    ],
)
def test_dependents_that_were_miscounted(message: str, expected: int) -> None:
    assert extract_dependents(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("I was unemployed but now I work full time", "CLT"),
        ("sou MEI mas estava desempregado", "MEI"),
        ("era CLT, agora sou autônomo", "AUTONOMO"),
        ("I was laid off", "DESEMPREGADO"),
        ("fui contratado como CLT", "CLT"),
        ("I was hired full time", "CLT"),
        ("estava desempregado", None),
    ],
)
def test_a_past_job_is_not_the_current_one(message: str, expected: str | None) -> None:
    assert extract_employment(message) == expected


@pytest.mark.parametrize(
    ("message", "codes", "is_pair"),
    [
        ("cotação do peso argentino", ("ARS",), False),
        ("peso mexicano para real", ("MXN", "BRL"), True),
        ("do real pro dólar", ("BRL", "USD"), True),
    ],
)
def test_served_currencies_win_over_the_bare_peso(
    message: str, codes: tuple[str, ...], is_pair: bool
) -> None:
    request = extract_currencies(message)
    assert (request.codes, request.is_pair, request.unsupported) == (codes, is_pair, None)


def test_a_chilean_peso_is_still_not_an_argentine_one() -> None:
    assert extract_currencies("cotação do peso chileno").unsupported == "peso chileno"


def test_a_long_list_of_numbers_does_not_recurse() -> None:
    assert extract_dependents("1\n" * 1_000) == 1
