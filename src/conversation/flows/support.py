"""O que não é crédito nem câmbio: urgência, uma pessoa, serviços que não fazemos e o score.

Roubo e fraude vêm antes de tudo, em qualquer ponto da conversa e sem login, e a resposta nunca
traz uma oferta. Oferecer limite a quem acabou de perder o cartão era o pior erro deste assistente.
"""

import re
from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal

from src.conversation.actions import ActionDesk, describe_action
from src.conversation.flow import OneTurnFlow, Reply, Turn
from src.conversation.flows.credit_offers import interview_offer, review_offer
from src.conversation.flows.decisions import HOW_LONG, asks_for_news
from src.conversation.flows.situation import recap
from src.conversation.questions import (
    asks_for_a_recap,
    asks_for_my_manager,
    asks_for_our_phone,
    asks_what_now,
    asks_who_my_manager_is,
)
from src.conversation.session import Offer, PendingRequest, State
from src.country import get_country, policy_for
from src.i18n import t
from src.nlu.amounts import extract_amount
from src.nlu.rules import is_question
from src.nlu.text import clauses, clean, has_digits
from src.policy.credit_policy import MAX_SCORE
from src.services.decision_service import CreditStanding, DecisionService, find_protocol
from src.services.insights import Insight
from src.services.support_service import PROTOCOL_PREFIX, SupportCase, SupportService
from src.utils import clock
from src.utils.formatting import format_date, format_money

