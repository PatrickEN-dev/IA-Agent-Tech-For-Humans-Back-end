"""O perfil inteiro em uma frase, e a resposta a uma pergunta da entrevista.

O dono de cada valor é o que mais dava errado: "gasto 3 mil e ganho 8 mil" virava renda
de 3 mil, "ganho 60 mil por ano" virava renda mensal, e a renda da esposa virava a do
cliente.
"""

from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from src.nlu.profile import ProfileDraft, extract_profile, is_correction, read_answer

SENTENCES: list[tuple[str, dict[str, str], dict[str, Any]]] = [
    (
        "Ganho 8 mil, sou CLT, gasto 3 mil, dois filhos, sem dívidas",
        {},
        {
            "renda_mensal": 8000,
            "tipo_emprego": "CLT",
            "despesas": 3000,
            "num_dependentes": 2,
            "tem_dividas": False,
        },
    ),
    (
        "I make 8,000 a month, I'm employed, spend 3,000, two kids, no debts",
        {},
        {
            "renda_mensal": 8000,
            "tipo_emprego": "CLT",
            "despesas": 3000,
            "num_dependentes": 2,
            "tem_dividas": False,
        },
    ),
    ("ganho 8 mil e gasto 3 mil", {}, {"renda_mensal": 8000, "despesas": 3000}),
    ("gasto 3 mil e ganho 8 mil", {}, {"renda_mensal": 8000, "despesas": 3000}),
    ("gasto 3 mil, dois filhos", {}, {"despesas": 3000, "num_dependentes": 2}),
    ("8000", {}, {}),
    ("", {}, {}),
    ("minha renda e meu gasto é 5 mil", {"despesas": "ambiguous"}, {"renda_mensal": 5000}),
    ("ganho 50 milhões por mês", {"renda_mensal": "too_high"}, {}),
    ("renda 8,000, gastos 3,000", {}, {"renda_mensal": 8000, "despesas": 3000}),
    (
        "quero atualizar meu perfil: minha renda é a mesma, mas agora tenho 3 filhos",
        {},
        {"num_dependentes": 3},
    ),
    ("quero atualizar meu perfil, minha renda mudou e gasto 3 mil por mês", {}, {"despesas": 3000}),
    ("ganho 60 mil por ano", {}, {"renda_mensal": 5000}),
    ("my salary is $96k per year", {}, {"renda_mensal": 8000}),
    ("ganho 2 salários mínimos", {}, {"renda_mensal": 3242}),
    ("aluguel 1200, mercado 800 e luz 200", {}, {"despesas": 2200}),
    ("rent 1200, groceries 800 and utilities 200", {}, {"despesas": 2200}),
    ("gasto 1200 com aluguel e 800 com mercado", {}, {"despesas": 2000}),
    ("gasto 3 mil, sendo 1200 de aluguel", {}, {"despesas": 3000}),
    ("ganho 5 mil, meu marido tá desempregado", {}, {"renda_mensal": 5000}),
    ("minha esposa ganha 5 mil", {}, {}),
    ("a renda da minha esposa é 5 mil", {}, {}),
    ("my wife makes 5k and I make 3k", {}, {"renda_mensal": 3000}),
    ("ganho 5 mil, na verdade 7 mil", {}, {"renda_mensal": 7000}),
    ("I make 5k, actually 7k", {}, {"renda_mensal": 7000}),
    ("minha renda subiu de 4 mil para 6 mil", {}, {"renda_mensal": 6000}),
    ("ganho entre 5 e 7 mil", {"renda_mensal": "ambiguous"}, {}),
    ("ganho 5 ou 6 mil", {"renda_mensal": "ambiguous"}, {}),
    ("ganho, em média, 8 mil", {}, {"renda_mensal": 8000}),
    ("renda: 8 mil. despesas: 3 mil", {}, {"renda_mensal": 8000, "despesas": 3000}),
    ("8 mil de renda e 3 mil de gastos", {}, {"renda_mensal": 8000, "despesas": 3000}),
    ("8k income, 3k in expenses", {}, {"renda_mensal": 8000, "despesas": 3000}),
    ("ganho 8", {"renda_mensal": "too_low"}, {}),
    ("ganho 3 mil dólares", {"renda_mensal": "currency"}, {}),
    ("ganho R$ 300 por dia", {"renda_mensal": "period"}, {}),
    ("não tenho renda, tô desempregado", {}, {"renda_mensal": 0, "tipo_emprego": "DESEMPREGADO"}),
    ("I have no income and no kids", {}, {"renda_mensal": 0, "num_dependentes": 0}),
    (
        "ganho 9 mil, sou MEI e tenho 1 filho",
        {},
        {"renda_mensal": 9000, "tipo_emprego": "MEI", "num_dependentes": 1},
    ),
    (
        "atualizar perfil: ganho 15 mil, CLT, gasto 2 mil, sem filhos, sem dívidas",
        {},
        {
            "renda_mensal": 15000,
            "tipo_emprego": "CLT",
            "despesas": 2000,
            "num_dependentes": 0,
            "tem_dividas": False,
        },
    ),
    (
        "quero melhorar meu score, ganho 900 mil, sou clt, gasto 1 real, 0 filhos, sem dividas",
        {},
        {
            "renda_mensal": 900000,
            "tipo_emprego": "CLT",
            "despesas": 1,
            "num_dependentes": 0,
            "tem_dividas": False,
        },
    ),
    (
        "I'm 34, retired, my pension is 4,500 and I spend about 2k a month, no debts",
        {},
        {
            "renda_mensal": 4500,
            "tipo_emprego": "APOSENTADO",
            "despesas": 2000,
            "tem_dividas": False,
        },
    ),
    (
        "I'm self-employed, bring home 6.5k, rent is 1,800, one daughter and a car loan. I have a loan",
        {},
        {
            "renda_mensal": 6500,
            "tipo_emprego": "AUTONOMO",
            "despesas": 1800,
            "num_dependentes": 1,
            "tem_dividas": True,
        },
    ),
    ("gasto 50% da renda", {"despesas": "relative"}, {}),
    (
        "recebo 5 mil limpos por mês e pago 1.200 de aluguel",
        {},
        {"renda_mensal": 5000, "despesas": 1200},
    ),
    ("não ganho 5 mil, ganho 7 mil", {}, {"renda_mensal": 7000}),
    (
        "ganho mil e quinhentos reais e sou autônoma",
        {},
        {"renda_mensal": 1500, "tipo_emprego": "AUTONOMO"},
    ),
    ("quero 10 mil de limite", {}, {}),
    ("gasto uns 2.500,00 e tenho 3 filhos", {}, {"despesas": 2500, "num_dependentes": 3}),
    (
        "sou aposentada, recebo 3 mil e tenho um empréstimo",
        {},
        {"renda_mensal": 3000, "tipo_emprego": "APOSENTADO", "tem_dividas": True},
    ),
    (
        "I'm retired, I get 4,000 and spend 2,000",
        {},
        {"renda_mensal": 4000, "despesas": 2000, "tipo_emprego": "APOSENTADO"},
    ),
    ("can I get 10,000?", {}, {}),
]

