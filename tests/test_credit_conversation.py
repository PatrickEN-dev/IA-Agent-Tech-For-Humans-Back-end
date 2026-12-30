"""O que o cliente lê sobre crédito no chat: verdadeiro, com protocolo e sem oferta inútil."""

import re

import pytest
from httpx import AsyncClient

from src.db.repositories import ClientRepository
from src.i18n import t, use_locale
from src.services.auth_service import AuthService
from src.services.decision_service import DecisionService
from src.services.review_service import ReviewService
from src.utils.exceptions import ClientNotFoundError, ConcurrentUpdate
from src.utils.value_extractor import extract_employment_type
from tests.credit_helpers import make_client, reload

LOCALES = ["pt-BR", "en"]

# O assistente responde no idioma da frase, então o cliente em inglês precisa escrever em inglês.
ENGLISH = {
    "meu limite": "my limit",
    "atualizar perfil": "update my profile",
    "sim": "yes",
    "não": "no",
}


class Chat:
    def __init__(self, client: AsyncClient, locale: str) -> None:
        self._client = client
        self._locale = locale
        self._session: str | None = None

    async def say(self, message: str) -> dict:
        if self._locale == "en":
            message = ENGLISH.get(message, message).replace("quero aumentar meu limite para", "raise my limit to")
        payload = {"session_id": self._session, "message": message, "locale": self._locale}
        response = await self._client.post("/unified/chat", json=payload)
        assert response.status_code == 200
        data = response.json()
        self._session = data["session_id"]
        assert "—" not in data["message"] and "{" not in data["message"]
        return data


async def signed_in(client: AsyncClient, customer, locale: str) -> Chat:
    chat = Chat(client, locale)
    await chat.say(customer.cpf)
    assert (await chat.say("18/04/1988"))["authenticated"]
    return chat


async def interview(chat: Chat, *answers: str) -> dict:
    await chat.say("atualizar perfil")
    for answer in answers:
        await chat.say(answer)
    return await chat.say("sim")


@pytest.mark.parametrize("locale", LOCALES)
async def test_top_customer_is_not_sent_to_a_harmful_interview(client, locale) -> None:
    """Patricia, 920 e no teto: a melhor entrevista possível baixaria o score dela."""
    chat = await signed_in(client, await make_client(score=920, limit="50000"), locale)
    shown = await chat.say("meu limite")
    assert shown["redirect_suggestion"] is None
    denied = await chat.say("quero aumentar meu limite para 100000")
    assert denied["redirect_suggestion"] is None
    assert "entrevista" not in denied["message"].lower()
    assert "interview" not in denied["message"].lower()


@pytest.mark.parametrize("locale", LOCALES)
async def test_yes_opens_what_the_message_offered(client, locale) -> None:
    """No teto, a frase oferecia a entrevista e o "sim" abria um pedido de aumento."""
    chat = await signed_in(client, await make_client(score=500, limit="5000"), locale)
    shown = await chat.say("meu limite")
    assert shown["redirect_suggestion"]["target_agent"] == "interview"
    assert (await chat.say("sim" if locale == "pt-BR" else "yes"))["state"].startswith("interview")


@pytest.mark.parametrize("locale", LOCALES)
async def test_request_for_review_gives_a_protocol_and_does_not_pile_up(client, locale) -> None:
    customer = await make_client()
    chat = await signed_in(client, customer, locale)
    asked = await chat.say("quero aumentar meu limite para 20000")
    assert asked["proposed_action"]["expected_outcome"] == "pending_review"
    assert await ReviewService().list_cases(customer.cpf) == []
    first = await chat.say("sim")
    protocol = re.search(r"BA-\d{4}-\w{6}", first["message"])
    assert protocol, first["message"]
    # Nenhuma promessa de prazo que ninguém cumpre.
    assert "dias" not in first["message"] and "days" not in first["message"]

    again = await chat.say("quero aumentar meu limite para 20000")
    assert protocol.group() in again["message"]
    assert len(await ReviewService().list_cases(customer.cpf)) == 1


@pytest.mark.parametrize(
    ("locale", "offer"), [("pt-BR", "R$ 1.000,00"), ("en", "R$ 1,000.00")]
)
async def test_denial_says_what_would_be_approved(client, locale, offer) -> None:
    customer = await make_client(score=315, limit="500")
    chat = await signed_in(client, customer, locale)
    denied = await chat.say("quero aumentar meu limite para 20000")
    assert offer in denied["message"]
    # O "sim" abre a proposta do valor que a frase ofereceu, e só o segundo grava.
    assert (await chat.say("sim"))["proposed_action"]["proposed"] == 1000.0
    assert (await reload(customer)).limite_atual == 500
    await chat.say("sim")
    assert (await reload(customer)).limite_atual == 1000


