"""Os dados do cliente pelo chat: ver, entender o uso e apagar, com o banco conferido no fim."""

from decimal import Decimal

import pytest

from src.config import get_settings
from src.db.models import ClientModel, LimitRequestModel, ScoreEventModel
from src.db.repositories import ClientRepository
from src.db.session import session_scope
from src.services.decision_service import DecisionService
from tests.conftest import TEST_CPF
from tests.credit_helpers import answers, make_client
from tests.login_helpers import Chat, accounts, rows_of

clients = ClientRepository()
decisions = DecisionService()
MARIA = f"{TEST_CPF} 15/05/1990"

SEE = [("pt-BR", "quais dados vocês têm sobre mim?"), ("en", "what data do you have about me?")]
ERASE = [
    ("pt-BR", "apagar meus dados", "sim"),
    ("en", "delete my data", "yes"),
    ("en", "can you delete my data?", "yes, please"),
]


async def signed_in(raw_client, locale: str = "pt-BR", credential: str = MARIA) -> Chat:
    chat = Chat(raw_client, locale)
    assert (await chat.say(credential))["authenticated"]
    return chat


@pytest.mark.parametrize(("locale", "message"), SEE)
async def test_the_customer_sees_what_is_kept(raw_client, locale: str, message: str) -> None:
    chat = await signed_in(raw_client, locale)
    own = chat.session.cpf
    assert own is not None
    await decisions.apply_increase(own, Decimal(9000))
    await decisions.apply_interview(own, answers())
    text = (await chat.say(message))["message"]
    client = await clients.get_by_cpf(own)
    assert client is not None
    assert "Maria Silva" in text and str(client.score) in text
    assert ("R$ 9.000,00" if locale == "pt-BR" else "R$ 9,000.00") in text
    # O CPF que ela digitou, mascarado. O da cópia é detalhe nosso.
    assert "123.***.***-09" in text
    assert own not in text and "15/05/1990" not in text and "1990" not in text
    history = "entrevistas de perfil: 1" if locale == "pt-BR" else "profile interviews: 1"
    assert f"1, {history}" in text


@pytest.mark.parametrize(("locale", "message", "yes"), ERASE)
async def test_erasing_removes_every_row_and_signs_out(raw_client, locale, message, yes) -> None:
    chat = await signed_in(raw_client, locale)
    own = chat.session.cpf
    assert own is not None
    await decisions.apply_increase(own, Decimal(9000))
    await decisions.apply_interview(own, answers())

    asked = await chat.say(message)
    assert asked["pending_offer"] == {"intent": "my_data"} and asked["expects"] == "yes_no"
    assert await clients.get_by_cpf(own) is not None

    done = await chat.say(yes)
    assert (done["state"], done["authenticated"]) == ("goodbye", False)
    assert await clients.get_by_cpf(own) is None
    assert await rows_of(LimitRequestModel, own) == await rows_of(ScoreEventModel, own) == 0
    assert "Maria" not in await chat.snapshot()
    # A persona e as cópias dos outros visitantes não têm nada com isso.
    assert await clients.get_by_cpf(TEST_CPF) is not None
    assert (await chat.say("oi"))["state"] == "collecting_cpf"


async def test_erasing_leaves_other_visitors_alone(raw_client) -> None:
    other = await signed_in(raw_client)
    chat = await signed_in(raw_client)
    await chat.say("apagar meus dados", "sim")
    assert [copy.cpf for copy in await accounts("sandbox")] == [other.session.cpf]


async def test_a_sign_up_account_can_be_erased(raw_client) -> None:
    customer = await make_client()
    chat = await signed_in(raw_client, credential=f"{customer.cpf} 18/04/1988")
    await chat.say("apagar meus dados", "sim")
    assert await clients.get_by_cpf(customer.cpf) is None


