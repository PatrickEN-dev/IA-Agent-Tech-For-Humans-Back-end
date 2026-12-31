"""Quem é o cliente em uma conversa americana, e o número de Social Security, que não fica em lugar nenhum.

Os números daqui são impossíveis: nenhum Social Security começa com 000 ou 666.
"""

import logging
import re
from dataclasses import replace
from datetime import date

import pytest

from src.api.routes import llm_service
from src.conversation import about
from src.conversation.session import Session, State
from src.country import use_country
from src.country.document import document_key, format_document, new_document
from src.db.repositories import ClientRepository
from src.i18n import t, use_locale
from src.llm.redaction import mask_identity, redact
from src.nlu.dates import extract_date
from src.nlu.rules import classify
from src.services.auth_attempts import auth_attempt_tracker
from src.services.auth_service import AuthService
from src.services.telemetry import telemetry
from src.utils.logging_config import mask_personal_data
from tests.conftest import TEST_CPF
from tests.llm_fakes import FakeProvider, fake_gateway
from tests.login_helpers import Chat
from tests.us_customers import DENISE, LUIS, open_account

clients = ClientRepository()
SSN = "000-12-3456"
DENISE_ID = "AG-3160-7427"
UNKNOWN_CPF = "529.982.247-25"
EXAMPLE = "AG-4827-1936"


@pytest.fixture(autouse=True)
async def _american_customers(_reset_test_data) -> None:
    await open_account(DENISE)
    await open_account(LUIS)


@pytest.fixture
def chat(raw_client) -> Chat:
    return Chat(raw_client, "en", "US")


def in_country(raw_client, country: str | None, locale: str = "en") -> Chat:
    return Chat(raw_client, locale, country)


def text(key: str, locale: str = "en", country: str = "US", **values: object) -> str:
    with use_locale(locale), use_country(country):
        return t(key, **values)


async def sign_in(chat: Chat) -> dict:
    return await chat.say("AG-5051-1773", "10/17/1986")


# ------------------------------------------------------------------ o Social Security


SIGNED_OUT_WITH_SSN = [
    "my ssn is 000-12-3456",
    "000-12-3456",
    "ssn: 000 - 12 - 3456",
    "my social is 000 12 3456, can you find me?",
    "000123456",
    "0 0 0 1 2 3 4 5 6",
    "meu social security é 000-12-3456",
    "John 000-12-3456 Smith, born 05/15/1990",
    "my itin is 900-12-3456",
    "000\u201112\u20113456",
    "０００-１２-３４５６",
]


@pytest.mark.parametrize("message", SIGNED_OUT_WITH_SSN)
async def test_a_social_security_number_is_refused_and_costs_no_try(chat, message) -> None:
    answer = await chat.say(message)
    assert answer["message"].startswith(text("error.ssn_not_accepted")), answer["message"]
    assert answer["message"].endswith(text("auth.ask_cpf"))
    assert chat.session.auth_attempts == 0
    assert chat.session.messages[0].content == text("session.number_removed")


@pytest.mark.parametrize("message", ["my ssn is 000-12-3456", "my ssn is 000 12 3456"])
async def test_the_number_reaches_no_history_trace_log_or_model(
    chat, monkeypatch, caplog, message
) -> None:
    provider = FakeProvider()
    monkeypatch.setattr(llm_service, "gateway", fake_gateway(provider))
    caplog.set_level(logging.DEBUG)
    await chat.say(message)
    await sign_in(chat)
    answer = await chat.say(message)
    await chat.say("tell me something about my account that I should know")
    seen = " ".join((
        str(answer), await chat.snapshot(), provider.sent, caplog.text, str(telemetry.snapshot()),
        str([vars(record) for record in caplog.records]),
    ))  # fmt: skip
    # Inteiro ou só o fim. Colado a outra coisa é o relógio, um endereço de memória ou um sorteio.
    assert not re.search(r"000\W*12\W*3456|(?<![\w.-])3456(?!\w)", seen)


@pytest.mark.parametrize(
    "steps",
    [
        ["create account"],
        ["create account", "John Smith"],
        ["create account", "John Smith", "04/18/1988"],
        ["AG-5051-1773", "10/17/1986", "update my financial profile"],
        ["AG-5051-1773", "10/17/1986", "update my financial profile", "4100"],
    ],
)
async def test_the_question_that_was_open_comes_back(chat, steps) -> None:
    before = await chat.say(*steps)
    after = await chat.say(f"sure, {SSN}")
    assert after["message"].startswith(text("error.ssn_not_accepted"))
    assert (after["state"], after["expects"]) == (before["state"], before["expects"])


