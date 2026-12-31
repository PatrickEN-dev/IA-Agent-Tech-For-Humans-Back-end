"""A entrevista pela conversa: o que fica no banco, e não só o que o texto diz."""

import asyncio
from datetime import timedelta
from decimal import Decimal

import pytest

from src.api.services import client_repository, decision_service, engine
from src.conversation.flow import Flow, Reply, Turn
from src.conversation.flows.interview_reading import question_about, statements
from src.conversation.session import Session, session_store
from src.policy.credit_policy import FinancialProfile
from src.utils import clock
from tests.chat_helpers import talk_as
from tests.conftest import ChatClient, customer_cpf
from tests.credit_helpers import answers, count_decisions, make_client, reload, travel_to

OPEN = {"pt-BR": "atualizar perfil", "en": "update my profile"}
YES = {"pt-BR": "sim", "en": "yes"}
# Uma frase que responde às cinco perguntas e para no resumo.
ALL = {
    "pt-BR": "atualizar perfil: ganho 8 mil, CLT, gasto 3 mil, sem filhos, sem dívidas",
    "en": "update my profile: I make 8,000 a month, I'm employed, spend 3,000, no kids, no debts",
}
# As cinco respostas, uma por pergunta.
STEPS = {
    "pt-BR": ("8 mil", "CLT", "3 mil", "nenhum", "não"),
    "en": ("8,000", "I'm an employee", "3,000", "none", "no"),
}
STATES = (
    "interview_income",
    "interview_employment",
    "interview_expenses",
    "interview_dependents",
    "interview_debts",
    "interview_confirm",
)
BOTH = pytest.mark.parametrize("locale", ["pt-BR", "en"])


class Talk:
    """Uma conversa já identificada, em um idioma."""

    def __init__(self, client: ChatClient, session_id: str, cpf: str, locale: str) -> None:
        self.client, self.id, self.cpf, self.locale = client, session_id, cpf, locale

    async def say(self, *messages: str) -> dict:
        for message in messages:
            payload = {"session_id": self.id, "message": message, "locale": self.locale}
            response = await self.client.post("/unified/chat", json=payload)
            assert response.status_code == 200
            data = response.json()
            assert "—" not in data["message"] and "{" not in data["message"]
        return data

    async def click(self, action_id: str, decision: str = "confirm") -> dict:
        payload = {"session_id": self.id, "decision": decision, "locale": self.locale}
        return (await self.client.post(f"/unified/actions/{action_id}", json=payload)).json()

    async def saved(self) -> list[FinancialProfile]:
        """As entrevistas gravadas, da mais nova para a mais velha."""
        return [event.profile for event in await client_repository.list_score_events(self.cpf)]

    @property
    def session(self) -> Session:
        session = session_store.get(self.client.current_session(self.id))
        assert session is not None
        return session


async def sign_in(client: ChatClient, locale: str = "pt-BR", score: int = 500, limit: str = "2000") -> Talk:
    """Por padrão, um cliente que a entrevista pode ajudar: score 500, limite 2.000, teto 5.000."""
    customer = await make_client(score=score, limit=limit)
    session_id = (await client.post("/unified/init", json={"locale": locale})).json()["session_id"]
    talk = Talk(client, session_id, customer.cpf, locale)
    assert (await talk.say(customer.cpf, "18/04/1988"))["authenticated"]
    return talk


async def untouched(talk: Talk, score: int = 500, limit: int = 2000) -> bool:
    customer = await client_repository.get_by_cpf(talk.cpf)
    same = (customer.score, customer.limite_atual) == (score, limit)
    return same and not await talk.saved() and await count_decisions(talk.cpf) == 0


# ------------------------------------------------------------------ do começo ao fim


@BOTH
async def test_five_answers_a_summary_and_two_separate_decisions(client, locale) -> None:
    talk = await sign_in(client, locale)
    data = await talk.say(OPEN[locale])
    for answer, state in zip(STEPS[locale], STATES, strict=False):
        assert data["state"] == state
        data = await talk.say(answer)
    assert data["state"] == "interview_confirm" and data["expects"] == "yes_no"
    assert data["proposed_action"]["type"] == "profile_update"
    assert await untouched(talk)

    done = await talk.say(YES[locale])
    assert done["decision"]["kind"] == "interview" and done["decision"]["outcome"] == "scored"
    assert await talk.saved() == [answers()]
    customer = await client_repository.get_by_cpf(talk.cpf)
    # 500 de base e 580 de entrevista: 0,6 x 500 + 0,4 x 579 = 532. O limite não se mexeu.
    assert customer.score == done["decision"]["score_after"] == 532
    assert customer.limite_atual == 2000
    offer = done["proposed_action"]
    assert (offer["type"], offer["current"], offer["proposed"], offer["expected_outcome"]) == (
        "limit_increase", 2000, 5000, "approved",
    )  # fmt: skip
    assert await count_decisions(talk.cpf) == 1

    raised = await talk.say(YES[locale])
    assert raised["decision"]["kind"] == "limit_increase"
    assert (await client_repository.get_by_cpf(talk.cpf)).limite_atual == 5000
    assert await count_decisions(talk.cpf) == 2


