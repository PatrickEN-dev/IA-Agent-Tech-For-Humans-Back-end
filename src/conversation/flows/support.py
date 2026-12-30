"""O que não é crédito nem câmbio: urgência, uma pessoa, serviços que não fazemos e o score.

Roubo e fraude vêm antes de tudo, em qualquer ponto da conversa e sem login, e a resposta nunca
traz uma oferta. Oferecer limite a quem acabou de perder o cartão era o pior erro deste assistente.
"""

import re
from dataclasses import replace

from src.conversation.actions import ActionDesk
from src.conversation.flow import OneTurnFlow, Reply, Turn
from src.conversation.flows.credit_offers import interview_offer, review_offer
from src.conversation.flows.decisions import HOW_LONG, asks_for_news
from src.conversation.session import Offer, PendingRequest, State
from src.i18n import t
from src.nlu.rules import is_question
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
        ("invoice", r"faturas?|invoices?|card bill"),
        ("bill", r"boletos?|segunda via|bills?"),
        ("statement", r"extratos?|statements?"),
        (
            "loan",
            r"emprestimos?|financiamento|consorcio|loans?|mortgages?|overdraft|cheque especial",
        ),
        ("insurance", r"seguro|insurance"),
        ("investment", r"investimentos?|poupanca|investments?|savings"),
        ("card", r"cartao|cartoes|cards?"),
        ("fees", r"juros|tarifas?|taxas?|anuidade|custos?|interest(?: rates?)?|fees?|costs?"),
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
# "E agora?" e "bloqueia pra mim", logo depois do aviso de roubo.
_STILL_URGENT = re.compile(
    r"(?<!\w)(?:bloque\w+|block(?:ed|ing)?|e agora|(?:o )?que (?:eu )?(?:faco|devo fazer)"
    r"|what (?:do|should) i do|now what)(?!\w)"
)
_PHONE = re.compile(r"(?<!\w)(?:telefone|numero|whatsapp|phone|number)(?!\w)")
# Sem um pedido na frase. Responder com o menu a quem está reclamando só piora.
_COMPLAINT = re.compile(
    r"(?<!\w)(?:procon|reclame aqui|reclam(?:ar|acao)|absurdo|palhacada|vergonha|pessim[oa]|horrivel"
    r"|ridicul[oa]|inutil|inuteis|incompetentes?|ladr(?:ao|oes)|(?:nao|nunca) (?:me )?(?:ajuda|resolve)\w*"
    r"|ridiculous|useless|terrible|awful|horrible|(?:the )?worst|unacceptable|pathetic"
    r"|(?:file|make|have) a complaint|complain)(?!\w)"
)
# "Isso muda meu score?" e "só se não mexer no score": a dúvida é o efeito, não o número.
_SCORE_MOVES = re.compile(
    r"(?=.*(?<!\w)(?:scores?|pontuacao)(?!\w))"
    r"(?=.*(?<!\w)(?:mud(?:a|ar|aria)|mex(?:e|er|eria)|afet(?:a|ar|aria)|alter(?:a|ar|aria)|baix(?:a|ar|aria)"
    r"|cai(?:r|ria)?|prejudic(?:a|ar|aria)|affects?|changes?|hurts?|lowers?|drop|damage|impacts?)(?!\w))"
)
# "Como melhora?", depois de ver o score. Só o caminho, sem repetir o score inteiro.
_HOW_TO_IMPROVE = re.compile(
    r"(?:(?:e|and|so|entao|but|mas) )*(?:como(?: e que)?(?: eu)?(?: (?:faco|posso|consigo)(?: para)?)?"
    r"|how (?:do|can|could|would) i) (?:melhor\w+|aument\w+|sub\w+|improve|raise|increase|fix)"
    r"(?: (?:isso|ele|esse score|o score|meu score|it|that|my score))?"
)
_FEES = re.compile(r"(?<!\w)(?:juros|tarifas?|taxas?|anuidade|interest(?: rates?)?|fees?)(?!\w)")
_ONLY_IF = re.compile(r"(?<!\w)(?:so se|desde que|contanto que|only if|as long as|unless|sem (?:mexer|mudar))(?!\w)")
_REQUESTS_A_LIMIT = re.compile(
    r"(?<!\w)(?:aument\w*|sub(?:ir|o)|ped(?:ir|ido)|consult\w*|limites?|quero|rais\w+|increas\w+|ask\w*"
    r"|request\w*|check\w*|limits?|want)(?!\w)"
)
# A pergunta em que o visitante estava, para a urgência não o deixar sem saber o que fazer.
_SIGN_IN_QUESTION = {
    State.COLLECTING_CPF: "auth.ask_cpf",
    State.COLLECTING_BIRTHDATE: "auth.ask_birthdate",
}