@pytest.mark.parametrize(
    "answer",
    ["não", "no", "ok", "beleza", "apagar meus dados", "delete my data", "sim, mas só as entrevistas",
     "yes?", "quais dados vocês têm sobre mim?", "meu limite"],
)  # fmt: skip
async def test_nothing_is_erased_without_a_clear_yes(raw_client, answer: str) -> None:
    chat = await signed_in(raw_client)
    data = await chat.say("apagar meus dados", answer)
    assert data["authenticated"]
    assert await clients.get_by_cpf(chat.session.cpf or "") is not None


async def test_a_yes_said_later_erases_nothing(raw_client) -> None:
    chat = await signed_in(raw_client)
    await chat.say("apagar meus dados", "não", "sim")
    assert await clients.get_by_cpf(chat.session.cpf or "") is not None


@pytest.mark.parametrize(
    "message",
    ["don't delete my data", "never delete my data", "não quero apagar meus dados",
     "is my data safe?", "vocês vendem meus dados?"],
)  # fmt: skip
async def test_a_question_or_a_refusal_does_not_offer_to_erase(raw_client, message: str) -> None:
    chat = await signed_in(raw_client)
    assert (await chat.say(message))["pending_offer"] is None


@pytest.mark.parametrize(
    ("message", "says"), [("vocês vendem meus dados?", "modelo de IA"), ("is my data safe?", "AI model")]
)
async def test_the_practice_is_explained_before_asking_for_the_cpf(raw_client, message, says) -> None:
    chat = Chat(raw_client)
    data = await chat.say(message)
    assert says in data["message"]
    assert (data["state"], data["expects"]) == ("collecting_cpf", "cpf")
    assert chat.session.pending_request is None
    # No meio do cadastro também, sem perder a etapa.
    data = await chat.say("criar conta", "Ana Lima", message)
    assert says in data["message"] and data["state"] == "signup_birthdate"


@pytest.mark.parametrize(("locale", "message", "yes"), ERASE)
async def test_a_request_before_the_login_waits_for_it(raw_client, locale, message, yes) -> None:
    chat = Chat(raw_client, locale)
    data = await chat.say(message)
    assert data["state"] == "collecting_cpf" and data["pending_offer"] is None
    data = await chat.say(MARIA)
    assert data["authenticated"] and data["pending_offer"] == {"intent": "my_data"}
    own = chat.session.cpf or ""
    await chat.say(yes)
    assert await clients.get_by_cpf(own) is None


async def test_the_request_and_the_cpf_in_one_sentence(raw_client) -> None:
    chat = Chat(raw_client)
    data = await chat.say(f"apagar meus dados, meu cpf é {TEST_CPF}")
    assert data["state"] == "collecting_birthdate"
    assert (await chat.say("15/05/1990"))["pending_offer"] == {"intent": "my_data"}


async def _otto() -> str:
    """Um cliente do seed que não é uma das quatro personas."""
    async with session_scope() as session:
        session.add(
            ClientModel(
                cpf="28261527506", nome="Otto Lins", data_nascimento="1989-03-11", score=500,
                base_score=500, limite_atual=Decimal(1000), origem="seed", is_demo_persona=False,
            )
        )  # fmt: skip
    return "28261527506"


async def test_erasing_the_copy_of_any_public_customer_keeps_the_original(raw_client) -> None:
    """A lista do seed é pública. Cada visitante trabalha em uma cópia, e é ela que ele apaga."""
    otto = await _otto()
    chat = await signed_in(raw_client, credential=f"{otto} 11/03/1989")
    own = chat.session.cpf or ""
    assert own != otto
    assert not (await chat.say("apagar meus dados", "sim"))["authenticated"]
    assert await clients.get_by_cpf(own) is None
    assert await clients.get_by_cpf(otto) is not None


async def test_fixed_data_cannot_be_erased_outside_the_demo(raw_client, monkeypatch) -> None:
    otto = await _otto()
    monkeypatch.setattr(get_settings(), "demo_mode", False)
    chat = await signed_in(raw_client, credential=f"{otto} 11/03/1989")
    data = await chat.say("apagar meus dados", "sim")
    assert data["authenticated"]
    assert await clients.get_by_cpf(otto) is not None