@BOTH
async def test_one_sentence_goes_straight_to_the_summary(client, locale) -> None:
    talk = await sign_in(client, locale)
    data = await talk.say(ALL[locale])
    assert data["state"] == "interview_confirm" and await untouched(talk)
    await talk.say(YES[locale])
    assert await talk.saved() == [answers()]


async def test_another_amount_answers_the_offered_increase(client) -> None:
    """ "Melhor 3 mil" fala do aumento oferecido, e não da entrevista que acabou."""
    talk = await sign_in(client)
    await talk.say(ALL["pt-BR"], "sim", "4 mil")
    await talk.say("sim")
    assert (await client_repository.get_by_cpf(talk.cpf)).limite_atual == 4000
    assert len(await talk.saved()) == 1


# ------------------------------------------------------------------ o resumo


@pytest.mark.parametrize(
    ("locale", "word"),
    [("pt-BR", w) for w in ("sim", "ok", "pode gravar", "confirmo", "tudo certo", "beleza",
                            "certinho", "uhum", "👍", "isso mesmo", "sim, pode", "pode salvar")]
    + [("en", w) for w in ("yes", "ok", "go ahead", "save it", "that's right", "looks good", "yes, save it", "y")],
)  # fmt: skip
async def test_a_short_yes_saves(client, locale, word) -> None:
    talk = await sign_in(client, locale)
    data = await talk.say(ALL[locale], word)
    assert data["decision"]["kind"] == "interview", data["message"]
    assert await talk.saved() == [answers()]


@pytest.mark.parametrize(
    ("locale", "word"),
    [("pt-BR", w) for w in ("isso está errado", "não", "tá errado", "não está certo", "certo?",
                            "sei lá", "sim, mas só amanhã", "quero corrigir", "ok, obrigado",
                            "pode ser?", "errei", "não quero aumento")]
    + [("en", w) for w in ("that's wrong", "that's not right", "there's a mistake",
                           "no, there's a mistake", "let's fix it", "it's", "is that right?", "no",
                           "nope", "yes, but only next month")],
)  # fmt: skip
async def test_anything_else_never_saves(client, locale, word) -> None:
    talk = await sign_in(client, locale)
    data = await talk.say(ALL[locale], word)
    assert data["state"] == "interview_confirm", data["message"]
    assert await untouched(talk)
    # Nada se perdeu: dizer o valor certo traz o resumo de volta com ele.
    fix = {"pt-BR": "a renda é 7 mil", "en": "my income is 7k"}[locale]
    data = await talk.say(fix)
    assert data["proposed_action"]["type"] == "profile_update"
    await talk.say(YES[locale])
    assert await talk.saved() == [answers(renda="7000")]


@pytest.mark.parametrize(
    ("locale", "correction"),
    [("pt-BR", "a renda é 7 mil"), ("pt-BR", "sim, mas a renda é 7 mil"),
     ("pt-BR", "não, a renda é 7 mil"), ("pt-BR", "na verdade ganho 7 mil"),
     ("pt-BR", "está tudo certo, menos a renda, 7 mil"), ("pt-BR", "a renda, 7 mil"),
     ("en", "yes, but my income is 7k"), ("en", "my income's 7000 actually"),
     ("en", "no, I make 7,000")],
)  # fmt: skip
async def test_a_correction_changes_one_field_and_asks_again(client, locale, correction) -> None:
    talk = await sign_in(client, locale)
    old = (await talk.say(ALL[locale]))["proposed_action"]["id"]
    data = await talk.say(correction)
    assert data["state"] == "interview_confirm" and await untouched(talk)
    # O cartão antigo mostrava a renda errada: clicar nele não grava nada.
    assert data["proposed_action"]["id"] != old
    stale = await talk.click(old)
    assert stale["decision"] is None and await untouched(talk)
    await talk.say(YES[locale])
    assert await talk.saved() == [answers(renda="7000")]


@pytest.mark.parametrize(
    ("locale", "ask", "value"),
    [("pt-BR", "quero corrigir a renda", "7 mil"), ("pt-BR", "pode mudar a renda?", "7 mil"),
     ("pt-BR", "a renda está errada", "7 mil"), ("en", "my income's wrong", "7k"),
     ("en", "can you change my income?", "7k"), ("en", "fix my salary", "7k")],
)  # fmt: skip
async def test_naming_the_wrong_field_asks_only_for_it(client, locale, ask, value) -> None:
    talk = await sign_in(client, locale)
    data = await talk.say(ALL[locale], ask)
    assert data["state"] == "interview_income" and data["proposed_action"] is None
    data = await talk.say(value)
    assert data["state"] == "interview_confirm" and await untouched(talk)
    await talk.say(YES[locale])
    assert await talk.saved() == [answers(renda="7000")]


async def test_no_then_the_field_then_no_again(client) -> None:
    talk = await sign_in(client)
    data = await talk.say(ALL["pt-BR"], "não")
    assert data["expects"] == "free_text" and data["proposed_action"] is None
    # "Sim" aqui não responde a "o que está errado?": mostra o resumo, sem gravar.
    data = await talk.say("sim")
    assert data["proposed_action"]["type"] == "profile_update" and await untouched(talk)
    data = await talk.say("não", "as despesas e a renda")
    assert data["state"] == "interview_income"
    data = await talk.say("9 mil", "4 mil")
    assert data["state"] == "interview_confirm"
    # Recusar o resumo e não ter o que corrigir é desistir.
    data = await talk.say("não", "não")
    assert data["state"] == "authenticated" and await untouched(talk)


