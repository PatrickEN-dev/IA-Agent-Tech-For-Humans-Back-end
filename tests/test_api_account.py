"""Os dados do visitante: a cópia que ele leva e o que sobra depois que ele apaga."""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient

from src.api.services import (
    auth_service,
    client_repository,
    decision_service,
    review_service,
    signup_service,
)
from src.config import get_settings
from src.conversation.session import session_store
from src.db.models import ClientModel, LimitRequestModel, ScoreEventModel
from src.services.closed_accounts import ClosedAccounts
from src.services.sandbox_service import SandboxService
from src.services.signup_service import SignupError
from src.utils import clock
from src.utils.cpf import mask_cpf
from tests.api_helpers import Visitor, everything_stored, new_visitor, sign_in
from tests.conftest import SECOND_TEST_CPF, TEST_CPF
from tests.credit_helpers import answers, reload, travel_to
from tests.llm_fakes import Clock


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
    assert body.keys() == {
        "exported_at",
        "profile",
        "interviews",
        "decisions",
        "assistant_access",
        "support_cases",
    }
    assert body["assistant_access"] == []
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


async def test_export_has_every_field(client: AsyncClient) -> None:
    visitor = await new_visitor(
        email="a@example.com", cidade="Recife", uf="PE", cep="50030230", base_score=700
    )
    await decision_service.apply_interview(visitor.cpf, answers("8000", "MEI", "3000", 2, True))
    await decision_service.apply_decrease(visitor.cpf, Decimal(6000))
    current = await reload(visitor.client)

    body = (await client.get("/me/data", headers=visitor.speaking("en"))).json()
    opened_at = body["profile"].pop("opened_at")
    assert datetime.fromisoformat(opened_at) == current.created_at
    assert body["profile"] == {
        "kind": "signup", "cpf": mask_cpf(visitor.cpf), "name": "Fernanda Teste",
        "birth_date": "1988-04-18", "email": "a@example.com", "city": "Recife", "state": "PE",
        "postal_code": "50030230", "score": current.score, "base_score": 700,
        "current_limit": 6000.0, "country": "BR", "currency": "BRL",
    }  # fmt: skip

    [event] = await client_repository.list_score_events(visitor.cpf)
    [interview] = body["interviews"]
    assert datetime.fromisoformat(interview.pop("declared_at")) == event.criado_em
    assert event.interview_score > 0
    assert interview == {
        "monthly_income": 8000.0, "monthly_expenses": 3000.0, "employment": "MEI",
        "dependents": 2, "has_debts": True, "interview_points": event.interview_score,
        "scored": True, "score_before": 720, "score_after": current.score, "alerts": [],
    }  # fmt: skip
    assert datetime.fromisoformat(body["decisions"][0]["decided_at"]).tzinfo is not None


def test_new_column_is_exported_or_declared_internal() -> None:
    """Uma coluna nova com dado do cliente não pode ficar fora da cópia por esquecimento."""
    exported = {
        ClientModel: "cpf nome data_nascimento score base_score limite_atual email cidade uf cep "
        "origem criado_em country",
        ScoreEventModel: "score_anterior score_novo criado_em declared_income declared_expenses "
        "employment_type dependents has_debts interview_score scored flags",
        LimitRequestModel: "protocol kind data_hora_solicitacao limite_atual limit_after "
        "novo_limite_solicitado status_pedido policy_version rule_id reason_codes ceiling "
        "score_before score_after origin decided_by decided_at analyst_reason customer_reason",
    }
    # Chaves, versões e o que se deduz do resto.
    internal = {
        ClientModel: "version is_demo_persona persona_cpf sandbox_key sandbox_expires_at "
        "atualizado_em",
        ScoreEventModel: "id cpf_cliente origem",
        LimitRequestModel: "id cpf_cliente base_score score_event_id declaration_flags "
        "idempotency_key",
    }
    for model, names in exported.items():
        known = {*names.split(), *internal[model].split()}
        assert {column.key for column in model.__table__.columns} == known, model.__tablename__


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
    for _ in range(12):
        await decision_service.apply_interview(visitor.cpf, answers())
    body = (await client.get("/me/data", headers=visitor.headers)).json()
    assert (len(body["decisions"]), len(body["interviews"])) == (67, 12)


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


async def test_old_credentials_never_open_the_account_of_the_next_owner(
    client: AsyncClient,
) -> None:
    """Uma aba esquecida e um token guardam o CPF. Outra pessoa não pode abrir conta com ele agora."""
    ana = await new_visitor()
    other_tab, token = sign_in(ana.client), auth_service.create_token(ana.cpf)
    assert (await client.request("DELETE", "/me", headers=ana.headers)).status_code == 204

    bruno = {"nome": "Bruno Lima", "cpf": ana.cpf, "data_nascimento": "1991-01-01", "locale": "en"}
    refused = await client.post("/signup", json=bruno)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "cpf_rejected")
    with pytest.raises(SignupError, match="CPF"):
        # É por aqui que o cadastro da conversa passa.
        await signup_service.ensure_cpf_available(ana.cpf)

    assert (await client.get("/me/data", headers=other_tab.headers)).status_code == 404
    bearer = {"Authorization": f"Bearer {token}"}
    assert (await client.get("/credit/limit", headers=bearer)).status_code == 404


def test_deleted_cpf_is_free_again_when_the_last_credential_expires() -> None:
    clock = Clock()
    closed = ClosedAccounts(now=clock)
    closed.add("123.456.789-09")
    clock.now += get_settings().session_max_minutes * 60
    assert "12345678909" in closed
    clock.now += 1
    assert "12345678909" not in closed
    closed.add("98765432100")
    assert len(closed._closed_at) == 1


async def test_resending_the_login_after_deleting_brings_nothing_back(
    raw_client: AsyncClient,
) -> None:
    """O id de antes do login ainda responde a reenvios, e a resposta guardada tem o token."""
    before = (await raw_client.post("/unified/init")).json()["session_id"]
    login = {"session_id": before, "message": "15/05/1990", "client_message_id": "envio-do-login"}
    await raw_client.post("/unified/chat", json={"session_id": before, "message": TEST_CPF})
    signed_in = (await raw_client.post("/unified/chat", json=login)).json()
    assert signed_in["token"] and signed_in["user_name"] == "Maria"
    assert (await raw_client.post("/unified/chat", json=login)).json() == signed_in

    headers = {"X-Session-Id": signed_in["session_id"]}
    assert (await raw_client.request("DELETE", "/me", headers=headers)).status_code == 204
    again = (await raw_client.post("/unified/chat", json=login)).json()
    assert (again["authenticated"], again["user_name"], again["token"]) == (False, None, None)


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
