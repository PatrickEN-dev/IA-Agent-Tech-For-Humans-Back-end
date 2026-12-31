import logging
from typing import TypedDict

from src.country.document import mask_document
from src.i18n import t
from src.models.domain import Decision, Origin
from src.models.schemas import (
    CreditLimitResponse,
    LimitIncreaseRequest,
    LimitIncreaseResponse,
)
from src.policy.credit_policy import RULE_DECLARED_DATA, Evaluation, Outcome, RequestOutcome
from src.policy.explanation import explain, principal_reasons
from src.services.decision_service import (
    CreditStanding,
    DecisionResult,
    DecisionService,
    IncreasePreview,
    requested_amount,
)
from src.utils import clock
from src.utils.formatting import format_date, format_money

logger = logging.getLogger(__name__)


class CreditAgent:
    """Consulta de limite e pedido de aumento, em texto pronto para o cliente.

    O limite atual é o valor persistido do cliente, não o teto da faixa de score: são
    coisas diferentes, e confundi-las fazia um pedido "aprovado" não alterar nada. Quem
    decide e grava é o `DecisionService`; aqui só se escolhe o que dizer.
    """

    def __init__(self, decision_service: DecisionService | None = None) -> None:
        self._decisions = decision_service or DecisionService()

    async def get_limit(self, cpf: str) -> CreditLimitResponse:
        standing = await self._decisions.standing(cpf)
        logger.info("Consulta de limite para %s", mask_document(cpf))
        return CreditLimitResponse(
            cpf=cpf,
            current_limit=standing.client.limite_atual,
            max_limit_for_score=standing.ceiling,
            score=standing.client.score,
            standing=standing.standing,
            interview_can_help=standing.interview_can_help,
        )

    async def request_increase(
        self,
        cpf: str,
        request: LimitIncreaseRequest,
        *,
        idempotency_key: str | None = None,
        origin: Origin = "chat",
    ) -> LimitIncreaseResponse:
        """Decide o pedido confirmado. Sem a confirmação, diz o que ela daria e não grava nada.

        A conferência fica aqui, e não na rota, para que nenhum outro caminho até este método
        decida sem o sim do cliente.
        """
        if not request.confirm:
            preview = await self._decisions.preview_increase(cpf, request.new_limit)
            return self._preview(cpf, preview)

        result = await self._decisions.apply_increase(
            cpf,
            request.new_limit,
            idempotency_key=idempotency_key,
            origin=origin,
            expected_limit=request.seen_limit,
        )
        decision = result.decision
        standing = await self._decisions.standing(cpf)

        # A entrevista só é oferecida a quem ela pode ajudar: quem já está no topo, ou acabou de
        # fazer uma, sairia dela com o mesmo teto ou com um score pior.
        offer_interview = decision.outcome == "denied" and standing.interview_can_help

        return LimitIncreaseResponse(
            cpf=cpf,
            requested_limit=request.new_limit,
            status=_request_outcome(decision.outcome),
            current_limit=standing.client.limite_atual,
            max_limit_for_score=decision.ceiling,
            message=self._message(result, standing),
            offer_interview=offer_interview,
            interview_message=t("credit.offer_interview") if offer_interview else None,
            protocol=decision.protocol,
            counter_offer=standing.best_offer if decision.outcome == "denied" else None,
        )

    @staticmethod
    def _preview(cpf: str, preview: IncreasePreview) -> LimitIncreaseResponse:
        evaluation, standing = preview.evaluation, preview.standing
        denied = evaluation.outcome == "denied"
        offer_interview = denied and standing.interview_can_help
        return LimitIncreaseResponse(
            cpf=cpf,
            requested_limit=preview.requested,
            status="needs_confirmation",
            expected_outcome=_request_outcome(evaluation.outcome),
            current_limit=preview.limit_before,
            max_limit_for_score=evaluation.ceiling,
            message=describe_preview(preview),
            offer_interview=offer_interview,
            interview_message=t("credit.offer_interview") if offer_interview else None,
            counter_offer=standing.best_offer if denied else None,
        )

    @staticmethod
    def _message(result: DecisionResult, standing: CreditStanding) -> str:
        decision = result.decision
        names_reasons = bool(principal_reasons(decision))
        if decision.outcome != "denied" or standing.best_offer is None or names_reasons:
            return describe_increase(result)
        return t(
            "credit.denied_with_offer", **_amounts(decision), offer=format_money(standing.best_offer)
        )


