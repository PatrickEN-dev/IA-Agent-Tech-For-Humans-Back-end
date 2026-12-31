"""Análise humana: a fila tem alguém do outro lado, e a palavra final vale uma vez só."""

import asyncio
from decimal import Decimal

import pytest

from src.db.unit_of_work import CreditUnit, run_credit_unit
from src.i18n import use_locale
from src.policy.explanation import explain
from src.services.decision_service import DecisionService
from src.services.review_service import ReviewService
from src.utils.exceptions import (
    ClientNotFoundError,
    DecisionNotFound,
    ReviewAboveAuthority,
    ReviewAlreadyDecided,
    ReviewAlreadyOpen,
    ReviewNotAllowed,
    ReviewReasonRequired,
    ReviewReasonTooLong,
)
from tests.credit_helpers import answers, make_client, reload

decisions = DecisionService()
reviews = ReviewService()


async def waiting_case(requested: int = 20000):
    client = await make_client()
    decision = (await decisions.apply_increase(client.cpf, Decimal(requested))).decision
    assert decision.outcome == "pending_review"
    return client, decision


async def denied_case(requested: int = 2500):
    """Teto de 1.000: acima da faixa de análise automática, dentro da alçada de 3.000."""
    client = await make_client(score=315, limit="500")
    decision = (await decisions.apply_increase(client.cpf, Decimal(requested))).decision
    assert decision.outcome == "denied"
    return client, decision


async def test_approval_moves_the_limit_and_the_record_together() -> None:
    client, waiting = await waiting_case()
    decided = await reviews.approve(client.cpf, waiting.protocol, "  Cliente antiga,  sem atraso. ")

    stored = await decisions.get_decision(client.cpf, waiting.protocol)
    assert stored == decided
    assert (await reload(client)).limite_atual == stored.limit_after == 20000
    assert (stored.outcome, stored.decided_by) == ("approved", "analyst")
    assert stored.analyst_reason == "Cliente antiga, sem atraso."
    # A regra que mandou para análise continua no registro, com quem decidiu depois.
    assert stored.rule_id == "R2-REVIEW-BAND"
    assert stored.reason_codes == ("ABOVE_CEILING", "WITHIN_REVIEW_BAND", "ANALYST_APPROVED")
    assert stored.decided_at >= stored.created_at


async def test_rejection_keeps_the_limit() -> None:
    client, waiting = await waiting_case()
    decided = await reviews.reject(client.cpf, waiting.protocol, "Renda não comprovada")
    assert (decided.outcome, decided.limit_after) == ("denied", 8000)
    assert (await reload(client)).limite_atual == 8000
    # Uma pessoa já analisou: não volta para a mesma fila.
    assert not decided.can_request_review


@pytest.mark.parametrize(
    "reason", ["", "   ", "ok", None, "...", "-- !! --", "\u200b\u200b\u200b\u200b", "\u202e\u2066ab"]
)
async def test_reason_is_mandatory(reason) -> None:
    client, waiting = await waiting_case()
    with pytest.raises(ReviewReasonRequired):
        await reviews.approve(client.cpf, waiting.protocol, reason)
    assert (await reload(client)).limite_atual == 8000


async def test_reason_is_stored_as_written_or_not_at_all() -> None:
    client, waiting = await waiting_case()
    with pytest.raises(ReviewReasonTooLong) as error:
        await reviews.reject(client.cpf, waiting.protocol, "a" * 501)
    assert "500" in error.value.message
    decided = await reviews.reject(
        client.cpf, waiting.protocol, "Renda\u202e não\n\ncomprovada\u200b 😀 " + "a" * 400
    )
    assert decided.analyst_reason == "Renda não comprovada 😀 " + "a" * 400


# Teto de hoje e alçada de três vezes ele.
@pytest.mark.parametrize(
    ("score", "limit", "requested", "allowed"),
    [
        (315, "500", "2000", True),
        (315, "500", "3000", True),
        (315, "500", "3000.01", False),
        (315, "500", "15000", False),
        (920, "50000", "150000", True),
        (920, "50000", "1000000", False),
    ],
)
async def test_analyst_has_a_limit_too(score, limit, requested, allowed) -> None:
    """Contestar uma recusa de 900.000 e ter alguém que clica em aprovar liberava 900.000."""
    client = await make_client(score=score, limit=limit)
    denied = (await decisions.apply_increase(client.cpf, Decimal(requested))).decision
    await reviews.request_review(client.cpf, denied.protocol)
    if allowed:
        decided = await reviews.approve(client.cpf, denied.protocol, "Conferido")
        assert (await reload(client)).limite_atual == decided.limit_after == Decimal(requested)
        return
    with pytest.raises(ReviewAboveAuthority) as error:
        await reviews.approve(client.cpf, denied.protocol, "Conferido")
    assert (error.value.code, error.value.status_code) == ("above_authority", 409)
    assert (await reload(client)).limite_atual == Decimal(limit)
    # Continua na fila, e recusar está sempre ao alcance de quem analisa.
    rejected = await reviews.reject(client.cpf, denied.protocol, "Acima da alçada")
    assert rejected.outcome == "denied"