async def test_bad_interview_lowers_the_score_and_never_raises_the_limit(client) -> None:
    """Roberto, 580: o score caía e a mesma mensagem comemorava um limite maior."""
    customer = await make_client(score=580, limit="3000")
    chat = await signed_in(client, customer, "pt-BR")
    done = await interview(chat, "3000", "desempregado", "2900", "3", "sim")
    after = await reload(customer)
    assert after.score < 580 and after.limite_atual == 3000
    assert "Seu limite segue em R$ 3.000,00" in done["message"]
    assert "limite passou" not in done["message"]


@pytest.mark.parametrize(
    ("locale", "expected"), [("pt-BR", "a cada 30 dias"), ("en", "every 30 days")]
)
async def test_second_interview_is_told_it_does_not_count(client, locale, expected) -> None:
    customer = await make_client(score=315, limit="500")
    chat = await signed_in(client, customer, locale)
    # O parser desta base ainda não entende um "no" solto; o de `src/nlu` cuida disso.
    answers = ("8000", "CLT", "3000", "0", "false")
    await interview(chat, *answers)
    score = (await reload(customer)).score
    second = await interview(chat, *answers)
    assert expected in second["message"]
    assert second["redirect_suggestion"] is None
    assert (await reload(customer)).score == score


@pytest.mark.parametrize(
    ("locale", "announced", "answered"),
    [
        ("pt-BR", "despesas declaradas são muito baixas", "cabe no seu teto, mas depende"),
        ("en", "expenses you declared are very low", "fits within your ceiling, but it depends"),
    ],
)
async def test_increase_held_for_checking_says_the_real_reason(
    client, locale, announced, answered
) -> None:
    """A entrevista anunciava teto de 8.000 e o pedido de 8.000 "passava do que aprovo sozinho"."""
    customer = await make_client(score=500, limit="2000")
    chat = await signed_in(client, customer, locale)
    done = await interview(chat, "8000", "CLT", "100", "0", "false")
    assert announced in done["message"]
    # O score novo é dito uma vez só, e não em três frases seguidas.
    assert done["message"].count("660") == 1
    held = await chat.say("quero aumentar meu limite para 8000")
    assert answered in held["message"]
    held = await chat.say("sim")
    assert re.search(r"BA-\d{4}-\w{6}", held["message"])


@pytest.mark.parametrize(
    ("locale", "text"), [("pt-BR", "Não encontrei esta conta"), ("en", "couldn't find this account")]
)
async def test_api_explains_an_account_that_is_gone(client, locale, text) -> None:
    """O token de uma demonstração sobrevive à cópia, e a resposta citava parte do CPF."""
    customer = await make_client()
    token = AuthService().create_token(customer.cpf)
    await ClientRepository().delete_visitor(customer.cpf)
    headers = {"Authorization": f"Bearer {token}", "Accept-Language": locale}
    response = await client.get("/credit/limit", headers=headers)
    assert response.status_code == 404
    detail = response.json()["detail"]
    assert detail["code"] == "client_not_found" and text in detail["message"]
    assert customer.cpf[:3] not in response.text


@pytest.mark.parametrize("locale", LOCALES)
async def test_chat_explains_what_stopped_the_request(client, locale, monkeypatch) -> None:
    """Tudo virava "tive um problema técnico", mesmo quando a regra sabia o motivo."""
    customer = await make_client()
    chat = await signed_in(client, customer, locale)

    async def busy(*_args, **_kwargs):
        raise ConcurrentUpdate()

    with monkeypatch.context() as patch, use_locale(locale):
        patch.setattr(DecisionService, "apply_increase", busy)
        await chat.say("quero aumentar meu limite para 9000")
        answer = await chat.say("sim")
        assert answer["message"] == ConcurrentUpdate().message

        await ClientRepository().delete_visitor(customer.cpf)
        answer = await chat.say("meu limite")
        # A conta sumiu, então a conversa volta a pedir a identificação.
        assert answer["message"] == f"{ClientNotFoundError().message}\n\n{t('auth.ask_cpf')}"
        assert answer["authenticated"] is False


@pytest.mark.parametrize(
    "text",
    ["sou aposentado", "aposentada", "recebo aposentadoria", "servidor aposentado", "I'm retired"],
)
def test_retirement_is_understood(text) -> None:
    assert extract_employment_type(text) == "APOSENTADO"


@pytest.mark.parametrize("text", ["Infinity", "1e400", "nan", "-500", "0"])
async def test_impossible_amount_in_chat_changes_nothing(client, text) -> None:
    customer = await make_client()
    chat = await signed_in(client, customer, "pt-BR")
    await chat.say("quero aumentar meu limite")
    await chat.say(text)
    assert (await reload(customer)).limite_atual == 8000
