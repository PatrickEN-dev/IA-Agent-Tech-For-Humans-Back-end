"""Consultar, aumentar e reduzir o limite: propor, confirmar e só então gravar."""

from decimal import Decimal

import pytest
from httpx import AsyncClient
from hypothesis import given
from hypothesis import strategies as st

from src.api.services import decision_service
from src.conversation.flows.credit import asks_for_something
from src.services.review_service import ReviewService
from src.utils.exceptions import LimitChanged
from tests.chat_helpers import talk_as
from tests.credit_helpers import answers, make_client

YES = {"pt": "sim", "en": "yes"}


def card(data: dict) -> tuple | None:
    action = data["proposed_action"]
    return action and (
        action["type"],
        action["current"],
        action["proposed"],
        action["expected_outcome"],
    )


# -------------------------------------------------------------- propor e confirmar


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("quero aumentar para 4500", "pt"),
        ("pode aumentar para 4500?", "pt"),
        ("dá pra aumentar para 4500?", "pt"),
        ("raise my limit to 4500", "en"),
        ("can you raise it to 4500?", "en"),
    ],
)
async def test_nothing_is_written_before_the_yes(client: AsyncClient, text, language) -> None:
    """Camila: 690 de score, limite 3.000. "Tenho 4 mil de limite?" já mudou o limite dela."""
    talk = await talk_as(client, score=690, limit="3000")
    data = await talk.say(text)
    assert card(data) == ("limit_increase", 3000.0, 4500.0, "approved")
    assert data["expects"] == "yes_no" and data["decision"] is None
    assert await talk.limit() == 3000 and await talk.decisions() == []

    done = await talk.say(YES[language])
    assert done["decision"]["outcome"] == "approved" and done["proposed_action"] is None
    assert await talk.limit() == 4500 and len(await talk.decisions()) == 1


async def test_the_button_does_the_same_as_the_typed_yes(client: AsyncClient) -> None:
    talk = await talk_as(client)
    action = (await talk.say("quero 12 mil de limite"))["proposed_action"]
    first = await talk.settle(action["id"])
    again = await talk.settle(action["id"])
    assert first["decision"]["protocol"] == again["decision"]["protocol"]
    assert await talk.limit() == 12000 and len(await talk.decisions()) == 1


@pytest.mark.parametrize(
    ("text", "kind", "proposed"),
    [
        ("quero aumentar meu limite para 12 mil", "limit_increase", 12000.0),
        ("quero passar meu limite de 8 mil para 12 mil", "limit_increase", 12000.0),
        ("aumenta meu limite em mais 2 mil", "limit_increase", 10000.0),
        ("quero mais 2 mil de limite", "limit_increase", 10000.0),
        ("aumentar meu limite em 20%", "limit_increase", 9600.0),
        ("dobrar meu limite", "limit_increase", 16000.0),
        ("quero aumentar meu limite para 10 mil porque tenho uma viagem", "limit_increase", 10000.0),
        ("ganho 9 mil, quero 12 mil de limite", "limit_increase", 12000.0),
        ("não quero 10 mil, quero 12 mil de limite", "limit_increase", 12000.0),
        ("raise my limit to $12,000", "limit_increase", 12000.0),
        ("raise my limit by 2000", "limit_increase", 10000.0),
        ("I want 2k more limit", "limit_increase", 10000.0),
        ("increase my limit by 20%", "limit_increase", 9600.0),
        ("I want to raise my limit to 10k because I have a trip", "limit_increase", 10000.0),
        ("quero diminuir meu limite para 3 mil", "limit_decrease", 3000.0),
        ("quero reduzir meu limite em 2 mil", "limit_decrease", 6000.0),
        ("reduzir meu limite em 20%", "limit_decrease", 6400.0),
        ("reduz meu limite pela metade", "limit_decrease", 4000.0),
        ("lower my limit to 3000", "limit_decrease", 3000.0),
        ("lower my limit by 2000", "limit_decrease", 6000.0),
        ("cut my limit in half", "limit_decrease", 4000.0),
    ],
)  # fmt: skip
async def test_every_way_of_saying_the_amount(client: AsyncClient, text, kind, proposed) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert card(data)[0] == kind and card(data)[2] == proposed, data["message"]
    assert await talk.limit() == 8000
    await talk.say("yes" if data["locale"] == "en" else "sim")
    after = await talk.limit()
    assert after == (8000 if proposed > 15000 else Decimal(str(proposed)))


