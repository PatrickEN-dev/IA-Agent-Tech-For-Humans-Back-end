"""Análise humana: a fila, a decisão da pessoa e o caminho do cliente até ela.

"Encaminhei para o time de crédito" era uma promessa sem ninguém do outro lado. Aqui o pedido
pode ser lido, aprovado ou recusado, sempre com motivo escrito e só enquanto ainda está em
aberto. O limite e o registro mudam na mesma transação da política.

O dossiê é montado por código, só com o que o banco tem. Um resumo escrito por modelo traria
de volta o problema que o projeto diz ter resolvido.
"""

import logging
import unicodedata
from dataclasses import replace

from src.country import policy_for
from src.country.document import looks_like_ssn, mask_document
from src.db.repositories import ClientRepository, DecisionRepository
from src.db.unit_of_work import CreditUnit, run_credit_unit
from src.i18n import plural, t
from src.models.domain import Client, Decision, DossierItem, ReviewCase
from src.services.decision_service import close_review, requested_amount
from src.utils import clock
from src.utils.exceptions import (
    ClientNotFoundError,
    DecisionNotFound,
    ReviewAboveAuthority,
    ReviewAlreadyDecided,
    ReviewAlreadyOpen,
    ReviewNotAllowed,
    ReviewReasonRequired,
    ReviewReasonTooLong,
    SsnNotAccepted,
)
from src.utils.formatting import format_count, format_date, format_money

logger = logging.getLogger(__name__)

MIN_REASON_LENGTH = 3
MAX_REASON_LENGTH = 500


def _clean_reason(reason: str | None) -> str:
    """O motivo em uma linha, sem caractere invisível nem de controle de direção."""
    visible = "".join(
        char for char in reason or "" if char.isspace() or unicodedata.category(char)[0] != "C"
    )
    text = " ".join(visible.split())
    if len(text) > MAX_REASON_LENGTH:
        raise ReviewReasonTooLong(maximum=MAX_REASON_LENGTH)
    return text


def _refuse_an_ssn(text: str, client: Client) -> None:
    """O motivo é um campo livre que fica gravado e que outra pessoa lê."""
    if looks_like_ssn(text, client.country):
        raise SsnNotAccepted()


def _as_value(text: str) -> str:
    """No dossiê o valor está sozinho na linha, e não no meio de uma frase."""
    return text[:1].upper() + text[1:]


def _says_something(text: str) -> bool:
    """"..." e "---" têm três caracteres e não são um motivo."""
    return sum(char.isalnum() for char in text) >= MIN_REASON_LENGTH