async def test_the_buttons_of_the_card(client) -> None:
    talk = await sign_in(client)
    card = (await talk.say(ALL["pt-BR"]))["proposed_action"]
    data = await talk.click(card["id"], "reject")
    assert data["state"] == "interview_confirm" and data["proposed_action"] is None
    card = (await talk.say("gasto 4 mil"))["proposed_action"]
    data = await talk.click(card["id"])
    assert data["state"] == "authenticated"
    assert data["proposed_action"]["type"] == "limit_increase"
    assert await talk.saved() == [answers(despesas="4000")]


@BOTH
async def test_an_old_summary_is_shown_again_before_saving(client, locale, monkeypatch) -> None:
    talk = await sign_in(client, locale)
    old = (await talk.say(ALL[locale]))["proposed_action"]["id"]
    travel_to(monkeypatch, clock.now_utc() + timedelta(minutes=11))
    data = await talk.say(YES[locale])
    assert data["proposed_action"]["id"] != old and await untouched(talk)
    await talk.say(YES[locale])
    assert await talk.saved() == [answers()]


async def test_three_yes_at_once_do_not_accept_the_increase(client) -> None:
    """O segundo "sim" saiu antes de o cliente ver a proposta de aumento: ele não a confirma."""
    talk = await sign_in(client)
    await talk.say(ALL["pt-BR"])
    await asyncio.gather(*(talk.say("sim") for _ in range(3)))
    assert len(await talk.saved()) == 1
    assert (await client_repository.get_by_cpf(talk.cpf)).limite_atual == 2000
    assert talk.session.action is not None and talk.session.action.type == "limit_increase"


@pytest.mark.parametrize(
    ("locale", "word"),
    [("pt-BR", "não quero gravar"), ("pt-BR", "não salva"), ("en", "don't save it"),
     ("en", "I don't want to save this")],
)  # fmt: skip
async def test_refusing_to_save_leaves_the_interview(client, locale, word) -> None:
    talk = await sign_in(client, locale)
    data = await talk.say(ALL[locale], word)
    assert data["state"] == "authenticated" and data["proposed_action"] is None
    assert await untouched(talk)


@pytest.mark.parametrize(
    ("locale", "word"),
    [("en", "that's all, thanks"), ("en", "no, that's ok"), ("en", "what's the weather like?"),
     ("pt-BR", "ok"), ("pt-BR", "pode ser?"), ("pt-BR", "isso está errado")],
)  # fmt: skip
async def test_only_an_explicit_yes_accepts_the_increase_that_follows(client, locale, word) -> None:
    talk = await sign_in(client, locale)
    data = await talk.say(ALL[locale], YES[locale])
    assert data["proposed_action"]["type"] == "limit_increase"
    await talk.say(word)
    assert (await client_repository.get_by_cpf(talk.cpf)).limite_atual == 2000


async def test_a_new_interview_does_not_leave_the_increase_waiting_for_a_yes(client) -> None:
    talk = await sign_in(client)
    await talk.say(ALL["pt-BR"], "sim")
    data = await talk.say("quero mudar minha renda")
    assert data["state"] == "interview_income"
    await talk.say("sim")
    assert (await client_repository.get_by_cpf(talk.cpf)).limite_atual == 2000


# ------------------------------------------------------------------ o que cada resposta grava