async def test_an_offer_survives_the_refusal(chat) -> None:
    await sign_in(chat)
    offer = await chat.say("raise my limit to $2,500")
    refused = await chat.say(f"my ssn is {SSN}")
    assert refused["proposed_action"] == offer["proposed_action"]
    assert "$2,500.00" in (await chat.say("yes"))["message"]
    client = await clients.get_by_cpf(chat.session.cpf or "")
    assert client is not None and client.limite_atual == 2500


async def test_a_locked_conversation_stays_locked(chat) -> None:
    await chat.say(DENISE_ID, "01/01/1980", "02/02/1981", "03/03/1982")
    assert (await chat.say(f"my ssn is {SSN}"))["message"] == text("session.locked")


GROUPED = ["00012-3456", "000.123.456", "AG-0001-23456", "my number is 000.123.456"]


@pytest.mark.parametrize("message", GROUPED)
async def test_at_the_id_question_nine_digits_are_enough(raw_client, message) -> None:
    american = in_country(raw_client, "US")
    answer = await american.say(message)
    assert answer["message"].startswith(text("error.ssn_not_accepted"))
    assert american.session.auth_attempts == 0


@pytest.mark.parametrize("country", ["BR", None])
@pytest.mark.parametrize("message", GROUPED)
async def test_in_brazil_they_are_an_incomplete_cpf(raw_client, country, message) -> None:
    answer = await in_country(raw_client, country).say(message)
    expected = text("auth.cpf_incomplete.other", country="BR", count=9, expected=11)
    assert answer["message"] == expected


async def test_pieces_of_a_number_are_hidden_from_the_history(chat) -> None:
    await chat.say("000", "12", "3456")
    said = [m.content for m in chat.session.messages if m.role == "user"]
    assert said == ["•••"] * 3
    assert chat.session.auth_attempts == 0


@pytest.mark.parametrize(
    "message",
    ["my phone is (212) 555-0147", "I was born on 05/15/1990", "$1,250.00"],
)
async def test_other_numbers_are_not_taken_for_one(chat, message) -> None:
    assert text("error.ssn_not_accepted") not in (await chat.say(message))["message"]


# ------------------------------------------------------------------ entrar


@pytest.mark.parametrize(
    ("locale", "typed", "born"),
    [
        ("en", DENISE_ID, "06/23/1991"),
        ("en", "ag 3160 7427", "June 23, 1991"),
        ("en", "31607427", "06/23/1991"),
        ("en", "my id is 3160 7427", "6/23/1991"),
        ("en", "AG.3160.7427", "06.23.1991"),
        ("en", "AG_3160_7427", "06/23/1991"),
        ("en", "3160/7427", "06/23/1991"),
        ("en", "3160-7427", "06231991"),
        ("pt-BR", DENISE_ID, "23/06/1991"),
        ("pt-BR", "meu ID é AG31607427", "23 de junho de 1991"),
    ],
)
async def test_an_american_signs_in(raw_client, locale, typed, born) -> None:
    answer = await in_country(raw_client, "US", locale).say(typed, born)
    assert answer["authenticated"], answer["message"]
    assert (answer["country"], answer["currency"]) == ("US", "USD")


@pytest.mark.parametrize("document", ["AG08006405", "AG55630800"])
async def test_an_id_with_0800_is_not_a_phone_number(raw_client, document: str) -> None:
    """O banco sorteia IDs assim. Lidos como um 0800, eles pediam um atendente e ninguém entrava."""
    await ClientRepository().create(replace(DENISE.client, cpf=document))
    typed = format_document(document)
    for said in ([typed, "06/23/1991"], [f"{typed} 06/23/1991"], [f"my id is {typed[3:]}", "06/23/1991"]):
        assert (await in_country(raw_client, "US").say(*said))["authenticated"], said


@pytest.mark.parametrize("asked", ["qual o 0800 de vocês?", "0800", "ligo no 0800 123 4567?"])
def test_a_toll_free_number_is_still_a_request_for_a_person(asked: str) -> None:
    assert classify(asked).intent == "human_handoff"


@pytest.mark.parametrize("order", ["id first", "date first", "together", "together, no letters"])
async def test_the_id_and_the_date_in_any_order(chat, order) -> None:
    says = {
        "id first": [DENISE_ID, "06/23/1991"],
        "date first": ["I was born on 06/23/1991", DENISE_ID],
        "together": [f"{DENISE_ID} 06/23/1991"],
        "together, no letters": ["31607427 06/23/1991"],
    }
    assert (await chat.say(*says[order]))["authenticated"]


async def test_the_request_made_before_the_login_is_not_an_id(chat) -> None:
    answer = await chat.say("I want to raise my limit to $450", "my id is 31607427", "06/23/1991")
    assert "$450.00" in answer["message"]