class ReviewService:
    def __init__(
        self,
        client_repository: ClientRepository | None = None,
        decision_repository: DecisionRepository | None = None,
    ) -> None:
        self._clients = client_repository or ClientRepository()
        self._decisions = decision_repository or DecisionRepository()

    # ------------------------------------------------------------- do analista

    async def list_cases(self, cpf: str, *, include_decided: bool = False) -> list[ReviewCase]:
        """Os casos deste cliente.

        O CPF é obrigatório de propósito: na demonstração, cada visitante só analisa a própria
        cópia, e uma listagem geral mostraria os pedidos dos outros.
        """
        client = await self._clients.get_by_cpf(cpf)
        if client is None:
            raise ClientNotFoundError()
        reviews = await self._decisions.list_reviews(cpf, include_decided=include_decided)
        increases = await self._decisions.count_increases(cpf)
        declarations = await self._clients.count_score_events(cpf)
        return [self._case(client, review, increases - 1, declarations) for review in reviews]

    async def approve(self, cpf: str, protocol: str, reason: str) -> Decision:
        return await self._decide(cpf, protocol, reason, approved=True)

    async def reject(self, cpf: str, protocol: str, reason: str) -> Decision:
        return await self._decide(cpf, protocol, reason, approved=False)

    async def get_case(self, cpf: str, protocol: str) -> ReviewCase:
        cases = await self.list_cases(cpf, include_decided=True)
        wanted = protocol.strip().upper()
        found = next((case for case in cases if case.decision.protocol == wanted), None)
        if found is None:
            raise DecisionNotFound()
        return found

    async def _decide(self, cpf: str, protocol: str, reason: str, *, approved: bool) -> Decision:
        text = _clean_reason(reason)
        if not _says_something(text):
            raise ReviewReasonRequired()

        async def work(unit: CreditUnit) -> Decision:
            client, waiting = await self._load(unit, cpf, protocol)
            _refuse_an_ssn(text, client)
            if not waiting.is_open_review:
                raise ReviewAlreadyDecided()

            requested = requested_amount(waiting)
            # A alçada sai do score de hoje, não do que valia no pedido: ele pode ter caído.
            authority = policy_for(client.country).analyst_authority(client.score)
            if approved and requested > authority:
                raise ReviewAboveAuthority(maximum=format_money(authority))

            # Entre o pedido e a análise o limite pode ter subido por outra decisão. O registro
            # encadeia no que vale agora, e aprovar nunca o reduz.
            current = client.limite_atual
            granted = max(current, requested) if approved else current
            decided = replace(
                waiting,
                outcome="approved" if approved else "denied",
                limit_before=current,
                limit_after=granted,
                reason_codes=(
                    *waiting.reason_codes,
                    "ANALYST_APPROVED" if approved else "ANALYST_REJECTED",
                ),
                decided_by="analyst",
                decided_at=clock.now_utc(),
                analyst_reason=text,
            )
            await unit.save_client(client, limit=granted)
            await unit.move_decision(waiting, decided)
            return decided

        decision = await run_credit_unit(work)
        logger.info(
            "Analise humana %s para %s: %s", protocol, mask_document(cpf), decision.outcome
        )
        return decision

    # -------------------------------------------------------------- do cliente

    async def request_review(self, cpf: str, protocol: str, reason: str | None = None) -> Decision:
        """O cliente contesta uma recusa automática e o pedido vai para uma pessoa.

        A regra que recusou continua no registro. O que muda é quem dá a palavra final.
        """

        async def work(unit: CreditUnit) -> Decision:
            client, denied = await self._load(unit, cpf, protocol)
            if denied.is_open_review:
                return denied
            if not denied.can_request_review or requested_amount(denied) <= client.limite_atual:
                raise ReviewNotAllowed()
            if await unit.open_review(cpf) is not None:
                raise ReviewAlreadyOpen()
            text = _clean_reason(reason)
            _refuse_an_ssn(text, client)
            reopened = replace(
                denied,
                outcome="pending_review",
                reason_codes=(*denied.reason_codes, "CUSTOMER_REQUESTED_REVIEW"),
                customer_reason=text or None,
                decided_at=None,
            )
            await unit.save_client(client)
            await unit.move_decision(denied, reopened)
            return reopened

        return await run_credit_unit(work)

    async def withdraw(self, cpf: str, protocol: str) -> Decision:
        """O cliente desiste de um pedido que ainda esperava análise."""

        async def work(unit: CreditUnit) -> Decision:
            client, waiting = await self._load(unit, cpf, protocol)
            if not waiting.is_open_review:
                raise ReviewAlreadyDecided()
            closed = close_review(waiting, "WITHDRAWN_BY_CUSTOMER")
            await unit.save_client(client)
            await unit.move_decision(waiting, closed)
            return closed

        return await run_credit_unit(work)

    @staticmethod
    async def _load(unit: CreditUnit, cpf: str, protocol: str) -> tuple[Client, Decision]:
        client = await unit.client(cpf)
        decision = await unit.decision_by_protocol(cpf, protocol)
        if client is None or decision is None:
            raise DecisionNotFound()
        return client, decision

    # ------------------------------------------------------------------ dossiê

    def _case(
        self,
        client: Client,
        decision: Decision,
        other_increases: int,
        declarations: int,
    ) -> ReviewCase:
        policy = policy_for(client.country)
        authority = policy.analyst_authority(client.score)
        rows: list[tuple[str, str]] = [
            ("requested", format_money(requested_amount(decision))),
            ("limit", format_money(decision.limit_before)),
            (
                "score",
                t(
                    "review.value.score",
                    score=decision.score_before,
                    base_score=decision.base_score,
                    ceiling=format_money(decision.ceiling),
                ),
            ),
        ]
        if decision.is_open_review:
            # O que mudou desde o pedido, e até onde quem analisa pode ir com o score de hoje.
            if client.limite_atual != decision.limit_before:
                rows.append(("limit_now", format_money(client.limite_atual)))
            if client.score != decision.score_before:
                rows.append(("score_now", str(client.score)))
            rows.append(("authority", format_money(authority)))

        if decision.declaration is not None:
            profile = decision.declaration.profile
            declared_at = decision.declaration.declared_at
            points = policy.interview_points(profile)
            # Onde a pergunta não é feita, o campo é nulo e a linha não existe.
            dependents = profile.num_dependentes
            asked = [] if dependents is None else [("dependents", str(dependents))]
            rows += [
                ("income", format_money(profile.renda_mensal)),
                ("expenses", format_money(profile.despesas)),
                ("employment", _as_value(t(f"employment.{profile.tipo_emprego.upper()}"))),
                *asked,
                ("debts", _as_value(t("interview.yes" if profile.tem_dividas else "interview.no"))),
                (
                    "interview",
                    t(
                        "review.value.interview",
                        points=points.total,
                        max_points=format_count(policy.interview_points_max),
                        date=format_date(clock.date_here(declared_at)) if declared_at else "-",
                    ),
                ),
            ]
            rows += [
                ("alert", t(f"policy.reason.{flag}")) for flag in decision.declaration.flags
            ]
        else:
            rows.append(("interview", t("review.value.no_interview")))

        if declarations:
            rows.append(("declarations", plural("review.value.declarations", declarations)))
        rows.append(("previous", plural("review.value.previous", other_increases)))
        if decision.customer_reason:
            rows.append(("customer_reason", decision.customer_reason))

        dossier = tuple(DossierItem(t(f"review.dossier.{key}"), value) for key, value in rows)
        return ReviewCase(decision, client.nome, dossier, authority)
