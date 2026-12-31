"""Entrevista financeira: as respostas que o país da conta pede, um resumo e uma confirmação.

O que o cliente diz vale mais do que a pergunta que está aberta. Um valor com rótulo vai para o campo
do rótulo ("na verdade ganho 7 mil" corrige a renda na pergunta sobre filhos), e só o que sobra
responde à pergunta. O que não dá para ler com certeza é perguntado, nunca adivinhado.

O resumo é uma proposta como as outras: nada é gravado antes do "sim". A entrevista muda o score,
para cima ou para baixo, e nunca o limite. Se abrir espaço, o aumento é uma segunda proposta.
"""

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from src.agents.entrevista import describe_interview
from src.conversation.actions import ActionDesk, ProposedAction, Settled, describe_profile
from src.conversation.flow import Flow, Reply, Turn
from src.conversation.flows.interview_reading import (
    MONEY_FIELDS,
    Guess,
    approves,
    find_doubt,
    is_about_something_else,
    may_be_a_fix,
    missing,
    question_about,
    question_about_offer,
    questions,
    read_fix,
    reads_dollars_as_reais,
    refuses_to_save,
    settle_guess,
    settle_work,
    statements,
    summed_up,
    to_fix,
    wants_to_fix,
)
from src.conversation.flows.interview_texts import (
    answer_doubt,
    ask_for,
    check_guess,
    explain_problem,
    explain_question,
    facts,
    intro,
    paragraphs,
    reset_hint,
    score_change,
)
from src.conversation.session import AgentType, Session, State
from src.i18n import t
from src.nlu.amounts import scan
from src.nlu.profile import FieldName, ProfileDraft, extract_profile, is_correction, read_answer
from src.observability.trace import add_step
from src.policy.credit_policy import FinancialProfile
from src.services.decision_service import DecisionService, InterviewResult
from src.services.insights import is_stretched
from src.utils.formatting import format_money

ASKED_IN: dict[State, FieldName] = {
    State.INTERVIEW_INCOME: "renda_mensal",
    State.INTERVIEW_EMPLOYMENT: "tipo_emprego",
    State.INTERVIEW_EXPENSES: "despesas",
    State.INTERVIEW_DEPENDENTS: "num_dependentes",
    State.INTERVIEW_DEBTS: "tem_dividas",
}
STATE_OF = {name: state for state, name in ASKED_IN.items()}


