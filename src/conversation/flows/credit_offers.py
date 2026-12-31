"""O que dá para oferecer depois de uma resposta de crédito.

Cada oferta leva junto o que o "sim" vai abrir. A frase e o destino nascem na mesma função, porque
quando saíam de lugares diferentes a mensagem oferecia uma coisa e o "sim" começava outra.
"""

from decimal import Decimal

from src.conversation.session import Offer
from src.country import policy_for
from src.i18n import t
from src.models.domain import Decision
from src.services.decision_service import CreditStanding, requested_amount
from src.services.insights import is_stretched
from src.utils import clock
from src.utils.formatting import format_date, format_money


def counter_offer(standing: CreditStanding) -> Offer | None:
    """O maior valor que passaria agora. O "sim" abre a proposta exatamente dele.

    Não a quem declarou dívida ou gasta mais do que ganha: a explicação ainda diz até quanto passaria,
    mas sugerir é outra coisa. Ver `insights.is_stretched`.
    """
    if standing.best_offer is None or is_stretched(standing.latest_profile):
        return None
    question = t("credit.offer_amount", amount=format_money(standing.best_offer))
    return Offer("request_increase", question=question, params={"amount": standing.best_offer})


def interview_offer(standing: CreditStanding) -> Offer | None:
    """A entrevista, só para quem ela pode ajudar hoje."""
    if not standing.interview_can_help:
        return None
    return Offer("interview", question=t("credit.offer_interview"))


def review_offer(decision: Decision, standing: CreditStanding) -> Offer | None:
    """A revisão de uma pessoa, quando ela teria alçada para mudar a resposta.

    Quem pede a revisão por conta própria sempre consegue. O que não fazemos é sugerir uma espera
    que só pode terminar em outro "não".
    """
    client = standing.client
    if (
        not decision.can_request_review
        or standing.open_review is not None
        or not client.limite_atual
        < requested_amount(decision)
        <= policy_for(client.country).analyst_authority(client.score)
    ):
        return None
    return Offer(
        "request_review",
        question=t("decision.offer_review"),
        params={"protocol": decision.protocol},
    )


def withdraw_offer(waiting: Decision) -> Offer:
    """Desistir de um pedido em análise. Encerra o caso, então pergunta antes."""
    question = t("decision.offer_withdraw", requested=format_money(requested_amount(waiting)))
    return Offer("withdraw_request", question=question, params={"protocol": waiting.protocol})


def describe_waiting(waiting: Decision, limit: Decimal) -> str:
    """O andamento de um pedido que uma pessoa ainda não respondeu. Sem prazo: não existe um.

    `limit` é o de agora. O que está gravado no pedido é o do dia em que ele foi feito, e outro
    aumento pode ter sido aprovado enquanto este esperava.
    """
    return t(
        "decision.waiting",
        requested=format_money(requested_amount(waiting)),
        date=format_date(clock.date_here(waiting.created_at)),
        protocol=waiting.protocol,
        limit=format_money(limit),
    )
