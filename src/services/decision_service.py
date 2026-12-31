"""Decisões de crédito: aumento, redução e entrevista.

Cada método público é uma transação: lê o cliente, consulta a política, muda o cliente e grava
o registro da decisão, ou não faz nada. A chave de idempotência (o id da ação confirmada, ou a
que o cliente da API manda) garante que um clique duplo ou um reenvio devolva a decisão que já
existe em vez de tomar outra.

A regra em si não está aqui: está em `src/policy`. Este módulo só junta os fatos e grava.
"""

import logging
import re
import secrets
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Literal

from src.country import policy_for, policy_for_version
from src.country.document import document_key, mask_document
from src.db.repositories import DecisionRepository
from src.db.unit_of_work import CreditUnit, run_credit_unit
from src.models.domain import Client, Decision, DecisionKind, Origin, ScoreEvent
from src.models.money import MAX_MONEY, as_money
from src.policy.credit_policy import (
    DECLARATION_FLAGS,
    FLAG_LATEST_LOWER,
    MAX_DEPENDENTS,
    RULE_INTERVIEW_COOLDOWN,
    RULE_INTERVIEW_SCORED,
    CreditPolicy,
    Declaration,
    Evaluation,
    FinancialProfile,
    LimitStanding,
    best_approvable_amount,
    evaluate_decrease,
    evaluate_increase,
)
from src.policy.explanation import Simulation, simulate
from src.utils import clock
from src.utils.exceptions import (
    ClientNotFoundError,
    DecisionNotFound,
    IdempotencyConflict,
    InvalidAmount,
    InvalidProfile,
    LimitChanged,
)

logger = logging.getLogger(__name__)

# Sem 0/O, 1/I/L e U: o protocolo é lido em voz alta e digitado de volta.
_PROTOCOL_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
_PROTOCOL_LENGTH = 6
_PROTOCOL_IN_TEXT = re.compile(
    rf"(?<!\w)([A-Z]{{2}})-?(\d{{4}})-?([{_PROTOCOL_ALPHABET}]{{{_PROTOCOL_LENGTH}}})(?!\w)",
    re.IGNORECASE,
)

# created: decidido agora. replayed: a chave já tinha uma decisão e é ela que volta.
# already_open: já havia um pedido em análise, e um segundo não foi aberto.
ResultStatus = Literal["created", "replayed", "already_open"]


def new_protocol(moment: datetime | None = None, *, prefix: str = "BA") -> str:
    """Número da decisão, no formato BA-2026-7F3K9Q.

    Sorteado com `secrets`: em sequência, o protocolo de um cliente entregaria o dos outros.
    """
    year = clock.date_here(moment or clock.now_utc()).year
    code = "".join(secrets.choice(_PROTOCOL_ALPHABET) for _ in range(_PROTOCOL_LENGTH))
    return f"{prefix}-{year}-{code}"


def find_protocol(text: str) -> str | None:
    """O protocolo citado na mensagem, mesmo em minúsculas ou sem os traços."""
    found = _PROTOCOL_IN_TEXT.search(text)
    return "-".join(found.groups()).upper() if found else None


def _checked_amount(value: Decimal) -> Decimal:
    """Um valor que dá para pedir como limite, em centavos inteiros."""
    try:
        amount = as_money(value)
    except ValueError as exc:
        raise InvalidAmount() from exc
    if not 0 < amount <= MAX_MONEY:
        raise InvalidAmount()
    return amount


def _checked_profile(profile: FinancialProfile, policy: CreditPolicy) -> FinancialProfile:
    """As respostas em forma canônica. A fórmula não tem o que fazer com renda negativa."""
    try:
        income, expenses = as_money(profile.renda_mensal), as_money(profile.despesas)
    except ValueError as exc:
        raise InvalidProfile() from exc
    employment = profile.tipo_emprego.upper()
    if (
        not 0 <= income <= MAX_MONEY
        or not 0 <= expenses <= MAX_MONEY
        or employment not in policy.employment_points
        or not _dependents_fit(profile.num_dependentes, policy)
    ):
        raise InvalidProfile()
    return replace(profile, renda_mensal=income, despesas=expenses, tipo_emprego=employment)


def _dependents_fit(told: int | None, policy: CreditPolicy) -> bool:
    """Um número da faixa, onde a pergunta é feita. Onde não é, informá-lo é que é o erro."""
    if not policy.asks_dependents:
        return told is None
    return told is not None and 0 <= told <= MAX_DEPENDENTS


