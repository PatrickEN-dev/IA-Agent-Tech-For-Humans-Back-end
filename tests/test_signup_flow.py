"""O cadastro pelo chat, nos dois idiomas, conferido pela conta que ficou no banco."""

import asyncio

import httpx
import pytest

from src.api.routes import llm_service
from src.api.services import address_service
from src.db.repositories import ClientRepository
from src.nlu.fields import extract_cpf
from src.services import signup_service as signup_module
from src.services.address_service import Address
from tests.conftest import TEST_CPF
from tests.llm_fakes import FakeProvider, fake_gateway
from tests.login_helpers import Chat, accounts

clients = ClientRepository()
FREE_CPF, OTHER_CPF = "52998224725", "11144477735"


@pytest.fixture(autouse=True)
def _no_postal_code_lookup(monkeypatch) -> None:
    """Nenhum teste consulta um CEP de verdade. Quem precisa de um troca este dublê."""

    async def unknown(cep: str) -> None:
        return None

    monkeypatch.setattr(address_service, "lookup", unknown)


@pytest.fixture
def chat(raw_client) -> Chat:
    return Chat(raw_client)


@pytest.fixture
def english(raw_client) -> Chat:
    return Chat(raw_client, "en")


async def the_account():
    created = await accounts("signup")
    assert len(created) == 1
    return created[0]


# ------------------------------------------------------------------ do começo ao fim


@pytest.mark.parametrize(
    ("locale", "messages"),
    [
        ("pt-BR", ("não tenho conta", "meu nome é João Silva", "11/10/1990", "gera um pra mim", "pular")),
        ("en", ("I don't have an account", "My name is João Silva", "October 11, 1990", "generate one for me", "skip")),
        ("pt-BR", ("criar conta", "me chamo João Silva, nasci em 11/10/1990", "não tenho", "prefiro não informar")),
        ("en", ("sign up", "I'm João Silva and I was born on 11 October 1990", "make one up", "I'd rather not")),
    ],
)  # fmt: skip
async def test_opening_an_account(raw_client, locale: str, messages: tuple[str, ...]) -> None:
    chat = Chat(raw_client, locale)
    data = await chat.say(*messages[:-1])
    assert (data["state"], data["expects"]) == ("signup_cep", "cep")
    before = chat.session_id
    data = await chat.say(messages[-1])
    assert data["authenticated"] and data["token"] and data["user_name"] == "João"
    assert data["locale"] == locale and data["session_id"] != before

    account = await the_account()
    assert (account.nome, account.data_nascimento) == ("João Silva", "1990-10-11")
    assert (account.score, account.limite_atual, account.cep) == (500, 2000, None)
    assert chat.session.cpf == account.cpf
    # O CPF que a mensagem manda guardar é o que ficou gravado, e entra de novo.
    shown = extract_cpf(data["message"])
    assert shown is not None and shown.value == account.cpf
    assert (await Chat(raw_client).say(f"{account.cpf} 11/10/1990"))["authenticated"]


async def test_everything_in_one_sentence(chat: Chat) -> None:
    data = await chat.say("criar conta", "Bia Costa 25/03/1992 529.982.247-25")
    assert data["state"] == "signup_cep"
    for value in ("Bia Costa", "25/03/1992", "529.982.247-25"):
        assert value in data["message"]
    await chat.say("não")
    account = await the_account()
    assert (account.nome, account.data_nascimento, account.cpf) == (
        "Bia Costa", "1992-03-25", FREE_CPF,
    )  # fmt: skip


async def test_the_cpf_given_with_the_request_is_not_a_failed_login(chat: Chat) -> None:
    data = await chat.say("quero abrir uma conta, meu cpf é 529.982.247-25")
    assert data["state"] == "signup_name" and chat.session.auth_attempts == 0
    assert (await chat.say("Caio Reis", "25/03/1992"))["state"] == "signup_cep"
    await chat.say("pular")
    assert (await the_account()).cpf == FREE_CPF


# ------------------------------------------------------------------ o que é nome


@pytest.mark.parametrize(
    "message",
    [
        "bom dia", "tudo bem?", "obrigado", "sim", "1234 5678", "😀 😀", "quero criar conta",
        "gera um pra mim", "errei", "corrigir a data", "não sei",
        "good morning", "how are you?", "thank you", "yes", "sign up", "generate one for me",
        "make one up", "I made a mistake", "what is this?",
    ],
)  # fmt: skip
async def test_small_talk_and_commands_are_not_names(chat: Chat, message: str) -> None:
    data = await chat.say("criar conta", message)
    assert (data["state"], data["expects"]) == ("signup_name", "name")
    assert not chat.session.has_answers("signup")


