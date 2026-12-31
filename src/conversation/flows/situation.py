"""Em que pé o cliente está, dito a partir do registro: o que houve hoje, se é definitivo e o que vem agora.

"E agora?", "essa é a resposta final?" e "resume o que eu fiz" pedem a mesma coisa de jeitos diferentes:
os fatos da conta, curtos, e os caminhos que existem de verdade. Nada aqui sai da memória da conversa.
"""

from collections.abc import Sequence

from src.conversation.actions import ProposedAction, describe_action
from src.conversation.flows.credit_offers import (
    counter_offer,
    describe_waiting,
    review_offer,
)
from src.conversation.session import Session
from src.i18n import t
from src.models.domain import Decision, SupportCase
from src.policy.credit_policy import CLOSED_BY_CUSTOMER
from src.services.decision_service import CreditStanding, requested_amount
from src.utils import clock
from src.utils.formatting import format_date, format_money

# Um resumo curto. O que passar disto vira uma contagem.
_LINES_SHOWN = 8


def is_a_denial(decision: Decision | None) -> bool:
    """Uma recusa de verdade: o pedido que o próprio cliente encerrou também fica como negado."""
    return (
        decision is not None
        and decision.kind == "limit_increase"
        and decision.outcome == "denied"
        and CLOSED_BY_CUSTOMER.isdisjoint(decision.reason_codes)
    )


# --------------------------------------------------------------------- os caminhos


def ways_forward(standing: CreditStanding, last: Decision | None) -> str:
    """Só os caminhos que podem dar em algo hoje. Prometer uma revisão sem alçada seria empurrar a espera."""
    ways: list[str] = []
    if counter_offer(standing) is not None and standing.best_offer is not None:
        ways.append(t("next.raise", offer=format_money(standing.best_offer)))
    if last is not None and is_a_denial(last) and review_offer(last, standing) is not None:
        ways.append(t("next.review"))
    if standing.interview_can_help:
        ways.append(t("next.interview"))
    if ways:
        return "\n".join([t("next.you_can"), *(f"- {way}" for way in ways)])
    if standing.next_interview_at is not None:
        date = format_date(clock.date_here(standing.next_interview_at))
        return t("next.none_until", date=date)
    return t("next.none")


def next_steps(headline: str | None, standing: CreditStanding, last: Decision | None) -> str:
    """ "E agora?": onde a pessoa está e o que ela pode fazer a partir daí.

    `headline` conta a última decisão, e é de quem sabe escrevê-la.
    """
    limit = standing.client.limite_atual
    if standing.open_review is not None:
        return f"{describe_waiting(standing.open_review, limit)}\n\n{t('next.just_wait')}"
    if last is None or headline is None:
        lead = t("next.nothing_asked", limit=format_money(limit))
    elif last.limit_after != last.limit_before:
        # O que mudou já vale. O caminho de volta é a única coisa que falta dizer.
        return f"{headline}\n\n{t('next.in_force')}"
    else:
        lead = headline
    return f"{lead}\n\n{ways_forward(standing, last)}"


def is_it_final(
    standing: CreditStanding, last: Decision | None, card: ProposedAction | None
) -> str:
    if card is not None:
        return t("final.card")
    if standing.open_review is not None:
        waiting = describe_waiting(standing.open_review, standing.client.limite_atual)
        return f"{t('final.waiting')} {waiting}"
    if last is not None and is_a_denial(last):
        by_a_person = last.analyst_reason is not None
        key = "final.denied_by_a_person" if by_a_person else "final.denied"
        lead = t(key, requested=format_money(requested_amount(last)))
    else:
        lead = t("final.limit", limit=format_money(standing.client.limite_atual))
    return f"{lead}\n\n{ways_forward(standing, last)}"


def why_not_more(standing: CreditStanding, card: ProposedAction | None) -> str:
    """Sem uma recusa para explicar: o valor é o que ele pediu, ou o que ele já tem."""
    client, ceiling = standing.client, format_money(standing.ceiling)
    if card is not None and card.type == "limit_increase" and card.proposed is not None:
        proposed, most = format_money(card.proposed), standing.best_offer
        if card.proposed > standing.ceiling:
            return t("why_not_more.card_review", proposed=proposed, score=client.score, ceiling=ceiling)
        # Com uma declaração a conferir, o que sai na hora para antes do teto: quem diz é a política.
        if most is None or card.proposed > most:
            return t("why_not_more.card_declared", proposed=proposed, ceiling=ceiling)
        if most < standing.ceiling:
            offer = format_money(most)
            return t("why_not_more.card_held", proposed=proposed, offer=offer, ceiling=ceiling)
        return t("why_not_more.card", proposed=proposed, score=client.score, ceiling=ceiling)
    below = client.limite_atual < standing.ceiling
    key = "why_not_more.limit" if below else "why_not_more.at_ceiling"
    limit = format_money(client.limite_atual)
    return t(key, limit=limit, score=client.score, ceiling=ceiling)


# ---------------------------------------------------------------------- o resumo


def recap(
    session: Session,
    standing: CreditStanding,
    decisions: Sequence[Decision],
    cases: Sequence[SupportCase],
    card: ProposedAction | None,
) -> str:
    """O que esta pessoa fez hoje, na ordem em que fez, e como a conta ficou."""
    today = clock.today_here()
    events = [
        (item.created_at, _line_of(item))
        for item in decisions
        if clock.date_here(item.created_at) == today
    ]
    events += [
        (case.created_at, _line_of_case(case))
        for case in cases
        if clock.date_here(case.created_at) == today
    ]
    lines = [line for _, line in sorted(events, key=lambda event: event[0])]
    hidden = len(lines) - _LINES_SHOWN
    if hidden > 0:
        lines = [t("recap.earlier", count=hidden), *lines[hidden:]]
    if card is not None and card.type != "profile_update":
        lines.append(t("recap.card", summary=describe_action(card)))
    elif session.has_answers("interview"):
        lines.append(t("recap.interview_open"))

    limit, score = format_money(standing.client.limite_atual), standing.client.score
    if not lines:
        return t("recap.nothing", limit=limit, score=score)
    listed = "\n".join(f"- {line}" for line in lines)
    return f"{t('recap.today')}\n{listed}\n\n{t('recap.now', limit=limit, score=score)}"


def _line_of(decision: Decision) -> str:
    if decision.kind == "interview":
        key = "recap.interview" if decision.outcome == "scored" else "recap.interview_saved"
        return t(key, before=decision.score_before, after=decision.score_after)
    if decision.kind == "limit_decrease":
        return t(
            "recap.lowered",
            before=format_money(decision.limit_before),
            after=format_money(decision.limit_after),
        )
    closed = not CLOSED_BY_CUSTOMER.isdisjoint(decision.reason_codes)
    return t(
        "recap.asked",
        requested=format_money(requested_amount(decision)),
        outcome=t("decision.closed" if closed else f"trace.outcome.{decision.outcome}"),
        protocol=decision.protocol,
    )


def _line_of_case(case: SupportCase) -> str:
    state = "closed" if case.closed_at is not None else "open"
    return t(f"recap.case.{case.kind}.{state}", protocol=case.protocol)