class InterviewFlow(Flow):
    name = "interview"
    agent = AgentType.INTERVIEW
    intents = frozenset({"interview"})
    states = frozenset({*ASKED_IN, State.INTERVIEW_CONFIRM})
    action_types = frozenset({"profile_update"})

    def __init__(self, actions: ActionDesk, decisions: DecisionService) -> None:
        self._actions = actions
        self._decisions = decisions

    # ---------------------------------------------------------------- entradas

    async def start(self, turn: Turn) -> Reply:
        session = turn.session
        data = session.flow_data(self.name)
        heard = extract_profile(statements(turn.text))
        doubt = self._take(data, heard, turn.text)
        standing = await self._decisions.standing(session.customer)
        lead = [intro(standing, session, complete=not missing(data))]
        known = facts(data, ProfileDraft.FIELDS)
        if known and missing(data):
            lead.append(t("interview.already_noted", facts=known))
        return self._next(session, heard, doubt, lead)

    async def handle(self, turn: Turn) -> Reply:
        session = turn.session
        data = session.flow_data(self.name)
        asked = ASKED_IN.get(session.state)
        heard = self._read(turn, asked, data)
        topic = question_about(turn.text, asked, turn.rules.intent)
        lead = [answer_doubt(topic, data)] if topic else []

        if heard.filled() or heard.problems:
            return self._record(turn, heard, asked, lead)
        if lead:
            return self._ask_again(session, lead)
        if asked is None and (settled := await self._answer_summary(turn)):
            return settled
        if fields := to_fix(turn, asked, data):
            data.update(dict.fromkeys(fields), fixing=None, guess=None)
            return self._ask_missing(session, [t("interview.fixing")])
        guess = data.get("guess")
        if guess and not guess.refused and turn.control == "no":
            data["guess"] = replace(guess, refused=True)
            return Reply.ask(ask_for(guess.field, data), STATE_OF[guess.field])
        if asked is None:
            action = self._propose(session)
            text = t("interview.confirm_retry", summary=describe_profile(action.answers))
            return replace(Reply.unclear(text), action=action)
        return Reply.unclear(explain_question(asked, turn.text))

    def prompt(self, session: Session) -> Reply:
        return self._ask_again(session, [])

    def accepts(self, turn: Turn) -> bool:
        """ "Ganho 8 mil" responde à oferta de entrevista tão bem quanto um "sim"."""
        return bool(extract_profile(statements(turn.text)).filled())

    def answer_about_offer(self, turn: Turn) -> str | None:
        topic = question_about_offer(turn.text, turn.rules.intent)
        return answer_doubt(topic, {}) if topic else None

    def step_back(self, session: Session) -> Reply | None:
        """Esquece a resposta anterior e pergunta de novo. Na primeira pergunta, não há para onde."""
        data = session.flow_data(self.name)
        asked = ASKED_IN.get(session.state)
        fields = questions()
        before = fields[: fields.index(asked)] if asked else fields
        if not before:
            return None
        data.update({before[-1]: None, "guess": None, "fixing": None, "last": None})
        return self._ask_missing(session, [])

    def cancel(self, session: Session) -> Reply:
        self._forget(session)
        return Reply.done(t("interview.cancelled", menu=t("menu.list")))

    async def declined(self, turn: Turn) -> Reply:
        """O "não" ao resumo quase sempre quer dizer que algo está errado, não que a pessoa desistiu.

        Apagar as respostas obrigava a ditar tudo de novo por causa de uma.
        """
        session = turn.session
        if session.state is not State.INTERVIEW_CONFIRM:
            self._forget(session)
            return await super().declined(turn)
        _drop_card(session)
        session.flow_data(self.name)["fixing"] = True
        return Reply(t("interview.what_is_wrong"), expects="free_text")

    async def settled(self, turn: Turn, result: Settled) -> Reply:
        session, interview = turn.session, result.result
        assert isinstance(interview, InterviewResult)
        decision = interview.decision
        self._forget(session)
        if not interview.scored:
            hint, closing = reset_hint(session), t("menu.anything_else")
            text = paragraphs([describe_interview(interview), hint, closing])
            return Reply.done(text, decision=decision)

        change = score_change(decision.score_after - decision.score_before)
        parts: list[str | None] = [
            t("interview.done", previous=decision.score_before, new=decision.score_after),
            f"{change} {describe_interview(interview)}",
        ]
        # O reenvio de uma confirmação antiga repete o resultado, sem abrir outra proposta por cima
        # do que o cliente fez depois.
        increase = await self._propose_increase(session) if interview.status == "created" else None
        if increase is None:
            parts.append(t("menu.anything_else"))
            return Reply.done(paragraphs(parts), decision=decision)
        key = "offer_review" if increase.expected_outcome == "pending_review" else "offer_increase"
        limit, proposed = (format_money(value) for value in increase.limits)
        parts.append(t(f"interview.{key}", limit=limit, proposed=proposed))
        return Reply.done(paragraphs(parts), action=increase, decision=decision)

    # ---------------------------------------------------------------- leitura

    def _read(self, turn: Turn, asked: FieldName | None, data: dict) -> ProfileDraft:
        """O que a mensagem declara, já com a resposta a um "você quis dizer...?" pendente."""
        said = statements(turn.text)
        stated = extract_profile(said)
        guess = data.get("guess")
        if guess and (confirmed := settle_guess(guess, turn)) is not None:
            if getattr(stated, guess.field) is None:
                setattr(stated, guess.field, confirmed)
            return stated
        if asked is None:
            return stated if stated.filled() or stated.problems else read_fix(said)
        answer = read_answer(asked, said)
        if is_about_something_else(turn, asked, answer):
            return stated
        last = data.get("last")
        # "Na verdade 7 mil", na pergunta seguinte: sem rótulo, conserta a resposta anterior. Um valor
        # solto na pergunta do trabalho também só pode ser da renda.
        fixes = is_correction(said) or (asked == "tipo_emprego" and bool(scan(said).found))
        if last and not answer.filled() and not answer.problems and fixes:
            return read_answer(last, said)
        return answer

    def _record(
        self, turn: Turn, heard: ProfileDraft, asked: FieldName | None, lead: list[str]
    ) -> Reply:
        data = turn.session.flow_data(self.name)
        before = dict(data)
        doubt = self._take(data, heard, turn.text)
        changed = [
            name for name in heard.filled() if before.get(name) not in (None, data.get(name))
        ]
        if reads_dollars_as_reais(turn.text) and (money := _money_heard(heard)):
            lead.append(t("interview.read_in_reais", facts=facts(data, money)))
        extra = [name for name in heard.filled() if name != asked and name not in changed]
        if changed:
            lead.append(t("interview.corrected", facts=facts(data, changed)))
        if extra and missing(data):
            lead.append(t("interview.already_noted", facts=facts(data, extra)))
        if asked == "renda_mensal" and not changed and (income := summed_up(heard, turn.text)):
            lead.append(t("interview.income_per_month", value=format_money(income)))
        if asked and data.get(asked) is not None:
            data["last"] = asked
        return self._next(turn.session, heard, doubt, lead)

    def _take(self, data: dict, heard: ProfileDraft, text: str) -> Guess | None:
        """Guarda o que é certo e devolve o valor que precisa de um "sim" antes."""
        pending: Guess | None = data.get("guess")
        doubt = find_doubt(heard, text, pending)
        heard.overwrite(data)
        settle_work(data)
        settled = pending is not None and data.get(pending.field) is not None
        data["guess"] = doubt or (None if settled else pending)
        data["fixing"] = None
        # O cliente disse que o valor de antes não vale, e o novo ainda não se sabe qual é.
        data.update(dict.fromkeys([*heard.problems, *([doubt.field] if doubt else [])]))
        if heard.filled():
            add_step("tool", t("trace.interview"), facts(data, heard.filled()))
        return doubt

    # ---------------------------------------------------------------- perguntas

    def _next(
        self, session: Session, heard: ProfileDraft, doubt: Guess | None, lead: list[str]
    ) -> Reply:
        """O valor que não serviu, a dúvida, a próxima pergunta ou o resumo, nesta ordem."""
        if doubt or heard.problems:
            _drop_card(session)
        if doubt:
            text = paragraphs([*lead, check_guess(doubt)])
            return Reply(text, state=STATE_OF[doubt.field], expects="yes_no")
        if heard.problems:
            name = next(name for name in STATE_OF if name in heard.problems)
            return Reply.ask(paragraphs([*lead, explain_problem(name, heard)]), STATE_OF[name])
        return self._ask_missing(session, lead)

    def _ask_missing(self, session: Session, lead: Sequence[str]) -> Reply:
        data = session.flow_data(self.name)
        if left := missing(data):
            _drop_card(session)
            return Reply.ask(paragraphs([*lead, ask_for(left[0], data)]), STATE_OF[left[0]])
        action = self._propose(session)
        summary = t("interview.confirm", summary=describe_profile(action.answers))
        return Reply(
            paragraphs([*lead, summary]), state=State.INTERVIEW_CONFIRM, action=action
        )

    def _ask_again(self, session: Session, lead: list[str]) -> Reply:
        """A pergunta em curso, depois de uma dúvida respondida ou de um "repete"."""
        data = session.flow_data(self.name)
        guess = data.get("guess")
        if guess and not guess.refused:
            return Reply(paragraphs([*lead, check_guess(guess)]), expects="yes_no")
        asked = ASKED_IN.get(session.state)
        if asked:
            return Reply(paragraphs([*lead, ask_for(asked, data)]))
        return self._ask_missing(session, lead)

    # ---------------------------------------------------------------- resumo e propostas

    async def _answer_summary(self, turn: Turn) -> Reply | None:
        """O "sim" ou o "não" ao resumo. `None` se a mensagem não é nenhum dos dois."""
        session, data = turn.session, turn.session.flow_data(self.name)
        if refuses_to_save(turn.text):
            return self.cancel(session)
        fixing = data.get("fixing")
        complains = turn.control == "no" or (may_be_a_fix(turn) and wants_to_fix(turn.text))
        if complains and not to_fix(turn, None, data):
            # Um segundo "não", a "o que está errado?", é de quem não quer mais.
            again = fixing and turn.control == "no"
            return self.cancel(session) if again else await self.declined(turn)
        if fixing or not approves(turn):
            return None
        action = self._actions.open_action(session)
        if action is None or action.type != "profile_update":
            return self._ask_missing(session, [t("interview.expired")])
        return await self.settled(turn, await self._actions.confirm(session, action.id))

    def _propose(self, session: Session) -> ProposedAction:
        """A proposta que o resumo mostra, sempre com as respostas de agora.

        Uma proposta nova substitui a anterior: o cartão de antes de uma correção deixa de valer.
        """
        data = session.flow_data(self.name)
        data["fixing"] = None
        # O que não foi perguntado vai nulo, e não com uma resposta que ninguém deu.
        unasked: dict[str, Any] = dict.fromkeys(ProfileDraft.FIELDS)
        profile = FinancialProfile(**unasked | {name: data[name] for name in questions()})
        action = self._actions.open_action(session)
        if action and action.type == "profile_update" and action.profile == profile:
            return action
        return self._actions.propose(session, "profile_update", profile=profile)

    async def _propose_increase(self, session: Session) -> ProposedAction | None:
        """O aumento que o score de agora permite, se vale a pena oferecer.

        Não a quem declarou dívida ou gasta mais do que ganha: sugerir mais crédito a quem já está
        apertado serve à meta do banco, não ao cliente. Quem quiser ainda pode pedir.
        """
        cpf = session.customer
        standing = await self._decisions.standing(cpf)
        amount = standing.best_offer or standing.ceiling
        if is_stretched(standing.latest_profile) or amount <= standing.client.limite_atual:
            return None
        preview = await self._decisions.preview_increase(cpf, amount)
        outcome = preview.evaluation.outcome
        if outcome == "pending_review" and standing.open_review:
            # Só cabe um pedido por vez na fila, e já há um esperando.
            return None
        # Daqui em diante a conversa é sobre o aumento: "melhor 6 mil" muda o valor proposto.
        session.intent = "request_increase"
        return self._actions.propose(
            session,
            "limit_increase",
            current=preview.limit_before,
            proposed=preview.requested,
            expected_outcome="approved" if outcome == "approved" else "pending_review",
        )

    def _forget(self, session: Session) -> None:
        """Apaga as respostas, a pausa e o cartão: a entrevista acabou, gravada ou não."""
        session.data.pop(self.name, None)
        if session.paused and session.paused.flow == self.name:
            session.paused = None
        _drop_card(session)


def _money_heard(heard: ProfileDraft) -> list[FieldName]:
    return [name for name in MONEY_FIELDS if getattr(heard, name) is not None]


def _drop_card(session: Session) -> None:
    """O cartão do resumo deixa de valer: as respostas dele estão erradas ou incompletas."""
    if session.action and session.action.type == "profile_update":
        session.action = None