@pytest.mark.parametrize(
    ("locale", "said", "expected"),
    [
        # Um valor com rótulo vai para o campo dele, qualquer que seja a pergunta.
        ("pt-BR", ("5 mil", "na verdade ganho 7 mil", "CLT", "3 mil", "0", "não"), answers("7000")),
        ("pt-BR", ("5 mil", "CLT", "na verdade ganho 7 mil", "3 mil", "0", "não"), answers("7000")),
        ("pt-BR", ("5 mil", "CLT", "3 mil", "na verdade ganho 7 mil", "0", "não"), answers("7000")),
        ("en", ("5k", "CLT", "3k", "actually I make 7k", "0", "no"), answers("7000")),
        ("pt-BR", ("5 mil", "na verdade 7 mil", "CLT", "3 mil", "0", "não"), answers("7000")),
        ("en", ("5k", "actually 7k", "employed", "3k", "0", "no"), answers("7000")),
        ("pt-BR", ("gasto 3 mil e ganho 8 mil", "CLT", "0", "não"), answers()),
        ("pt-BR", ("8 mil", "CLT", "3 mil", "0", "sim, mas a renda é 7 mil"), answers("7000", dividas=True)),
        # Filhos e dívidas
        ("pt-BR", ("8 mil", "CLT", "3 mil", "tenho 2 filhos e não tenho dívidas"), answers(dependentes=2)),
        ("pt-BR", ("8 mil", "CLT", "3 mil", "dois, sem dívidas"), answers(dependentes=2)),
        ("pt-BR", ("8 mil", "CLT", "3 mil", "tenho uma filha de 12 anos", "não"), answers(dependentes=1)),
        ("pt-BR", ("8 mil", "CLT", "3 mil", "minha esposa e dois filhos", "não"), answers(dependentes=3)),
        ("en", ("8k", "CLT", "3k", "my wife and two kids", "no"), answers(dependentes=3)),
        ("en", ("8k", "CLT", "3k", "two kids, 5 and 7", "no"), answers(dependentes=2)),
        ("en", ("8k", "CLT", "3k", "I'm 34 and have 2 kids", "no"), answers(dependentes=2)),
        ("en", ("8k", "CLT", "3k", "just me", "nope"), answers()),
        ("pt-BR", ("8 mil", "CLT", "3 mil", "só eu mesmo", "sim, não paguei o cartão"), answers(dividas=True)),
        ("pt-BR", ("8 mil", "CLT", "3 mil", "moro sozinho", "devo sim, ainda não quitei o empréstimo"), answers(dividas=True)),
        ("pt-BR", ("8 mil", "CLT", "3 mil", "0", "tenho sim, nada grave"), answers(dividas=True)),
        ("pt-BR", ("8 mil", "CLT", "3 mil", "0", "tenho não"), answers()),
        ("pt-BR", ("8 mil", "CLT", "3 mil", "0", "cartão de crédito atrasado"), answers(dividas=True)),
        ("en", ("8k", "CLT", "3k", "0", "I have no debts"), answers()),
        ("en", ("8k", "CLT", "3k", "0", "I have a car loan"), answers(dividas=True)),
        ("en", ("8k", "CLT", "3k", "0", "a loan"), answers(dividas=True)),
        # Vínculos que não tinham opção
        ("pt-BR", ("8 mil", "sou aposentada", "3 mil", "0", "não"), answers(emprego="APOSENTADO")),
        ("pt-BR", ("8 mil", "aposentadoria do inss", "3 mil", "0", "não"), answers(emprego="APOSENTADO")),
        ("pt-BR", ("8 mil", "motorista de uber", "3 mil", "0", "não"), answers(emprego="AUTONOMO")),
        ("pt-BR", ("8 mil", "trabalho por conta", "3 mil", "0", "não"), answers(emprego="AUTONOMO")),
        ("en", ("8k", "self-employed", "3k", "0", "no"), answers(emprego="AUTONOMO")),
        ("en", ("8k", "civil servant", "3k", "0", "no"), answers(emprego="PUBLICO")),
        ("en", ("8k", "business owner", "3k", "0", "no"), answers(emprego="MEI")),
        # Sem renda é zero, e não uma resposta que falta
        ("pt-BR", ("nada", "do lar", "1 mil", "0", "não"), answers("0", "DESEMPREGADO", "1000")),
        ("pt-BR", ("tô desempregado", "1 mil", "0", "não"), answers("0", "DESEMPREGADO", "1000")),
        ("en", ("I'm unemployed", "1k", "0", "no"), answers("0", "DESEMPREGADO", "1000")),
        *(("en", ("8k", job, "3k", "0", "no"), answers(emprego=code)) for job, code in (
            ("employed", "CLT"), ("full-time", "CLT"), ("freelance", "AUTONOMO"),
            ("contractor", "AUTONOMO"), ("government employee", "PUBLICO"), ("jobless", "DESEMPREGADO"),
        )),
        ("pt-BR", ("não tenho renda", "do lar", "1 mil", "0", "não"), answers("0", "DESEMPREGADO", "1000")),
        ("pt-BR", ("ganho 8 mil, meu marido tá desempregado", "CLT", "3 mil", "0", "não"), answers()),
        # Soma dos itens, e o salário mínimo
        ("pt-BR", ("8 mil", "CLT", "aluguel 1200, mercado 800 e luz 200", "0", "não"), answers(despesas="2200")),
        ("en", ("8k", "CLT", "rent 1200, groceries 800 and utilities 200", "0", "no"), answers(despesas="2200")),
        ("pt-BR", ("2 salários mínimos", "CLT", "1 mil", "0", "não"), answers("3242", despesas="1000")),
        ("pt-BR", ("8 mil", "CLT", "1 salário", "0", "não"), answers(despesas="1621")),
        ("en", ("$96k per year", "yes", "CLT", "3k", "0", "no"), answers()),
        ("en", ("8k", "CLT", "3k", "0", "no", "my income's 9000 actually"), answers("9000")),
    ],
)  # fmt: skip
async def test_answers_reach_the_database_in_the_right_field(client, locale, said, expected) -> None:
    talk = await sign_in(client, locale)
    data = await talk.say(OPEN[locale], *said)
    assert data["state"] == "interview_confirm", data["message"]
    await talk.say(YES[locale])
    assert await talk.saved() == [expected]