async def test_eight_digits_with_a_typo_cost_no_try(chat) -> None:
    answer = await chat.say("31607428")
    assert answer["message"] == text("auth.cpf_check_digits")
    assert chat.session.auth_attempts == 0
    await chat.say("AG-3160-7428")
    assert chat.session.auth_attempts == 1


@pytest.mark.parametrize(
    ("country", "document", "asked_in", "answered_in", "born"),
    [
        ("US", LUIS.client.cpf, "en", "en", "1990-04-05"),
        ("US", LUIS.client.cpf, "en", "pt-BR", "1990-04-05"),
        ("US", LUIS.client.cpf, "pt-BR", "en", "1990-05-04"),
        ("BR", TEST_CPF, "pt-BR", "pt-BR", "1990-05-04"),
        ("BR", TEST_CPF, "pt-BR", "en", "1990-05-04"),
        ("BR", TEST_CPF, "en", "en", "1990-05-04"),
    ],
)
async def test_the_date_follows_the_question(
    raw_client, monkeypatch, country, document, asked_in, answered_in, born
) -> None:
    compared: list[str] = []
    verify = AuthService.verify_credentials

    async def spy(self: AuthService, cpf: str, birthdate: date, **options: object):
        compared.append(birthdate.isoformat())
        return await verify(self, cpf, birthdate, **options)

    monkeypatch.setattr(AuthService, "verify_credentials", spy)
    chat = in_country(raw_client, country, asked_in)
    await chat.say(format_document(document))
    chat.locale = answered_in
    await chat.say("04/05/1990")
    assert compared == [born]


async def test_an_unknown_document_and_the_next_question(chat) -> None:
    answer = await chat.say(UNKNOWN_CPF)
    assert answer["message"] == text("auth.cpf_not_found_demo")
    assert (await chat.say("hello"))["message"] == text("auth.ask_cpf_greeting")


async def test_the_cpf_of_a_customer_opens_that_account_in_reais(chat) -> None:
    answer = await chat.say("123.456.789-09", "05/15/1990")
    assert answer["authenticated"]
    assert (answer["country"], answer["currency"]) == ("BR", "BRL")
    assert "R$" in (await chat.say("what is my limit?"))["message"]


async def test_after_the_goodbye_the_customer_id_is_asked_again(chat) -> None:
    await sign_in(chat)
    await chat.say("bye")
    assert (await chat.say("hello"))["message"] == text("auth.ask_cpf_greeting")


async def test_a_client_that_never_sent_a_country_gets_the_answer_of_today(raw_client) -> None:
    chat = in_country(raw_client, None, "pt-BR")
    answer = await chat.say(DENISE_ID)
    assert answer["message"] == text(
        "auth.cpf_incomplete.other", "pt-BR", "BR", count=8, expected=11
    )
    assert answer["country"] == "BR"


async def test_a_client_that_never_sent_a_country_cannot_pick_an_american(raw_client) -> None:
    chat = in_country(raw_client, None)
    await chat.say("hello")
    body = {"persona_id": DENISE.client.cpf, "session_id": chat.session_id}
    response = await raw_client.post("/unified/demo-login", json=body)
    assert response.status_code == 404
    assert not chat.session.signed_in


# ------------------------------------------------------------------ quem tenta adivinhar


async def test_the_id_of_a_private_copy_looks_unknown(raw_client) -> None:
    owner = in_country(raw_client, "US")
    await sign_in(owner)
    copy = owner.session.cpf
    assert copy is not None and copy != LUIS.client.cpf
    nobody = new_document("US")

    async def tries(document: str) -> list[object]:
        visitor = in_country(raw_client, "US")
        said = await visitor.say(format_document(document))
        again = await visitor.say("10/17/1986")
        return [said["message"], said["state"], again["message"], visitor.session.auth_attempts]

    assert await tries(copy) == await tries(nobody)


@pytest.mark.parametrize("sentence", ["create account with id {}", "I don't have an account, {}"])
async def test_asking_for_an_account_does_not_tell_who_exists(raw_client, sentence) -> None:
    owner = in_country(raw_client, "US")
    await sign_in(owner)
    answers = []
    for document in (owner.session.cpf or "", new_document("US")):
        visitor = in_country(raw_client, "US")
        said = await visitor.say(sentence.format(format_document(document)))
        answers.append((said["message"], said["state"]))
        assert "cpf" not in visitor.session.flow_data("signup")
    assert answers[0] == answers[1]


