"""Abrir uma conta americana: o banco dá o ID, e o estado entra no lugar do CEP."""

from datetime import date

import pytest

from src.country import use_country
from src.country.document import document_key, is_valid_document
from src.db.repositories import ClientRepository
from src.i18n import t, use_locale
from src.nlu.signup import extract_name, wants_signup
from src.nlu.states import STATES, extract_state, gives_a_zip
from src.services.signup_service import SignupError, SignupService
from src.utils.exceptions import SsnNotAccepted
from src.utils.person_name import parse_person_name
from tests.login_helpers import Chat, accounts
from tests.us_customers import DENISE, open_account

clients = ClientRepository()
UNTIL_THE_STATE = ("create account", "John Smith", "04/18/1988")


@pytest.fixture
def chat(raw_client) -> Chat:
    return Chat(raw_client, "en", "US")


def text(key: str, locale: str = "en", **values: object) -> str:
    with use_locale(locale), use_country("US"):
        return t(key, **values)


async def test_an_american_account_from_beginning_to_end(chat) -> None:
    asked = await chat.say(*UNTIL_THE_STATE)
    document = chat.session.flow_data("signup")["cpf"]
    assert asked["expects"] == "state"
    created = await chat.say("OR")
    assert created["authenticated"]
    assert (created["country"], created["currency"]) == ("US", "USD")
    assert "State: Oregon." in created["message"] and "$1,200.00" in created["message"]
    # "Welcome from Oregon" é quem está no Oregon dando as boas-vindas, e não o cliente que mora lá.
    assert "Welcome from" not in created["message"]
    client = await clients.get_by_cpf(document)
    assert client is not None
    assert is_valid_document(client.cpf) and client.cpf.startswith("AG")
    assert (client.nome, client.data_nascimento) == ("John Smith", "1988-04-18")
    assert (client.country, client.uf, client.cep, client.cidade) == ("US", "OR", None, None)


async def test_the_id_of_the_new_account_signs_in(raw_client, chat) -> None:
    await chat.say(*UNTIL_THE_STATE, "skip")
    document = chat.session.cpf or ""
    entered = await Chat(raw_client, "en", "US").say(document, "04/18/1988")
    assert entered["authenticated"]
    assert (await clients.get_by_cpf(document)).uf is None


@pytest.mark.parametrize(
    ("locale", "answers", "born"),
    [
        ("en", ("create account", "John Smith", "04/05/1990"), date(1990, 4, 5)),
        ("pt-BR", ("criar conta", "John Smith", "04/05/1990"), date(1990, 5, 4)),
    ],
)
async def test_the_day_and_the_month_are_confirmed(raw_client, locale, answers, born) -> None:
    chat = Chat(raw_client, locale, "US")
    asked = await chat.say(*answers)
    if locale == "en":
        assert asked["expects"] == "yes_no"
        asked = await chat.say("yes")
    assert asked["expects"] == "state"
    assert chat.session.flow_data("signup")["birthdate"] == born


async def test_the_answer_in_the_other_language_is_read_in_the_order_of_the_question(chat) -> None:
    await chat.say("create account", "John Smith")
    chat.locale = "pt-BR"
    assert (await chat.say("04/05/1990"))["expects"] == "yes_no"
    await chat.say("sim")
    assert chat.session.flow_data("signup")["birthdate"] == date(1990, 4, 5)


async def test_a_word_that_is_also_a_state_is_confirmed(chat) -> None:
    await chat.say(*UNTIL_THE_STATE)
    asked = await chat.say("ok")
    assert asked["message"] == text("signup.confirm_state", state="Oklahoma")
    refused = await chat.say("no")
    assert refused["message"] == text("signup.state_not_confirmed")
    assert (await chat.say("ok"))["expects"] == "yes_no"
    await chat.say("yes")
    client = await clients.get_by_cpf(chat.session.cpf or "")
    assert client is not None and client.uf == "OK"


async def test_the_zip_is_more_than_we_need(chat) -> None:
    await chat.say(*UNTIL_THE_STATE)
    assert (await chat.say("97205"))["message"] == text("signup.state_only")
    assert (await chat.say("banana"))["message"] == text("signup.state_unreadable")
    assert (await chat.say("Portland, OR 97205"))["authenticated"]


async def test_the_customer_id_does_not_change_when_going_back(chat) -> None:
    await chat.say(*UNTIL_THE_STATE)
    document = chat.session.flow_data("signup")["cpf"]
    assert (await chat.say("go back"))["expects"] == "date"
    await chat.say("04/19/1988", "Texas")
    client = await clients.get_by_cpf(document)
    assert client is not None
    assert (client.data_nascimento, client.uf) == ("1988-04-19", "TX")


async def test_who_types_an_id_during_the_sign_up_wants_to_sign_in(chat) -> None:
    await open_account(DENISE)
    asked = await chat.say("create account", "AG-3160-7427")
    assert asked["expects"] == "date"
    assert (await chat.say("06/23/1991"))["authenticated"]
    assert await accounts("signup") == []


