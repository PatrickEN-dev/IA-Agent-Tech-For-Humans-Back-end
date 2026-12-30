"""O login pelo chat, do jeito que as pessoas escrevem, conferido no banco e na sessão."""

import asyncio
from decimal import Decimal

import pytest

from src.api.routes import llm_service
from src.db.repositories import ClientRepository
from src.i18n import t
from src.models.domain import Client
from src.services.auth_attempts import auth_attempt_tracker
from tests.conftest import SECOND_TEST_CPF, TEST_CPF
from tests.credit_helpers import make_client
from tests.llm_fakes import FakeProvider, fake_gateway
from tests.login_helpers import Chat, accounts

clients = ClientRepository()
MARIA = "123.456.789-09"
LANGUAGES = ["pt-BR", "en"]


@pytest.fixture
def chat(raw_client) -> Chat:
    return Chat(raw_client)


@pytest.fixture
def english(raw_client) -> Chat:
    return Chat(raw_client, "en")


async def kate(born: str, cpf: str = "52998224725") -> Client:
    """Uma cliente com CPF e nascimento escolhidos pelo teste."""
    return await clients.create(
        Client(
            cpf=cpf,
            nome="Kate Ames",
            data_nascimento=born,
            score=500,
            limite_atual=Decimal(1000),
            origem="signup",
        )
    )


async def signed_in_as(chat: Chat, persona_cpf: str) -> None:
    """Identificado, e escrevendo em uma cópia: a persona não pode ser tocada."""
    own = await clients.get_by_cpf(chat.session.cpf or "")
    assert own is not None
    assert (own.persona_cpf, own.origem) == (persona_cpf, "sandbox")
    assert own.cpf != persona_cpf


# ------------------------------------------------------------------ tudo em uma frase


@pytest.mark.parametrize(
    "message",
    [
        f"nasci em 15/05/1990 e meu cpf é {MARIA}",
        "12345678909 15/05/1990",
        "12345678909 15051990",
        f"oi! cpf {MARIA}, nascimento 15 de maio de 1990",
        f"my CPF is {MARIA} and I was born on May 15, 1990",
        "I was born 1990-05-15, cpf 123 456 789 09",
    ],
)
async def test_cpf_and_birth_date_in_one_sentence(chat: Chat, message: str) -> None:
    data = await chat.say(message)
    assert data["authenticated"] and data["token"] and data["user_name"] == "Maria"
    await signed_in_as(chat, TEST_CPF)


@pytest.mark.parametrize(
    ("messages", "intent"),
    [
        (("nasci em 15/05/1990 e meu cpf é 529.982.247-25",), None),
        (("I was born on 05/15/1990 and my cpf is 529.982.247-25",), None),
        (("52998224725 15/05/1990",), None),
        (("já tenho cadastro, cpf 52998224725", "15/05/1990"), None),
        ((MARIA, "meu cpf na verdade é 52998224725", "15/05/1990"), None),
        ((MARIA, "actually my cpf is 52998224725", "15 May 1990"), None),
        (("oi, meu cpf é 529.982.247-25 e quero aumentar meu limite", "15/05/1990"), "request_increase"),
    ],
)
async def test_the_sentences_that_used_to_fail(chat: Chat, messages, intent) -> None:
    customer = await kate("1990-05-15")
    data = await chat.say(*messages)
    assert data["authenticated"], data["message"]
    assert (chat.session.cpf, chat.session.intent) == (customer.cpf, intent)
    assert chat.session.auth_attempts == 0


async def test_the_amount_said_before_the_cpf_is_the_one_asked(chat: Chat) -> None:
    """ "12 mil" e o CPF na mesma frase: o valor chegava como parte do documento."""
    customer = await kate("1990-05-15", cpf="52685955631")
    data = await chat.say("quero 12 mil de limite, meu cpf é 526.859.556-31")
    assert data["state"] == "collecting_birthdate"
    data = await chat.say("15/05/1990")
    assert data["authenticated"] and "R$ 12.000,00" in data["message"]
    assert chat.session.cpf == customer.cpf


@pytest.mark.parametrize(
    "messages", [("15/05/1990", MARIA), ("I was born on 15 May 1990", f"my cpf is {MARIA}")]
)
async def test_the_birth_date_may_come_first(chat: Chat, messages: tuple[str, str]) -> None:
    first = await chat.say(messages[0])
    assert (first["state"], first["expects"]) == ("collecting_cpf", "cpf")
    assert (await chat.say(messages[1]))["authenticated"]


async def test_signing_in_by_typing_changes_the_session_id(raw_client) -> None:
    chat = Chat(raw_client)
    await chat.say(MARIA)
    before = chat.session_id
    await chat.say("15/05/1990")
    assert chat.session_id != before
    old = await raw_client.get("/unified/session", headers={"X-Session-Id": before})
    assert old.status_code == 404