async def test_the_rest_endpoint_answers_the_same_for_a_copy(raw_client) -> None:
    owner = in_country(raw_client, "US")
    await sign_in(owner)
    answers = []
    for document in (owner.session.cpf or "", new_document("US")):
        body = {"cpf": format_document(document), "birthdate": "1986-10-17"}
        response = await raw_client.post("/triage/authenticate", json=body)
        answers.append((response.status_code, response.json().get("detail")))
    assert answers[0] == answers[1]


async def test_the_rest_endpoint_refuses_a_social_security_number(raw_client) -> None:
    body = {"cpf": SSN, "birthdate": "1986-10-17"}
    response = await raw_client.post("/triage/authenticate", json=body)
    assert response.status_code == 422
    assert "3456" not in response.text


async def test_three_wrong_dates_lock_that_id_for_that_visitor(raw_client) -> None:
    attacker = in_country(raw_client, "US")
    await attacker.say(DENISE_ID, "01/01/1980", "02/02/1981", "03/03/1982")
    assert attacker.session.locked
    visitor = attacker.session.visitor
    assert auth_attempt_tracker.is_locked(DENISE.client.cpf, visitor)
    assert not auth_attempt_tracker.is_locked(DENISE.client.cpf, "somebody else")
    assert not auth_attempt_tracker.is_locked(LUIS.client.cpf, visitor)
    assert not (await attacker.say(DENISE_ID, "06/23/1991"))["authenticated"]
    assert (await in_country(raw_client, "US").say(DENISE_ID, "06/23/1991"))["authenticated"]


# ------------------------------------------------------------------ o que fica escrito


def test_the_example_of_the_question_can_be_read_again() -> None:
    session = Session(id="s", locale="en", country="US", state=State.COLLECTING_CPF)
    question = text("auth.ask_cpf")
    session.add_message("assistant", question)
    session.add_message("assistant", text("auth.ask_birthdate"))
    session.add_message("assistant", f"Your Customer ID will be {DENISE_ID}.")
    said = [m.content for m in session.messages]
    assert said[:2] == [question, text("auth.ask_birthdate")]
    assert DENISE_ID not in said[2]


@pytest.mark.parametrize(
    ("locale", "key"), [("en", "auth.ask_birthdate"), ("pt-BR", "signup.birthdate_not_confirmed")]
)
def test_a_brazilian_reads_the_example_date_again_but_no_other(locale, key) -> None:
    session = Session(id="s", locale=locale, country="BR", state=State.COLLECTING_BIRTHDATE)
    with use_country("BR"), use_locale(locale):
        question = t(key)
        session.add_message("assistant", question)
        # O exemplo do outro país pode ser a data de alguém daqui.
        session.add_message("assistant", "15/05/1990")
        said = [m.content for m in session.messages]
    assert "1992" in question
    assert said == [question, "•••"]


@pytest.mark.parametrize("typed", [DENISE_ID, "AG31607427", "ag 3160 7427", "3160 7427"])
def test_a_customer_id_never_goes_to_the_model(typed) -> None:
    with use_country("US"):
        sent = redact(f"my id is {typed} and I need $2,500").text
    assert sent == "my id is [ID_1] and I need $[NUMBER_1]"


def test_eight_digits_that_are_no_id_are_two_numbers() -> None:
    with use_country("US"):
        assert "[ID" not in redact("between 2500 3000 a month").text


@pytest.mark.parametrize("typed", [DENISE_ID, "AG31607427"])
def test_a_customer_id_is_hidden_in_the_log(typed) -> None:
    assert mask_personal_data(f"login of {typed} failed") == "login of [customer id] failed"


def test_brazil_masks_as_before() -> None:
    assert mask_identity("ag 1234 conta 56789") == "ag 1234 conta 56789"
    with use_country("US"):
        assert document_key(EXAMPLE) not in mask_identity(document_key(EXAMPLE))


def test_the_order_of_the_date_is_a_choice_of_who_reads() -> None:
    month_first, day_first = extract_date("04/05/1990", "mdy"), extract_date("04/05/1990")
    assert month_first is not None and day_first is not None
    assert month_first.value.isoformat() == "1990-04-05"
    assert day_first.value.isoformat() == "1990-05-04"


@pytest.mark.parametrize(
    "question",
    [
        "do you need my SSN?", "what is a customer ID?", "I forgot my ID", "where do I find my ID?",
        "I don't want to give my social security number", "why do you need my ID?",
        "onde encontro meu ID?", "vocês precisam do meu SSN?",
    ],
)  # fmt: skip
async def test_people_ask_about_the_number(chat, question) -> None:
    answer = await chat.say(question)
    assert answer["message"].startswith(text("about.cpf", answer["locale"])), answer["message"]
    with use_country("BR"):
        assert about.topic_of("do you need my SSN?", State.AUTHENTICATED) is None