@pytest.mark.parametrize(
    ("locale", "said"),
    [("pt-BR", "3 mil dólares"), ("en", "3000 dollars"), ("en", "5000€"), ("pt-BR", "R$ 300 por dia"),
     ("en", "1200 a week"), ("pt-BR", "entre 5 e 7 mil"), ("en", "5 or 6k"), ("pt-BR", "-5000"),
     ("pt-BR", "2 milhões"), ("en", "$2,000,000"), ("pt-BR", "não sei"), ("en", "it varies"),
     ("pt-BR", "meu marido ganha 5 mil"), ("en", "my husband makes 5k"),
     ("pt-BR", "quanto preciso ganhar para ter 10 mil?")],
)  # fmt: skip
async def test_income_that_cannot_be_used_is_asked_again(client, locale, said) -> None:
    talk = await sign_in(client, locale)
    data = await talk.say(OPEN[locale], said)
    assert data["state"] == "interview_income", data["message"]
    assert talk.session.flow_data("interview").get("renda_mensal") is None
    data = await talk.say(*STEPS[locale], YES[locale])
    assert await talk.saved() == [answers()]


@pytest.mark.parametrize(
    ("opening", "noted"),
    [("quero atualizar meu perfil: minha renda é a mesma, mas agora tenho 3 filhos",
      {"num_dependentes": 3}),
     ("quero atualizar meu perfil, minha renda mudou e gasto 3 mil por mês", {"despesas": 3000})],
)  # fmt: skip
async def test_a_mentioned_income_without_a_value_is_still_asked(client, opening, noted) -> None:
    talk = await sign_in(client)
    data = await talk.say(opening)
    assert data["state"] == "interview_income"
    kept = talk.session.flow_data("interview")
    assert kept.get("renda_mensal") is None and noted.items() <= kept.items()


@pytest.mark.parametrize(
    ("locale", "said", "shown"),
    [("pt-BR", "ganho 60 mil por ano", "R$ 5.000,00"), ("pt-BR", "60 mil por ano", "R$ 5.000,00"), ("en", "60k a year", "R$ 5,000.00"),
     ("en", "$60k per year", "R$ 5,000.00"), ("pt-BR", "ganho 5", "R$ 5.000,00"),
     ("pt-BR", "R$ 5,00", "R$ 5.000,00"), ("en", "I make 5", "R$ 5,000.00")],
)  # fmt: skip
async def test_yearly_or_tiny_income_waits_for_a_yes(client, locale, said, shown) -> None:
    talk = await sign_in(client, locale)
    data = await talk.say(OPEN[locale], said)
    assert data["state"] == "interview_income" and data["expects"] == "yes_no"
    assert shown in data["message"]
    assert talk.session.flow_data("interview").get("renda_mensal") is None
    assert (await talk.say(YES[locale]))["state"] == "interview_employment"
    await talk.say(*STEPS[locale][1:], YES[locale])
    assert await talk.saved() == [answers("5000")]


async def test_a_denied_guess_asks_again_and_then_believes_the_customer(client) -> None:
    talk = await sign_in(client)
    data = await talk.say("atualizar perfil", "80", "não")
    assert data["state"] == "interview_income" and data["expects"] == "amount"
    assert (await talk.say("80"))["state"] == "interview_employment"
    assert talk.session.flow_data("interview")["renda_mensal"] == 80


async def test_a_yearly_correction_does_not_keep_the_old_value(client) -> None:
    talk = await sign_in(client)
    data = await talk.say(ALL["pt-BR"], "na verdade ganho 60 mil por ano")
    assert data["state"] == "interview_income" and data["proposed_action"] is None
    # Mudou de ideia sem responder: a renda antiga não volta escondida.
    assert (await talk.say("sou MEI"))["state"] == "interview_income"
    assert (await talk.say("sim"))["state"] == "interview_confirm"
    await talk.say("sim")
    assert await talk.saved() == [answers("5000", "MEI")]


# ------------------------------------------------------------------ dúvidas no meio


@pytest.mark.parametrize(
    ("locale", "at", "question", "answered"),
    [
        ("pt-BR", 0, "bruta ou líquida?", "renda líquida"),
        ("en", 0, "gross or net?", "net income"),
        ("pt-BR", 0, "pra que vc precisa disso?", "40%"),
        ("en", 0, "why do you need this?", "40%"),
        ("pt-BR", 0, "quanto tempo demora a entrevista?", "faltam 5 perguntas"),
        ("pt-BR", 4, "falta muito?", "falta só 1 pergunta"),
        ("en", 4, "how long does this take?", "just 1 question"),
        ("pt-BR", 0, "isso vai baixar meu score?", "pode subir ou descer"),
        ("en", 2, "will this lower my score?", "can go up or down"),
        ("en", 2, "can my score go down?", "can go up or down"),
        ("pt-BR", 2, "isso aumenta meu limite?", "e não o limite"),
        ("en", 2, "does this raise my limit?", "not your limit"),
        ("pt-BR", 0, "preciso mandar comprovante?", "Não peço comprovante"),
        ("en", 0, "do I need to send proof?", "don't ask for proof"),
        ("pt-BR", 1, "o que é MEI?", "microempresa"),
        ("en", 1, "what's CLT?", "registered job"),
        ("pt-BR", 2, "inclui aluguel?", "moradia"),
        ("en", 2, "what counts as expenses?", "housing"),
        ("pt-BR", 3, "minha mãe conta?", "vive da sua renda"),
        ("en", 3, "what is a dependent?", "lives on your income"),
        ("pt-BR", 4, "financiamento conta?", "financiamento"),
        ("en", 4, "does a mortgage count?", "financing"),
        ("pt-BR", 4, "só o cartão de crédito", "Fatura paga em dia não conta"),
        ("en", 4, "my credit card", "Bills you pay on time don't count"),
        ("pt-BR", 0, "prefiro não dizer", "não é obrigado"),
        ("en", 0, "I'd rather not say", "don't have to answer"),
        ("pt-BR", 5, "isso vai baixar meu score?", "pode subir ou descer"),
        ("en", 5, "will this lower my score?", "can go up or down"),
    ],
)  # fmt: skip
async def test_a_question_is_answered_and_the_interview_goes_on(client, locale, at, question, answered) -> None:
    talk = await sign_in(client, locale)
    await talk.say(OPEN[locale], *STEPS[locale][:at])
    data = await talk.say(question)
    assert answered in data["message"], data["message"]
    assert data["state"] == STATES[at] and await untouched(talk)
    # Nenhuma resposta se perdeu, e a pergunta não virou resposta.
    await talk.say(*STEPS[locale][at:], YES[locale])
    assert await talk.saved() == [answers()]


