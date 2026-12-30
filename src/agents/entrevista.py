import logging

from src.i18n import t
from src.models.domain import Origin
from src.models.schemas import InterviewRequest, InterviewResponse
from src.policy.credit_policy import CREDIT_POLICY, FinancialProfile
from src.policy.explanation import Reason, describe_score_change
from src.services.decision_service import DecisionService, InterviewResult
from src.utils import clock
from src.utils.cpf import mask_cpf
from src.utils.formatting import format_brl, format_date

logger = logging.getLogger(__name__)


class InterviewAgent:
    """Recalcula o score a partir do perfil financeiro declarado e conta o que mudou.

    A entrevista mexe no score e no teto, nunca no limite: ele só sobe por um pedido que o
    cliente confirma e que fica registrado. A resposta diz o que mais pesou, porque decisão de
    crédito que o cliente não consegue entender é decisão que o banco não consegue defender.
    """

    def __init__(self, decision_service: DecisionService | None = None) -> None:
        self._decisions = decision_service or DecisionService()

    async def submit(
        self,
        cpf: str,
        request: InterviewRequest,
        *,
        idempotency_key: str | None = None,
        origin: Origin = "chat",
    ) -> InterviewResponse:
        profile = FinancialProfile(**request.model_dump())
        result = await self._decisions.apply_interview(
            cpf, profile, idempotency_key=idempotency_key, origin=origin
        )
        decision = result.decision
        logger.info("Entrevista concluida para %s (scored=%s)", mask_cpf(cpf), result.scored)

        points = CREDIT_POLICY.interview_points(profile)
        return InterviewResponse(
            cpf=cpf,
            previous_score=decision.score_before,
            new_score=decision.score_after,
            interview_score=points.total,
            score_factors={
                "renda_vs_despesas": round(float(points.income), 1),
                "tipo_de_emprego": points.employment,
                "dependentes": points.dependents,
                "dividas": points.debts,
            },
            current_limit=decision.limit_after,
            max_limit_for_score=decision.ceiling,
            recommendation=self._recommendation(result, profile),
            redirect_to="/credit/limit",
            scored=result.scored,
            next_interview_at=result.next_interview_at,
            protocol=decision.protocol,
        )

    @staticmethod
    def _recommendation(result: InterviewResult, profile: FinancialProfile) -> str:
        decision = result.decision
        previous, current = decision.score_before, decision.score_after
        limit = format_brl(decision.limit_after)
        next_date = format_date(clock.to_br_date(result.next_interview_at))
        if not result.scored:
            return t("interview.cooldown", date=next_date, score=current)

        head_key = "same" if current == previous else "up" if current > previous else "down"
        has_room = decision.ceiling > decision.limit_after
        room_key = "room" if has_room else "limit_same"
        sentences = [
            t(f"interview.head_{head_key}", previous=previous, new=current),
            describe_score_change(previous, current, profile),
            t(f"interview.{room_key}", limit=limit, ceiling=format_brl(decision.ceiling)),
        ]
        if has_room and decision.declaration is not None:
            # Dito agora, e não na hora do pedido: anunciar um teto novo e depois mandar para
            # análise o valor que cabe nele parece uma armadilha.
            sentences += [Reason(flag).text for flag in decision.declaration.flags]
        return " ".join(sentence for sentence in sentences if sentence)
