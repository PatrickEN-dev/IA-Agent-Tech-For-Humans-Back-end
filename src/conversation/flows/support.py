"""O que não é crédito nem câmbio: urgência, uma pessoa, serviços que não fazemos e o score.

Roubo e fraude vêm antes de tudo, em qualquer ponto da conversa e sem login, e a resposta nunca
traz uma oferta. Oferecer limite a quem acabou de perder o cartão era o pior erro deste assistente.
"""

import re
from dataclasses import replace

from src.conversation.actions import ActionDesk
from src.conversation.flow import OneTurnFlow, Reply, Turn
from src.conversation.flows.credit_offers import interview_offer, review_offer
from src.conversation.session import Offer, PendingRequest, State
from src.i18n import t
from src.nlu.text import clean
from src.policy.credit_policy import CREDIT_POLICY
from src.services.decision_service import DecisionService, find_protocol
from src.services.insights import Insight
from src.services.support_service import PROTOCOL_PREFIX, SupportCase, SupportService
from src.utils import clock
from src.utils.formatting import format_brl, format_date

# O nome do serviço na resposta. A ordem decide quando a frase cita dois ("fatura do cartão").
_SERVICES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(rf"(?<!\w)(?:{words})(?!\w)"))
    for name, words in (
        ("pix", r"pix"),
        ("credentials", r"senha|password|pin|endereco|address|telefone|celular|phone|e ?mail|cep"),
        ("invoice", r"faturas?|anuidade|invoices?|card bill"),
        ("bill", r"boletos?|segunda via|bills?"),
        ("statement", r"extratos?|statements?"),
        (
            "loan",
            r"emprestimos?|financiamento|consorcio|loans?|mortgages?|overdraft|cheque especial",
        ),
        ("insurance", r"seguro|insurance"),
        ("investment", r"investimentos?|poupanca|investments?|savings"),
        ("card", r"cartao|cartoes|cards?"),
        ("branch", r"agencias?|branch|branches"),
        ("transfer", r"transfer\w*|ted|saque|sacar|deposit\w*|withdraw\w*|wire|send"),
        ("account", r"contas?|accounts?"),
    )
)
# Pergunta sobre um atendimento. O andamento de um pedido de crédito é de outro fluxo.
_CASE_STATUS = re.compile(
    r"(?<!\w)(?:(?:status|andamento|situacao|resposta|novidade)(?: \w+){0,3} (?:atendimento|caso|chamado)"
    r"|(?:status|update|news|progress)(?: \w+){0,3} (?:case|ticket))(?!\w)"
)
# A pergunta em que o visitante estava, para a urgência não o deixar sem saber o que fazer.
_SIGN_IN_QUESTION = {
    State.COLLECTING_CPF: "auth.ask_cpf",
    State.COLLECTING_BIRTHDATE: "auth.ask_birthdate",
}