async def test_a_value_and_a_question_in_the_same_message(client) -> None:
    talk = await sign_in(client)
    data = await talk.say("atualizar perfil", "Ganho 8 mil. Isso baixa meu score?")
    assert "pode subir ou descer" in data["message"] and data["state"] == "interview_employment"


@pytest.mark.parametrize(
    ("text", "intent"),
    [("qual o saldo da minha conta?", "credit_limit"), ("qual meu limite?", "credit_limit"),
     ("por que meu pedido precisa de análise?", "explain_decision"), ("que horas são?", None),
     ("what's my limit?", "credit_limit"), ("who won the game?", "off_topic")],
)  # fmt: skip
def test_questions_about_something_else_are_not_answered_here(text, intent) -> None:
    assert question_about(text, "renda_mensal", intent) is None


def test_a_question_declares_nothing() -> None:
    assert statements("o que é MEI?") == ""
    assert statements("ganho 8.000,00 por mês, quanto você libera?") == "ganho 8.000,00 por mês,"


# ------------------------------------------------------------------ sair e voltar


@pytest.mark.parametrize("at", range(6))
@pytest.mark.parametrize(
    ("locale", "word", "state"),
    [("pt-BR", "cancelar", "authenticated"), ("pt-BR", "menu", "authenticated"),
     ("pt-BR", "voltar ao menu", "authenticated"), ("pt-BR", "tchau", "goodbye"),
     ("en", "cancel", "authenticated"), ("en", "main menu", "authenticated"),
     ("en", "never mind", "authenticated"), ("en", "stop", "authenticated"),
     ("en", "quit", "authenticated"), ("en", "exit", "authenticated"), ("en", "bye", "goodbye"),
     ("en", "see you later", "goodbye")],
)  # fmt: skip
async def test_every_step_has_a_way_out(client, at, locale, word, state) -> None:
    talk = await sign_in(client, locale)
    data = await talk.say(OPEN[locale], *STEPS[locale][:at], word)
    assert data["state"] == state and data["proposed_action"] is None
    assert await untouched(talk)


@pytest.mark.parametrize("at", [1, 4, 5])
@pytest.mark.parametrize(
    ("locale", "aside"),
    [("pt-BR", "quero ver meu limite"), ("pt-BR", "quero aumentar meu limite para 10 mil"),
     ("pt-BR", "cotação do dólar"), ("pt-BR", "cotação de 100 dólares"),
     ("en", "show me my limit"), ("en", "how much is 100 dollars in reais?")],
)  # fmt: skip
async def test_another_subject_pauses_the_interview(client, at, locale, aside) -> None:
    """Os botões do painel jogavam fora quatro respostas sem avisar."""
    talk = await sign_in(client, locale)
    data = await talk.say(OPEN[locale], *STEPS[locale][:at], aside)
    assert data["state"] == "authenticated" and data["pending_offer"] == {"intent": "interview"}
    data = await talk.say(YES[locale])
    assert data["state"] == STATES[at], data["message"]
    await talk.say(*STEPS[locale][at:], YES[locale])
    assert await talk.saved() == [answers()]


async def test_refusing_to_resume_also_takes_the_card_away(client) -> None:
    talk = await sign_in(client)
    data = await talk.say(ALL["pt-BR"], "cotação do dólar", "não")
    assert data["proposed_action"] is None and data["state"] == "authenticated"
    assert (await talk.say("sim"))["decision"] is None and await untouched(talk)


async def test_confirming_the_card_of_a_paused_interview_ends_the_pause(client) -> None:
    talk = await sign_in(client)
    card = (await talk.say(ALL["pt-BR"]))["proposed_action"]
    await talk.say("cotação do dólar")
    assert (await talk.click(card["id"]))["decision"]["kind"] == "interview"
    assert talk.session.paused is None and talk.session.data == {}


async def test_declining_the_card_of_a_paused_interview_forgets_it(client) -> None:
    talk = await sign_in(client)
    card = (await talk.say(ALL["pt-BR"]))["proposed_action"]
    await talk.say("cotação do dólar")
    data = await talk.click(card["id"], "reject")
    assert data["state"] == "authenticated" and data["proposed_action"] is None
    assert talk.session.paused is None and talk.session.data == {} and await untouched(talk)


