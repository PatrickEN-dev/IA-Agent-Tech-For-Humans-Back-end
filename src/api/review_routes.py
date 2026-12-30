"""A mesa do analista.

Em um banco de verdade, quem analisa é outra pessoa, com outro login. Aqui o visitante faz os
dois papéis, e por isso só enxerga os casos da própria conta: a fila sai do CPF da sessão dele.
"""

from fastapi import APIRouter, Depends

from src.api.conversation_routes import CurrentCustomer, CurrentSession
from src.api.dependencies import answer_in_language_of, never_cache, require_demo_mode
from src.api.services import review_service
from src.conversation.session import Session
from src.i18n import t, use_locale
from src.models.credit_schemas import (
    DecisionView,
    ReviewCaseList,
    ReviewCaseView,
    ReviewDecisionRequest,
)
from src.models.domain import Decision
from src.utils.formatting import format_brl

router = APIRouter(prefix="/review", dependencies=[Depends(require_demo_mode), Depends(never_cache)])


@router.get("/cases", response_model=ReviewCaseList)
async def list_cases(cpf: CurrentCustomer) -> ReviewCaseList:
    """Os casos que ainda esperam resposta."""
    cases = await review_service.list_cases(cpf)
    return ReviewCaseList(items=[ReviewCaseView.of_case(case) for case in cases])


@router.post("/cases/{protocol}", response_model=ReviewCaseView)
async def decide_case(
    protocol: str, payload: ReviewDecisionRequest, cpf: CurrentCustomer, session: CurrentSession
) -> ReviewCaseView:
    answer_in_language_of(payload)
    decide = review_service.approve if payload.decision == "approve" else review_service.reject
    _tell_the_customer(session, await decide(cpf, protocol, payload.reason))
    return ReviewCaseView.of_case(await review_service.get_case(cpf, protocol))


def _tell_the_customer(session: Session, decision: Decision) -> None:
    """Põe a resposta na conversa, que é onde o cliente a espera.

    A tela consulta a conversa enquanto há um caso aberto. O texto sai no idioma da conversa, que
    pode não ser o da tela do analista.
    """
    with use_locale(session.locale):
        text = t(
            f"review.answer.{'approved' if decision.outcome == 'approved' else 'rejected'}",
            requested=format_brl(decision.requested),
            limit_before=format_brl(decision.limit_before),
            limit_after=format_brl(decision.limit_after),
            reason=decision.analyst_reason,
            protocol=decision.protocol,
        )
        session.add_message("assistant", text, decision=DecisionView.of(decision))
