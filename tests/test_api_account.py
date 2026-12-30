"""Os dados do visitante: a cópia que ele leva e o que sobra depois que ele apaga."""

from datetime import timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient

from src.api.services import client_repository, decision_service, review_service
from src.conversation.session import session_store
from src.services.sandbox_service import SandboxService
from src.utils import clock
from tests.api_helpers import Visitor, everything_stored, new_visitor, sign_in
from tests.conftest import SECOND_TEST_CPF, TEST_CPF
from tests.credit_helpers import answers, travel_to


async def ask(visitor: Visitor, amount: int) -> str:
    result = await decision_service.apply_increase(visitor.cpf, Decimal(amount))
    return result.decision.protocol


async def test_export_has_everything_the_bank_keeps(client: AsyncClient) -> None:
    visitor = await new_visitor(
        score=500, limit="2000", email="visitante@example.com", cidade="Recife", uf="PE"
    )
    await decision_service.apply_interview(visitor.cpf, answers("20", dividas=True))
    protocol = await ask(visitor, 9000)
    await review_service.request_review(visitor.cpf, protocol, "Vendi um carro")

    body = (await client.get("/me/data", headers=visitor.speaking("en"))).json()
    assert body.keys() == {"exported_at", "profile", "interviews", "decisions"}
    profile = body["profile"]
    assert (profile["kind"], profile["name"], profile["city"]) == (
        "signup",
        "Fernanda Teste",
        "Recife",
    )
    assert (profile["email"], profile["current_limit"]) == ("visitante@example.com", 2000.0)
    interview = body["interviews"][0]
    assert (interview["monthly_income"], interview["has_debts"]) == (20.0, True)
    assert interview["alerts"][0]["text"].startswith("The income you declared")
    assert [item["kind"] for item in body["decisions"]] == ["limit_increase", "interview"]
    assert body["decisions"][0]["customer_reason"] == "Vendi um carro"


async def test_export_does_not_carry_the_login(client: AsyncClient) -> None:
    """CPF e data abrem a conta. Quem só tem a sessão não pode sair daqui com os dois."""
    visitor = await new_visitor()
    await ask(visitor, 20000)
    response = await client.get("/me/data", headers=visitor.headers)
    assert visitor.cpf not in response.text
    assert response.json()["profile"]["cpf"].startswith(visitor.cpf[:3] + ".***")


async def test_export_is_not_cut_short(client: AsyncClient) -> None:
    visitor = await new_visitor()
    for amount in range(1000, 1055):
        await decision_service.apply_increase(visitor.cpf, Decimal(amount))
    body = (await client.get("/me/data", headers=visitor.headers)).json()
    assert len(body["decisions"]) == 55


async def test_delete_leaves_nothing_behind(client: AsyncClient) -> None:
    ana, bruno = await new_visitor(), await new_visitor()
    for visitor in (ana, bruno):
        await decision_service.apply_interview(visitor.cpf, answers())
        await ask(visitor, 20000)

    response = await client.request("DELETE", "/me", headers=ana.headers)
    assert (response.status_code, response.content) == (204, b"")

    stored = await everything_stored()
    assert ana.cpf not in str(stored)
    assert str(stored).count(bruno.cpf) >= 3
    # A sessão acabou junto, com a conversa: o id não serve para mais nada.
    assert session_store.get(ana.session.id) is None
    assert (await client.get("/me/data", headers=ana.headers)).status_code == 404
    assert (await client.get("/me/data", headers=bruno.headers)).status_code == 200


async def test_deleting_what_is_already_gone_is_fine(client: AsyncClient) -> None:
    """A cópia pode vencer com a tela aberta. O que o cliente pediu já aconteceu."""
    visitor = await new_visitor()
    await client_repository.delete_visitor(visitor.cpf)
    assert (await client.request("DELETE", "/me", headers=visitor.headers)).status_code == 204


async def test_shared_customer_cannot_be_deleted(client: AsyncClient) -> None:
    visitor = sign_in(await client_repository.get_by_cpf(SECOND_TEST_CPF))
    response = await client.request("DELETE", "/me", headers=visitor.speaking("en"))
    assert (response.status_code, response.json()["detail"]["code"]) == (
        409,
        "account_not_deletable",
    )
    assert await client_repository.exists(SECOND_TEST_CPF)
    # A conversa continua: nada foi apagado.
    assert (await client.get("/me/data", headers=visitor.headers)).status_code == 200


async def test_interview_again_after_thirty_days_is_in_the_export(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    visitor = await new_visitor(score=500, limit="2000")
    await decision_service.apply_interview(visitor.cpf, answers())
    await decision_service.apply_interview(visitor.cpf, answers("9000"))
    travel_to(monkeypatch, clock.now_utc() + timedelta(days=31))
    await decision_service.apply_interview(visitor.cpf, answers("9500"))
    body = (await client.get("/me/data", headers=visitor.headers)).json()
    assert [item["scored"] for item in body["interviews"]] == [True, False, True]


async def test_two_copies_of_the_same_persona(client: AsyncClient) -> None:
    """Dois visitantes entram como Maria. Um pede aumento e apaga tudo; o outro não percebe."""
    sandboxes = SandboxService()
    ana = sign_in(await sandboxes.create(TEST_CPF, "ana"))
    bruno = sign_in(await sandboxes.create(TEST_CPF, "bruno"))
    template = await client_repository.get_by_cpf(TEST_CPF)
    await ask(ana, 14000)

    mine = (await client.get("/me/data", headers=bruno.headers)).json()
    assert (mine["profile"]["kind"], mine["profile"]["current_limit"]) == ("sandbox", 5000.0)
    assert mine["decisions"] == []

    assert (await client.request("DELETE", "/me", headers=ana.headers)).status_code == 204
    assert (await client.get("/me/data", headers=bruno.headers)).json()["profile"] == mine["profile"]
    assert await client_repository.get_by_cpf(TEST_CPF) == template