ANSWERS: list[tuple[str, str, dict[str, str], dict[str, Any]]] = [
    ("renda_mensal", "8000", {}, {"renda_mensal": 8000}),
    ("renda_mensal", "gasto 3 mil e ganho 8 mil", {}, {"renda_mensal": 8000, "despesas": 3000}),
    ("despesas", "na verdade ganho 7 mil", {}, {"renda_mensal": 7000}),
    ("num_dependentes", "na verdade ganho 7 mil", {}, {"renda_mensal": 7000}),
    ("tipo_emprego", "na verdade ganho 7 mil", {}, {"renda_mensal": 7000}),
    ("renda_mensal", "$8,000", {}, {"renda_mensal": 8000}),
    ("despesas", "3,000", {}, {"despesas": 3000}),
    ("renda_mensal", "nada", {}, {"renda_mensal": 0}),
    ("renda_mensal", "tô desempregado", {}, {"renda_mensal": 0, "tipo_emprego": "DESEMPREGADO"}),
    ("despesas", "aluguel 1200, mercado 800 e luz 200", {}, {"despesas": 2200}),
    ("num_dependentes", "2", {}, {"num_dependentes": 2}),
    ("num_dependentes", "tenho uma filha de 12 anos", {}, {"num_dependentes": 1}),
    ("tem_dividas", "sim, não paguei o cartão", {}, {"tem_dividas": True}),
    ("tem_dividas", "sim", {}, {"tem_dividas": True}),
    ("tem_dividas", "no", {}, {"tem_dividas": False}),
    ("renda_mensal", "não sei", {}, {}),
    ("renda_mensal", "3", {"renda_mensal": "too_low"}, {}),
    (
        "renda_mensal",
        "8 mil, sou CLT e tenho dois filhos",
        {},
        {"renda_mensal": 8000, "tipo_emprego": "CLT", "num_dependentes": 2},
    ),
    ("renda_mensal", "5 ou 6 mil", {"renda_mensal": "ambiguous"}, {}),
    ("renda_mensal", "1200 a week", {"renda_mensal": "period"}, {}),
    ("renda_mensal", "60k a year", {}, {"renda_mensal": 5000}),
    ("despesas", "2k", {}, {"despesas": 2000}),
    ("num_dependentes", "25", {"num_dependentes": "too_high"}, {}),
    ("tipo_emprego", "trabalho de carteira assinada", {}, {"tipo_emprego": "CLT"}),
    ("renda_mensal", "-5000", {"renda_mensal": "negative"}, {}),
    ("renda_mensal", "minha renda chega perto dos 6k", {}, {"renda_mensal": 6000}),
    ("despesas", "gasto cerca de 4k por mês", {}, {"despesas": 4000}),
    ("renda_mensal", "trinta e cinco mil", {}, {"renda_mensal": 35000}),
    ("renda_mensal", "zero", {}, {"renda_mensal": 0}),
    ("renda_mensal", "ganho 11 mil por mês, quanto você libera?", {}, {"renda_mensal": 11000}),
]