# ------------------------------------------------------------------ o pedido que veio junto


@pytest.mark.parametrize(
    ("messages", "intent"),
    [
        ((f"oi, meu cpf é {MARIA} e quero aumentar meu limite", "15/05/1990"), "request_increase"),
        ((f"hi, my cpf is {MARIA} and I want to raise my limit", "May 15, 1990"), "request_increase"),
        ((f"quero ver meu limite, cpf {MARIA}, nasci em 15/05/1990",), "credit_limit"),
        (("what is my limit?", MARIA, "15 May 1990"), "credit_limit"),
        (("quero atualizar meu cadastro", f"{MARIA} 15/05/1990"), "interview"),
        # Falar que tem cadastro não é pedir a entrevista.
        (("já tenho cadastro, cpf 12345678909", "15/05/1990"), None),
        (("I already have an account, 12345678909", "15 May 1990"), None),
    ],
)
async def test_the_request_survives_the_login(chat: Chat, messages, intent) -> None:
    data = await chat.say(*messages)
    assert data["authenticated"]
    assert chat.session.intent == intent
    assert chat.session.pending_request is None


@pytest.mark.parametrize(
    ("message", "born", "amount"),
    [
        (f"quero 12 mil de limite, meu cpf é {MARIA}", "15/05/1990", "R$ 12.000,00"),
        (f"I want a limit of 12000, my cpf is {MARIA}", "May 15, 1990", "R$ 12,000.00"),
    ],
)
async def test_the_amount_is_not_part_of_the_cpf(chat: Chat, message, born, amount) -> None:
    asked = await chat.say(message)
    assert asked["state"] == "collecting_birthdate"
    kept = chat.session.pending_request
    assert kept is not None and not any(part in kept.text for part in ("123", "789"))
    assert amount in (await chat.say(born))["message"]


async def test_correcting_the_cpf_keeps_the_request(chat: Chat) -> None:
    await chat.say("quero ver meu limite", MARIA, "voltar", SECOND_TEST_CPF, "22/03/1985")
    assert chat.session.intent == "credit_limit"
    await signed_in_as(chat, SECOND_TEST_CPF)


async def test_giving_up_forgets_the_request(chat: Chat) -> None:
    data = await chat.say("quero ver meu limite", "cancelar", MARIA, "15/05/1990")
    assert data["authenticated"] and chat.session.intent is None


# ------------------------------------------------------------------ corrigir o CPF


@pytest.mark.parametrize(
    "message",
    [
        "errei o cpf", "voltar", "cancelar", "esse não é meu cpf", "meu cpf está errado",
        "wrong CPF", "I typed the wrong CPF", "go back", "that's not my cpf", "cancel",
    ],
)  # fmt: skip
async def test_a_wrong_cpf_can_be_corrected(chat: Chat, message: str) -> None:
    data = await chat.say(SECOND_TEST_CPF, message)
    assert (data["state"], data["expects"]) == ("collecting_cpf", "cpf")
    assert chat.session.auth_attempts == 0
    await chat.say(MARIA, "15/05/1990")
    await signed_in_as(chat, TEST_CPF)


@pytest.mark.parametrize(
    "message",
    ["meu cpf na verdade é 12345678909", "sorry, my cpf is 123.456.789-09", "12345678909, 15/05/1990"],
)
async def test_a_new_cpf_at_the_date_step_replaces_the_old_one(chat: Chat, message: str) -> None:
    data = await chat.say(SECOND_TEST_CPF, message)
    if not data["authenticated"]:
        assert data["state"] == "collecting_birthdate"
        await chat.say("15/05/1990")
    assert chat.session.auth_attempts == 0
    await signed_in_as(chat, TEST_CPF)


# ------------------------------------------------------------------ o que não gasta tentativa


@pytest.mark.parametrize(
    "written",
    [
        "1990-05-15", "15 05 1990", "15051990", "05/15/1990", "May 15, 1990", "15th of May, 1990",
        "15 de maio, 1990", "nasci em 15 05 1990",
    ],
)  # fmt: skip
async def test_every_usual_way_to_write_the_date_signs_in(chat: Chat, written: str) -> None:
    assert (await chat.say(MARIA, written))["authenticated"]


@pytest.mark.parametrize(
    "messages",
    [
        ["529982247250", "123", "meu cpf é 1234567", "cpf", "não sei"],
        ["529982247250", "123", "my cpf is 1234567", "I don't know", "what?"],
        [MARIA, "31/02/1990", "15/05/2090", "não sei", "01/01/1850", "15/51/990"],
        [MARIA, "31/02/1990", "15 May 2090", "not telling", "hello", "thank you"],
    ],
)
async def test_what_we_could_not_read_never_locks(chat: Chat, messages: list[str]) -> None:
    data = await chat.say(*messages)
    assert data["state"] in ("collecting_cpf", "collecting_birthdate")
    assert chat.session.auth_attempts == 0
    assert (await chat.say(f"{MARIA} 15/05/1990"))["authenticated"]