def describe_preview(preview: IncreasePreview) -> str:
    """O que a confirmação faria, com as frases do cartão e da simulação do chat."""
    evaluation, waiting = preview.evaluation, preview.standing.open_review
    requested, limit = format_money(preview.requested), format_money(preview.limit_before)
    if evaluation.outcome == "already_covered":
        return t("credit.already_covered", requested=requested, limit=limit)
    if evaluation.outcome == "denied":
        ceiling = format_money(evaluation.ceiling)
        return t("credit.what_if.denied", requested=requested, ceiling=ceiling)
    if evaluation.outcome == "pending_review" and waiting is not None:
        # Só cabe um pedido por vez na fila: confirmar devolveria este, e não abriria outro.
        return describe_increase(DecisionResult(waiting, "already_open"))
    review = evaluation.outcome == "pending_review"
    summary = "action.summary.limit_increase_review" if review else "action.summary.limit_increase"
    return f"{t(summary, current=limit, proposed=requested)} {what_happens(evaluation)}"


def what_happens(evaluation: Evaluation) -> str:
    """O efeito de confirmar um pedido que passa ou que vai para análise."""
    if evaluation.outcome == "approved":
        return t("credit.will_approve")
    declared = evaluation.rule_id == RULE_DECLARED_DATA
    key = "credit.will_review_declared" if declared else "credit.will_review"
    return t(key, ceiling=format_money(evaluation.ceiling))


def describe_increase(result: DecisionResult) -> str:
    """O resultado de um pedido de aumento. O que oferecer em seguida é de quem chama."""
    decision = result.decision
    if result.status == "already_open":
        since = format_date(clock.date_here(decision.created_at))
        return t("credit.review_already_open", **_amounts(decision), date=since)
    if decision.outcome == "pending_review" and decision.rule_id == RULE_DECLARED_DATA:
        # O valor cabe no teto que acabamos de anunciar. O que falta é conferir a entrevista.
        return t("credit.pending_review_declared", **_amounts(decision))
    text = t(f"credit.{decision.outcome}", **_amounts(decision))
    if reasons := main_reasons(decision):
        return "\n\n".join([text, reasons, *_what_passes(decision)])
    return text


def describe_denial_with_card(decision: Decision) -> str:
    """A recusa no chat. Os motivos ficam no cartão, logo abaixo: nos dois lugares, a pessoa lia a mesma
    lista duas vezes antes de chegar à decisão.
    """
    text = t("credit.denied", **_amounts(decision))
    if not principal_reasons(decision):
        return text
    return "\n\n".join([text, *_what_passes(decision)])


def _what_passes(decision: Decision) -> list[str]:
    return [item.text for item in explain(decision).counterfactuals if item.code == "LOWER_AMOUNT"]


def main_reasons(decision: Decision) -> str:
    """Os motivos principais de uma recusa, em lista. Vazio onde o país não pede que ela os diga."""
    reasons = principal_reasons(decision)
    if not reasons:
        return ""
    return "\n".join([t("decision.main_reasons"), *(f"- {reason.label}" for reason in reasons)])


def _request_outcome(outcome: Outcome) -> RequestOutcome:
    """O tipo da política também cobre a entrevista, e um pedido de limite nunca termina como ela."""
    assert outcome != "scored" and outcome != "recorded_only"
    return outcome


class _Amounts(TypedDict):
    requested: str
    limit: str
    ceiling: str
    protocol: str


def _amounts(decision: Decision) -> _Amounts:
    return {
        "requested": format_money(requested_amount(decision)),
        "limit": format_money(decision.limit_before),
        "ceiling": format_money(decision.ceiling),
        "protocol": decision.protocol,
    }