@pytest.mark.parametrize("message", ["cancelar", "voltar", "never mind", "I want to cancel", "não"])
async def test_giving_up_leaves_the_sign_up(chat: Chat, message: str) -> None:
    data = await chat.say("criar conta", message)
    assert (data["state"], data["expects"]) == ("collecting_cpf", "cpf")
    assert await accounts("signup") == []


@pytest.mark.parametrize(
    ("message", "stored"),
    [
        ("joão da silva", "João da Silva"),
        ("Oi, sou a Maria Souza", "Maria Souza"),
        ("Bom dia, meu nome é Ana Lima", "Ana Lima"),
        ("Hi, I'm Mary O'Brien", "Mary O'Brien"),
        ("Good morning, my name is Ronald McDonald", "Ronald McDonald"),
        # Nomes que também são palavras do banco.
        ("Rosa Libra", "Rosa Libra"),
        ("John Pound", "John Pound"),
        ("Any Costa", "Any Costa"),
        ("João Silva e quero aumentar meu limite", "João Silva"),
    ],
)
async def test_the_name_is_what_the_person_said(chat: Chat, message: str, stored: str) -> None:
    data = await chat.say("criar conta", message)
    assert data["state"] == "signup_birthdate"
    await chat.say("25/03/1992", "gera um", "pular")
    assert (await the_account()).nome == stored


async def test_a_first_name_alone_asks_for_the_rest(chat: Chat) -> None:
    data = await chat.say("criar conta", "Maria")
    assert data["state"] == "signup_name" and "sobrenome" in data["message"]


# ------------------------------------------------------------------ quem já tem conta


@pytest.mark.parametrize("message", ["já sou cliente", "já tenho conta", "I already have an account", "log in"])
async def test_an_existing_customer_leaves_the_sign_up(chat: Chat, message: str) -> None:
    data = await chat.say("criar conta", message)
    assert data["state"] == "collecting_cpf"
    assert (await chat.say(f"{TEST_CPF} 15/05/1990"))["authenticated"]
    assert await accounts("signup") == []


@pytest.mark.parametrize("message", ["quero ver meu limite", "what is my limit?"])
async def test_a_request_instead_of_a_name_goes_to_the_login(chat: Chat, message: str) -> None:
    data = await chat.say("criar conta", message)
    assert data["state"] == "collecting_cpf"
    await chat.say(f"{TEST_CPF} 15/05/1990")
    assert chat.session.intent == "credit_limit"


async def test_a_request_in_the_middle_waits_for_the_account(chat: Chat) -> None:
    data = await chat.say("criar conta", "Ana Lima", "quero ver meu limite")
    assert data["state"] == "signup_birthdate" and "Anotado" in data["message"]
    data = await chat.say("25/03/1992", "gera um", "pular")
    assert data["authenticated"] and chat.session.intent == "credit_limit"


@pytest.mark.parametrize(
    "answers", [("sim, é minha", "15/05/1990"), ("entrar", "15/05/1990"), ("15/05/1990",), ("it's mine", "15 May 1990")]
)  # fmt: skip
async def test_a_cpf_that_has_an_account_leads_to_its_login(chat: Chat, answers) -> None:
    data = await chat.say("criar conta", "Ana Lima", "25/03/1992", TEST_CPF)
    assert data["state"] == "signup_cpf" and "Já existe uma conta" in data["message"]
    data = await chat.say(*answers)
    assert data["authenticated"] and data["user_name"] == "Maria"
    assert await accounts("signup") == []


async def test_a_taken_cpf_does_not_erase_the_other_answers(chat: Chat) -> None:
    data = await chat.say("criar conta", "Ana Lima", "25/03/1992", TEST_CPF, "gera um")
    assert data["state"] == "signup_cep"
    await chat.say("pular")
    account = await the_account()
    assert (account.nome, account.data_nascimento) == ("Ana Lima", "1992-03-25")


# ------------------------------------------------------------------ a data


@pytest.mark.parametrize(
    ("message", "says"),
    [
        ("15/05/2015", "18 anos"), ("10/10/2090", "futuro"), ("31/02/1990", "não existe"),
        ("15 May 2015", "18 years"), ("10 October 2090", "future"),
    ],
)  # fmt: skip
async def test_a_bad_birth_date_is_refused_at_once(chat: Chat, message: str, says: str) -> None:
    data = await chat.say("criar conta", "Ana Lima", message)
    assert data["state"] == "signup_birthdate" and says in data["message"]
    assert (await chat.say("25/03/1992"))["state"] == "signup_cpf"