class _Desk(Flow):
    """Faz o papel do atendimento humano, que mora em outro fluxo."""

    name = "support"
    intents = frozenset({"human_handoff"})

    async def start(self, turn: Turn) -> Reply:
        return Reply.done("human desk")

    async def handle(self, turn: Turn) -> Reply:
        raise NotImplementedError

    def prompt(self, session: Session) -> Reply:
        raise NotImplementedError


@pytest.mark.parametrize("at", [1, 3, 5])
@pytest.mark.parametrize(("locale", "ask"), [("pt-BR", "falar com atendente"), ("en", "talk to a human")])
async def test_a_person_can_be_called_at_any_step(client, monkeypatch, at, locale, ask) -> None:
    monkeypatch.setitem(engine._dispatcher._by_intent, "human_handoff", _Desk())
    talk = await sign_in(client, locale)
    data = await talk.say(OPEN[locale], *STEPS[locale][:at], ask)
    assert data["message"].startswith("human desk")
    assert (await talk.say(YES[locale]))["state"] == STATES[at]


async def test_changing_the_language_keeps_the_answers(client) -> None:
    talk = await sign_in(client)
    data = await talk.say("atualizar perfil", "8 mil", "CLT", "speak English")
    assert data["locale"] == "en" and data["state"] == "interview_expenses"
    data = await talk.say("3,000", "none", "no")
    assert "Monthly income: R$ 8,000.00" in data["message"]
    data = await talk.say("fala português")
    assert "Renda mensal: R$ 8.000,00" in data["message"]
    await talk.say("sim")
    assert await talk.saved() == [answers()]


# ------------------------------------------------------------------ o resultado, dito como é


@pytest.mark.parametrize(
    ("locale", "said", "phrases"),
    [("pt-BR", "atualizar perfil: ganho 3 mil, desempregado, gasto 2900, 3 filhos, com dívidas",
      ("Seu score passou de 580 para 348", "Seu limite segue em R$ 3.000,00")),
     ("en", "update my profile: I make 3k, unemployed, spend 2900, 3 kids, I have debts",
      ("Your score went from 580 to 348", "Your limit stays at R$ 3,000.00"))],
)  # fmt: skip
async def test_a_worse_score_is_said_and_offers_nothing(client, locale, said, phrases) -> None:
    talk = await sign_in(client, locale, score=580, limit="3000")
    data = await talk.say(said, YES[locale])
    assert all(phrase in data["message"] for phrase in phrases), data["message"]
    assert data["proposed_action"] is None and data["pending_offer"] is None
    customer = await client_repository.get_by_cpf(talk.cpf)
    assert customer.score == 348 and customer.limite_atual == 3000


async def test_who_declares_debts_is_not_invited_to_borrow_more(client) -> None:
    talk = await sign_in(client, score=720, limit="1000")
    data = await talk.say("atualizar perfil: ganho 8 mil, CLT, gasto 1 mil, sem filhos, com dívidas", "sim")
    assert data["decision"]["ceiling"] > 1000 and data["proposed_action"] is None

    # O convite voltava logo depois, na consulta do limite e no fim de uma recusa.
    for later in ("qual é o meu limite?", "quero 500 mil de limite", "por que foi negado?"):
        data = await talk.say(later)
        offer = data["pending_offer"] or {}
        assert offer.get("intent") != "request_increase", data["message"]
        assert "Quer pedir um aumento" not in data["message"]
    # Quem pede assim mesmo é atendido como qualquer um.
    assert (await talk.say("aumenta para 1500"))["proposed_action"]["proposed"] == 1500


@pytest.mark.parametrize(
    ("locale", "said", "warning"),
    [("pt-BR", "atualizar perfil: ganho 900 mil, clt, gasto 1 real, 0 filhos, sem dividas", "pessoa do time de crédito"),
     ("en", "update my profile: I make 900k, employed, spend 1 real, no kids, no debts", "person on the credit team")],
)  # fmt: skip
async def test_an_implausible_profile_goes_to_a_person(client, locale, said, warning) -> None:
    """Maria, 315: a mesma frase repetida levava o limite de 500 a 25.000."""
    talk = await sign_in(client, locale, score=315, limit="1000")
    data = await talk.say(said, YES[locale])
    assert data["proposed_action"]["expected_outcome"] == "pending_review"
    assert warning in data["message"]
    data = await talk.say(YES[locale])
    assert data["decision"]["outcome"] == "pending_review"
    customer = await client_repository.get_by_cpf(talk.cpf)
    assert customer.score == 549 and customer.limite_atual == 1000


