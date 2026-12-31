"""A entrevista de uma conta americana: quatro perguntas, uma renda por ano, e nada sobre filhos."""

from decimal import Decimal

import pytest

from src.country import use_country
from src.i18n import use_locale
from src.nlu.fields import extract_debts, extract_employment, only_names_a_debt
from src.nlu.profile import extract_profile, read_answer
from src.policy.credit_policy import FinancialProfile
from src.policy.explanation import describe_score_change
from src.policy.us_policy import US_CREDIT_POLICY
from src.services.decision_service import DecisionService
from tests.us_customers import GRACE, open_account
from tests.us_talk import talk_as_american

START = {"en": "update my financial profile", "pt-BR": "quero atualizar meu perfil"}


@pytest.fixture
def american():
    with use_country("US"):
        yield


# --------------------------------------------------------------------- leitura


@pytest.mark.parametrize(
    ("text", "monthly"),
    [
        ("$62,000 a year", "5166.67"),
        ("62k per year", "5166.67"),
        ("62 mil por ano", "5166.67"),
        ("$4,500 a month", "4500"),
        ("$1,900 every two weeks", "4116.67"),
        ("$1,900 biweekly", "4116.67"),
        ("1900 dólares a cada duas semanas", "4116.67"),
        ("$2,000 twice a month", "4000"),
        ("$900 a week", "3900"),
        ("I get social security, $1850 a month", "1850"),
        ("recebo social security, 1850 por mês", "1850"),
        ("my pension is $2,300 a month", "2300"),
        ("$5,000", "5000"),
    ],
)
def test_an_income_becomes_a_month(american, text: str, monthly: str) -> None:
    assert read_answer("renda_mensal", text).renda_mensal == Decimal(monthly)


@pytest.mark.parametrize("text", ["$25 an hour", "I make $25/hour", "25 dólares por hora"])
def test_a_rate_by_the_hour_is_asked_again(american, text: str) -> None:
    heard = read_answer("renda_mensal", text)
    assert heard.renda_mensal is None
    assert heard.problems == {"renda_mensal": "hourly"}


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("full time", "FULL_TIME"),
        ("I work full-time at a hospital", "FULL_TIME"),
        ("tempo integral", "FULL_TIME"),
        ("part-time", "PART_TIME"),
        ("meio período", "PART_TIME"),
        ("I'm self-employed", "SELF_EMPLOYED"),
        ("freelancer", "SELF_EMPLOYED"),
        ("I drive for Uber", "SELF_EMPLOYED"),
        ("autônomo", "SELF_EMPLOYED"),
        ("retired", "RETIRED"),
        ("aposentada", "RETIRED"),
        ("not working with other income", "OTHER_INCOME"),
        ("sem trabalho mas com outra renda", "OTHER_INCOME"),
        ("I'm on disability", "OTHER_INCOME"),
        ("unemployed", "NO_INCOME"),
        ("no income", "NO_INCOME"),
        ("sem renda", "NO_INCOME"),
    ],
)
def test_the_work_is_one_of_the_american_codes(american, text: str, code: str) -> None:
    assert extract_employment(text) == code


def test_every_american_code_can_be_said() -> None:
    said = {
        "full time", "part time", "self-employed", "retired",
        "not working with other income", "no income",
    }  # fmt: skip
    with use_country("US"):
        assert {extract_employment(text) for text in said} == set(US_CREDIT_POLICY.employment_points)


@pytest.mark.parametrize(
    ("text", "past_due"),
    [
        ("yes", True),
        ("I have one in collections", True),
        ("I'm behind on my card", True),
        ("I missed two payments", True),
        ("tenho uma conta atrasada", True),
        ("no", False),
        ("nothing past due", False),
        ("I pay everything on time", False),
        ("it's current", False),
        ("está em dia", False),
        ("no, just a mortgage", False),
        # Ter uma dívida em dia, ou outra coisa, não responde a esta pergunta.
        ("I have a mortgage", None),
        ("I have a car loan", None),
        ("tenho um financiamento", None),
        ("I have two kids", None),
        ("tenho dois filhos", None),
    ],
)
def test_only_a_late_debt_is_a_yes(american, text: str, past_due: bool | None) -> None:
    assert extract_debts(text) is past_due


def test_in_a_brazilian_account_any_debt_is_still_a_yes() -> None:
    assert extract_debts("tenho um financiamento") is True
    assert not only_names_a_debt("tenho um financiamento")


@pytest.mark.parametrize("text", ["I have two kids", "tenho dois filhos e ganho $4,000 por mês"])
def test_children_told_without_being_asked_are_not_kept(text: str) -> None:
    with use_country("US"):
        assert extract_profile(text).num_dependentes is None
    assert extract_profile(text).num_dependentes == 2


# --------------------------------------------------------------------- a conversa


async def test_62k_asks_if_it_is_a_year_and_no_makes_it_a_month(client) -> None:
    talk = await talk_as_american(client, GRACE)
    asked = await talk.say(START["en"], "62k")
    assert "Is $62,000.00 per year? That comes to $5,166.67 a month." in asked["message"]
    assert asked["expects"] == "yes_no"
    # O "não" já é a resposta: a pergunta seguinte é a do trabalho.
    assert (await talk.say("no"))["message"].startswith("What best describes your work?")
    assert "Monthly income: $62,000.00" in (await talk.say("full time", "4,100", "no"))["message"]