@pytest.mark.parametrize(
    ("locale", "text"), [("pt-BR", "Encontrei 12 dígitos"), ("en", "I found 12 digits")]
)
async def test_twelve_digits_are_not_a_cpf_with_one_to_spare(raw_client, locale, text) -> None:
    """ "123456789090" entrava como a Maria: o último dígito era jogado fora."""
    chat = Chat(raw_client, locale)
    data = await chat.say("123456789090")
    assert data["state"] == "collecting_cpf" and text in data["message"]


async def test_a_date_that_does_not_exist_is_told_apart(chat: Chat) -> None:
    assert "não existe" in (await chat.say(MARIA, "31/02/1990"))["message"]
    assert "15/05/2090" in (await chat.say("15/05/2090"))["message"]


# ------------------------------------------------------------------ bloqueio


@pytest.mark.parametrize("right", ["18/04/1988", "18 April 1988"])
async def test_a_locked_cpf_refuses_even_the_right_date(raw_client, right: str) -> None:
    """Cada conversa nova dava mais um palpite, e o certo entrava e zerava o bloqueio."""
    customer = await make_client()
    for guess in ("01/01/1980", "02/02/1981", "03/03/1982"):
        await Chat(raw_client).say(customer.cpf, guess)
    assert auth_attempt_tracker.is_locked(customer.cpf)

    fresh = Chat(raw_client)
    asked = await fresh.say(customer.cpf)
    assert asked["state"] == "collecting_cpf"
    assert not (await fresh.say(right))["authenticated"]
    assert not (await Chat(raw_client).say(f"{customer.cpf} {right}"))["authenticated"]
    assert auth_attempt_tracker.is_locked(customer.cpf)


async def test_a_lock_that_falls_between_the_two_questions_holds(raw_client) -> None:
    customer = await make_client()
    waiting = Chat(raw_client)
    await waiting.say(customer.cpf)
    for guess in ("01/01/1980", "02/02/1981", "03/03/1982"):
        await Chat(raw_client).say(customer.cpf, guess)
    data = await waiting.say("18/04/1988")
    assert not data["authenticated"] and data["state"] == "collecting_cpf"


async def test_the_api_and_the_chat_share_the_lock(raw_client) -> None:
    customer = await make_client()
    for _ in range(3):
        await raw_client.post(
            "/triage/authenticate", json={"cpf": customer.cpf, "birthdate": "1980-01-01"}
        )
    assert not (await Chat(raw_client).say(customer.cpf, "18/04/1988"))["authenticated"]


async def test_locking_a_public_persona_locks_it_only_for_who_did_it(raw_client) -> None:
    visitor = Chat(raw_client)
    data = await visitor.say(MARIA, "01/01/1980", "02/02/1981", "03/03/1982")
    assert data["state"] == "goodbye"
    assert not (await visitor.say(f"{MARIA} 15/05/1990"))["authenticated"]
    assert (await Chat(raw_client).say(MARIA, "15/05/1990"))["authenticated"]


async def test_thirty_guesses_at_once_do_not_get_in(raw_client) -> None:
    """A trava da conversa era lida antes do banco, e o palpite 15 de 30 entrava."""
    customer = await make_client()
    chat = Chat(raw_client)
    await chat.say(customer.cpf)
    guesses = [f"{day:02d}/04/1988" for day in range(1, 31)]
    url, session_id = "/unified/chat", chat.session_id
    replies = await asyncio.gather(
        *(raw_client.post(url, json={"session_id": session_id, "message": g}) for g in guesses)
    )
    assert not any(reply.json()["authenticated"] for reply in replies)
    assert chat.session.locked and chat.session.cpf is None


@pytest.mark.parametrize("locale", LANGUAGES)
async def test_the_lock_message_shows_a_way_out(raw_client, locale: str) -> None:
    chat = Chat(raw_client, locale)
    data = await chat.say("11144477735", "52998224725", "11144477735")
    assert data["state"] == "goodbye"
    assert t("auth.locked_now_demo", locale).strip() in data["message"]


# ------------------------------------------------------------------ dia e mês


async def test_a_swapped_date_is_read_back_and_costs_one_attempt(raw_client) -> None:
    """Aceitar as duas ordens daria dois palpites por tentativa."""
    customer = await kate("1990-05-06")
    chat = Chat(raw_client, "en")
    data = await chat.say(customer.cpf, "05/06/1990")
    assert not data["authenticated"]
    assert "5 June 1990" in data["message"] and "day/month/year" in data["message"]
    assert auth_attempt_tracker.remaining(customer.cpf) == 2
    assert (await chat.say("6 May 1990"))["authenticated"]


