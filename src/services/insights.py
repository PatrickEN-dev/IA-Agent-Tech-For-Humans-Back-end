"""No máximo um aviso útil por vez, tirado do que o banco realmente sabe.

O banco desta demonstração não tem extrato nem compras, então não existe "você gastou 20% a
mais". O que existe é score, limite, pedidos e o que foi declarado, e cada aviso sai de uma
conta sobre isso.

Quem declarou dívida em aberto, ou gasta mais do que ganha, nunca recebe convite para mais
crédito. Sugerir limite maior a quem já está apertado é bom para a meta do banco e ruim para o
cliente.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from src.country import policy_for
from src.i18n import t
from src.models.domain import Decision
from src.policy.credit_policy import FinancialProfile
from src.services.decision_service import (
    CreditStanding,
    DecisionService,
    base_score_of,
    requested_amount,
)
from src.utils import clock
from src.utils.formatting import format_money

# Por quanto tempo a resposta de uma pessoa continua sendo novidade.
_RECENT = timedelta(days=7)


@dataclass(frozen=True)
class Insight:
    code: str
    message: str
    # Intenção que o front pode oferecer como botão, com os nomes do classificador.
    action: str | None = None


def is_stretched(profile: FinancialProfile | None) -> bool:
    """Declarou dívida em aberto, ou gasta mais do que ganha."""
    return profile is not None and (
        profile.tem_dividas or profile.despesas > profile.renda_mensal
    )


def pick_insight(
    standing: CreditStanding, decisions: list[Decision], now: datetime
) -> Insight | None:
    """O aviso mais importante para este cliente agora, ou nenhum.

    A ordem é de urgência para o cliente: a resposta que ele espera, o que está parado, o que
    pode mudar contra ele, e só por último uma oferta.
    """
    answered = _recent_answer(decisions, now)
    if answered is not None:
        return Insight(
            f"REVIEW_{'APPROVED' if answered.outcome == 'approved' else 'REJECTED'}",
            t(
                f"insight.review_{'approved' if answered.outcome == 'approved' else 'rejected'}",
                protocol=answered.protocol,
                requested=format_money(requested_amount(answered)),
            ),
            "explain_decision",
        )

    if standing.open_review is not None:
        waiting = standing.open_review
        message = t(
            "insight.review_open",
            protocol=waiting.protocol,
            requested=format_money(requested_amount(waiting)),
        )
        return Insight("REVIEW_OPEN", message, "request_status")

    client, policy = standing.client, policy_for(standing.client.country)
    if standing.standing == "above_ceiling":
        message = t(
            "insight.limit_above_ceiling",
            limit=format_money(client.limite_atual),
            ceiling=format_money(standing.ceiling),
        )
        return Insight("LIMIT_ABOVE_CEILING", message, "score_info")

    counted = standing.declaration.profile if standing.declaration else None
    latest = standing.latest_profile
    if counted and latest and counted.tem_dividas and latest.tem_dividas:
        # Só vale prometer estes pontos se a dívida pesou no score de hoje.
        swing = policy.debt_free_points - policy.in_debt_points
        points = policy.interview_weight * swing // 10
        return Insight("CLEAR_DEBTS_FIRST", t("insight.clear_debts_first", points=points))
    if is_stretched(counted) or is_stretched(latest):
        # Uma entrevista dentro dos 30 dias não muda o score, mas o que ela contou é verdade:
        # quem acabou de declarar uma dívida não pode ouvir que dá para pedir mais.
        return None

    if standing.best_offer is not None:
        message = t(
            "insight.room_to_grow",
            offer=format_money(standing.best_offer),
            limit=format_money(client.limite_atual),
        )
        return Insight("ROOM_TO_GROW", message, "request_increase")

    if standing.interview_can_help:
        best = policy.best_interview_score(base_score_of(client))
        message = t(
            "insight.interview_may_help",
            ceiling=format_money(standing.ceiling),
            best_ceiling=format_money(policy.ceiling_for(best)),
        )
        return Insight("INTERVIEW_MAY_HELP", message, "interview")
    return None


def _recent_answer(decisions: list[Decision], now: datetime) -> Decision | None:
    """A última palavra de uma pessoa, enquanto nenhuma decisão mais nova a tornou velha."""
    if not decisions:
        return None
    latest = max(decisions, key=lambda item: item.decided_at or item.created_at)
    if latest.decided_by != "analyst" or latest.decided_at is None:
        return None
    return latest if now - latest.decided_at <= _RECENT else None


class InsightService:
    def __init__(self, decision_service: DecisionService | None = None) -> None:
        self._decisions = decision_service or DecisionService()

    async def for_customer(self, cpf: str) -> Insight | None:
        standing = await self._decisions.standing(cpf)
        decisions = await self._decisions.list_decisions(cpf)
        return pick_insight(standing, decisions, clock.now_utc())