@pytest.mark.parametrize(
    ("locale", "income", "yes", "shown"),
    [
        ("en", "62k", "yes", "$5,166.67"),
        ("en", "$62,000", "a year", "$5,166.67"),
        ("en", "$62,000", "per month", "$62,000.00"),
        ("pt-BR", "62 mil", "sim", "US$ 5.166,67"),
        ("pt-BR", "62 mil dólares", "por mês", "US$ 62.000,00"),
    ],
)
async def test_the_answer_about_the_period_settles_the_income(
    client, locale, income, yes, shown
) -> None:
    talk = await talk_as_american(client, GRACE, locale)
    rest = ("full time", "$3,000", "no") if locale == "en" else ("tempo integral", "3 mil", "não")
    summary = (await talk.say(START[locale], income, yes, *rest))["message"]
    assert f": {shown}\n" in summary


async def test_a_value_below_a_yearly_one_is_a_month_without_asking(client) -> None:
    talk = await talk_as_american(client, GRACE)
    said = await talk.say(START["en"], "$11,999")
    assert said["message"].startswith("What best describes your work?")


async def test_every_two_weeks_shows_what_it_comes_to(client) -> None:
    talk = await talk_as_american(client, GRACE)
    said = (await talk.say(START["en"], "$1,900 every two weeks"))["message"]
    assert said.startswith("That comes to $4,116.67 a month.")


@pytest.mark.parametrize("locale", ["en", "pt-BR"])
async def test_the_whole_interview_never_mentions_dependents(client, locale) -> None:
    talk = await talk_as_american(client, GRACE, locale)
    lines = {
        "en": ("$7,400 a month", "I have two kids", "full time", "I have two kids", "$4,100",
               "I have two kids", "no", "yes", "what is my score?"),
        "pt-BR": ("7.400 por mês", "tenho dois filhos", "tempo integral", "tenho dois filhos", "4.100",
                  "tenho dois filhos", "não", "sim", "qual é o meu score?"),
    }[locale]  # fmt: skip
    said = [(await talk.say(START[locale]))["message"]]
    for line in lines:
        answer = await talk.say(line)
        said.append(answer["message"])
    everything = " ".join(said).lower()
    for word in ("dependent", "kids", "children", "filho", "dependente"):
        assert word not in everything

    recorded = (await talk.decisions())[0]
    assert recorded.kind == "interview" and recorded.declaration is not None
    assert recorded.declaration.profile == GRACE.profile
    # As mesmas respostas dão o mesmo score.
    assert recorded.score_after == GRACE.client.score


async def test_the_four_questions_in_the_words_of_the_plan(client) -> None:
    talk = await talk_as_american(client, GRACE)
    asked = [
        (await talk.say(line))["message"].split("\n\n")[-1]
        for line in (START["en"], "$7,400 a month", "full time", "$4,100")
    ]
    assert asked == [
        "How much do you make before taxes? You can say it per year or per month. "
        "You can leave out alimony or child support.",
        "What best describes your work? Full time, part time, self-employed, retired, "
        "or not working with other income.",
        "About how much do you spend per month, housing included?",
        "Do you have any debt that is past due or in collections?",
    ]


async def test_not_working_asks_for_the_other_income(client) -> None:
    talk = await talk_as_american(client, GRACE)
    said = (await talk.say(START["en"], "not working"))["message"]
    assert "Do you have any other income" in said
    summary = (await talk.say("$900 a month", "$700", "no"))["message"]
    assert "Work: not working, with other income" in summary


async def test_no_income_at_all_is_the_only_one_without_points(client) -> None:
    talk = await talk_as_american(client, GRACE)
    summary = (await talk.say(START["en"], "zero", "other income", "$700", "no"))["message"]
    assert "Work: no income right now" in summary


async def test_a_mortgage_gets_the_explanation_and_the_question_again(client) -> None:
    talk = await talk_as_american(client, GRACE)
    said = await talk.say(START["en"], "$7,400 a month", "full time", "$4,100", "I have a mortgage")
    assert "Only count what is past due or in collections." in said["message"]
    assert said["message"].endswith("Do you have any debt that is past due or in collections?")


async def test_reais_are_asked_again_in_dollars(client) -> None:
    talk = await talk_as_american(client, GRACE)
    said = await talk.say(START["en"], "R$ 5000 a month")
    assert said["message"].startswith("Your account is in US dollars.")


@pytest.mark.parametrize(("before", "after"), [(700, 740), (740, 700)])
def test_the_change_of_score_names_no_children(american, before: int, after: int) -> None:
    with use_locale("en"):
        text = describe_score_change(before, after, GRACE.profile, US_CREDIT_POLICY)
    assert "ependent" not in text and "children" not in text


def test_a_factor_that_lost_almost_nothing_is_not_the_cause_of_a_drop(american) -> None:
    # US$ 5.000 e US$ 2.000 valem 499,75 dos 500 pontos da renda. O que derrubou o score foi a dívida.
    declared = FinancialProfile(Decimal(5000), "PART_TIME", Decimal(2000), None, tem_dividas=True)
    with use_locale("en"):
        text = describe_score_change(740, 700, declared, US_CREDIT_POLICY)
    assert text == "What counted against you the most: your debt past due or in collections."


def test_what_would_be_a_reason_against_is_not_praised_after_a_rise(american) -> None:
    # Quem deixou o meio período para trabalhar por conta própria lia que isso ajudou o score.
    declared = FinancialProfile(Decimal(6667), "SELF_EMPLOYED", Decimal(3000), None, tem_dividas=False)
    with use_locale("en"):
        text = describe_score_change(552, 600, declared, US_CREDIT_POLICY)
    assert "self-employment" not in text and text.startswith("What helped the most:")


async def test_the_preview_accepts_the_answers_without_dependents() -> None:
    client = await open_account(GRACE)
    preview = await DecisionService().preview_interview(client.cpf, GRACE.profile)
    assert preview.new_score == GRACE.client.score
