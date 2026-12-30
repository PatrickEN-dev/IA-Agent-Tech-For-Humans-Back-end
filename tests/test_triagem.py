import pytest
from httpx import AsyncClient

from src.api.services import client_repository
from tests.conftest import TEST_CPF


@pytest.mark.asyncio
async def test_authenticate_success(client: AsyncClient) -> None:
    response = await client.post(
        "/triage/authenticate",
        json={"cpf": "12345678909", "birthdate": "1990-05-15"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["authenticated"] is True
    assert data["token"] is not None
    assert data["remaining_attempts"] == 3


@pytest.mark.asyncio
async def test_authenticate_with_formatted_cpf(client: AsyncClient) -> None:
    response = await client.post(
        "/triage/authenticate",
        json={"cpf": "123.456.789-09", "birthdate": "1990-05-15"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["authenticated"] is True


@pytest.mark.asyncio
async def test_authenticate_malformed_cpf(client: AsyncClient) -> None:
    """CPF que nao passa nos digitos verificadores: 422, e sem consultar a base."""
    response = await client.post(
        "/triage/authenticate",
        json={"cpf": "00000000000", "birthdate": "1990-05-15"},
    )
    assert response.status_code == 422
    data = response.json()
    assert data["detail"]["remaining_attempts"] == 2


@pytest.mark.asyncio
async def test_authenticate_valid_cpf_not_in_base(client: AsyncClient) -> None:
    """CPF bem formado mas desconhecido: 401, mensagem generica."""
    response = await client.post(
        "/triage/authenticate",
        json={"cpf": "52998224725", "birthdate": "1990-05-15"},
    )
    assert response.status_code == 401
    data = response.json()
    assert data["detail"]["remaining_attempts"] == 2


@pytest.mark.asyncio
async def test_authenticate_invalid_birthdate(client: AsyncClient) -> None:
    response = await client.post(
        "/triage/authenticate",
        json={"cpf": "12345678909", "birthdate": "1990-01-01"},
    )
    assert response.status_code == 401
    data = response.json()
    assert data["detail"]["remaining_attempts"] == 2


@pytest.mark.asyncio
async def test_authenticate_max_attempts_exceeded(client: AsyncClient) -> None:
    for i in range(3):
        response = await client.post(
            "/triage/authenticate",
            json={"cpf": "52998224725", "birthdate": "1990-01-01"},
        )
        if i < 2:
            assert response.status_code == 401
        else:
            assert response.status_code == 401

    response = await client.post(
        "/triage/authenticate",
        json={"cpf": "52998224725", "birthdate": "1990-01-01"},
    )
    assert response.status_code == 429


@pytest.mark.asyncio
async def test_authenticate_with_intent_message(client: AsyncClient) -> None:
    response = await client.post(
        "/triage/authenticate",
        json={
            "cpf": "12345678909",
            "birthdate": "1990-05-15",
            "user_message": "Quero ver meu limite de crédito",
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["authenticated"] is True
    assert data["redirect_intent"] == "credit_limit"


@pytest.mark.asyncio
async def test_authenticate_with_exchange_intent(client: AsyncClient) -> None:
    response = await client.post(
        "/triage/authenticate",
        json={
            "cpf": "12345678909",
            "birthdate": "1990-05-15",
            "user_message": "Qual a cotação do dólar hoje?",
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["redirect_intent"] == "exchange_rate"


async def test_token_of_a_persona_never_writes_on_the_shared_row(client: AsyncClient) -> None:
    """Um aumento pela API direta mudava a Maria de todos os visitantes."""
    template = await client_repository.get_by_cpf(TEST_CPF)
    login = {"cpf": TEST_CPF, "birthdate": "1990-05-15"}
    tokens = [
        (await client.post("/triage/authenticate", json=login)).json()["token"] for _ in range(2)
    ]
    ana, bruno = [{"Authorization": f"Bearer {token}"} for token in tokens]

    raised = await client.post("/credit/request_increase", json={"new_limit": 14000}, headers=ana)
    assert (raised.json()["status"], raised.json()["current_limit"]) == ("approved", 14000.0)
    assert (await client.get("/credit/limit", headers=ana)).json()["current_limit"] == 14000.0
    assert (await client.get("/credit/limit", headers=bruno)).json()["current_limit"] == 5000.0
    assert await client_repository.get_by_cpf(TEST_CPF) == template


@pytest.mark.parametrize(
    ("language", "refused", "locked"),
    [
        ("pt-BR", "O CPF e a data de nascimento", "Por segurança"),
        ("en", "The CPF and date of birth", "For your security"),
    ],
)
async def test_refusals_have_a_code_and_the_language_of_the_reader(
    client: AsyncClient, language, refused, locked
) -> None:
    async def attempt(cpf: str):
        body = {"cpf": cpf, "birthdate": "1990-01-01"}
        headers = {"Accept-Language": language}
        return await client.post("/triage/authenticate", json=body, headers=headers)

    malformed = (await attempt("00000000000")).json()["detail"]
    assert malformed["code"] == "invalid_cpf" and "CPF" in malformed["message"]
    for _ in range(3):
        detail = (await attempt("52998224725")).json()["detail"]
        assert detail["code"] == "invalid_credentials"
        assert detail["message"].startswith(refused)
    response = await attempt("52998224725")
    assert response.json()["detail"]["code"] == "cpf_locked"
    assert response.json()["detail"]["message"].startswith(locked)
    assert response.headers["Retry-After"] == "900"