# O nome do serviço na resposta. A ordem decide quando a frase cita dois ("fatura do cartão").
_SERVICES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(rf"(?<!\w)(?:{words})(?!\w)"))
    for name, words in (
        ("pix", r"pix"),
        # Antes do resto: "juros do cartão" pergunta dos juros.
        ("fees", r"juros|tarifas?|taxas?|anuidade|custos?|interest(?: rates?)?|fees?|costs?"),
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
_CASE = r"casos?|atendimentos?|chamados?|cases?|tickets?"
_ANY_CASE = re.compile(
    rf"(?<!\w)(?:tenho|tem|existe|ha|have|got|is there|are there)(?: \w+){{0,3}} (?:{_CASE})(?!\w)"
    rf"|(?<!\w)(?:saber|falar|ver|consultar|sobre|cade|know|about|check|see)(?: \w+){{0,2}} (?:meus?|my) (?:{_CASE})(?!\w)"
    rf"|^(?:(?:e|and|o|os|cade) )*(?:meus?|my) (?:{_CASE})$"
)
# Quem encerra cita o caso. "Já resolvi", sem dizer o quê, só tem assunto depois de um.
_CLOSE = r"encerr\w+|fech\w+|cancel\w*|finaliz\w+|desist\w+|clos\w+|withdraw|drop"
_NO_LONGER = r"nao (?:preciso|precisa|quero)(?: \w+)? mais|nao (?:preciso|precisa)|nao vou mais precisar|do not need|no longer need"
_CLOSES_A_CASE = re.compile(
    # "Cancela e quero falar com um atendente" pede um, não o dispensa.
    rf"(?<!\w)(?:{_CLOSE})(?: (?!fal\w+|cham\w+|quero|talk|speak|want)\w+){{0,4}} (?:{_CASE}|atendente|protocolo at|at \d{{4}})(?!\w)"
    rf"|(?<!\w)(?:{_NO_LONGER})(?: \w+){{0,4}} (?:{_CASE}|atendente|humano|pessoa|alguem|agent|person|human)(?: anymore| mais)?$"
)
# Depois de "registrei seu pedido", dispensa o atendente. Em qualquer outro ponto, é uma despedida.
_NOT_ANYMORE = re.compile(
    r"(?:(?:ja|agora|obrigad[oa]|i|thanks) )*(?:nao (?:preciso|precisa|quero)(?: \w+)? mais|nao precisa"
    r"|(?:do not|no longer) need (?:it|that|one)(?: anymore)?)(?: (?:nao|obrigad[oa]|thanks))*"
)
_FOUND_THE_CARD = re.compile(
    r"(?<!\w)(?:(?:achei|encontrei|apareceu)(?: \w+){0,2} cartao|o? ?cartao (?:apareceu|estava (?:no|na|em|comigo))"
    r"|found(?: \w+){0,2} card|(?:have|got)(?: \w+){0,2} card back|(?:my|the) card (?:turned up|was in)"
    r"|(?:alarme falso|false alarm)|nao (?:era|foi) (?:um |uma )?(?:golpe|fraude|roubo)"
    r"|(?:was|is) not (?:a )?(?:scam|fraud|theft|stolen))(?!\w)"
)
_SOLVED = re.compile(
    r"(?:(?:ja|agora|pronto|obrigad[oa]|tudo|esta|foi|it|is|i|have|has|been|all|now|thanks) )*"
    r"(?:resolvi(?:do)?|resolveu|solucionad[oa]|resolved|solved|fixed|sorted(?: out)?)"
    r"(?: (?:ja|agora|aqui|isso|tudo|it|now|already|obrigad[oa]|thanks))*"
)
# "E agora?" e "bloqueia pra mim", logo depois do aviso de roubo.
_STILL_URGENT = re.compile(
    r"(?<!\w)(?:bloque\w+|block(?:ed|ing)?|e agora|(?:o )?que (?:eu )?(?:faco|devo fazer)"
    r"|what (?:do|should) i do|now what)(?!\w)"
)
_ABOUT_A_PERSON = re.compile(r"(?<!\w)(?:atendente|humano|pessoa|agent|person|human)(?!\w)")
_PHONE = re.compile(r"(?<!\w)(?:telefone|numero|whatsapp|phone|number)(?!\w)")
# Sem um pedido na frase. Responder com o menu a quem está reclamando só piora.
_COMPLAINT = re.compile(
    r"(?<!\w)(?:procon|reclame aqui|reclam(?:ar|acao)|absurdo|palhacada|vergonha|pessim[oa]|horrivel"
    r"|ridicul[oa]|inutil|inuteis|incompetentes?|ladr(?:ao|oes)|(?:nao|nunca) (?:me )?(?:ajuda|resolve)\w*"
    r"|ridiculous|useless|terrible|awful|horrible|(?:the )?worst|unacceptable|pathetic"
    r"|(?:file|make|have|raise|lodge|submit) a (?:formal )?complaint|complain)(?!\w)"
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
# Quem conta um aperto não pediu nada do menu. Oferecer mais crédito aqui seria o pior caminho.
_HARDSHIP = re.compile(
    r"(?<!\w)(?:(?:estou|to|muito|bem|super|ando) (?:muito |bem |super )?(?:devendo|endividad[oa]|enrolad[oa]|apertad[oa]|no vermelho)"
    r"|(?:perdi|sem) (?:o )?(?:meu )?emprego|fui (?:demitid[oa]|mandad[oa] embora)"
    r"|(?:sair|livrar|cheio|cheia|afundad[oa]|atolad[oa])(?: \w+){0,2} (?:de|das?|nas?|em) (?:minhas )?dividas?"
    r"|nao (?:consigo|estou conseguindo|tenho como) pagar"
    r"|(?:lost|losing) my job|(?:got|was|been) (?:fired|laid off)|(?:deep |drowning |heavily )?in debt|get out of debt"
    r"|can not (?:afford|pay)(?: \w+){0,3})(?!\w)"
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


def _amount_named(text: str) -> Decimal | None:
    """Um limite citado na pergunta. O próprio score ("tenho 550") não é um."""
    amount = extract_amount(text)
    if amount is None or amount.kind != "absolute" or amount.period:
        return None
    named = amount.currency == get_country().currency
    money = named or (amount.currency is None and amount.value > MAX_SCORE)
    return amount.value if money else None


class SupportFlow(OneTurnFlow):
    name = "support"
    intents = frozenset(
        {
            "urgent_security",
            "human_handoff",
            "support_status",
            "close_case",
            "unsupported_service",
            "score_info",
            "complaint",
            "hardship",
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
        if turn.intent == "close_case":
            return await self._close(turn)
        if turn.intent == "urgent_security":
            return await self._urgent(turn)
        if turn.intent == "human_handoff":
            # "Não preciso mais do atendente" cita um atendente, e abria o caso outra vez.
            if turn.session.cpf is not None and _CLOSES_A_CASE.search(clean(turn.text)):
                return await self._close(turn)
            # Mesmo com a oferta de uma pessoa na tela: perguntar pelo número não é dizer "sim" a ela.
            if asks_for_our_phone(turn.text):
                return await self._no_phone(turn)
            return await self._handoff(turn)
        if turn.intent == "support_status":
            return await self._status(turn)
        if turn.intent == "score_info":
            return await self._score(turn)
        if turn.intent == "complaint":
            return self._complaint()
        if turn.intent == "hardship":
            question = t("support.offer_human")
            return Reply.done(t("support.hardship"), offer=Offer("human_handoff", question))
        return self._not_served(turn)

    async def glance(self, turn: Turn) -> str | None:
        return self._not_served_text(turn) if turn.intent == "unsupported_service" else None

    def reads(self, turn: Turn) -> str | None:
        if (find_protocol(turn.text) or "").startswith(PROTOCOL_PREFIX):
            return "support_status"
        said, before = clean(turn.text), turn.session.intent
        waiting = before in ("human_handoff", "support_status", "close_case")
        if asks_for_my_manager(turn.text) or (not waiting and asks_for_our_phone(turn.text)):
            return "human_handoff"
        if _CLOSES_A_CASE.search(said) or (not is_question(turn.text) and _FOUND_THE_CARD.search(said)):
            return "close_case"
        if (waiting or before == "urgent_security") and self._says_solved(turn.text):
            return "close_case"
        if _CASE_STATUS.search(said) or _ANY_CASE.search(said):
            return "support_status"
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
        if _HARDSHIP.search(said) and not has_digits(turn.text):
            return "hardship"
        return "complaint" if _COMPLAINT.search(said) else None

    async def aside(self, turn: Turn) -> str | None:
        session = turn.session
        if asks_who_my_manager_is(turn.text):
            return t("support.no_manager")
        if asks_for_a_recap(turn.text):
            cpf = session.customer
            return recap(
                session,
                await self._decisions.standing(cpf),
                await self._decisions.list_decisions(cpf),
                await self._cases.list_cases(cpf),
                self._actions.open_action(session),
            )
        if session.state is not State.AUTHENTICATED or not asks_what_now(turn.text):
            return None
        if session.intent == "hardship":
            return t("next.hardship")
        if session.intent not in ("human_handoff", "support_status") or session.offer is not None:
            return None
        cases = await self._cases.list_cases(session.customer)
        waiting = next((case for case in cases if case.is_open and case.kind == "handoff"), None)
        if waiting is None:
            return None
        return f"{self._describe(waiting)} {t('support.demo_handoff')}\n\n{t('next.case')}"

    @staticmethod
    def _says_solved(text: str) -> bool:
        said = clauses(text)
        return any(_SOLVED.fullmatch(part) or _NOT_ANYMORE.fullmatch(part) for part in said)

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
        # terminar uma entrevista: oferecê-la de volta aqui seria vender com outro nome.
        if (proposal := self._actions.open_action(session)) is not None:
            self._actions.reject(session, proposal.id)
            parts.append(t("support.proposal_closed"))
        # As respostas ficam guardadas, e só voltam se for a pessoa a pedir.
        if session.paused:
            session.paused.offered = True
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
                    limit=format_money(standing.client.limite_atual),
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

    async def _no_phone(self, turn: Turn) -> Reply:
        """Pediu o número, e não uma pessoa. Dizemos que não há um, e o caso só abre se ele quiser."""
        session, text = turn.session, t("support.no_phone")
        if session.cpf is None:
            question = None if session.locked else _SIGN_IN_QUESTION.get(session.state)
            return Reply(f"{text}\n\n{t(question)}" if question else text)
        cases = await self._cases.list_cases(session.cpf)
        known = next((case for case in cases if case.is_open and case.kind == "handoff"), None)
        if known is not None:
            return self._closing(f"{text}\n\n{self._describe_handoff(known)}", None)
        card = self._actions.open_action(session)
        if card is not None and card.type != "profile_update":
            # O "sim" que vem em seguida é do cartão. Quem quiser a pessoa pede com as palavras dele.
            confirm = t("action.confirm", summary=describe_action(card))
            told = f"{text} {t('support.ask_for_a_person')}"
            return Reply.done(confirm, action=card).saying(told)
        return Reply.done(text, offer=Offer("human_handoff", question=t("support.offer_human")))

    @staticmethod
    def _describe_handoff(case: SupportCase) -> str:
        since = format_date(clock.date_here(case.created_at))
        return t("support.handoff_again", protocol=case.protocol, date=since)

    async def _status(self, turn: Turn) -> Reply:
        cases = await self._cases.list_cases(turn.session.customer)
        asked = find_protocol(turn.text)
        shown = [case for case in cases if case.protocol == asked if not case.is_open] or [
            case for case in cases if case.is_open
        ]
        if not shown:
            return self._closing(self._none_open(cases), None)
        parts = [self._describe(case) for case in shown]
        if asks_for_our_phone(turn.text):
            parts.insert(0, t("support.no_phone"))
        if any(case.is_open for case in shown):
            parts.append(t("support.demo_handoff"))
        return self._closing("\n\n".join(parts), None)

    def _describe(self, case: SupportCase) -> str:
        if case.closed_at is not None:
            closed = format_date(clock.date_here(case.closed_at))
            return t("support.case_closed_on", protocol=case.protocol, date=closed)
        if case.kind == "security":
            return t("support.urgent_case_again", protocol=case.protocol)
        return self._describe_handoff(case)

    def _none_open(self, cases: Sequence[SupportCase]) -> str:
        if not cases:
            return t("support.no_case")
        return f"{t('support.no_open_case')} {self._describe(cases[0])}"

    # ----------------------------------------------------------------- encerrar

    async def _close(self, turn: Turn) -> Reply:
        """Encerra só com um "sim" claro à pergunta que diz qual caso é. "Ok" não basta."""
        cpf = turn.session.customer
        cases = await self._cases.list_cases(cpf)
        waiting = [case for case in cases if case.is_open]
        offered = turn.offer.params["protocol"] if turn.offer and turn.offer.params else None
        case = next((each for each in waiting if each.protocol == offered), None)
        if case is None:
            case = self._which_to_close(turn.text, waiting)
        if case is None:
            return self._closing(self._none_open(cases), None)
        if not (case.protocol == offered and turn.explicit_yes):
            question = t("support.offer_close", protocol=case.protocol)
            offer = Offer("close_case", question, {"protocol": case.protocol})
            return self._closing(self._describe(case), offer)

        await self._cases.close_case(cpf, case.protocol)
        parts = [t(f"support.closed.{case.kind}", protocol=case.protocol)]
        parts.extend(self._describe(other) for other in waiting if other is not case)
        return self._closing("\n\n".join(parts), None)

    @staticmethod
    def _which_to_close(text: str, waiting: Sequence[SupportCase]) -> SupportCase | None:
        """O caso citado pelo protocolo ou pelo assunto. Sem nenhum dos dois, o mais recente."""
        asked, said = find_protocol(text), clean(text)
        about_theft = _FOUND_THE_CARD.search(said) is not None
        about_a_person = _ABOUT_A_PERSON.search(said) is not None
        by_subject = {"security": about_theft, "handoff": about_a_person}
        return next(
            (each for each in waiting if each.protocol == asked),
            next((each for each in waiting if by_subject[each.kind]), next(iter(waiting), None)),
        )

    # -------------------------------------------------------------------- score

    async def _score(self, turn: Turn) -> Reply:
        if asks_if_the_score_moves(turn.text):
            # A dúvida é uma só. O score inteiro, com os pontos, esconderia a resposta no meio.
            return self._closing(t("support.score_moves"), None)
        cpf = turn.session.customer
        standing = await self._decisions.standing(cpf)
        simulation = await self._decisions.simulate(cpf)
        if (wanted := _amount_named(turn.text)) is not None:
            return await self._score_needed(cpf, standing, wanted)
        moves = [item.text for item in simulation.counterfactuals]
        if moves and _HOW_TO_IMPROVE.fullmatch(clean(turn.text)):
            return self._closing("\n\n".join(moves), interview_offer(standing))
        policy = policy_for(standing.client.country)
        ceiling = format_money(standing.ceiling)
        made_of = t(
            "support.score_made_of",
            history=policy.history_weight * 10,
            interview=policy.interview_weight * 10,
        )
        score = t("support.score", score=standing.client.score, ceiling=ceiling)
        parts = [f"{score} {made_of}"]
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
        offer = interview_offer(standing)
        if offer is None:
            # Com a entrevista oferecida, até onde ela levaria só interessa a quem pergunta como melhorar.
            parts.extend(moves)
        return self._closing("\n\n".join(parts), offer)

    async def _score_needed(self, cpf: str, standing: CreditStanding, wanted: Decimal) -> Reply:
        """ "Quanto de score preciso para ter 5 mil?": a conta é deste valor, e não a do próximo teto."""
        if wanted <= standing.ceiling:
            requested, ceiling = format_money(wanted), format_money(standing.ceiling)
            return self._closing(t("support.score_needed", requested=requested, ceiling=ceiling), None)
        ways = (await self._decisions.simulate(cpf, requested=wanted)).counterfactuals
        # "Peça menos" não responde a quem perguntou como chegar a este valor.
        text = "\n\n".join(item.text for item in ways if item.code != "LOWER_AMOUNT")
        return self._closing(text, interview_offer(standing))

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