async def test_the_order_does_not_change_with_the_language(raw_client) -> None:
    customer = await kate("1990-06-05")
    for locale in LANGUAGES:
        assert (await Chat(raw_client, locale).say(customer.cpf, "05/06/1990"))["authenticated"]


# ------------------------------------------------------------------ quem já é e quem não é cliente


@pytest.mark.parametrize(
    "message",
    [
        "já tenho cadastro", "não quero criar conta, já sou cliente", "já sou cliente", "entrar",
        "quero atualizar meu cadastro", "I already have an account",
        "I don't want to create an account", "log in",
    ],
)  # fmt: skip
async def test_an_existing_customer_is_never_sent_to_sign_up(chat: Chat, message: str) -> None:
    data = await chat.say(message)
    assert (data["state"], data["expects"]) == ("collecting_cpf", "cpf")
    assert (await chat.say(f"{MARIA} 15/05/1990"))["authenticated"]
    assert await accounts("signup") == []


@pytest.mark.parametrize(
    "message",
    [
        "cadastro", "quero fazer cadastro", "fazer meu cadastro", "criar conta", "não tenho cpf",
        "nao tenho cpf", "não tenho conta", "não tenho",
        "I don't have a CPF", "I don't have an account", "sign up", "create account",
        "I'm new here", "I don't have one",
    ],
)  # fmt: skip
async def test_a_newcomer_reaches_the_sign_up(chat: Chat, message: str) -> None:
    data = await chat.say(message)
    assert (data["state"], data["expects"]) == ("signup_name", "name")


async def test_the_sign_up_is_not_offered_when_it_is_off(chat, test_settings, monkeypatch) -> None:
    monkeypatch.setattr(test_settings, "signup_enabled", False)
    data = await chat.say("criar conta")
    assert data["state"] == "collecting_cpf" and "não está disponível" in data["message"]
    assert "criar conta" not in (await chat.say("oi, tudo certo por aí?"))["message"]


async def test_outside_the_demo_the_chat_does_not_say_who_is_a_customer(
    raw_client, test_settings, monkeypatch
) -> None:
    monkeypatch.setattr(test_settings, "demo_mode", False)
    customer = await make_client()
    known, unknown = Chat(raw_client), Chat(raw_client)
    for message in ("01/01/1980", "02/02/1981", "03/03/1982"):
        answers = [
            await chat.say(cpf, message) if chat.session_id is None else await chat.say(message)
            for chat, cpf in ((known, customer.cpf), (unknown, "52998224725"))
        ]
        assert answers[0]["message"] == answers[1]["message"]
        assert answers[0]["state"] == answers[1]["state"]
    locked = [await Chat(raw_client).say(cpf) for cpf in (customer.cpf, "52998224725")]
    assert locked[0]["message"] == locked[1]["message"]


# ------------------------------------------------------------------ outros assuntos e privacidade


@pytest.mark.parametrize(
    ("message", "says"),
    [
        ("quero um empréstimo", "ainda não faço"),
        ("I need a loan", "can't do that here yet"),
        ("me conta uma piada", "só consigo ajudar com assuntos do banco"),
        ("tell me a joke", "only help with banking"),
    ],
)
async def test_what_the_bank_does_not_do_is_not_promised(chat: Chat, message, says) -> None:
    data = await chat.say(message)
    assert says in data["message"] and "CPF" in data["message"]
    assert chat.session.pending_request is None


@pytest.mark.parametrize("locale", LANGUAGES)
async def test_the_credential_never_reaches_the_screen_the_trace_or_the_model(
    raw_client, monkeypatch, locale
) -> None:
    provider = FakeProvider()
    monkeypatch.setattr(llm_service, "gateway", fake_gateway(provider))
    chat = Chat(raw_client, locale)
    data = await chat.say("oi", SECOND_TEST_CPF, "errei o cpf", "01/01/1980", f"{MARIA}", "15/05/1990")
    assert data["authenticated"]
    assert provider.prompts == []
    shown = await chat.snapshot() + str(data["trace"])
    for secret in (TEST_CPF, MARIA, SECOND_TEST_CPF, "15/05/1990", "1990-05-15", "15 May 1990"):
        assert secret not in shown


async def test_the_trace_shows_the_check_and_the_private_copy(english: Chat) -> None:
    refused = await english.say(MARIA, "1 January 1980")
    step = next(s for s in refused["trace"]["steps"] if s["label"] == "Identity")
    assert step["status"] == "rejected"
    accepted = await english.say("15 May 1990")
    step = next(s for s in accepted["trace"]["steps"] if s["label"] == "Identity")
    assert step["status"] == "ok" and "private copy" in step["detail"]