async def test_authority_follows_the_score_of_today() -> None:
    """Pediu com score 720. Quando a pessoa abre o caso, uma entrevista ruim já o derrubou."""
    client, waiting = await waiting_case(20000)
    await decisions.apply_interview(client.cpf, answers("0", "DESEMPREGADO", "3000", 3, True))
    score = (await reload(client)).score
    assert score == 432
    with use_locale("pt-BR"):
        dossier = {i.label: i.value for i in (await reviews.list_cases(client.cpf))[0].dossier}
    assert dossier["Score no pedido"].startswith("720 ")
    assert dossier["Score hoje"] == "432"
    assert dossier["Você pode aprovar até"] == "R$ 9.000,00"
    with pytest.raises(ReviewAboveAuthority):
        await reviews.approve(client.cpf, waiting.protocol, "Aprovado")


async def test_open_case_never_falls_off_the_queue() -> None:
    """A fila lia as cinquenta decisões mais novas: pedir centavos escondia o caso em aberto."""
    client, waiting = await waiting_case()
    for _ in range(51):
        await decisions.apply_increase(client.cpf, Decimal(10))
    assert [c.decision.protocol for c in await reviews.list_cases(client.cpf)] == [waiting.protocol]
    case = await reviews.get_case(client.cpf, waiting.protocol)
    with use_locale("en"):
        dossier = {i.label: i.value for i in (await reviews.list_cases(client.cpf))[0].dossier}
    assert case.decision.protocol == waiting.protocol
    assert dossier["Other increase requests"] == "51 requests"


async def test_denial_overtaken_by_the_limit_has_nothing_to_contest() -> None:
    client = await make_client(score=315, limit="500")
    smaller = (await decisions.apply_increase(client.cpf, Decimal(1500))).decision
    larger = (await decisions.apply_increase(client.cpf, Decimal(2000))).decision
    await reviews.request_review(client.cpf, larger.protocol)
    await reviews.approve(client.cpf, larger.protocol, "Conferido")
    with pytest.raises(ReviewNotAllowed):
        await reviews.request_review(client.cpf, smaller.protocol)


async def test_two_analysts_at_once_decide_once() -> None:
    for _ in range(5):
        client, waiting = await waiting_case()
        results = await asyncio.gather(
            reviews.approve(client.cpf, waiting.protocol, "Aprovado por mim"),
            reviews.reject(client.cpf, waiting.protocol, "Recusado por mim"),
            return_exceptions=True,
        )
        failures = [result for result in results if isinstance(result, Exception)]
        assert [type(failure) for failure in failures] == [ReviewAlreadyDecided]
        assert (failures[0].code, failures[0].status_code) == ("already_decided", 409)

        stored = await decisions.get_decision(client.cpf, waiting.protocol)
        expected = 20000 if stored.outcome == "approved" else 8000
        assert (await reload(client)).limite_atual == stored.limit_after == expected


async def test_failed_approval_changes_nothing(monkeypatch) -> None:
    client, waiting = await waiting_case()

    async def broken(*_args, **_kwargs):
        raise RuntimeError("banco caiu")

    with monkeypatch.context() as patch:
        patch.setattr(CreditUnit, "move_decision", broken)
        with pytest.raises(RuntimeError):
            await reviews.approve(client.cpf, waiting.protocol, "Aprovado")
    assert (await reload(client)).limite_atual == 8000
    assert (await decisions.get_decision(client.cpf, waiting.protocol)).is_open_review


async def test_approval_never_lowers_a_limit_raised_meanwhile() -> None:
    client, waiting = await waiting_case(16000)
    await decisions.apply_increase(client.cpf, Decimal(15000))
    decided = await reviews.approve(client.cpf, waiting.protocol, "Tudo certo")
    # O registro encadeia no limite que valia na hora da análise, não no do pedido.
    assert (decided.limit_before, decided.limit_after) == (15000, 16000)

    client, waiting = await waiting_case(16000)
    moved = await reload(client)
    # Nenhum caminho de hoje deixa o limite passar de um pedido aberto. Se um dia deixar,
    # aprovar o pedido velho não pode tirar dinheiro do cliente.
    await run_credit_unit(lambda unit: unit.save_client(moved, limit=Decimal(18000)))
    decided = await reviews.approve(client.cpf, waiting.protocol, "Tudo certo")
    assert decided.limit_after == (await reload(client)).limite_atual == 18000