def requested_amount(decision: Decision) -> Decimal:
    """O valor de um pedido de limite. Só a entrevista não tem um, e ela não é um pedido."""
    assert decision.requested is not None
    return decision.requested


def base_score_of(client: Client) -> int:
    """O score de partida. É opcional só no construtor: `Client` o preenche ao nascer."""
    assert client.base_score is not None
    return client.base_score


@dataclass(frozen=True)
class DecisionResult:
    decision: Decision
    status: ResultStatus = "created"


@dataclass(frozen=True)
class InterviewResult:
    decision: Decision
    # Falso quando a entrevista ficou registrada, mas caiu no intervalo de 30 dias.
    scored: bool
    next_interview_at: datetime
    status: ResultStatus = "created"


@dataclass(frozen=True)
class CreditStanding:
    """Retrato do crédito do cliente, para mostrar o limite e escolher o que oferecer."""

    client: Client
    ceiling: Decimal
    standing: LimitStanding
    # O maior valor aprovado na hora, ou `None` se não há nada acima do limite de hoje.
    best_offer: Decimal | None
    # A entrevista pode levar a um teto maior e conta para o score hoje.
    interview_can_help: bool
    next_interview_at: datetime | None
    declaration: Declaration | None
    # As últimas respostas, tenham elas contado para o score ou não.
    latest_profile: FinancialProfile | None
    open_review: Decision | None


@dataclass(frozen=True)
class IncreasePreview:
    """O que a política responderia agora. É o que o cartão de confirmação mostra."""

    limit_before: Decimal
    requested: Decimal
    evaluation: Evaluation
    # A mesma leitura que deu a resposta, para quem ainda precisa oferecer algo a partir dela.
    standing: CreditStanding


@dataclass(frozen=True)
class InterviewPreview:
    """O que estas respostas fazem com o score de agora.

    Sai da mesma conta que `apply_interview` grava: uma prévia calculada à parte acabaria
    prometendo um score que a confirmação não dá.
    """

    client: Client
    profile: FinancialProfile
    # Falso dentro do intervalo de 30 dias: as respostas ficam registradas, e o score não muda.
    scored: bool
    interview_score: int
    new_score: int
    ceiling: Decimal
    flags: tuple[str, ...]
    next_interview_at: datetime


@dataclass(frozen=True)
class _InForce:
    """A entrevista que sustenta o score de hoje."""

    event: ScoreEvent
    declaration: Declaration


def _in_force(events: list[ScoreEvent]) -> _InForce | None:
    """Encontra a última entrevista que contou e junta os alertas levantados desde ela.

    Uma declaração posterior não muda o score, mas se contradiz a primeira o aumento que
    depende dela merece a conferência de uma pessoa.
    """
    since: list[ScoreEvent] = []
    for event in events:
        since.append(event)
        if event.scored:
            raised = {flag for item in since for flag in item.flags}
            flags = tuple(flag for flag in DECLARATION_FLAGS if flag in raised)
            return _InForce(event, Declaration(event.profile, flags, event.criado_em))
    return None