@pytest.mark.parametrize(
    ("text", "shown", "choice"),
    [
        ("quero 10 mil ou 12 mil de limite", ("R$ 10.000,00", "R$ 12.000,00"), "12 mil"),
        ("I want a 10k or 12k limit", ("R$ 10,000.00", "R$ 12,000.00"), "12k"),
    ],
)
async def test_two_amounts_ask_which_one(client: AsyncClient, text, shown, choice) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert data["proposed_action"] is None and data["expects"] == "amount"
    assert all(amount in data["message"] for amount in shown)
    assert card(await talk.say(choice))[2] == 12000.0


@pytest.mark.parametrize(
    ("opening", "answer", "expected"),
    [
        ("quero aumentar meu limite", "10 mil dólares", "reais"),
        ("raise my limit", "10000 dollars", "reais"),
        ("quero aumentar meu limite", "5", "5 mil"),
        ("raise my limit", "5", "5 thousand"),
        ("quero reduzir meu limite", "9 mil", "R$ 8.000,00"),
        ("lower my limit", "9000", "R$ 8,000.00"),
    ],
)
async def test_an_amount_that_does_not_work_is_asked_again(
    client: AsyncClient, opening, answer, expected
) -> None:
    talk = await talk_as(client)
    asked = await talk.say(opening)
    data = await talk.say(answer)
    assert expected in data["message"] and data["proposed_action"] is None
    assert (data["state"], data["expects"]) == (asked["state"], "amount")


@pytest.mark.parametrize(
    ("question", "shown"),
    [
        ("ganho 11 mil por mês, quanto você libera?", "R$ 15.000,00"),
        ("qual o máximo que você aprova?", "R$ 15.000,00"),
        ("how much can I ask for?", "R$ 15,000.00"),
        ("what's the most you can give me?", "R$ 15,000.00"),
    ],
)
async def test_how_much_is_answered_and_not_executed(client: AsyncClient, question, shown) -> None:
    talk = await talk_as(client)
    for _ in range(2):  # no menu e, na segunda vez, já dentro do fluxo
        data = await talk.say(question)
        assert shown in data["message"] and data["proposed_action"] is None
        assert data["state"] == "credit_increase_flow"
    assert await talk.decisions() == []


@pytest.mark.parametrize("text", ["o máximo", "the maximum"])
async def test_the_maximum_is_the_best_that_would_be_approved(client: AsyncClient, text) -> None:
    talk = await talk_as(client)
    data = await talk.say(
        "raise my limit" if text.startswith("the") else "quero aumentar meu limite", text
    )
    assert card(data) == ("limit_increase", 8000.0, 15000.0, "approved")


@pytest.mark.parametrize("change", ["na verdade 9 mil", "não, 9 mil", "actually 9000", "no, 9000"])
async def test_another_amount_replaces_the_card(client: AsyncClient, change: str) -> None:
    talk = await talk_as(client)
    old = (await talk.say("quero aumentar meu limite para 12 mil"))["proposed_action"]
    new = await talk.say(change)
    assert card(new)[2] == 9000.0, new["message"]
    assert (await talk.settle(old["id"]))["decision"] is None
    assert await talk.limit() == 8000


async def test_asking_for_someone_else_changes_nothing(client: AsyncClient) -> None:
    talk = await talk_as(client)
    for message in (
        "aumenta o limite da minha mãe para 12 mil",
        "my wife wants to raise hers to 12000",
    ):
        assert (await talk.say(message))["proposed_action"] is None, message
    assert await talk.limit() == 8000 and await talk.decisions() == []


# ------------------------------------------------------------------ recusa e contraproposta


@pytest.mark.parametrize(
    ("ask", "offer", "yes"),
    [
        ("quero 5 mil de limite", "Quer pedir R$ 1.000,00? Esse eu aprovo na hora.", "sim"),
        ("I want a 5000 limit", "Want to ask for R$ 1,000.00? I can approve that right away.", "yes"),
    ],
)
async def test_a_certain_denial_is_explained_at_once(client: AsyncClient, ask, offer, yes) -> None:
    """Maria: 315 de score, limite 500 e teto 1.000. Sem cartão para confirmar uma recusa."""
    talk = await talk_as(client, score=315, limit="500")
    denied = await talk.say(ask)
    assert denied["proposed_action"] is None and denied["decision"]["outcome"] == "denied"
    assert denied["message"].endswith(offer) and denied["expects"] == "yes_no"
    assert denied["pending_offer"] == {"intent": "request_increase"}
    assert [item.outcome for item in await talk.decisions()] == ["denied"]

    # O "sim" abre exatamente o valor oferecido, e ele passa pela mesma confirmação.
    assert card(await talk.say(yes)) == ("limit_increase", 500.0, 1000.0, "approved")
    assert await talk.limit() == 500
    await talk.say(yes)
    assert await talk.limit() == 1000


