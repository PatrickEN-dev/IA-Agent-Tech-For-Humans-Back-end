"""O JSON que sai para o front: as chaves do contrato, com dinheiro em número."""

import json
from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.i18n import use_locale
from src.models.credit_schemas import (
    DecisionView,
    ReviewCaseView,
    SimulateRequest,
    SimulationView,
)
from src.policy.credit_policy import FinancialProfile
from src.services.decision_service import DecisionService
from src.services.review_service import ReviewService
from tests.credit_helpers import answers, make_client

decisions = DecisionService()

DECISION_KEYS = {
    "protocol", "kind", "outcome", "requested", "limit_before", "limit_after", "score_before",
    "score_after", "ceiling", "review_limit", "policy_version", "rule_id", "decided_by",
    "analyst_reason", "origin", "created_at", "reasons", "factors", "counterfactuals", "can_request_review",
    "country", "currency", "principal_reasons",
}  # fmt: skip


def as_json(view) -> dict:
    return json.loads(view.model_dump_json())


@pytest.mark.parametrize("locale", ["pt-BR", "en"])
async def test_decision_json(locale) -> None:
    client = await make_client(score=315, limit="500")
    decision = (await decisions.apply_increase(client.cpf, Decimal("20000.50"))).decision
    with use_locale(locale):
        body = as_json(DecisionView.of(decision))
    assert body.keys() == DECISION_KEYS
    assert (body["requested"], body["limit_before"], body["ceiling"]) == (20000.5, 500, 1000)
    # Cliente do seed, sem entrevista: não há composição do score para mostrar.
    assert body["factors"] == []
    assert body["counterfactuals"][0].keys() == {"code", "text", "reachable"}
    assert body["created_at"].endswith("Z")
    assert body["can_request_review"] is True
    # CPF não viaja na decisão.
    assert client.cpf not in json.dumps(body)


async def test_same_decision_reads_in_both_languages() -> None:
    client = await make_client()
    decision = (await decisions.apply_increase(client.cpf, Decimal(20000))).decision
    with use_locale("pt-BR"):
        portuguese = DecisionView.of(decision).reasons
    with use_locale("en"):
        english = DecisionView.of(decision).reasons
    assert [r.code for r in portuguese] == [r.code for r in english]
    assert all(p.text != e.text for p, e in zip(portuguese, english, strict=True))


async def test_interview_decision_has_no_amount() -> None:
    client = await make_client(score=500, limit="2000")
    decision = (await decisions.apply_interview(client.cpf, answers())).decision
    body = as_json(DecisionView.of(decision))
    assert (body["kind"], body["outcome"], body["requested"]) == ("interview", "scored", None)
    assert body["factors"][0] == {
        "code": "history", "label": "Histórico com o banco", "points": 300, "max_points": 600
    }  # fmt: skip
    assert abs(sum(factor["points"] for factor in body["factors"]) - body["score_after"]) <= 1


async def test_review_case_json() -> None:
    client = await make_client()
    await decisions.apply_increase(client.cpf, Decimal(20000))
    case = (await ReviewService().list_cases(client.cpf))[0]
    body = as_json(ReviewCaseView.of_case(case))
    assert body.keys() == DECISION_KEYS | {"customer_name", "dossier", "authority"}
    assert body["authority"] == 45000
    assert all(item.keys() == {"label", "value"} for item in body["dossier"])
    assert client.cpf not in json.dumps(body)


async def test_simulation_json() -> None:
    client = await make_client(score=315, limit="500")
    request = SimulateRequest.model_validate(
        {
            "requested_limit": 5000,
            "profile": {
                "renda_mensal": 8000,
                "tipo_emprego": "APOSENTADO",
                "despesas": 3000.5,
                "num_dependentes": 0,
                "tem_dividas": False,
            },
        }
    )
    profile = FinancialProfile(**request.profile.model_dump())
    result = await decisions.simulate(client.cpf, request.requested_limit, profile)
    body = as_json(SimulationView.of(result))
    assert body.keys() == {
        "score_now", "score_after", "ceiling_now", "ceiling_after", "review_limit", "outcome",
        "factors", "next_band", "best_case", "counterfactuals", "country", "currency",
    }  # fmt: skip
    assert (body["score_now"], body["ceiling_now"]) == (315, 1000)
    assert body["next_band"].keys() == {"score", "limit", "points_missing"}
    assert body["best_case"] == {"score": 549, "ceiling": 5000}


@pytest.mark.parametrize("bad", ["Infinity", "NaN", 0, -1, 9000.005, 1_000_000.01])
def test_simulation_refuses_what_is_not_money(bad) -> None:
    with pytest.raises(ValidationError):
        SimulateRequest.model_validate({"requested_limit": bad})


def test_simulation_of_nothing_is_allowed() -> None:
    assert SimulateRequest().requested_limit is None