class DecisionService:
    def __init__(self, decision_repository: DecisionRepository | None = None) -> None:
        self._decisions = decision_repository or DecisionRepository()

    # --------------------------------------------------------------- consulta

    async def list_decisions(self, cpf: str) -> list[Decision]:
        """As cinquenta mais recentes."""
        decisions = await self._decisions.list_by_cpf(cpf)
        if not decisions:
            # Uma conta que já acabou não é uma conta sem histórico: aqui ela vira o erro de sempre.
            await self.standing(cpf)
        return decisions

    async def get_decision(self, cpf: str, protocol: str) -> Decision:
        """A decisão deste cliente. O protocolo de outra pessoa responde o mesmo que um falso."""
        decision = await self._decisions.get(cpf, protocol)
        if decision is None:
            raise DecisionNotFound()
        return decision

    async def standing(self, cpf: str) -> CreditStanding:
        async def read(unit: CreditUnit) -> CreditStanding:
            client = await self._require_client(unit, cpf, for_update=False)
            policy = policy_for(client.country)
            events = await unit.score_events(cpf)
            current = _in_force(events)
            declaration = current.declaration if current else None
            available_from = self._next_interview(current, policy)
            helps = policy.interview_can_raise(
                score=client.score,
                base_score=base_score_of(client),
                current_limit=client.limite_atual,
            )
            return CreditStanding(
                client=client,
                ceiling=policy.ceiling_for(client.score),
                standing=policy.standing(client.score, client.limite_atual),
                best_offer=best_approvable_amount(
                    client.score,
                    client.limite_atual,
                    base_score=client.base_score,
                    declaration=declaration,
                    policy=policy,
                ),
                interview_can_help=helps and available_from is None,
                next_interview_at=available_from,
                declaration=declaration,
                latest_profile=events[0].profile if events else None,
                open_review=await unit.open_review(cpf),
            )

        return await run_credit_unit(read)

    async def preview_increase(self, cpf: str, requested: Decimal) -> IncreasePreview:
        """A resposta que a confirmação daria, sem gravar."""
        requested = _checked_amount(requested)
        standing = await self.standing(cpf)
        client = standing.client
        return IncreasePreview(
            limit_before=client.limite_atual,
            requested=requested,
            evaluation=self._evaluate(client, requested, standing.declaration),
            standing=standing,
        )

    async def preview_interview(self, cpf: str, profile: FinancialProfile) -> InterviewPreview:
        """O score que a confirmação daria, sem gravar."""

        async def read(unit: CreditUnit) -> InterviewPreview:
            client = await self._require_client(unit, cpf, for_update=False)
            declared = _checked_profile(profile, policy_for(client.country))
            return self._assess(client, _in_force(await unit.score_events(cpf)), declared)

        return await run_credit_unit(read)

    async def simulate(
        self,
        cpf: str,
        requested: Decimal | None = None,
        profile: FinancialProfile | None = None,
    ) -> Simulation:
        """E se? A mesma política da decisão real, com os dados de hoje e sem gravar."""
        if requested is not None:
            requested = _checked_amount(requested)
        standing = await self.standing(cpf)
        client, policy = standing.client, policy_for(standing.client.country)
        if profile is not None:
            profile = _checked_profile(profile, policy)
        return simulate(
            client.score,
            base_score_of(client),
            client.limite_atual,
            requested,
            profile,
            declaration=standing.declaration,
            interview_available_from=standing.next_interview_at,
            policy=policy,
        )

    # ---------------------------------------------------------------- decisão

    async def apply_increase(
        self,
        cpf: str,
        requested: Decimal,
        *,
        idempotency_key: str | None = None,
        origin: Origin = "chat",
        expected_limit: Decimal | None = None,
        confirmed: bool = True,
    ) -> DecisionResult:
        """Decide e aplica um aumento.

        `expected_limit` é o limite que o cliente viu ao confirmar. Se ele mudou no meio, a
        confirmação valia para outra pergunta, e nada é gravado. `confirmed=False` só registra o
        que não muda nada (recusa ou valor já coberto): se entre a prévia e o registro o score
        subiu, o cliente ainda precisa dizer sim.
        """
        requested = _checked_amount(requested)

        async def work(unit: CreditUnit) -> DecisionResult:
            replayed = await self._replay(unit, cpf, idempotency_key, "limit_increase", requested)
            if replayed is not None:
                return DecisionResult(replayed, "replayed")

            client = await self._require_client(unit, cpf)
            self._require_limit(client, expected_limit)
            current = _in_force(await unit.score_events(cpf))
            evaluation = self._evaluate(client, requested, current.declaration if current else None)
            if not confirmed and evaluation.outcome in ("approved", "pending_review"):
                raise LimitChanged()

            waiting = await unit.open_review(cpf)
            if evaluation.outcome == "pending_review" and waiting is not None:
                return DecisionResult(waiting, "already_open")

            approved = evaluation.outcome == "approved"
            new_limit = requested if approved else client.limite_atual
            decision = self._decision(
                client,
                "limit_increase",
                evaluation,
                requested=requested,
                limit_after=new_limit,
                current=current,
                origin=origin,
                key=idempotency_key,
            )
            await unit.save_client(client, limit=new_limit)
            if approved and waiting is not None and requested_amount(waiting) <= new_limit:
                # O teto subiu enquanto o pedido esperava. Se ele ficasse aberto, seguraria a
                # única vaga da fila por um valor que o cliente já tem.
                await unit.move_decision(waiting, close_review(waiting, "SUPERSEDED_BY_INCREASE"))
            return DecisionResult(await unit.add_decision(decision))

        return self._log(await run_credit_unit(work))

    async def apply_decrease(
        self,
        cpf: str,
        requested: Decimal,
        *,
        idempotency_key: str | None = None,
        origin: Origin = "chat",
        expected_limit: Decimal | None = None,
    ) -> DecisionResult:
        """Reduz o limite a pedido do cliente. Sempre aplica: é autocontrole, não crédito.

        Um aumento que ainda esperava análise é encerrado junto. Sem isso, a aprovação dele
        dias depois desfaria em silêncio a última vontade do cliente.
        """
        requested = _checked_amount(requested)

        async def work(unit: CreditUnit) -> DecisionResult:
            replayed = await self._replay(unit, cpf, idempotency_key, "limit_decrease", requested)
            if replayed is not None:
                return DecisionResult(replayed, "replayed")

            client = await self._require_client(unit, cpf)
            self._require_limit(client, expected_limit)
            evaluation = evaluate_decrease(
                client.score, client.limite_atual, requested, policy=policy_for(client.country)
            )
            lowered = evaluation.outcome == "approved"
            new_limit = requested if lowered else client.limite_atual
            decision = self._decision(
                client,
                "limit_decrease",
                evaluation,
                requested=requested,
                limit_after=new_limit,
                current=_in_force(await unit.score_events(cpf)),
                origin=origin,
                key=idempotency_key,
            )
            waiting = await unit.open_review(cpf)
            await unit.save_client(client, limit=new_limit)
            if lowered and waiting is not None:
                await unit.move_decision(waiting, close_review(waiting, "SUPERSEDED_BY_DECREASE"))
            return DecisionResult(await unit.add_decision(decision))

        return self._log(await run_credit_unit(work))

    async def apply_interview(
        self,
        cpf: str,
        profile: FinancialProfile,
        *,
        idempotency_key: str | None = None,
        origin: Origin = "chat",
    ) -> InterviewResult:
        """Recalcula o score. O limite não muda: ele só sobe por um pedido confirmado.

        Uma entrevista conta a cada 30 dias. As outras ficam registradas, com os alertas que
        levantarem, e voltam explicadas em vez de recusadas.
        """

        async def work(unit: CreditUnit) -> InterviewResult:
            client = await self._require_client(unit, cpf)
            declared = _checked_profile(profile, policy_for(client.country))
            replayed = await self._replay(unit, cpf, idempotency_key, "interview", None)
            if replayed is not None:
                return self._interview_result(replayed, "replayed")

            current = _in_force(await unit.score_events(cpf))
            assessed = self._assess(client, current, declared)
            scored, new_score, flags = assessed.scored, assessed.new_score, assessed.flags

            await unit.save_client(client, score=new_score)
            event = await unit.add_score_event(
                ScoreEvent(
                    cpf_cliente=client.cpf,
                    score_anterior=client.score,
                    score_novo=new_score,
                    origem="entrevista",
                    criado_em=clock.now_utc(),
                    profile=declared,
                    interview_score=assessed.interview_score,
                    scored=scored,
                    flags=flags,
                )
            )
            evaluation = Evaluation(
                outcome="scored" if scored else "recorded_only",
                rule_id=RULE_INTERVIEW_SCORED if scored else RULE_INTERVIEW_COOLDOWN,
                reason_codes=("INTERVIEW_SCORED" if scored else "INTERVIEW_COOLDOWN", *flags),
                ceiling=assessed.ceiling,
            )
            decision = self._decision(
                client,
                "interview",
                evaluation,
                requested=None,
                limit_after=client.limite_atual,
                current=_InForce(event, Declaration(declared, flags, event.criado_em))
                if scored
                else current,
                origin=origin,
                key=idempotency_key,
            )
            decision = replace(decision, score_after=new_score)
            return self._interview_result(await unit.add_decision(decision))

        result = await run_credit_unit(work)
        self._log(DecisionResult(result.decision, result.status))
        return result

    # ---------------------------------------------------------------- interno

    @staticmethod
    async def _require_client(unit: CreditUnit, cpf: str, *, for_update: bool = True) -> Client:
        client = await unit.client(cpf, for_update=for_update)
        if client is None:
            raise ClientNotFoundError()
        return client

    @staticmethod
    def _require_limit(client: Client, expected: Decimal | None) -> None:
        if expected is not None and client.limite_atual != as_money(expected):
            raise LimitChanged()

    @staticmethod
    async def _replay(
        unit: CreditUnit,
        cpf: str,
        key: str | None,
        kind: DecisionKind,
        requested: Decimal | None,
    ) -> Decision | None:
        """A decisão que esta chave já tomou, se tomou."""
        if key is None:
            return None
        found = await unit.decision_by_key(cpf, key)
        if found is not None and (found.kind, found.requested) != (kind, requested):
            raise IdempotencyConflict()
        return found

    def _evaluate(
        self, client: Client, requested: Decimal, declaration: Declaration | None
    ) -> Evaluation:
        return evaluate_increase(
            client.score,
            client.limite_atual,
            requested,
            base_score=client.base_score,
            declaration=declaration,
            policy=policy_for(client.country),
        )

    def _assess(
        self, client: Client, current: _InForce | None, profile: FinancialProfile
    ) -> InterviewPreview:
        """O que uma entrevista vale agora. A prévia mostra, e `apply_interview` grava."""
        policy = policy_for(client.country)
        waits_until = self._next_interview(current, policy)
        scored = waits_until is None

        points, base = policy.interview_points(profile), base_score_of(client)
        new_score = policy.blend(base, points.total) if scored else client.score
        previous_income = current.event.profile.renda_mensal if current else None
        flags = policy.declaration_flags(profile, previous_income)
        if not scored and policy.undercuts(score=client.score, base_score=base, profile=profile):
            flags = (*flags, FLAG_LATEST_LOWER)
        return InterviewPreview(
            client=client,
            profile=profile,
            scored=scored,
            interview_score=points.total,
            new_score=new_score,
            ceiling=policy.ceiling_for(new_score),
            flags=flags,
            next_interview_at=waits_until or clock.now_utc() + policy.interview_cooldown,
        )

    @staticmethod
    def _next_interview(current: _InForce | None, policy: CreditPolicy) -> datetime | None:
        """Quando a próxima entrevista volta a contar, ou `None` se já conta hoje."""
        if current is None:
            return None
        available = current.event.criado_em + policy.interview_cooldown
        return available if available > clock.now_utc() else None

    def _interview_result(
        self, decision: Decision, status: ResultStatus = "created"
    ) -> InterviewResult:
        assert decision.declaration is not None and decision.declaration.declared_at is not None
        cooldown = policy_for_version(decision.policy_version).interview_cooldown
        return InterviewResult(
            decision=decision,
            scored=decision.rule_id == RULE_INTERVIEW_SCORED,
            next_interview_at=decision.declaration.declared_at + cooldown,
            status=status,
        )

    def _decision(
        self,
        client: Client,
        kind: DecisionKind,
        evaluation: Evaluation,
        *,
        requested: Decimal | None,
        limit_after: Decimal,
        current: _InForce | None,
        origin: Origin,
        key: str | None,
    ) -> Decision:
        now = clock.now_utc()
        return Decision(
            protocol=new_protocol(now),
            cpf=document_key(client.cpf),
            kind=kind,
            outcome=evaluation.outcome,
            requested=requested,
            limit_before=client.limite_atual,
            limit_after=limit_after,
            score_before=client.score,
            score_after=client.score,
            base_score=base_score_of(client),
            ceiling=evaluation.ceiling,
            policy_version=policy_for(client.country).version,
            rule_id=evaluation.rule_id,
            reason_codes=evaluation.reason_codes,
            origin=origin,
            created_at=now,
            decided_at=None if evaluation.outcome == "pending_review" else now,
            idempotency_key=key,
            declaration=current.declaration if current else None,
            declaration_id=current.event.id if current else None,
        )

    @staticmethod
    def _log(result: DecisionResult) -> DecisionResult:
        decision = result.decision
        logger.info(
            "Decisao %s para %s: %s %s (%s, %s)",
            decision.protocol,
            mask_document(decision.cpf),
            decision.kind,
            decision.outcome,
            decision.rule_id,
            result.status,
        )
        return result


def close_review(decision: Decision, reason_code: str) -> Decision:
    """Encerra um pedido em análise sem decisão de analista, por iniciativa do cliente."""
    return replace(
        decision,
        outcome="denied",
        reason_codes=(*decision.reason_codes, reason_code),
        decided_at=clock.now_utc(),
    )