def filled(draft: ProfileDraft) -> dict[str, Any]:
    return {name: getattr(draft, name) for name in draft.filled()}


@pytest.mark.parametrize(("sentence", "problems", "expected"), SENTENCES)
def test_profile_in_one_sentence(
    sentence: str, problems: dict[str, str], expected: dict[str, Any]
) -> None:
    draft = extract_profile(sentence)
    assert filled(draft) == expected
    assert draft.problems == problems


@pytest.mark.parametrize(("asked", "answer", "problems", "expected"), ANSWERS)
def test_answer_to_a_question(
    asked: str, answer: str, problems: dict[str, str], expected: dict[str, Any]
) -> None:
    """Um valor com dono vai para o dono, não para a pergunta que estava aberta."""
    draft = read_answer(asked, answer)  # type: ignore[arg-type]
    assert filled(draft) == expected
    assert draft.problems == problems


class TestCorrections:
    def test_overwrites_and_tells_what_changed(self) -> None:
        data: dict[str, Any] = {"renda_mensal": 5000, "num_dependentes": 2}
        changed = extract_profile("na verdade ganho 7 mil e gasto 3 mil").overwrite(data)
        assert data["renda_mensal"] == 7000
        assert data["despesas"] == 3000
        assert data["num_dependentes"] == 2
        assert "renda_mensal" in changed
        assert "num_dependentes" not in changed

    def test_merge_does_not_touch_what_was_already_said(self) -> None:
        data: dict[str, Any] = {"renda_mensal": 5000}
        extract_profile("ganho 7 mil e gasto 3 mil").merge_into(data)
        assert data["renda_mensal"] == 5000
        assert data["despesas"] == 3000

    @pytest.mark.parametrize(
        ("message", "expected"),
        [
            ("na verdade ganho 7 mil", True),
            ("actually I make 7k", True),
            ("sorry, my income is 7k", True),
            ("ganho 7 mil", False),
            ("8000", False),
        ],
    )
    def test_a_correction_is_recognised(self, message: str, expected: bool) -> None:
        assert is_correction(message) is expected