def asks_if_the_score_moves(text: str) -> bool:
    """Pedir ou consultar mexe no score? A entrevista tem a resposta dela, dentro do fluxo."""
    said = clean(text)
    asks = is_question(text) or _ONLY_IF.search(said) is not None
    return bool(asks and _SCORE_MOVES.search(said) and _REQUESTS_A_LIMIT.search(said))


class SupportFlow(OneTurnFlow):
    name = "support"
    intents = frozenset(
        {
            "urgent_security",
            "human_handoff",
            "support_status",
            "unsupported_service",
            "score_info",
            "complaint",
        }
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
        if turn.intent == "complaint":
            return self._complaint()
        return self._not_served(turn)

    async def glance(self, turn: Turn) -> str | None:
        return self._not_served_text(turn) if turn.intent == "unsupported_service" else None

    def reads(self, turn: Turn) -> str | None:
        if (find_protocol(turn.text) or "").startswith(PROTOCOL_PREFIX):
            return "support_status"
        said, before = clean(turn.text), turn.session.intent
        if _CASE_STATUS.search(said):
            return "support_status"
        waiting = before in ("human_handoff", "support_status")
        if waiting and (
            asks_for_news(turn.text) or HOW_LONG.search(said) or _PHONE.search(said)
        ):
            return "support_status"
        if asks_if_the_score_moves(turn.text):
            return "score_info"
        if before in ("score_info", "credit_limit") and _HOW_TO_IMPROVE.fullmatch(said):
            return "score_info"
        if turn.rules.intent is not None:
            return None
        if before != "exchange_rate" and _FEES.search(said):
            return "unsupported_service"
        if before == "urgent_security" and _STILL_URGENT.search(said):
            return "urgent_security"
        return "complaint" if _COMPLAINT.search(said) else None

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
        if asks_if_the_score_moves(turn.text):
            # A dúvida é uma só. O score inteiro, com os pontos, esconderia a resposta no meio.
            return self._closing(t("support.score_moves"), None)
        cpf = turn.session.cpf
        standing = await self._decisions.standing(cpf)
        simulation = await self._decisions.simulate(cpf)
        moves = [item.text for item in simulation.counterfactuals]
        if moves and _HOW_TO_IMPROVE.fullmatch(clean(turn.text)):
            return self._closing("\n\n".join(moves), interview_offer(standing))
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
        parts.extend(moves)
        return self._closing("\n\n".join(parts), interview_offer(standing))

    # ------------------------------------------------------------ fora do escopo

    @staticmethod
    def _complaint() -> Reply:
        offer = Offer("human_handoff", question=t("support.offer_human"))
        return Reply.done(t("support.complaint"), offer=offer)

    def _not_served(self, turn: Turn) -> Reply:
        offer = Offer("human_handoff", question=t("support.offer_human"))
        return Reply.done(self._not_served_text(turn), offer=offer)

    @staticmethod
    def _not_served_text(turn: Turn) -> str:
        said = clean(turn.text)
        name = next((name for name, pattern in _SERVICES if pattern.search(said)), "other")
        return t("support.not_served", service=t(f"support.service.{name}"))

    @staticmethod
    def _closing(text: str, offer: Offer | None) -> Reply:
        if offer is not None:
            return Reply.done(text, offer=offer)
        return Reply.done(f"{text}\n\n{t('menu.anything_else')}")
