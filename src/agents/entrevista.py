import logging

from src.conversation.actions import describe_profile
from src.country import policy_for, policy_for_version
from src.country.document import mask_document
from src.i18n import t
from src.models.domain import Origin
from src.models.schemas import InterviewResponse, InterviewSubmission
from src.policy.credit_policy import CreditPolicy, FinancialProfile
from src.policy.explanation import Reason, describe_score_change
from src.services.decision_service import DecisionService, InterviewPreview, InterviewResult
from src.utils import clock
from src.utils.formatting import format_date, format_money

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
        request: InterviewSubmission,
        *,
        idempotency_key: str | None = None,
        origin: Origin = "chat",
    ) -> InterviewResponse:
        """Recalcula o score confirmado. Sem a confirmação, diz o que ela daria e não grava nada."""
        profile = FinancialProfile(**request.model_dump(exclude={"confirm"}))
        if not request.confirm:
            return self._preview(cpf, await self._decisions.preview_interview(cpf, profile))

        result = await self._decisions.apply_interview(
            cpf, profile, idempotency_key=idempotency_key, origin=origin
        )
        decision = result.decision
        policy = policy_for_version(decision.policy_version)
        logger.info("Entrevista concluida para %s (scored=%s)", mask_document(cpf), result.scored)

        return InterviewResponse(
            cpf=cpf,
            status="scored" if result.scored else "recorded_only",
            previous_score=decision.score_before,
            new_score=decision.score_after,
            interview_score=policy.interview_points(profile).total,
            score_factors=_factors(profile, policy),
            current_limit=decision.limit_after,
            max_limit_for_score=decision.ceiling,
            recommendation=describe_interview(result),
            redirect_to="/credit/limit",
            scored=result.scored,
            next_interview_at=result.next_interview_at,
            protocol=decision.protocol,
        )

    @staticmethod
    def _preview(cpf: str, preview: InterviewPreview) -> InterviewResponse:
        return InterviewResponse(
            cpf=cpf,
            status="needs_confirmation",
            previous_score=preview.client.score,
            new_score=preview.new_score,
            interview_score=preview.interview_score,
            score_factors=_factors(preview.profile, policy_for(preview.client.country)),
            current_limit=preview.client.limite_atual,
            max_limit_for_score=preview.ceiling,
            recommendation=describe_preview(preview),
            redirect_to="/interview/submit",
            scored=preview.scored,
            next_interview_at=preview.next_interview_at,
        )


def _factors(profile: FinancialProfile, policy: CreditPolicy) -> dict[str, float]:
    points = policy.interview_points(profile)
    asked = {"dependentes": points.dependents} if policy.asks_dependents else {}
    return {
        "renda_vs_despesas": round(float(points.income), 1),
        "tipo_de_emprego": points.employment,
        **asked,
        "dividas": points.debts,
    }


def describe_preview(preview: InterviewPreview) -> str:
    """O que a confirmação faria: o mesmo resumo do cartão do chat, ou por que não conta hoje."""
    if not preview.scored:
        next_date = format_date(clock.date_here(preview.next_interview_at))
        return t("interview.intro_cooldown", date=next_date)
    summary = t("action.summary.profile_update", answers=describe_profile(preview.profile))
    # O mesmo aviso que viria depois de gravar: antes do sim ele ainda serve para corrigir a resposta.
    warns = preview.ceiling > preview.client.limite_atual
    warnings = [Reason(flag).text for flag in preview.flags] if warns else []
    return "\n\n".join([summary, *warnings])


def describe_interview(result: InterviewResult) -> str:
    """O que mais pesou no score e onde isso deixa o limite. O chat e a API dizem o mesmo."""
    decision = result.decision
    if not result.scored:
        next_date = format_date(clock.date_here(result.next_interview_at))
        return t("interview.cooldown", date=next_date, score=decision.score_after)

    declared = decision.declaration
    assert declared is not None
    limit, ceiling = decision.limit_after, decision.ceiling
    room_key = "room" if ceiling > limit else "above_ceiling" if ceiling < limit else "limit_same"
    sentences = [
        describe_score_change(
            decision.score_before,
            decision.score_after,
            declared.profile,
            policy_for_version(decision.policy_version),
        ),
        t(f"interview.{room_key}", limit=format_money(limit), ceiling=format_money(ceiling)),
    ]
    facts = " ".join(sentence for sentence in sentences if sentence)
    # Dito agora, e não na hora do pedido: anunciar um teto novo e depois mandar para análise o valor
    # que cabe nele parece uma armadilha. Em outro parágrafo: o site troca o primeiro pelo cartão.
    warnings = [Reason(flag).text for flag in declared.flags] if ceiling > limit else []
    return "\n\n".join([facts, *warnings])