MONEY = st.integers(min_value=1, max_value=90).map(lambda n: n * 500)


@given(MONEY, MONEY, st.booleans(), st.sampled_from(["pt", "en"]))
def test_income_and_expenses_never_swap(
    income: int, expenses: int, income_first: bool, language: str
) -> None:
    earns, spends = {
        "pt": (f"ganho {income}", f"gasto {expenses}"),
        "en": (f"I make {income:,}", f"I spend {expenses:,}"),
    }[language]
    first, second = (earns, spends) if income_first else (spends, earns)
    draft = extract_profile(f"{first}, {second}")
    assert (draft.renda_mensal, draft.despesas) == (income, expenses)


@given(st.text(max_size=80))
def test_any_text_is_read_without_crashing(message: str) -> None:
    draft = extract_profile(message)
    assert set(draft.filled()).isdisjoint(draft.problems)


# ------------------------------------------------------------------ entradas da revisão


@pytest.mark.parametrize(
    ("asked", "answer", "problems", "expected"),
    [
        # A correção citava o valor errado primeiro, e era ele que ficava
        ("renda_mensal", "minha renda não é 5 mil, é 7 mil", {}, {"renda_mensal": 7000}),
        ("renda_mensal", "my income isn't 5k, it's 7k", {}, {"renda_mensal": 7000}),
        ("renda_mensal", "5 mil não, 7 mil", {}, {"renda_mensal": 7000}),
        ("renda_mensal", "não ganho 5 mil", {}, {}),
        ("renda_mensal", "minha renda não é 5 mil", {}, {}),
        # Quem paga pensão gasta
        ("despesas", "pago pensão de 800", {}, {"despesas": 800}),
        ("renda_mensal", "recebo pensão de 2 mil", {}, {"renda_mensal": 2000}),
        # Somar ou não o bônus é uma pergunta
        ("renda_mensal", "5 mil + 2 mil de bônus", {"renda_mensal": "ambiguous"}, {}),
        # O total sem rótulo ao lado de um item: gravava só o item
        ("despesas", "3 mil por mês e 1 mil de cartão", {"despesas": "ambiguous"}, {}),
        ("renda_mensal", "I want to earn 10k", {}, {}),
        ("renda_mensal", "2000 every two weeks", {"renda_mensal": "ambiguous"}, {}),
        ("renda_mensal", "5000€", {"renda_mensal": "currency"}, {}),
        ("num_dependentes", "não tenho filhos, mas sustento meus pais", {}, {"num_dependentes": 2}),
        ("tem_dividas", "I don't", {}, {"tem_dividas": False}),
        # A renda do marido não é a de quem responde, mas a esposa pode estar ditando
        ("renda_mensal", "meu marido ganha 5 mil", {}, {}),
        ("renda_mensal", "my husband makes 5k", {}, {}),
        ("renda_mensal", "meu marido ganha 5 mil e eu 3 mil", {}, {"renda_mensal": 3000}),
        ("renda_mensal", "minha esposa falou que é 8 mil", {}, {"renda_mensal": 8000}),
        # A lista inteira responde à pergunta: três pessoas, e não os dois filhos
        ("num_dependentes", "minha esposa e dois filhos", {}, {"num_dependentes": 3}),
        ("num_dependentes", "my wife and two kids", {}, {"num_dependentes": 3}),
    ],
)
def test_answers_that_were_recorded_wrong(
    asked: str, answer: str, problems: dict[str, str], expected: dict[str, Any]
) -> None:
    draft = read_answer(asked, answer)  # type: ignore[arg-type]
    assert filled(draft) == expected
    assert draft.problems == problems


@given(MONEY, MONEY, st.sampled_from(["pt", "en"]))
def test_the_denied_income_never_stays(wrong: int, right: int, language: str) -> None:
    message = {
        "pt": f"minha renda não é {wrong}, é {right}",
        "en": f"my income isn't {wrong:,}, it's {right:,}",
    }[language]
    assert extract_profile(message).renda_mensal == right
