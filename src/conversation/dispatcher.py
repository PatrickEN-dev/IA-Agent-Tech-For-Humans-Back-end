"""Quem responde a uma mensagem: um comando, a pergunta em aberto, o fluxo do estado ou a intenção.

A ordem importa e é a mesma em todo lugar. O que é próprio de um assunto mora em `flows/`; aqui só
se decide a quem entregar o turno.
"""

import logging
import re
from collections.abc import Awaitable, Iterable
from dataclasses import replace

from src.conversation import about, questions, small_talk
from src.conversation.actions import (
    ACTION_INTENT,
    ActionAlreadyDone,
    ActionDesk,
    ActionExpired,
    ActionGone,
    ProposedAction,
    describe_action,
    describe_decision,
)
from src.conversation.flow import Flow, Reply, Turn
from src.conversation.responses import Responder
from src.conversation.session import Offer, Paused, Session, State
from src.conversation.sign_in import SignIn
from src.i18n import get_locale, requested_language, t
from src.nlu.amounts import scan
from src.nlu.control import goes_back, is_polite_no, is_soft_yes
from src.nlu.subjects import Subject, subjects_in
from src.nlu.text import clean, has_digits
from src.observability.trace import add_step, decided_by
from src.services.llm_service import LLMService
from src.utils.exceptions import (
    ClientNotFoundError,
    DomainError,
    LimitChanged,
    SsnNotAccepted,
)

logger = logging.getLogger(__name__)

# Com um cartão na tela, isto não o aceita nem o recusa: a pergunta é feita de novo.
_NOT_AN_ANSWER_TO_A_CARD = (None, "confirm", "off_topic", "thanks", "greeting")

# Depois de tantas respostas não entendidas seguidas, lembramos que dá para sair com "cancelar".
_MISSES_BEFORE_HINT = 2
# Uma oferta é um convite: perguntada duas vezes sem um sim ou um não, ela sai do caminho.
_MISSES_BEFORE_LETTING_GO = 2
# "That's it" no menu encerra a conversa. No meio de uma pergunta só fecha a resposta anterior, e sair
# dali apagaria o cadastro ou a entrevista pela metade.
_ONLY_THAT = re.compile(
    r"(?:(?:and|e|ok) )?(?:that is|this is|it is) (?:it|all|everything)|nothing else|nada mais"
    r"|(?:(?:e|era) )?so isso|(?:isso )?e tudo|e isso"
)
# O que um fluxo pode ler no meio de outro. Só perguntas: um pedido de limite ou um "por quê?"
# dito ali responde à pergunta que está aberta. Pedir uma pessoa nunca responde a nenhuma delas.
_READ_IN_ANY_FLOW = frozenset(
    {"credit_limit", "request_status", "request_review", "score_info", "support_status", "human_handoff"}
)
# Estas respostas já começam por reconhecer o que aconteceu com a pessoa.
_ALREADY_HEAR_THE_PERSON = frozenset({"complaint", "hardship", "urgent_security"})