@BOTH
async def test_repeating_the_interview_changes_nothing_and_says_when_it_will(client, locale) -> None:
    talk = await sign_in(client, locale, score=315, limit="500")
    refuse = {"pt-BR": "não", "en": "no"}[locale]
    await talk.say(ALL[locale], YES[locale], refuse)
    first = await client_repository.get_by_cpf(talk.cpf)
    for _ in range(3):
        opening = await talk.say(ALL[locale])
        # Dito antes das perguntas, e não depois de cinco respostas.
        assert {"pt-BR": "o score não muda", "en": "won't change"}[locale] in opening["message"]
        data = await talk.say(YES[locale])
        assert data["decision"]["outcome"] == "recorded_only" and data["proposed_action"] is None
        assert {"pt-BR": "a cada 30 dias", "en": "every 30 days"}[locale] in data["message"]
        # Uma conta de cadastro não tem o botão de recomeçar a demonstração.
        assert "demo" not in opening["message"] and "demo" not in data["message"]
    after = await client_repository.get_by_cpf(talk.cpf)
    assert (after.score, after.limite_atual) == (first.score, 500)


@pytest.mark.parametrize(("locale", "button"), [("pt-BR", "Reiniciar a demonstração"), ("en", "Reset the demo")])
async def test_a_demo_customer_is_told_how_to_start_over(client, locale, button) -> None:
    persona = (await client.get("/demo/personas")).json()["personas"][0]
    login = {"persona_id": persona["id"], "locale": locale}
    data = (await client.post("/unified/demo-login", json=login)).json()
    talk = Talk(client, data["session_id"], customer_cpf(client, data["session_id"]), locale)
    refuse = {"pt-BR": "não", "en": "no"}[locale]
    await talk.say(ALL[locale], YES[locale], refuse)
    assert button in (await talk.say(ALL[locale]))["message"]
    assert button in (await talk.say(YES[locale]))["message"]

    await client.post("/unified/demo-reset", json={"session_id": talk.id, "locale": locale})
    data = await talk.say(ALL[locale], YES[locale])
    assert data["decision"]["outcome"] == "scored"


@pytest.mark.parametrize(
    ("locale", "score", "limit", "warned"),
    [("pt-BR", 920, "50000", "R$ 50.000,00"), ("en", 920, "50000", "R$ 50,000.00"),
     ("pt-BR", 720, "8000", "R$ 15.000,00"), ("pt-BR", 500, "2000", None)],
)  # fmt: skip
async def test_who_has_nothing_to_gain_is_warned_first(client, locale, score, limit, warned) -> None:
    talk = await sign_in(client, locale, score=score, limit=limit)
    message = (await talk.say(OPEN[locale]))["message"]
    if warned is None:
        assert "além de" not in message and "pode subir ou descer" in message
    else:
        assert warned in message


@pytest.mark.parametrize(("locale", "ask"), [("pt-BR", "quero ver meu limite"), ("en", "show me my limit")])
async def test_the_top_client_is_not_offered_an_interview_that_cannot_help(client, locale, ask) -> None:
    """Patricia, 920 e no teto: a oferta só podia baixar o score dela."""
    talk = await sign_in(client, locale, score=920, limit="50000")
    data = await talk.say(ask)
    assert (data["pending_offer"] or {}).get("intent") != "interview"
    await talk.say(YES[locale])
    assert not talk.session.state.value.startswith("interview") and await untouched(talk, 920, 50000)


async def test_an_offered_interview_starts_with_the_answer_itself(client) -> None:
    """No teto, o "sim" abre a entrevista, e "ganho 8 mil" também."""
    talk = await sign_in(client, score=500, limit="5000")
    assert (await talk.say("meu limite"))["pending_offer"] == {"intent": "interview"}
    assert (await talk.say("ganho 8 mil"))["state"] == "interview_employment"


async def test_a_replayed_confirmation_does_not_open_another_proposal(client) -> None:
    talk = await sign_in(client)
    card = (await talk.say(ALL["pt-BR"]))["proposed_action"]
    await talk.click(card["id"])
    await talk.say("não")
    talk.session.answers.clear()
    again = await talk.click(card["id"])
    assert again["decision"]["kind"] == "interview" and again["proposed_action"] is None
    assert len(await talk.saved()) == 1


async def test_only_one_request_waits_for_a_person(client) -> None:
    talk = await sign_in(client, score=700, limit="15000")
    await decision_service.apply_increase(talk.cpf, Decimal("20000"))
    data = await talk.say("atualizar perfil: ganho 90 mil, CLT, gasto 10 mil, sem filhos, sem dívidas", "sim")
    assert data["proposed_action"] is None
    assert (await reload(await client_repository.get_by_cpf(talk.cpf))).limite_atual == 15000


@pytest.mark.parametrize(
    ("question", "says"),
    [("demora?", "faltam 5 perguntas"), ("quanto tempo leva?", "faltam 5 perguntas"),
     ("isso vai me prejudicar?", "pode subir ou descer"), ("precisa de comprovante?", "Não peço comprovante"),
     ("how long does it take?", "5 short questions")],
)  # fmt: skip
async def test_a_doubt_before_accepting_keeps_the_offer(client: ChatClient, question, says) -> None:
    """ "Demora?" recebia "é só responder sim ou não", como se ninguém tivesse ouvido."""
    talk = await talk_as(client, score=315, limit="1000")
    offered = await talk.say("qual meu limite?")
    assert offered["pending_offer"] == {"intent": "interview"}
    data = await talk.say(question)
    assert says in data["message"] and data["pending_offer"] == {"intent": "interview"}
    assert (await talk.say("sim"))["state"] == "interview_income"