@pytest.mark.parametrize(
    ("answers", "stored"),
    [
        (("yes",), "1990-06-05"),
        (("that's right",), "1990-06-05"),
        (("no", "6 May 1990"), "1990-05-06"),
        (("no, May 6, 1990",), "1990-05-06"),
        (("hello", "yes"), "1990-06-05"),
    ],
)
async def test_english_reads_a_swappable_date_back(english: Chat, answers, stored) -> None:
    data = await english.say("sign up", "Kate Ames", "05/06/1990")
    assert (data["state"], data["expects"]) == ("signup_birthdate", "yes_no")
    assert "5 Jun 1990" in data["message"]
    data = await english.say(*answers)
    assert (data["state"], data["expects"]) == ("signup_cpf", "cpf")
    data = await english.say("generate one", "skip")
    assert (await the_account()).data_nascimento == stored


@pytest.mark.parametrize(
    ("locale", "written", "stored"),
    [
        ("pt-BR", "05/06/1990", "1990-06-05"),
        ("en", "2001-02-03", "2001-02-03"),
        ("en", "05/15/1990", "1990-05-15"),
        ("en", "05/05/1990", "1990-05-05"),
        ("en", "March 2, 1985", "1985-03-02"),
        ("pt-BR", "1º de maio de 1990", "1990-05-01"),
    ],
)
async def test_other_dates_are_stored_without_asking(raw_client, locale, written, stored) -> None:
    """ "2001-02-03" era gravada como 01/02/2003, e o cliente não entrava mais."""
    chat = Chat(raw_client, locale)
    data = await chat.say("sign up" if locale == "en" else "criar conta", "Kate Ames", written)
    assert data["state"] == "signup_cpf"
    await chat.say("generate one" if locale == "en" else "gera um", "skip" if locale == "en" else "pular")
    assert (await the_account()).data_nascimento == stored


# ------------------------------------------------------------------ voltar e corrigir

ANSWERS = ("criar conta", "Ana Lima", "25/03/1992", FREE_CPF)


@pytest.mark.parametrize(
    ("messages", "name", "born", "cpf"),
    [
        (("errei minha data, é 11/10/1990",), "Ana Lima", "1990-10-11", FREE_CPF),
        (("a data está errada", "11/10/1990"), "Ana Lima", "1990-10-11", FREE_CPF),
        (("my date of birth is wrong", "11 October 1990"), "Ana Lima", "1990-10-11", FREE_CPF),
        (("não, errei meu nome, é Ana Souza",), "Ana Souza", "1992-03-25", FREE_CPF),
        (("quero corrigir meu nome", "Ana Souza"), "Ana Souza", "1992-03-25", FREE_CPF),
        (("I want to change my name", "Ana Souza"), "Ana Souza", "1992-03-25", FREE_CPF),
        (("voltar", OTHER_CPF), "Ana Lima", "1992-03-25", OTHER_CPF),
        (("go back", OTHER_CPF), "Ana Lima", "1992-03-25", OTHER_CPF),
        (("meu cpf na verdade é 111.444.777-35",), "Ana Lima", "1992-03-25", OTHER_CPF),
        (("voltar", "voltar", "11/10/1990", OTHER_CPF), "Ana Lima", "1990-10-11", OTHER_CPF),
    ],
)
async def test_correcting_one_field_keeps_the_others(chat: Chat, messages, name, born, cpf) -> None:
    data = await chat.say(*ANSWERS, *messages)
    assert data["state"] == "signup_cep", data["message"]
    data = await chat.say("pular")
    assert data["authenticated"]
    account = await the_account()
    assert (account.nome, account.data_nascimento, account.cpf) == (name, born, cpf)


async def test_a_worse_correction_does_not_bring_the_old_answer_back(chat: Chat) -> None:
    data = await chat.say(*ANSWERS, "errei minha data, é 11/10/2015")
    assert data["state"] == "signup_birthdate" and "18 anos" in data["message"]


@pytest.mark.parametrize(
    ("messages", "word"),
    [((), "nome"), (("Ana Lima",), "nascimento"), (("Ana Lima", "25/03/1992"), "CPF"), (ANSWERS[1:], "CEP")],
)
async def test_the_question_can_be_repeated_at_every_step(chat: Chat, messages, word) -> None:
    before = await chat.say("criar conta", *messages)
    data = await chat.say("repete")
    assert data["state"] == before["state"] and word in data["message"]


# ------------------------------------------------------------------ o CEP


async def test_the_postal_code_fills_in_the_city(chat: Chat, monkeypatch) -> None:
    async def found(cep: str) -> Address:
        return Address(cep, "Avenida Paulista", "Bela Vista", "São Paulo", "SP")

    monkeypatch.setattr(address_service, "lookup", found)
    data = await chat.say(*ANSWERS, "meu cep é 01310-100")
    # Era "Bem-vindo em Bela Vista": a preposição errada, e um cumprimento a quem já mora lá.
    assert data["authenticated"] and "Endereço: Bela Vista, São Paulo - SP." in data["message"]
    account = await the_account()
    assert (account.cep, account.cidade, account.uf) == ("01310100", "São Paulo", "SP")