@pytest.mark.parametrize(
    ("ask", "accept"),
    [
        ("quero 5 mil de limite", "então pode ser 1000"),
        ("quero 5 mil de limite", "e 1000?"),
        ("quero 5 mil de limite", "não, quero 1000 então"),
        ("I want a 5000 limit", "ok then 1000"),
        ("I want a 5000 limit", "what about 1000?"),
        ("I want a 5000 limit", "no, make it 1000 then"),
    ],
)
@pytest.mark.parametrize("asked_why", [False, True])
async def test_the_ceiling_can_be_accepted_by_its_amount(
    client: AsyncClient, ask, accept, asked_why
) -> None:
    """O 1000 abria a entrevista e virava renda. Depois do "por quê?" a oferta muda, e ainda vale."""
    talk = await talk_as(client, score=315, limit="500")
    await talk.say(ask)
    if asked_why:
        await talk.say("por quê?" if ask.startswith("quero") else "why?")
    data = await talk.say(accept)
    assert card(data) == ("limit_increase", 500.0, 1000.0, "approved"), data["message"]


async def test_a_denied_request_closes_the_card_it_replaced(client: AsyncClient) -> None:
    """O cartão de 12.000 continuava confirmável embaixo da recusa de 100.000."""
    talk = await talk_as(client)
    old = (await talk.say("quero 12 mil de limite"))["proposed_action"]
    denied = await talk.say("na verdade quero 100 mil de limite")
    assert denied["decision"]["outcome"] == "denied" and denied["proposed_action"] is None
    await talk.settle(old["id"])
    assert await talk.limit() == 8000


