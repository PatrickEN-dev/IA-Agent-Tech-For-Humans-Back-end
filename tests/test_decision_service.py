"""Decisões de crédito sob falha e sob concorrência.

O caminho feliz já funcionava. O que quebrava era o meio: a auditoria que falhava depois de o
limite subir, dois pedidos ao mesmo tempo, o clique duplo e a entrevista repetida.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from hypothesis import HealthCheck, given, settings

from src.db.unit_of_work import CreditUnit
from src.policy.credit_policy import (
    CREDIT_POLICY,
    FLAG_EXPENSES_IMPLAUSIBLE,
    FLAG_INCOME_JUMP,
    POLICY_VERSION,
)
from src.policy.explanation import explain
from src.services.auth_service import AuthService
from src.services.decision_service import DecisionService, new_protocol
from src.utils.exceptions import (
    ClientNotFoundError,
    DecisionNotFound,
    IdempotencyConflict,
    LimitChanged,
)
from tests.credit_helpers import (
    answers,
    clients,
    count_decisions,
    make_client,
    reload,
    travel_to,
)
from tests.test_explanation import refusable_cases

service = DecisionService()

DAY_ONE = datetime(2026, 12, 30, 15, tzinfo=UTC)


async def _fail(*_args, **_kwargs):
    raise RuntimeError("banco caiu no meio da escrita")


# --------------------------------------------------------------- atomicidade


async def test_limit_does_not_move_when_the_record_fails(monkeypatch) -> None:
    """O achado mais grave: limite em 15.000, zero linhas de auditoria e um "deu erro"."""
    client = await make_client()
    with monkeypatch.context() as broken:
        broken.setattr(CreditUnit, "add_decision", _fail)
        with pytest.raises(RuntimeError):
            await service.apply_increase(client.cpf, Decimal(15000))

    after = await reload(client)
    assert (after.limite_atual, after.version) == (8000, 0)
    assert await count_decisions(client.cpf) == 0

    # E o cliente pode tentar de novo.
    assert (await service.apply_increase(client.cpf, Decimal(15000))).decision.limit_after == 15000


@pytest.mark.parametrize("broken_step", ["save_client", "add_score_event", "add_decision"])
async def test_interview_is_all_or_nothing(monkeypatch, broken_step) -> None:
    client = await make_client(score=315, limit="500")
    with monkeypatch.context() as broken:
        broken.setattr(CreditUnit, broken_step, _fail)
        with pytest.raises(RuntimeError):
            await service.apply_interview(client.cpf, answers())

    assert (await reload(client)).score == 315
    assert await clients.list_score_events(client.cpf) == []
    assert await count_decisions(client.cpf) == 0


async def test_chat_failure_message_is_true(client: AsyncClient, monkeypatch) -> None:
    """Quando o chat diz que deu problema, o limite não mudou mesmo."""
    customer = await make_client()
    session_id = (await client.post("/unified/init")).json()["session_id"]
    for message in (customer.cpf, "18/04/1988"):
        payload = {"session_id": session_id, "message": message}
        await client.post("/unified/chat", json=payload)

    monkeypatch.setattr(CreditUnit, "add_decision", _fail)
    payload = {"session_id": session_id, "message": "quero aumentar meu limite para 15000"}
    answer = (await client.post("/unified/chat", json=payload)).json()
    assert "problema técnico" in answer["message"]
    assert (await reload(customer)).limite_atual == 8000


# --------------------------------------------------------------- concorrência


async def test_concurrent_increases_never_lose_an_approval() -> None:
    """15.000, 9.000 e 12.000 juntos: a aprovação de 15.000 se perdia em 14 de 20 rodadas."""
    for _ in range(5):
        client = await make_client()
        amounts = [Decimal(15000), Decimal(9000), Decimal(12000)]
        await asyncio.gather(*(service.apply_increase(client.cpf, a) for a in amounts))

        assert (await reload(client)).limite_atual == 15000
        history = list(reversed(await service.list_decisions(client.cpf)))
        assert len(history) == 3
        # A trilha encadeia: cada decisão parte de onde a anterior terminou, sem descer.
        assert history[0].limit_before == 8000
        for previous, following in zip(history, history[1:], strict=False):
            assert following.limit_before == previous.limit_after
            assert following.limit_after >= following.limit_before


async def test_interview_racing_an_increase_does_not_undo_it() -> None:
    """A entrevista leva 720 a 686: o teto cai para 8.000, que ainda cobre o pedido."""
    for _ in range(5):
        client = await make_client(limit="5000")
        await asyncio.gather(
            service.apply_interview(client.cpf, answers("9000", despesas="2000")),
            service.apply_increase(client.cpf, Decimal(8000)),
        )
        after = await reload(client)
        assert (after.score, after.limite_atual) == (686, 8000)


async def test_double_confirmation_scores_the_interview_once() -> None:
    client = await make_client(score=315, limit="500")
    results = await asyncio.gather(
        *(service.apply_interview(client.cpf, answers()) for _ in range(4))
    )
    assert sorted(result.scored for result in results) == [False, False, False, True]
    expected = CREDIT_POLICY.score_after(315, answers())
    assert (await reload(client)).score == expected


# --------------------------------------------------------------- idempotência


async def test_same_key_returns_the_same_decision() -> None:
    client = await make_client()
    first = await service.apply_increase(client.cpf, Decimal(9000), idempotency_key="acao-1")
    again = await service.apply_increase(client.cpf, Decimal(9000), idempotency_key="acao-1")
    assert (first.status, again.status) == ("created", "replayed")
    assert again.decision == first.decision
    assert await count_decisions(client.cpf) == 1


async def test_same_key_in_parallel_decides_once() -> None:
    client = await make_client()
    results = await asyncio.gather(
        *(
            service.apply_increase(client.cpf, Decimal(9000), idempotency_key="clique-duplo")
            for _ in range(8)
        )
    )
    assert len({result.decision.protocol for result in results}) == 1
    assert [result.status for result in results].count("created") == 1
    assert await count_decisions(client.cpf) == 1


async def test_replayed_interview_keeps_the_original_answer() -> None:
    client = await make_client(score=315, limit="500")
    first = await service.apply_interview(client.cpf, answers(), idempotency_key="e-1")
    again = await service.apply_interview(client.cpf, answers(), idempotency_key="e-1")
    assert again.scored and again.status == "replayed"
    assert again.decision.protocol == first.decision.protocol
    assert again.next_interview_at == first.next_interview_at


async def test_key_reused_for_another_request_is_an_error() -> None:
    client = await make_client()
    await service.apply_increase(client.cpf, Decimal(9000), idempotency_key="k")
    with pytest.raises(IdempotencyConflict):
        await service.apply_increase(client.cpf, Decimal(10000), idempotency_key="k")
    with pytest.raises(IdempotencyConflict):
        await service.apply_decrease(client.cpf, Decimal(9000), idempotency_key="k")


async def test_key_of_one_customer_never_opens_the_decision_of_another() -> None:
    one, other = await make_client(), await make_client()
    first = await service.apply_increase(one.cpf, Decimal(9000), idempotency_key="k")
    second = await service.apply_increase(other.cpf, Decimal(9000), idempotency_key="k")
    assert second.status == "created"
    assert second.decision.protocol != first.decision.protocol
    with pytest.raises(DecisionNotFound):
        await service.get_decision(other.cpf, first.decision.protocol)


async def test_confirmation_only_counts_for_the_limit_the_customer_saw() -> None:
    client = await make_client()
    await service.apply_increase(client.cpf, Decimal(9000))
    with pytest.raises(LimitChanged):
        await service.apply_increase(client.cpf, Decimal(10000), expected_limit=Decimal(8000))
    assert (await reload(client)).limite_atual == 9000


# -------------------------------------------------------------------- aumento


async def test_decision_record_is_complete() -> None:
    client = await make_client()
    made = (await service.apply_increase(client.cpf, Decimal(9000), origin="api")).decision
    stored = await service.get_decision(client.cpf, made.protocol.lower())
    assert stored == made
    assert (stored.limit_before, stored.limit_after, stored.requested) == (8000, 9000, 9000)
    assert (stored.score_before, stored.base_score, stored.ceiling) == (720, 720, 15000)
    assert (stored.policy_version, stored.rule_id) == (POLICY_VERSION, "R1-WITHIN-CEILING")
    assert (stored.decided_by, stored.origin) == ("policy", "api")
    assert stored.created_at.tzinfo is not None and stored.decided_at == stored.created_at


async def test_only_one_review_is_open_at_a_time() -> None:
    """Cinco pedidos iguais viravam cinco linhas em análise."""
    client = await make_client()
    results = await asyncio.gather(
        *(service.apply_increase(client.cpf, Decimal(20000)) for _ in range(5))
    )
    assert len({result.decision.protocol for result in results}) == 1
    assert sorted(result.status for result in results) == ["already_open"] * 4 + ["created"]
    waiting = results[0].decision
    assert (waiting.outcome, waiting.decided_at) == ("pending_review", None)

    # Outro valor também espera, mas o que cabe no teto continua sendo aprovado na hora.
    other = await service.apply_increase(client.cpf, Decimal(21000))
    assert (other.status, other.decision.requested) == ("already_open", 20000)
    assert (await service.apply_increase(client.cpf, Decimal(9000))).decision.outcome == "approved"


async def test_unknown_customer() -> None:
    with pytest.raises(ClientNotFoundError):
        await service.apply_increase("52998224725", Decimal(9000))


def test_protocol_format_and_year_in_brasilia() -> None:
    protocols = {new_protocol(datetime(2027, 1, 1, 2, tzinfo=UTC)) for _ in range(200)}
    assert len(protocols) == 200
    for protocol in protocols:
        prefix, year, code = protocol.split("-")
        # 1º de janeiro às 2h em UTC ainda é 31 de dezembro em Brasília.
        assert (prefix, year, len(code)) == ("BA", "2026", 6)
        assert not set(code) & set("01OILU")


# -------------------------------------------------------------------- redução


async def test_decrease_applies_and_can_be_undone() -> None:
    client = await make_client()
    lowered = (await service.apply_decrease(client.cpf, Decimal(3000))).decision
    assert (lowered.outcome, lowered.limit_before, lowered.limit_after) == ("approved", 8000, 3000)
    assert (await reload(client)).limite_atual == 3000
    assert (await service.apply_increase(client.cpf, Decimal(8000))).decision.limit_after == 8000


async def test_decrease_to_a_higher_value_changes_nothing() -> None:
    client = await make_client()
    result = await service.apply_decrease(client.cpf, Decimal(9000))
    assert result.decision.outcome == "already_covered"
    assert (await reload(client)).limite_atual == 8000


async def test_decrease_closes_a_waiting_increase() -> None:
    client = await make_client()
    waiting = (await service.apply_increase(client.cpf, Decimal(20000))).decision
    await service.apply_decrease(client.cpf, Decimal(3000))
    closed = await service.get_decision(client.cpf, waiting.protocol)
    assert closed.outcome == "denied"
    assert closed.reason_codes[-1] == "SUPERSEDED_BY_DECREASE"
    assert not closed.can_request_review
    assert (await service.standing(client.cpf)).open_review is None


# ----------------------------------------------------------------- entrevista


async def test_interview_changes_the_score_and_never_the_limit() -> None:
    """Roberto: score caiu de 580 para 508 e o limite subiu de 3.000 para 5.000."""
    client = await make_client(score=580, limit="3000")
    declared = answers("14000", "DESEMPREGADO", "1000", 0, True)
    result = await service.apply_interview(client.cpf, declared)
    after = await reload(client)
    assert after.score < 580
    assert after.limite_atual == 3000
    assert after.base_score == 580
    decision = result.decision
    assert (decision.kind, decision.limit_before, decision.limit_after) == ("interview", 3000, 3000)
    assert (decision.score_before, decision.score_after) == (580, after.score)


async def test_repeating_the_interview_does_not_farm_score() -> None:
    """Oito vezes a mesma frase levavam a Maria de 315 a 890 e de R$ 500 a R$ 25.000."""
    client = await make_client(score=315, limit="500")
    farming = answers("900000", "CLT", "1")
    first = await service.apply_interview(client.cpf, farming)
    for _ in range(7):
        assert not (await service.apply_interview(client.cpf, farming)).scored
    after = await reload(client)
    assert after.score == first.decision.score_after == 549
    assert after.limite_atual == 500

    # E o aumento que só existe por causa dela passa por uma pessoa.
    increase = (await service.apply_increase(client.cpf, Decimal(5000))).decision
    assert (increase.outcome, increase.rule_id) == ("pending_review", "R3-DECLARED-DATA-REVIEW")
    # O que o histórico já sustentava, não.
    assert (await service.apply_increase(client.cpf, Decimal(1000))).decision.outcome == "approved"


async def test_no_sequence_of_interviews_beats_the_best_single_one(monkeypatch) -> None:
    client = await make_client(score=315, limit="500")
    best = CREDIT_POLICY.best_interview_score(315)
    for month in range(6):
        travel_to(monkeypatch, DAY_ONE + timedelta(days=31 * month))
        result = await service.apply_interview(client.cpf, answers("5000", despesas="300"))
        assert result.scored
        assert (await reload(client)).score <= best


async def test_thirty_day_cooldown_boundary(monkeypatch) -> None:
    client = await make_client(score=500, limit="2000")
    travel_to(monkeypatch, DAY_ONE)
    first = await service.apply_interview(client.cpf, answers("5000", despesas="2000"))
    assert first.next_interview_at == DAY_ONE + timedelta(days=30)

    travel_to(monkeypatch, DAY_ONE + timedelta(days=30, seconds=-1))
    early = await service.apply_interview(client.cpf, answers("6000", despesas="2000"))
    assert not early.scored
    assert (early.decision.outcome, early.decision.rule_id) == (
        "already_covered",
        "I2-INTERVIEW-COOLDOWN",
    )
    assert early.next_interview_at == first.next_interview_at

    travel_to(monkeypatch, DAY_ONE + timedelta(days=30))
    later = await service.apply_interview(client.cpf, answers("6000", despesas="2000"))
    assert later.scored


async def test_income_jump_is_measured_against_the_interview_in_force(monkeypatch) -> None:
    client = await make_client(score=500, limit="2000")
    travel_to(monkeypatch, DAY_ONE)
    await service.apply_interview(client.cpf, answers("5000", despesas="2000"))
    # Um degrau no meio do caminho, que não conta, não serve de escada para o salto.
    travel_to(monkeypatch, DAY_ONE + timedelta(days=10))
    await service.apply_interview(client.cpf, answers("7400", despesas="3000"))
    travel_to(monkeypatch, DAY_ONE + timedelta(days=31))
    await service.apply_interview(client.cpf, answers("10000", despesas="700"))

    increase = (await service.apply_increase(client.cpf, Decimal(8000))).decision
    assert increase.outcome == "pending_review"
    assert increase.reason_codes == (FLAG_INCOME_JUMP,)


async def test_contradicting_declaration_during_the_cooldown_raises_a_flag() -> None:
    client = await make_client(score=500, limit="2000")
    await service.apply_interview(client.cpf, answers("6000", despesas="450"))
    assert (await service.standing(client.cpf)).best_offer == 8000
    await service.apply_interview(client.cpf, answers("6000", despesas="10"))
    decision = (await service.apply_increase(client.cpf, Decimal(8000))).decision
    assert decision.reason_codes == (FLAG_EXPENSES_IMPLAUSIBLE,)
    # A explicação relida do banco vê os mesmos alertas que a decisão viu.
    stored = await service.get_decision(client.cpf, decision.protocol)
    assert stored.declaration.flags == (FLAG_EXPENSES_IMPLAUSIBLE,)
    offers = {c.code: c.params for c in explain(stored).counterfactuals}
    assert offers["LOWER_AMOUNT"]["amount"] == 5000


# -------------------------------------------------------- consulta e simulação


@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(case=refusable_cases())
async def test_simulation_matches_the_real_decision(case) -> None:
    base, current, requested, declared = case
    client = await make_client(score=base, limit=str(current))
    simulated = await service.simulate(client.cpf, requested, declared)
    preview_before = await count_decisions(client.cpf)
    assert preview_before == 0, "simular não grava"

    interview = await service.apply_interview(client.cpf, declared)
    assert interview.decision.score_after == simulated.score_after
    assert interview.decision.ceiling == simulated.ceiling_after
    preview = await service.preview_increase(client.cpf, requested)
    decision = (await service.apply_increase(client.cpf, requested)).decision
    assert decision.outcome == simulated.outcome == preview.evaluation.outcome


async def test_standing_tells_what_is_worth_offering() -> None:
    fernanda = await service.standing((await make_client()).cpf)
    assert (fernanda.standing, fernanda.best_offer) == ("below_ceiling", 15000)

    patricia = await service.standing((await make_client(score=920, limit="50000")).cpf)
    assert (patricia.standing, patricia.best_offer) == ("at_ceiling", None)
    assert patricia.interview_can_help is False

    collapsed = await service.standing((await make_client(score=43, limit="50000")).cpf)
    assert (collapsed.standing, collapsed.best_offer) == ("above_ceiling", None)

    maria = await make_client(score=315, limit="1000")
    assert (await service.standing(maria.cpf)).interview_can_help is True
    await service.apply_interview(maria.cpf, answers())
    standing = await service.standing(maria.cpf)
    # Acabou de fazer uma: outra só contaria daqui a 30 dias.
    assert standing.interview_can_help is False and standing.next_interview_at is not None


# ----------------------------------------------------- valores que não existem


@pytest.mark.parametrize(
    "raw", ["Infinity", "1e400", "NaN", "14999.999999", "9000.005", "0", "-500", "1000000.01"]
)
async def test_api_refuses_values_that_are_not_money(client: AsyncClient, raw: str) -> None:
    customer = await make_client()
    headers = {
        "Authorization": f"Bearer {AuthService().create_token(customer.cpf)}",
        "Content-Type": "application/json",
    }
    response = await client.post(
        "/credit/request_increase", headers=headers, content=f'{{"new_limit": {raw}}}'
    )
    assert response.status_code == 422
    assert set(response.json()["detail"][0]) == {"loc", "msg", "type"}
    body = (
        f'{{"renda_mensal": {raw if raw != "0" else "-1"}, "despesas": 0, "tipo_emprego": "CLT", '
        '"num_dependentes": 0, "tem_dividas": false}'
    )
    response = await client.post("/interview/submit", headers=headers, content=body)
    assert response.status_code == 422
    assert await count_decisions(customer.cpf) == 0