async def test_a_broken_postal_service_does_not_stop_the_account(chat: Chat, monkeypatch) -> None:
    """Uma página de manutenção em HTML com status 200 virava erro 500."""
    monkeypatch.undo()
    page = httpx.MockTransport(lambda request: httpx.Response(200, text="<html>maintenance</html>"))
    async with httpx.AsyncClient(transport=page) as broken:
        monkeypatch.setattr(address_service, "_client", broken)
        data = await chat.say(*ANSWERS, "01310-100")
    assert data["authenticated"]
    account = await the_account()
    assert (account.cep, account.cidade) == ("01310100", None)


@pytest.mark.parametrize("message", ["01310", "sim", "moro em São Paulo", "I live in Boston"])
async def test_what_is_not_a_postal_code_asks_again(chat: Chat, message: str) -> None:
    data = await chat.say(*ANSWERS, message)
    assert (data["state"], data["expects"]) == ("signup_cep", "cep")
    assert await accounts("signup") == []


# ------------------------------------------------------------------ corridas


async def test_a_cpf_taken_meanwhile_asks_only_for_another(raw_client) -> None:
    slow, fast = Chat(raw_client), Chat(raw_client)
    await slow.say(*ANSWERS)
    await fast.say("criar conta", "Rui Paz", "01/02/1980", FREE_CPF, "pular")
    data = await slow.say("pular")
    assert (data["state"], data["expects"]) == ("signup_cpf", "cpf")
    assert "Já existe uma conta" in data["message"]
    # O CEP já foi respondido: com o CPF novo não falta mais nada.
    data = await slow.say(OTHER_CPF)
    assert data["authenticated"]
    account = await clients.get_by_cpf(OTHER_CPF)
    assert account is not None and account.nome == "Ana Lima"


async def test_a_drawn_cpf_taken_meanwhile_is_drawn_again(raw_client, monkeypatch) -> None:
    """O número foi sugestão nossa: a colisão não é problema do cliente."""
    monkeypatch.setattr(signup_module, "new_document", lambda _: FREE_CPF)
    slow = Chat(raw_client)
    await slow.say("criar conta", "Ana Lima", "25/03/1992", "gera um")
    monkeypatch.setattr(signup_module, "new_document", lambda _: OTHER_CPF)
    await Chat(raw_client).say("criar conta", "Rui Paz", "01/02/1980", FREE_CPF, "pular")
    data = await slow.say("pular")
    assert data["authenticated"] and "111.444.777-35" in data["message"]
    assert slow.session.cpf == OTHER_CPF


async def test_two_sign_ups_at_once_make_one_account(raw_client) -> None:
    both = [Chat(raw_client), Chat(raw_client)]
    for chat in both:
        await chat.say(*ANSWERS)
    results = await asyncio.gather(*(chat.say("pular") for chat in both))
    assert sorted(data["authenticated"] for data in results) == [False, True]
    assert (await the_account()).cpf == FREE_CPF


async def test_a_double_click_at_the_end_opens_one_account(raw_client) -> None:
    chat = Chat(raw_client)
    await chat.say(*ANSWERS)
    body = {"session_id": chat.session_id, "message": "pular", "client_message_id": "clique-00001"}
    replies = await asyncio.gather(*(raw_client.post("/unified/chat", json=body) for _ in range(3)))
    assert len({reply.json()["session_id"] for reply in replies}) == 1
    assert all(reply.json()["authenticated"] for reply in replies)
    await the_account()


# ------------------------------------------------------------------ privacidade


@pytest.mark.parametrize("locale", ["pt-BR", "en"])
async def test_the_answers_never_reach_the_snapshot_or_the_model(
    raw_client, monkeypatch, locale
) -> None:
    provider = FakeProvider()
    monkeypatch.setattr(llm_service, "gateway", fake_gateway(provider))
    chat = Chat(raw_client, locale)
    opening = {"pt-BR": ["criar conta", "Kate Ames", "05/06/1990"]}
    await chat.say(*opening.get(locale, ["sign up", "Kate Ames", "05/06/1990", "yes"]))
    data = await chat.say(FREE_CPF, "01310-100")
    assert data["authenticated"], data["message"]
    assert provider.prompts == []
    shown = await chat.snapshot()
    for secret in (FREE_CPF, "529.982.247-25", "05/06/1990", "5 June 1990", "1990-06-05"):
        assert secret not in shown