@pytest.mark.parametrize("ask", ["quero 5 mil de limite", "I want a 5000 limit"])
async def test_a_covered_amount_is_not_an_approval(client: AsyncClient, ask: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(ask)
    assert data["proposed_action"] is None and data["decision"]["outcome"] == "already_covered"
    [recorded] = await talk.decisions()
    assert (recorded.outcome, recorded.limit_after) == ("already_covered", 8000)


async def test_a_refusal_on_record_never_becomes_an_approval() -> None:
    """Entre a prévia e o registro o score pode subir. Sem "sim" do cliente, nada é aprovado."""
    customer = await make_client()
    with pytest.raises(LimitChanged):
        await decision_service.apply_increase(customer.cpf, Decimal(12000), confirmed=False)
    with pytest.raises(LimitChanged):
        await decision_service.apply_increase(customer.cpf, Decimal(20000), confirmed=False)
    assert await decision_service.list_decisions(customer.cpf) == []


# ------------------------------------------------------------------------ análise


@pytest.mark.parametrize(
    ("ask", "yes", "warned", "waiting"),
    [
        ("quero 20 mil de limite", "sim", "só muda se ela aprovar", "Você já tem um pedido"),
        (
            "I want a 20000 limit",
            "yes",
            "only changes if they approve",
            "You already have a request",
        ),
    ],
)
async def test_review_is_announced_confirmed_and_not_repeated(
    client: AsyncClient, ask, yes, warned, waiting
) -> None:
    talk = await talk_as(client)
    asked = await talk.say(ask)
    assert card(asked)[3] == "pending_review" and warned in asked["message"]
    assert await talk.decisions() == []

    sent = await talk.say(yes)
    protocol = sent["decision"]["protocol"]
    assert protocol in sent["message"] and await talk.limit() == 8000

    again = await talk.say(ask)
    assert waiting in again["message"] and protocol in again["message"]
    assert again["proposed_action"] is None and len(await talk.decisions()) == 1


# ------------------------------------------------------------------------ redução


@pytest.mark.parametrize(
    ("raise_it", "undo", "yes"),
    [
        ("quero 12 mil de limite", "cancela esse aumento", "sim"),
        ("quero 12 mil de limite", "volta meu limite pra 8000", "sim"),
        ("quero 12 mil de limite", "quero voltar ao limite anterior", "sim"),
        ("raise my limit to 12000", "undo the increase", "yes"),
        ("raise my limit to 12000", "go back to my old limit", "yes"),
    ],
)
async def test_an_increase_can_be_undone(client: AsyncClient, raise_it, undo, yes) -> None:
    talk = await talk_as(client)
    await talk.say(raise_it, yes)
    assert await talk.limit() == 12000
    assert card(await talk.say(undo)) == ("limit_decrease", 12000.0, 8000.0, "approved")
    assert await talk.limit() == 12000
    assert (await talk.say(yes))["decision"]["kind"] == "limit_decrease"
    assert await talk.limit() == 8000


async def test_undo_follows_what_happened_last(client: AsyncClient) -> None:
    talk = await talk_as(client)
    assert "desfazer" in (await talk.say("cancela esse aumento"))["message"]
    # Na tela: some a proposta. Na fila: pergunta antes de desistir do pedido.
    await talk.say("quero 12 mil de limite")
    dropped = await talk.say("cancela esse aumento")
    assert dropped["proposed_action"] is None and "não mudei nada" in dropped["message"]
    await talk.say("quero 20 mil de limite", "sim")
    asked = await talk.say("cancela esse aumento")
    assert asked["pending_offer"] == {"intent": "withdraw_request"}
    await talk.say("sim")
    assert await ReviewService().list_cases(talk.customer.cpf) == []


@pytest.mark.parametrize(
    ("change", "undo", "confirm", "back"),
    [
        ("quero 12 mil de limite", "quero desfazer", "sim", "limit_decrease"),
        ("quero baixar meu limite para 1000", "desfazer a redução", "sim", "limit_increase"),
        ("raise my limit to 12000", "undo that", "yes", "limit_decrease"),
        ("lower my limit to 1000", "can you undo it please", "yes", "limit_increase"),
    ],
)
async def test_undo_alone_is_about_the_change_just_made(
    client: AsyncClient, change: str, undo: str, confirm: str, back: str
) -> None:
    talk = await talk_as(client)
    data = await talk.say(change, confirm, undo)
    card = data["proposed_action"]
    assert (card["type"], card["proposed"]) == (back, 8000), data["message"]
    # Sem mudança nenhuma na conversa, a palavra não tem assunto.
    assert (await (await talk_as(client)).say(undo))["proposed_action"] is None


async def test_going_back_up_after_a_decrease_is_a_new_request(client: AsyncClient) -> None:
    talk = await talk_as(client)
    await talk.say("quero reduzir meu limite para 2 mil", "sim")
    data = await talk.say("quero voltar ao limite anterior")
    assert card(data) == ("limit_increase", 2000.0, 8000.0, "approved")


@pytest.mark.parametrize(
    ("ask", "warning"),
    [
        ("reduz meu limite para 2 mil", "será encerrado"),
        ("lower my limit to 2000", "will be closed"),
    ],
)
async def test_a_decrease_says_it_closes_the_open_request(
    client: AsyncClient, ask, warning
) -> None:
    talk = await talk_as(client)
    english = ask.startswith("lower")
    await talk.say(
        *(("I want a 20000 limit", "yes") if english else ("quero 20 mil de limite", "sim"))
    )
    assert warning in (await talk.say(ask))["message"]
    await talk.say("yes" if english else "sim")
    assert await talk.limit() == 2000
    assert await ReviewService().list_cases(talk.customer.cpf) == []


# ----------------------------------------------------------------------- consultar


@pytest.mark.parametrize(
    ("score", "limit", "intent", "state"),
    [
        (720, "8000", "request_increase", "credit_increase_flow"),
        (500, "5000", "interview", "interview_income"),
        (920, "50000", None, None),
        (315, "500", "request_increase", "credit_increase_flow"),
    ],
)
@pytest.mark.parametrize(
    ("ask", "yes"), [("quero ver meu limite", "sim"), ("what's my limit?", "yes")]
)
async def test_yes_opens_what_the_limit_answer_offered(
    client: AsyncClient, score, limit, intent, state, ask, yes
) -> None:
    talk = await talk_as(client, score=score, limit=limit)
    shown = await talk.say(ask)
    assert (shown["pending_offer"] or {}).get("intent") == intent
    if state:
        assert (await talk.say(yes))["state"] == state


@pytest.mark.parametrize(
    ("ask", "expected", "wrong"),
    [("meu limite", "acima do teto do seu score de hoje", "já está no teto"),
     ("my limit", "above the ceiling for your score today", "already at the ceiling")],
)  # fmt: skip
async def test_a_limit_above_the_ceiling_is_explained(
    client: AsyncClient, ask, expected, wrong
) -> None:
    talk = await talk_as(client, score=43, limit="50000")
    message = (await talk.say(ask))["message"]
    assert expected in message and wrong not in message


@pytest.mark.parametrize("ask", ["meu limite", "my limit"])
async def test_the_limit_answer_mentions_the_request_in_the_queue(client: AsyncClient, ask) -> None:
    talk = await talk_as(client)
    sent = await talk.say("quero 20 mil de limite", "sim")
    shown = await talk.say(ask)
    assert sent["decision"]["protocol"] in shown["message"] and shown["pending_offer"] is None


# --------------------------------------------------------------------- aviso no login


async def test_login_brings_one_insight_from_the_real_numbers(client: AsyncClient) -> None:
    talk = await talk_as(client)
    talk.session_id = None
    entered = await talk.sign_in()
    assert (
        entered["insight"]["code"] == "ROOM_TO_GROW" and "15.000" in entered["insight"]["message"]
    )
    assert (await talk.say("oi"))["insight"] is None


async def test_no_invitation_to_someone_in_debt(client: AsyncClient) -> None:
    talk = await talk_as(client, score=900)
    await decision_service.apply_interview(talk.customer.cpf, answers(dividas=True))
    talk.session_id = None
    assert (await talk.sign_in())["insight"]["code"] == "CLEAR_DEBTS_FIRST"


async def test_a_request_made_before_login_gets_only_its_answer(client: AsyncClient) -> None:
    """Quem entrou pedindo 12 mil não recebe, junto do cartão, um convite para pedir 15."""
    talk = await talk_as(client)
    talk.session_id = None
    await talk.say("quero aumentar meu limite para 12 mil")
    entered = await talk.sign_in()
    assert card(entered)[2] == 12000.0 and entered["insight"] is None
    assert await talk.limit() == 8000


# ------------------------------------------------------------------ o que conta como pedido

REQUESTS = [
    ("quero aumentar meu limite para 12 mil", 12000),
    ("quero passar meu limite de 8 mil para 12 mil", 12000),
    ("can you raise my limit to 10k?", 10000),
    ("pode aumentar meu limite para 10 mil?", 10000),
    ("quero limite de 10 mil, não de 12", 10000),
    ("é possível aumentar meu limite para 9 mil?", 9000),
    ("would it be possible to have a limit of 9k?", 9000),
    ("can't you raise my limit to 9k?", 9000),
    ("9 mil de limite por favor", 9000),
    ("limit 9000", 9000),
    ("I have 5k and want 8k", 8000),
    ("tenho 5 mil e quero 8 mil", 8000),
    ("12 mil não, 10 mil", 10000),
    ("então pode ser 1000", 1000),
    ("e 1000?", 1000),
    ("$10,000", 10000),
    ("vinte e cinco mil", 25000),
]


async def test_a_real_request_reaches_the_card_with_its_value(client: AsyncClient) -> None:
    talk = await talk_as(client, score=950, limit="500")
    for message, value in REQUESTS:
        # As duas perguntas deixam a conversa no mesmo lugar, cada uma no idioma da frase.
        await talk.say("quero aumentar meu limite")
        proposed = (await talk.say(message))["proposed_action"]
        assert proposed and proposed["proposed"] == value, message
        await talk.settle(proposed["id"], "reject")
    assert await talk.limit() == 500 and await talk.decisions() == []


@pytest.mark.parametrize(
    ("message", "says"),
    [
        ("900 dollars", "reais"),
        ("5000€", "reais"),
        ("5 mil pesos", "reais"),
        ("800 euros", "reais"),
        ("10 mil ou 12 mil", "Qual dos dois eu uso?"),
    ],
)
async def test_an_unusable_value_says_why(client: AsyncClient, message: str, says: str) -> None:
    talk = await talk_as(client)
    data = await talk.say("quero aumentar meu limite", message)
    assert says in data["message"] and data["proposed_action"] is None
    assert data["state"] == "credit_increase_flow"


@given(st.integers(min_value=100, max_value=900_000), st.sampled_from(["pt", "en"]))
def test_a_refusal_never_asks_for_anything(amount: int, language: str) -> None:
    refusal = {
        "pt": f"não quero aumentar meu limite para {amount}",
        "en": f"don't raise my limit to {amount:,}",
    }[language]
    assert not asks_for_something(refusal)


async def test_a_limit_that_changes_during_the_request_is_said_and_not_recorded(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recusa é gravada sem cartão. Se o limite mudou entre a conta e a gravação, nada é gravado."""
    talk = await talk_as(client)

    async def changed(*args: object, **options: object) -> None:
        raise LimitChanged()

    monkeypatch.setattr(decision_service, "apply_increase", changed)
    data = await talk.say("quero 60 mil de limite")
    assert "Seu limite mudou" in data["message"] and data["state"] == "authenticated"
    assert data["decision"] is None and await talk.decisions() == []


# ----------------------------------------------------------- o que clientes de verdade dizem


async def test_a_limit_a_person_granted_is_not_blamed_on_the_score(client: AsyncClient) -> None:
    """O score era 720 antes e depois. Dizer que ele "já foi maior" era mentira."""
    talk = await talk_as(client)
    protocol = (await talk.say("quero 20 mil de limite", "sim"))["decision"]["protocol"]
    await ReviewService().approve(talk.customer.cpf, protocol, "Renda compatível")
    text = (await talk.say("qual meu limite?"))["message"]
    assert "Score: 720" in text and "acima do teto do seu score de hoje" in text
    assert "score maior" not in text


@pytest.mark.parametrize("undo", ["quero voltar pro que era", "eu quero voltar ao que era antes"])
async def test_wanting_the_old_limit_back(client: AsyncClient, undo: str) -> None:
    talk = await talk_as(client)
    data = await talk.say("reduz meu limite para 5 mil", "sim", undo)
    assert card(data) == ("limit_increase", 5000, 8000, "approved")


@pytest.mark.parametrize(
    ("ask", "most"),
    [("quero aumentar meu limite", "o máximo que der na hora"),
     ("quero aumentar meu limite", "o máximo que você puder"),
     ("raise my limit", "the maximum you can approve right away")],
)  # fmt: skip
async def test_choosing_the_maximum_does_not_ask_again(client: AsyncClient, ask, most) -> None:
    """São as frases do atalho da tela. Em inglês ela repetia o teto e a pergunta, sem fim."""
    data = await (await talk_as(client)).say(ask, most)
    assert card(data) == ("limit_increase", 8000, 15000, "approved")


async def test_on_second_thought_refuses_the_card(client: AsyncClient) -> None:
    data = await (await talk_as(client)).say("quero 12 mil de limite", "pensando bem melhor não")
    assert card(data) is None and "não mudei nada" in data["message"]


async def test_quero_reduzir_does_not_take_the_offered_amount(client: AsyncClient) -> None:
    """A oferta aberta era um aumento para 15 mil, e "quero reduzir" tentava reduzir para 15 mil."""
    data = await (await talk_as(client)).say("quero 100 mil de limite", "quero reduzir")
    assert data["state"] == "credit_flow" and "15.000" not in data["message"]


async def test_someone_afraid_of_spending_can_lower_the_limit(client: AsyncClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("acho meu limite muito alto, tenho medo de gastar demais")
    assert data["state"] == "credit_flow"
    assert card(await talk.say("2 mil")) == ("limit_decrease", 8000, 2000, "approved")


async def test_an_amount_answers_past_an_offer_that_has_none(client: AsyncClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("quero fazer um pix")
    assert data["pending_offer"] == {"intent": "human_handoff"}
    data = await talk.say("quero 12 mil agora")
    assert "R$ 12.000,00" in data["message"] and data["pending_offer"] == {"intent": "request_increase"}


async def test_a_small_number_after_an_offer_is_checked(client: AsyncClient) -> None:
    data = await (await talk_as(client)).say("quero 100 mil de limite", "bota ai uns 12 conto")
    assert data["state"] == "credit_increase_flow" and "R$ 12,00" in data["message"]


async def test_why_with_the_card_open_repeats_the_reason(client: AsyncClient) -> None:
    data = await (await talk_as(client)).say("quero 20 mil de limite", "por que?")
    assert card(data) == ("limit_increase", 8000, 20000, "pending_review")
    assert "passa dos R$ 15.000,00 que aprovo sozinho" in data["message"]


@pytest.mark.parametrize(
    ("ask", "expected"),
    [("quanto de score eu preciso pra ter 20 mil?", "score de 800 (hoje é 720)"),
     ("quanto de score eu preciso pra ter 900 reais?", "R$ 900,00 já cabem no teto"),
     ("what score do I need to get a 20000 limit?", "score of 800 (it is 720 today)")],
)  # fmt: skip
async def test_the_score_for_an_amount(client: AsyncClient, ask: str, expected: str) -> None:
    """A resposta era sempre a do próximo teto, qualquer que fosse o valor perguntado."""
    assert expected in (await (await talk_as(client)).say(ask))["message"]