class SupportFlow(OneTurnFlow):
    name = "support"
    intents = frozenset(
        {"urgent_security", "human_handoff", "support_status", "unsupported_service", "score_info"}
    )
    before_sign_in = frozenset({"urgent_security", "human_handoff"})

    def __init__(
        self, cases: SupportService, decisions: DecisionService, actions: ActionDesk
    ) -> None:
        self._cases = cases
        self._decisions = decisions
        self._actions = actions

    async def start(self, turn: Turn) -> Reply:
        if turn.intent == "urgent_security":
            return await self._urgent(turn)
        if turn.intent == "human_handoff":
            return await self._handoff(turn)
        if turn.intent == "support_status":
            return await self._status(turn)
        if turn.intent == "score_info":
            return await self._score(turn)
        return self._not_served(turn)

    def reads(self, turn: Turn) -> str | None:
        if (find_protocol(turn.text) or "").startswith(PROTOCOL_PREFIX):
            return "support_status"
        return "support_status" if _CASE_STATUS.search(clean(turn.text)) else None

    # ----------------------------------------------------------------- urgência

    async def _urgent(self, turn: Turn) -> Reply:
        # Um código, para a tela pôr o aviso dela sem ler o texto.
        warning = Insight("urgent_security", t("insight.urgent_security"))
        return replace(await self._tell_what_to_do(turn), insight=warning)

    async def _tell_what_to_do(self, turn: Turn) -> Reply:
        session = turn.session
        parts = [t("support.urgent")]
        if session.cpf is None:
            parts.append(t("support.demo_urgent"))
            return self._after_sign_in(turn, "urgent_security", parts)

        opened = await self._cases.open_case(session.cpf, "security")
        key = "support.urgent_case" if opened.created else "support.urgent_case_again"
        parts.append(t(key, protocol=opened.case.protocol))
        # Pode não ser o cliente quem abriu a proposta. E ninguém volta de um cartão roubado para
        # terminar uma entrevista: retomá-la aqui seria uma oferta com outro nome.
        if (proposal := self._actions.open_action(session)) is not None:
            self._actions.reject(session, proposal.id)
            parts.append(t("support.proposal_closed"))
        session.paused = None
        parts.append(t("support.demo_urgent"))
        return Reply.done("\n\n".join(parts))

    @staticmethod
    def _after_sign_in(turn: Turn, intent: str, parts: list[str]) -> Reply:
        """O caso precisa de um dono: guarda o pedido e o atende assim que o cliente entrar."""
        session = turn.session
        if not session.locked:
            waiting = session.pending_request
            # Pedir um atendente depois de contar o roubo não pode apagar o roubo.
            if waiting is None or waiting.intent != "urgent_security":
                session.pending_request = PendingRequest(intent, turn.text)
            question = _SIGN_IN_QUESTION.get(session.state)
            identify = t("support.identify")
            parts.append(f"{identify} {t(question)}" if question else identify)
        return Reply("\n\n".join(parts))

    # ------------------------------------------------------------------- pessoa

    async def _handoff(self, turn: Turn) -> Reply:
        cpf = turn.session.cpf
        if cpf is None:
            return self._after_sign_in(turn, "human_handoff", [t("support.handoff_sign_in")])

        standing = await self._decisions.standing(cpf)
        last = next(iter(await self._decisions.list_decisions(cpf)), None)
        opened = await self._cases.open_case(
            cpf, "handoff", related_protocol=last.protocol if last else None
        )
        case = opened.case
        if not opened.created:
            text = self._describe_handoff(case)
        else:
            summary = [
                t(
                    "support.summary_standing",
                    limit=format_brl(standing.client.limite_atual),
                    score=standing.client.score,
                )
            ]
            if last is not None:
                outcome = t(f"trace.outcome.{last.outcome}")
                line = t("support.summary_decision", protocol=last.protocol, outcome=outcome)
                summary.append(line)
            text = t("support.handoff", protocol=case.protocol, summary="\n".join(summary))
        parts = [text, t("support.demo_handoff")]
        # A fila de crédito tem quem responda. Se a conversa é sobre uma recusa, é ela que resolve.
        offer = review_offer(last, standing) if last else None
        return self._closing("\n\n".join(parts), offer)

    @staticmethod
    def _describe_handoff(case: SupportCase) -> str:
        since = format_date(clock.to_br_date(case.created_at))
        return t("support.handoff_again", protocol=case.protocol, date=since)

    async def _status(self, turn: Turn) -> Reply:
        cases = await self._cases.list_cases(turn.session.cpf)
        if not cases:
            return self._closing(t("support.no_case"), None)
        parts = [
            t("support.urgent_case_again", protocol=case.protocol)
            if case.kind == "security"
            else self._describe_handoff(case)
            for case in cases
        ]
        return self._closing("\n\n".join([*parts, t("support.demo_handoff")]), None)

    # -------------------------------------------------------------------- score

    async def _score(self, turn: Turn) -> Reply:
        cpf = turn.session.cpf
        standing = await self._decisions.standing(cpf)
        simulation = await self._decisions.simulate(cpf)
        parts = [
            t("support.score", score=standing.client.score, ceiling=format_brl(standing.ceiling)),
            t(
                "support.score_made_of",
                history=CREDIT_POLICY.history_weight * 10,
                interview=CREDIT_POLICY.interview_weight * 10,
            ),
        ]
        if simulation.factors:
            lines = [
                t(
                    "support.score_factor",
                    label=factor.label,
                    points=round(factor.points),
                    max_points=round(factor.max_points),
                )
                for factor in simulation.factors
            ]
            parts.append("\n".join([t("support.score_factors"), *lines]))
        parts.append(t("support.score_moves"))
        parts.extend(item.text for item in simulation.counterfactuals)
        return self._closing("\n\n".join(parts), interview_offer(standing))

    # ------------------------------------------------------------ fora do escopo

    @staticmethod
    def _not_served(turn: Turn) -> Reply:
        said = clean(turn.text)
        name = next((name for name, pattern in _SERVICES if pattern.search(said)), "other")
        text = t("support.not_served", service=t(f"support.service.{name}"))
        return Reply.done(text, offer=Offer("human_handoff", question=t("support.offer_human")))

    @staticmethod
    def _closing(text: str, offer: Offer | None) -> Reply:
        if offer is not None:
            return Reply.done(text, offer=offer)
        return Reply.done(f"{text}\n\n{t('menu.anything_else')}")