async def test_repeating_the_new_id_is_not_a_login(chat) -> None:
    await chat.say(*UNTIL_THE_STATE)
    document = chat.session.flow_data("signup")["cpf"]
    assert (await chat.say(f"ok so my id is {document}"))["state"] == "signup_cep"
    assert (await chat.say("Ohio"))["authenticated"]


async def test_a_typed_cpf_is_not_the_document_of_the_new_account(chat) -> None:
    await chat.say("create account, my cpf is 529.982.247-25", "John Smith", "04/18/1988", "skip")
    assert document_key(chat.session.cpf or "").startswith("AG")


async def test_without_a_free_id_the_last_answer_tries_again(chat, monkeypatch) -> None:
    draw = SignupService.suggest_cpf

    async def none_left(self: SignupService, country: str = "BR") -> str:
        raise SignupError("cpf_generation_failed")

    monkeypatch.setattr(SignupService, "suggest_cpf", none_left)
    assert (await chat.say(*UNTIL_THE_STATE))["message"].endswith(text("signup.ask_state_again"))
    refused = await chat.say("Ohio")
    assert refused["message"] == text("signup_error.cpf_generation_failed")
    assert refused["expects"] == "state"
    monkeypatch.setattr(SignupService, "suggest_cpf", draw)
    assert (await chat.say("Ohio"))["authenticated"]


# ------------------------------------------------------------------ pelo serviço


async def test_the_endpoint_opens_no_brazilian_account_with_a_customer_id(raw_client) -> None:
    body = {"nome": "John Smith", "data_nascimento": "1988-04-18", "cpf": "AG-3160-7427"}
    response = await raw_client.post("/signup", json=body)
    assert response.status_code in {400, 422}
    assert await accounts("signup") == []


async def test_each_country_only_takes_its_own_document() -> None:
    service = SignupService()
    for document, country in (("AG31607427", "BR"), ("52998224725", "US")):
        with pytest.raises(SignupError) as refused:
            await service.ensure_cpf_available(document, country)
        assert refused.value.code == "cpf_invalid"


def test_a_name_with_a_social_security_number_is_refused() -> None:
    with pytest.raises(SsnNotAccepted) as refused:
        SignupService().validate_name("John 000-12-3456 Smith")
    assert "3456" not in str(refused.value)


# ------------------------------------------------------------------ o que as pessoas escrevem


@pytest.mark.parametrize(
    ("typed", "code", "sure"),
    [
        ("OR", "OR", True), ("Oregon", "OR", True), ("I live in Portland, OR", "OR", True),
        ("Portland, OR 97205", "OR", True), ("new york", "NY", True), ("tx", "TX", True),
        ("Washington, D.C.", "DC", True), ("West Virginia", "WV", True),
        ("W. Virginia", "WV", True), ("N. Carolina", "NC", True), ("Kansas City, MO", "MO", True),
        ("not Texas, Ohio", "OH", True), ("Nova York", "NY", True), ("Havaí", "HI", True),
        ("Carolina do Norte", "NC", True), ("ok", "OK", False), ("hi", "HI", False),
        ("me", "ME", False), ("LA", "LA", False),
    ],
)  # fmt: skip
def test_the_state_in_the_words_of_the_person(typed, code, sure) -> None:
    found = extract_state(typed)
    assert found is not None
    assert (found.code, found.sure) == (code, sure)


@pytest.mark.parametrize("typed", ["", "hello", "skip", "97205", "São Paulo", "I'd rather not say"])
def test_what_is_not_a_state(typed) -> None:
    assert extract_state(typed) is None


def test_every_state_is_read_by_name_and_by_code() -> None:
    assert len(STATES) == 51
    for code, name in STATES.items():
        for typed in (name, name.lower(), name.upper(), code):
            found = extract_state(typed)
            assert found is not None and found.code == code, typed


def test_a_zip_is_five_digits_and_not_an_amount() -> None:
    assert gives_a_zip("97205") and gives_a_zip("97205-1234")
    assert not gives_a_zip("$97,205") and not gives_a_zip("972051")


@pytest.mark.parametrize("name", ["John Smith III", "Mary-Ann Smith", "Sean O'Neil", "José Rivera"])
def test_american_names(name) -> None:
    with use_country("US"):
        assert (extract_name(name), " ".join(parse_person_name(name) or [])) == (name, name)


@pytest.mark.parametrize("typed", ["I don't have an ID", "give me an ID", "não tenho ID"])
def test_without_an_id_people_want_an_account(typed) -> None:
    with use_country("US"):
        assert wants_signup(typed)
    assert not wants_signup(typed)


@pytest.mark.parametrize("typed", ["I don't want an ID", "I don't need an ID", "não quero um ID"])
def test_refusing_an_id_is_not_asking_for_one(typed) -> None:
    with use_country("US"):
        assert not wants_signup(typed)
