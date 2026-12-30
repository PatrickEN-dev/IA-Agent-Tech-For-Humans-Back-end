import logging

from src.i18n import t
from src.models.domain import Decision, Origin
from src.models.schemas import (
    CreditLimitResponse,
    LimitIncreaseRequest,
    LimitIncreaseResponse,
)
from src.policy.credit_policy import RULE_DECLARED_DATA
from src.services.decision_service import CreditStanding, DecisionResult, DecisionService
from src.utils import clock
from src.utils.cpf import mask_cpf
from src.utils.formatting import format_brl, format_date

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
        logger.info("Consulta de limite para %s", mask_cpf(cpf))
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
        result = await self._decisions.apply_increase(
            cpf, request.new_limit, idempotency_key=idempotency_key, origin=origin
        )
        decision = result.decision
        standing = await self._decisions.standing(cpf)

        # A entrevista só é oferecida a quem ela pode ajudar: quem já está no topo, ou acabou de
        # fazer uma, sairia dela com o mesmo teto ou com um score pior.
        offer_interview = decision.outcome == "denied" and standing.interview_can_help

        return LimitIncreaseResponse(
            cpf=cpf,
            requested_limit=request.new_limit,
            status=decision.outcome,
            current_limit=standing.client.limite_atual,
            max_limit_for_score=decision.ceiling,
            message=self._message(result, standing),
            offer_interview=offer_interview,
            interview_message=t("credit.offer_interview") if offer_interview else None,
            protocol=decision.protocol,
            counter_offer=standing.best_offer if decision.outcome == "denied" else None,
        )

    @staticmethod
    def _message(result: DecisionResult, standing: CreditStanding) -> str:
        decision = result.decision
        if decision.outcome != "denied" or standing.best_offer is None:
            return describe_increase(result)
        return t(
            "credit.denied_with_offer", **_amounts(decision), offer=format_brl(standing.best_offer)
        )


def describe_increase(result: DecisionResult) -> str:
    """O resultado de um pedido de aumento. O que oferecer em seguida é de quem chama."""
    decision = result.decision
    if result.status == "already_open":
        since = format_date(clock.to_br_date(decision.created_at))
        return t("credit.review_already_open", **_amounts(decision), date=since)
    if decision.outcome == "pending_review" and decision.rule_id == RULE_DECLARED_DATA:
        # O valor cabe no teto que acabamos de anunciar. O que falta é conferir a entrevista.
        return t("credit.pending_review_declared", **_amounts(decision))
    return t(f"credit.{decision.outcome}", **_amounts(decision))


def _amounts(decision: Decision) -> dict[str, str]:
    return {
        "requested": format_brl(decision.requested),
        "limit": format_brl(decision.limit_before),
        "ceiling": format_brl(decision.ceiling),
        "protocol": decision.protocol,
    }