class Dispatcher:
    def __init__(
        self,
        flows: Iterable[Flow],
        *,
        actions: ActionDesk,
        sign_in: SignIn,
        llm: LLMService,
        responder: Responder,
    ) -> None:
        self._flows = flows = tuple(flows)
        self._by_state = {state: flow for flow in flows for state in flow.states}
        self._by_intent = {name: flow for flow in flows for name in flow.intents}
        self._by_action = {kind: flow for flow in flows for kind in flow.action_types}
        self._actions = actions
        self._sign_in = sign_in
        self._llm = llm
        self._responder = responder

    async def safely(self, session: Session, work: Awaitable[Reply]) -> Reply:
        """Uma regra de negócio vira resposta; um erro inesperado não derruba a conversa."""
        known = tuple(session.settled)
        try:
            return await work
        except ClientNotFoundError as exc:
            # A cópia da persona foi apagada por baixo da conversa: não há mais quem atender.
            await self._sign_in.sign_out(session)
            return Reply(f"{exc.message}\n\n{t('auth.ask_cpf')}")
        except DomainError as exc:
            return self._home(session, exc.message)
        except Exception:
            logger.exception("Erro inesperado no turno (estado=%s)", session.state.value)
            told = await self._tell_what_was_written(session, known)
            return told or self._home(session, t("session.technical_error"))

    async def _tell_what_was_written(self, session: Session, known: tuple[str, ...]) -> Reply | None:
        """O turno falhou depois de gravar. "Tente de novo" esconderia que o limite já mudou."""
        written = next((action_id for action_id in session.settled if action_id not in known), None)
        if written is None:
            return None
        try:
            decision = (await self._actions.confirm(session, written)).decision
        except Exception:
            logger.exception("Decisao gravada, e nem a releitura dela funcionou")
            return None
        text = f"{describe_decision(decision)}\n\n{t('menu.anything_else')}"
        return self._home(session, text, decision=decision)

    @staticmethod
    def _home(session: Session, text: str, **signals: object) -> Reply:
        """Encerra o que estava em curso. Sem login não há menu para onde voltar."""
        return Reply.done(text, **signals) if session.signed_in else Reply(text)

    async def answer(self, turn: Turn) -> Reply:
        session = turn.session
        if session.locked and turn.rules.intent != "urgent_security":
            return Reply(t("session.locked"))
        if not turn.text:
            return self._ask_again(session)
        reply = (
            self._language_request(turn)
            or await self._two_subjects(turn)
            or await self._command(turn)
        )
        if reply is None:
            flow = self._by_state.get(session.state)
            reply = await (self._in_flow(flow, turn) if flow else self._at_menu(turn))
        if session.signed_in and not turn.began_signed_in:
            return await self.after_sign_in(turn, reply)
        return reply

    def refuse_ssn(self, session: Session) -> Reply:
        """A mensagem trazia um Social Security: diz que ele não ficou e volta à pergunta em aberto.

        Não gasta tentativa de login. Também não diz se o número é válido, o que seria conferi-lo.
        """
        if session.locked:
            return Reply(t("session.locked"))
        decided_by("rule")
        return self._and_back(
            session, SsnNotAccepted().message, otherwise=t("menu.anything_else")
        )

    async def after_sign_in(self, turn: Turn, greeting: Reply) -> Reply:
        """Completa a saudação com o que o cliente pediu antes de entrar, ou com o menu."""
        session = turn.session
        request, session.pending_request = session.pending_request, None
        flow = self._by_intent.get(request.intent) if request else None
        if request is None or flow is None:
            menu = t("menu.how_can_i_help", menu=t("menu.list"))
            return replace(greeting, text=f"{greeting.text}\n\n{menu}", state=State.AUTHENTICATED)
        asked = Turn(request.text, session)
        following = await self._two_subjects(asked) or await self._start(flow, request.intent, asked)
        return replace(following, text=f"{greeting.text}\n\n{following.text}")

    def _something_open(self, session: Session) -> bool:
        """Há uma pergunta esperando resposta, seja de um fluxo, de um cartão ou de uma oferta?"""
        card = session.action_in_focus and self._actions.open_action(session) is not None
        return session.state in self._by_state or card or session.offer is not None

    def _say_again(self, session: Session) -> Reply:
        """ "Não entendi": sem pergunta em aberto, o que repetir é a última resposta."""
        card = session.action_in_focus and self._actions.open_action(session) is not None
        if session.offer and not card and session.offer.intent != "my_data":
            # Repetir a mesma pergunta a quem não a entendeu não ajuda: diz o que o "sim" faz.
            again = self._repeat_offer(session.offer, "offer.again")
            return replace(again, text=f"{t(f'offer.explain.{session.offer.intent}')} {again.text}")
        if self._something_open(session):
            return self._ask_again(session)
        last = next((each for each in reversed(session.messages) if each.role == "assistant"), None)
        if last is None or last.locale != session.locale:
            return self._ask_again(session)
        return Reply(last.content)

    def _about_me(self, turn: Turn) -> Reply | None:
        """ "Quem é você?", "pra que o CPF?": responde e volta à pergunta que estava em aberto."""
        session = turn.session
        ours = turn.rules.intent in (None, "off_topic") or self._doubts_us(turn)
        if ours and (line := small_talk.answer(turn.text)):
            decided_by("rule")
            return self._and_back(session, line, otherwise=t("small_talk.can"))
        # "Is that in dollars?" cita uma moeda, e as regras leem uma cotação.
        asks_a_word = about.glossary(turn.text) is not None
        keeps_the_cpf = not session.signed_in and about.refuses_the_cpf(turn.text)
        # Depois do login a pergunta pode ser sobre uma decisão gravada, e quem sabe é o fluxo dela.
        asks_how = not session.signed_in and about.asks_how_we_decide(turn.text)
        if not (ours or asks_a_word or keeps_the_cpf or asks_how):
            return None
        topic = about.topic_of(turn.text, session.state)
        in_flow = session.signed_in and session.state in self._by_state
        if topic is None or (topic == "can" and in_flow):
            # "Ajuda" no meio de um fluxo é sobre a pergunta dele, e quem a explica é ele.
            return None
        decided_by("rule")
        status = self._llm.gateway.status()
        text = about.describe(
            topic, session.state, model=status["model"] if status["enabled"] else None
        )
        closing = "" if topic == "can" else t("menu.anything_else")
        return self._and_back(session, text, otherwise=closing)

    def _and_back(self, session: Session, text: str, *, otherwise: str) -> Reply:
        """Responde e volta ao que estava aberto, sem tocar nele. `otherwise` fecha a resposta quando
        não havia nada."""
        if not self._something_open(session):
            return Reply(f"{text}\n\n{otherwise}" if otherwise else text, amount=session.amount)
        again = self._ask_again(session)
        asked_at_the_end = again.offer is not None and again.offer.question
        text = text if asked_at_the_end else f"{text}\n\n{again.text}"
        return replace(again, text=text, warm=False, amount=session.amount)

    async def _aside(self, turn: Turn) -> Reply | None:
        """Uma pergunta com assunto claro, que algum fluxo sabe responder sem mexer no que está aberto."""
        if not turn.session.signed_in:
            return None
        for flow in self._flows:
            if (told := await flow.aside(turn)) is not None:
                decided_by("rule")
                reply = self._and_back(turn.session, told, otherwise=t("menu.anything_else"))
                return self._hear_anger(turn, reply)
        return None

    @staticmethod
    def _hear_anger(turn: Turn, reply: Reply) -> Reply:
        """Quem chega com raiva recebe a mesma resposta, e antes dela uma frase que diz que foi ouvido."""
        if not questions.sounds_angry(turn.text):
            return reply
        return replace(reply, text=f"{t('support.heard_anger')}\n\n{reply.text}")

    @staticmethod
    def _doubts_us(turn: Turn) -> bool:
        """ "É golpe?" na porta de entrada é sobre este site. Depois dela, ou de um relato, pode ser
        sobre uma ligação que a pessoa recebeu, e "não é golpe" seria a pior resposta possível."""
        if not about.only_asks_if_safe(turn.text):
            return False
        at_the_door = not turn.session.signed_in and turn.session.intent != "urgent_security"
        return at_the_door or turn.rules.intent != "urgent_security"

    def _ask_again(self, session: Session) -> Reply:
        """A última pergunta outra vez, seja ela de uma proposta, de uma oferta ou de um fluxo."""
        action = self._actions.open_action(session)
        if action and session.action_in_focus:
            return Reply(t("action.confirm", summary=describe_action(action)), action=action)
        if session.offer:
            return self._repeat_offer(session.offer, "offer.again")
        flow = self._by_state.get(session.state)
        if flow:
            return flow.prompt(session)
        return Reply(t("menu.how_can_i_help", menu=t("menu.list")), warm=True)

    def _language_request(self, turn: Turn) -> Reply | None:
        """ "Fala inglês?" e mais nada: responde no idioma novo e repete a pergunta em curso."""
        if requested_language(turn.text) is None or turn.rules.intent not in (None, "off_topic"):
            return None
        again = self._ask_again(turn.session)
        return replace(again, text=f"{t('session.language_switched')}\n\n{again.text}", warm=False)

    async def _command(self, turn: Turn) -> Reply | None:
        session, flow = turn.session, self._by_state.get(turn.session.state)
        if turn.rules.intent == "urgent_security" and (
            reply := self._about_me(turn) or await self._open(turn)
        ):
            return reply
        if turn.control == "human" and (reply := await self._open(turn, "human_handoff")):
            return reply
        if session.offer and turn.repeats_the_offer:
            decided_by("rule")
            return await self._start(self._by_intent[session.offer.intent], session.offer.intent, turn)
        if turn.control == "goodbye" and self._from_context(turn) == "close_case":
            # "Não preciso mais", logo depois de pedir um atendente. Sair apagaria a demonstração.
            self._trace_context("close_case")
            return await self._open(turn, "close_case")
        if turn.control == "goodbye" and not (flow and _ONLY_THAT.fullmatch(clean(turn.text))):
            decided_by("rule")
            return await self._goodbye(session)
        if turn.control == "cancel" and flow:
            decided_by("rule")
            earlier = flow.step_back(session) if goes_back(turn.text) else None
            return earlier or flow.cancel(session)
        if turn.control == "repeat":
            # "What now?" fora de um fluxo pede o próximo passo, e não a última resposta outra vez.
            if flow is None and (told := await self._aside(turn)):
                return told
            decided_by("rule")
            return self._say_again(session)
        return None

    # ---------------------------------------------------------------- dois assuntos de uma vez

    async def _two_subjects(self, turn: Turn) -> Reply | None:
        """ "Qual meu limite e quanto está o dólar?": nenhum dos dois some em silêncio.

        O que é só consulta é respondido na hora. O que pede uma conversa vai um por vez, e a
        resposta diz qual ficou para depois. Dentro de um fluxo a pergunta em aberto vem antes.
        """
        session = turn.session
        if not session.signed_in or session.state in self._by_state:
            return None
        asked = subjects_in(turn.text)
        if turn.rules.intent == "score_info" and [item.intent for item in asked] == ["credit_limit"]:
            # A tela do limite já traz o score, e a do score não traz o limite.
            return await self._open(Turn(asked[0].text, session), "credit_limit")
        if len(asked) < 2:
            return None

        urgent = next((item for item in asked if item.intent == "urgent_security"), None)
        if urgent is not None:
            # Nada de crédito por cima de um roubo: o outro pedido só é lembrado, no fim.
            reply = await self._open(turn, "urgent_security")
            waiting = self._name([item for item in asked if item is not urgent])
            return reply and replace(
                reply, text=f"{reply.text}\n\n{t('two_subjects.after_urgent', others=waiting)}"
            )

        answers = [(item, await self._glance(item, turn)) for item in asked]
        first = next((item for item, answer in answers if answer is None), asked[-1])
        parts = [answer for item, answer in answers if answer is not None and item is not first]
        later = [item for item, answer in answers if answer is None and item is not first]
        if later:
            parts.append(t("two_subjects.one_at_a_time", others=self._name(later)))
        rest = turn.text
        for item, _ in answers:
            # Os valores do outro assunto não podem virar o valor deste.
            rest = rest if item is first else rest.replace(item.text, " ", 1)
        main = Turn(rest.strip(), session, sent_unaware=turn.sent_unaware)
        reply = await self._open(main, first.intent)
        return reply and replace(reply, text="\n\n".join([*parts, reply.text]))

    async def _with_asides(self, flow: Flow, turn: Turn, reply: Reply) -> Reply:
        """ "8 mil, e quanto está o dólar?": a resposta entra no fluxo e a consulta também é feita."""
        if not turn.session.signed_in:
            return reply
        others = [item for item in subjects_in(turn.text) if item.intent not in flow.intents]
        parts = [answer for item in others if (answer := await self._glance(item, turn))]
        return replace(reply, text="\n\n".join([*parts, reply.text]))

    async def _glance(self, subject: Subject, turn: Turn) -> str | None:
        flow = self._by_intent[subject.intent]
        aside = Turn(subject.text, turn.session, intent=subject.intent)
        answer = await flow.glance(aside)
        if answer is not None:
            label = t(f"trace.intent.{subject.intent}")
            add_step("intent", t("trace.intent_also"), label)
        return answer

    @staticmethod
    def _name(subjects: Iterable[Subject]) -> str:
        labels = [t(f"two_subjects.subject.{item.intent}") for item in subjects]
        return t("two_subjects.and").join(labels)

    async def _open(self, turn: Turn, intent: str | None = None) -> Reply | None:
        """Abre o dono da intenção, se há um e ele pode atender agora."""
        intent = intent or turn.rules.intent
        flow = self._by_intent.get(intent or "")
        if flow is None or intent is None:
            return None
        if not turn.session.signed_in and intent not in flow.before_sign_in:
            return None
        if intent == turn.rules.intent:
            self._responder.trace_rule(turn)
        self._pause(turn.session, unless=flow)
        return await self._start(flow, intent, turn)

    async def _goodbye(self, session: Session) -> Reply:
        name = session.first_name
        await self._sign_in.sign_out(session)
        text = t("session.goodbye_named", name=name) if name else t("session.goodbye")
        return Reply(text, state=State.GOODBYE, warm=True)

    # ---------------------------------------------------------------- dentro de um fluxo

    async def _in_flow(self, flow: Flow, turn: Turn) -> Reply:
        session = turn.session
        reply = await flow.handle(turn)
        if reply.understood:
            session.flow_misses = 0
            return await self._with_asides(flow, turn, reply)
        if self._gives_up(flow, turn):
            return flow.cancel(session)
        if told := await self._aside(turn):
            return told
        if turn.rules.intent != session.intent and (other := await self._open(turn)):
            return other
        meant = None if scan(turn.text).found else self._from_context(turn)
        if meant in _READ_IN_ANY_FLOW and (other := await self._open(turn, meant)):
            self._trace_context(meant)
            return other
        if about_me := self._about_me(turn):
            return about_me
        session.flow_misses += 1
        if session.signed_in and session.flow_misses >= _MISSES_BEFORE_HINT:
            return replace(reply, text=f"{reply.text}\n\n{t('menu.cancel_hint')}")
        return reply

    @staticmethod
    def _gives_up(flow: Flow, turn: Turn) -> bool:
        """Desistiu sem dizer "cancelar"? "Não quero mais aumento", ou um "não" a "qual moeda?".

        Com respostas já dadas o "não" sozinho é ambíguo, e apagar o que o cliente contou custa
        mais do que perguntar de novo.
        """
        if turn.rules.intent != "reject":
            return False
        if turn.rules.negated in flow.intents:
            return True
        asked_yes_or_no = turn.session.expects == "yes_no"
        return turn.control == "no" and not asked_yes_or_no and not turn.session.has_answers(flow.name)

    def _pause(self, session: Session, *, unless: Flow) -> None:
        """Guarda o fluxo em curso, se ele já tinha recebido alguma resposta."""
        flow = self._by_state.get(session.state)
        if flow is None or flow is unless or not session.signed_in or session.intent is None:
            return
        if session.has_answers(flow.name):
            session.paused = Paused(flow.name, session.state, session.intent)

    async def _start(self, flow: Flow, intent: str, turn: Turn) -> Reply:
        session = turn.session
        offer, session.offer = session.offer, None
        turn.intent = session.intent = intent
        turn.offer = offer if offer and offer.intent in flow.intents else None
        if session.paused and session.paused.flow == flow.name:
            session.paused = None
        session.agent = flow.agent
        session.flow_misses = 0
        add_step("transition", t("trace.flow"), t(f"trace.intent.{intent}"))
        reply = await flow.start(turn)
        return reply if intent in _ALREADY_HEAR_THE_PERSON else self._hear_anger(turn, reply)

    # ---------------------------------------------------------------- no menu

    async def _at_menu(self, turn: Turn) -> Reply:
        session = turn.session
        if told := await self._aside(turn):
            return told
        action = self._actions.open_action(session)
        if session.action and action is None and session.action_in_focus and turn.explicit_yes:
            # O "sim" chegou depois do prazo. Como no botão, refaz a proposta em vez de ignorá-lo.
            return await self.confirm(turn, session.action.id)
        if action and session.action_in_focus:
            owner = self._by_action[action.type]
            if turn.rules.intent in (None, "reject") and owner.accepts(turn):
                # "Na verdade, 9 mil" e "não, 9 mil": outro valor para o mesmo pedido.
                return await self._start(owner, ACTION_INTENT[action.type], turn)
            if turn.explicit_yes or turn.rules.intent == "reject":
                self._responder.trace_rule(turn)
                settle = self.confirm if turn.explicit_yes else self.reject
                return await settle(turn, action.id)

        if session.offer and (about_offer := self._about_offer(turn, session.offer)):
            return about_offer
        if self._from_context(turn) is None and (about_me := self._about_me(turn)):
            return about_me
        intent = await self._understand(turn)
        if action and session.action_in_focus and intent == "reject":
            # "Para de me oferecer limite" recusa o cartão sem dizer "não".
            return await self.reject(turn, action.id)
        if action and session.action_in_focus and intent in _NOT_AN_ANSWER_TO_A_CARD:
            session.flow_misses += 1
            note = await self._by_action[action.type].note_on(action, session)
            summary = "\n".join(part for part in (describe_action(action), note) if part)
            text = t("action.confirm", summary=summary)
            if session.flow_misses >= _MISSES_BEFORE_HINT:
                text = f"{text}\n\n{t('menu.cancel_hint')}"
            return Reply(text, action=action)
        if session.offer and (reply := await self._answer_offer(turn, session.offer, intent)):
            return reply
        if action and intent == "confirm":
            # O pedido ficou aberto lá atrás. Este "sim" pode ser para ele, então pergunta de novo.
            return Reply(t("action.confirm", summary=describe_action(action)), action=action)
        return await self._dispatch(turn, intent)

    async def _understand(self, turn: Turn) -> str | None:
        """Regras primeiro. O modelo só lê o que elas não leram, e nunca uma frase com número."""
        if meant := self._from_context(turn):
            self._trace_context(meant)
            return meant
        if turn.rules.intent is not None:
            self._responder.trace_rule(turn)
            return turn.rules.intent
        if has_digits(turn.text):
            # O passo a passo diria "não foi preciso", embaixo de um "não entendi".
            add_step("llm", t("trace.llm"), t("trace.skipped.digits"), status="skipped")
            return None
        turn.read_by_model = True
        found = await self._llm.gateway.classify(turn.text, locale=turn.locale)
        return found.intent if found else None

    @staticmethod
    def _trace_context(intent: str) -> None:
        decided_by("rule")
        add_step("intent", t("trace.intent_context"), t(f"trace.intent.{intent}"))

    def _from_context(self, turn: Turn) -> str | None:
        """O que a mensagem quer dizer por causa da última resposta, se algum fluxo souber.

        Vem antes das regras: "não, quero 1000 então" é uma recusa para elas, e aqui é outro pedido.
        """
        return next((intent for flow in self._flows if (intent := flow.reads(turn))), None)

    async def _answer_offer(self, turn: Turn, offer: Offer, intent: str | None) -> Reply | None:
        """Resolve a oferta em aberto, ou devolve `None` se o cliente falou de outra coisa."""
        session, flow = turn.session, self._by_intent[offer.intent]
        if intent == "confirm":
            paused = session.paused
            if paused and paused.flow == flow.name:
                session.paused = session.offer = None
                session.state, session.agent = paused.state, flow.agent
                session.intent = paused.intent
                return flow.prompt(session)
            return await self._start(flow, offer.intent, turn)
        if intent == "reject":
            if session.paused and session.paused.flow == flow.name:
                session.data.pop(flow.name, None)
                session.paused = None
                return flow.cancel(session)
            if is_polite_no(turn.text):
                return Reply(t("closing.nothing_else", name=session.first_name), warm=True)
            return Reply(t("menu.all_good", menu=t("menu.list")), warm=True)
        if intent is None and flow.accepts(turn):
            return await self._start(flow, offer.intent, turn)
        if intent not in self._by_intent and intent not in ("thanks", "greeting", "goodbye"):
            # Assunto de fora não é resposta: a oferta continua valendo, senão o "sim" que vem em
            # seguida não teria a que responder. Mas insistir nela para sempre é um beco.
            if offer.misses + 1 >= _MISSES_BEFORE_LETTING_GO:
                return None
            return self._repeat_offer(
                offer, "offer.off_topic" if intent == "off_topic" else "offer.yes_or_no"
            )
        return None

    def _about_offer(self, turn: Turn, offer: Offer) -> Reply | None:
        """ "Demora?" pergunta antes de aceitar. Cobrar um "sim ou não" ali era não ter ouvido."""
        told = self._by_intent[offer.intent].answer_about_offer(turn)
        if told is None:
            return None
        decided_by("rule")
        again = self._repeat_offer(offer, "offer.again")
        asks_at_the_end = again.offer is not None and again.offer.question
        return replace(again, text=told if asks_at_the_end else f"{told}\n\n{again.text}")

    @staticmethod
    def _repeat_offer(offer: Offer, key: str) -> Reply:
        """Repete a pergunta como ela foi feita, com o valor e tudo, se o idioma ainda é o mesmo."""
        missed = replace(offer, misses=offer.misses + (key != "offer.again"))
        if offer.question and offer.locale == get_locale():
            # A pergunta vai no fim, posta pelo motor, como na primeira vez.
            return Reply(t(f"{key}_same_question"), offer=missed)
        text = t(key, intent=t(f"intent_label.{offer.intent}"))
        return Reply(text, offer=replace(missed, question=""))

    async def _dispatch(self, turn: Turn, intent: str | None) -> Reply:
        session = turn.session
        name = session.first_name
        flow = self._by_intent.get(intent or "")
        if flow and intent:
            return await self._start(flow, intent, turn)
        if intent == "thanks":
            # Sem abertura do modelo: "Obrigado pela mensagem. Por nada, Camila!" agradece duas vezes.
            return Reply(t("closing.thanks", name=name))
        if intent == "goodbye":
            # Só o comando reconhecido por regra encerra. Sair apaga a demonstração do visitante, e
            # um palpite do modelo é pouco para isso.
            if turn.rules.intent == "goodbye":
                return await self._goodbye(session)
            return Reply(t("closing.nothing_else", name=name), warm=True)
        if turn.control == "cancel":
            return Reply(t("menu.all_good", menu=t("menu.list")), warm=True)
        if intent == "confirm":
            # "Ok" depois de uma resposta só diz que leu. "Sim" responde a "posso ajudar com mais
            # alguma coisa?".
            if is_soft_yes(turn.text):
                return Reply(t("closing.nothing_else", name=name), warm=True)
            return Reply(t("menu.how_can_i_help", menu=t("menu.list")), warm=True)
        if intent == "reject":
            # "Não quero aumento" recusa algo e ainda pode querer outra coisa. Um "não" sozinho, sem
            # nada em aberto, responde a "posso ajudar com mais alguma coisa?" e encerra o assunto.
            if turn.rules.negated:
                return Reply(t("menu.all_good", menu=t("menu.list")), warm=True)
            return Reply(t("closing.nothing_else", name=name), warm=True)
        if intent == "greeting":
            return Reply(t("session.hello_named", name=name, menu=t("menu.list")), warm=True)
        if intent == "off_topic":
            return Reply(t("menu.off_topic", menu=t("menu.list")))
        return Reply(t("menu.inline"))

    # ---------------------------------------------------------------- propostas

    async def confirm(self, turn: Turn, action_id: str) -> Reply:
        session = turn.session
        action = session.action
        try:
            result = await self._actions.confirm(session, action_id)
        except ActionGone as exc:
            return Reply(exc.message)
        except (ActionExpired, LimitChanged) as exc:
            reason = "expired" if isinstance(exc, ActionExpired) else "limit_changed"
            return await self._propose_again(session, action, reason)
        flow = self._by_action.get(result.action.type)
        if flow is None:
            raise RuntimeError(f"Nenhum fluxo conta o resultado de {result.action.type}")
        # O botão pode ser clicado no meio da entrevista. Sem a pausa as respostas sumiam, e a
        # seguinte ("60 mil", de renda) era lida como outro pedido de limite.
        self._pause(session, unless=flow)
        session.agent = flow.agent
        return await flow.settled(turn, result)

    async def _propose_again(
        self, session: Session, action: ProposedAction | None, reason: str
    ) -> Reply:
        """Nada foi gravado. Refaz a proposta com os números de agora, se ela ainda couber."""
        renewed = await self._actions.renew(session, action) if action else None
        if renewed is None:
            return Reply(t("action.no_longer_applies"))
        summary = describe_action(renewed)
        return Reply(t(f"action.renewed.{reason}", summary=summary), action=renewed)

    async def reject(self, turn: Turn, action_id: str) -> Reply:
        action = turn.session.action
        try:
            self._actions.reject(turn.session, action_id)
        except (ActionAlreadyDone, ActionGone) as exc:
            return Reply(exc.message)
        owner = self._by_action.get(action.type) if action else None
        return await owner.declined(turn) if owner else Reply(t("action.rejected"))