async def test_customer_can_contest_a_denial() -> None:
    client, denied = await denied_case()
    assert denied.can_request_review
    reopened = await reviews.request_review(client.cpf, denied.protocol, "Troquei de emprego")
    assert (reopened.outcome, reopened.customer_reason) == ("pending_review", "Troquei de emprego")
    assert reopened.reason_codes[-1] == "CUSTOMER_REQUESTED_REVIEW"
    # Pedir de novo não abre outro caso nem dá erro.
    again = await reviews.request_review(client.cpf, denied.protocol)
    assert again.protocol == denied.protocol

    case = (await reviews.list_cases(client.cpf))[0]
    values = [item.value for item in case.dossier]
    assert "Troquei de emprego" in values

    await reviews.approve(client.cpf, denied.protocol, "Contrato novo conferido")
    assert (await reload(client)).limite_atual == 2500


async def test_only_one_review_open_even_when_contesting() -> None:
    client, first = await denied_case()
    second = (await decisions.apply_increase(client.cpf, Decimal(3000))).decision
    results = await asyncio.gather(
        reviews.request_review(client.cpf, first.protocol),
        reviews.request_review(client.cpf, second.protocol),
        return_exceptions=True,
    )
    assert sorted(type(result).__name__ for result in results) == ["Decision", "ReviewAlreadyOpen"]
    assert len(await reviews.list_cases(client.cpf)) == 1
    with pytest.raises(ReviewAlreadyOpen):
        loser = first if isinstance(results[0], ReviewAlreadyOpen) else second
        await reviews.request_review(client.cpf, loser.protocol)


async def test_approved_decision_cannot_be_sent_to_review() -> None:
    client = await make_client()
    approved = (await decisions.apply_increase(client.cpf, Decimal(9000))).decision
    with pytest.raises(ReviewNotAllowed):
        await reviews.request_review(client.cpf, approved.protocol)


async def test_customer_can_withdraw_a_waiting_request() -> None:
    client, waiting = await waiting_case()
    closed = await reviews.withdraw(client.cpf, waiting.protocol)
    assert closed.reason_codes[-1] == "WITHDRAWN_BY_CUSTOMER"
    assert await reviews.list_cases(client.cpf) == []
    assert explain(closed).counterfactuals == ()
    with pytest.raises(ReviewAlreadyDecided):
        await reviews.approve(client.cpf, waiting.protocol, "Tarde demais")
    # A vaga na fila foi liberada.
    assert (await decisions.apply_increase(client.cpf, Decimal(20000))).status == "created"


async def test_cases_never_cross_customers() -> None:
    client, waiting = await waiting_case()
    stranger = await make_client()
    assert await reviews.list_cases(stranger.cpf) == []
    for action in (reviews.approve, reviews.reject):
        with pytest.raises(DecisionNotFound):
            await action(stranger.cpf, waiting.protocol, "Não é meu cliente")
    with pytest.raises(DecisionNotFound):
        await reviews.request_review(stranger.cpf, waiting.protocol)
    with pytest.raises(ClientNotFoundError):
        await reviews.list_cases("52998224725")


async def test_dossier_has_only_facts_the_bank_knows() -> None:
    client = await make_client()
    await decisions.apply_increase(client.cpf, Decimal(20000))
    with use_locale("pt-BR"):
        dossier = {i.label: i.value for i in (await reviews.list_cases(client.cpf))[0].dossier}
    assert dossier == {
        "Valor pedido": "R$ 20.000,00",
        "Limite no pedido": "R$ 8.000,00",
        "Score no pedido": "720 (base 720), teto R$ 15.000,00",
        "Você pode aprovar até": "R$ 45.000,00",
        "Entrevista": "Nenhuma: o score vem só do histórico",
        "Outros pedidos de aumento": "0 pedidos",
    }


async def test_dossier_shows_declared_data_and_alerts_in_english() -> None:
    client = await make_client(score=500, limit="2000")
    await decisions.apply_interview(client.cpf, answers("8000", "APOSENTADO", "100", 1))
    await decisions.apply_increase(client.cpf, Decimal(8000))
    with use_locale("en"):
        case = (await reviews.list_cases(client.cpf))[0]
    dossier = {item.label: item.value for item in case.dossier}
    assert dossier["Declared income"] == "R$ 8,000.00"
    assert dossier["Type of work"] == "Retired"
    assert dossier["Declarations on record"] == "1 interview"
    assert dossier["Interview"].endswith("declared and not verified")
    assert dossier["Alert"].startswith("The expenses you declared are very low")
    assert case.customer_name == "Fernanda Teste"


async def test_decided_cases_are_listed_only_on_request() -> None:
    client, waiting = await waiting_case()
    await reviews.reject(client.cpf, waiting.protocol, "Sem comprovação")
    assert await reviews.list_cases(client.cpf) == []
    decided = await reviews.list_cases(client.cpf, include_decided=True)
    assert [case.decision.protocol for case in decided] == [waiting.protocol]
    found = await reviews.get_case(client.cpf, waiting.protocol)
    assert found.decision.analyst_reason == "Sem comprovação"
