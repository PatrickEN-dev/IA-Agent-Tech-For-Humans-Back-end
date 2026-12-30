"""Um turno de conversa, do id recebido à resposta tipada.

A ordem é sempre a mesma: tranca a sessão, escolhe o idioma, abre o trace, atende comandos, e só
então entrega a mensagem a quem está esperando por ela: a proposta ou oferta em aberto, o fluxo do
estado atual ou o dono da intenção. O que é próprio de um assunto mora em `flows/`.
"""

import logging
from collections.abc import AsyncGenerator, Awaitable, Iterable
from contextlib import asynccontextmanager
from dataclasses import replace

from src.config import get_settings
from src.conversation.actions import (
    ActionDesk,
    ActionExpired,
    ActionGone,
    ProposedAction,
    describe_action,
)
from src.conversation.flow import Flow, Reply, Turn
from src.conversation.responses import Responder
from src.conversation.session import Offer, Paused, Session, SessionStore, State
from src.conversation.sign_in import SignIn
from src.i18n import Locale, get_locale, requested_language, t, use_locale
from src.models.chat_schemas import ChatResponse, SessionSnapshot
from src.models.domain import Client
from src.nlu.text import has_digits
from src.observability.metrics import measure_turn
from src.observability.trace import add_step, decided_by, identify
from src.services.llm_service import LLMService
from src.services.sandbox_service import SandboxService
from src.utils.exceptions import (
    ClientNotFoundError,
    DomainError,
    LimitChanged,
    SandboxNotFound,
)
from src.utils.formatting import format_brl
from src.utils.logging_config import request_id_var

logger = logging.getLogger(__name__)

# Depois de tantas respostas não entendidas seguidas, lembramos que dá para sair com "cancelar".
_MISSES_BEFORE_HINT = 2
_SWEEP_EVERY_SECONDS = 60.0


class ConversationEngine:
    def __init__(
        self,
        *,
        store: SessionStore,
        flows: Iterable[Flow],
        actions: ActionDesk,
        sign_in: SignIn,
        sandboxes: SandboxService,
        llm: LLMService,
        responder: Responder,
    ) -> None:
        self._store = store
        self._flows = {flow.name: flow for flow in flows}
        self._by_state = {state: flow for flow in self._flows.values() for state in flow.states}
        self._by_intent = {name: flow for flow in self._flows.values() for name in flow.intents}
        self._by_action = {kind: flow for flow in self._flows.values() for kind in flow.action_types}
        self._actions = actions
        self._sign_in = sign_in
        self._sandboxes = sandboxes
        self._llm = llm
        self._responder = responder
        self._swept_at = store.now()

    # ---------------------------------------------------------------- entradas

    async def start(self, ui_locale: Locale | None = None) -> ChatResponse:
        await self._sweep()
        session = self._store.create(ui_locale or get_locale(), ui_locale=ui_locale)
        with use_locale(session.locale):
            welcome = Reply(t("session.welcome", menu=t("menu.list")))
            return await self._responder.respond(session, welcome)

    async def chat(
        self,
        session_id: str | None,
        text: str,
        *,
        ui_locale: Locale | None = None,
        client_message_id: str | None = None,
    ) -> ChatResponse:
        async with self._locked(session_id) as known:
            # Depois da trava: o primeiro envio podia estar em andamento. Vale também para o id
            # antigo, porque o login troca o id e o reenvio da data de nascimento chega com ele.
            if replayed := self._store.replay(session_id, client_message_id):
                return replayed
            session = known or self._new_session(session_id, ui_locale)
            if session.state is State.GOODBYE and not session.locked:
                session.start_over()
            text = text.strip()
            locale = session.choose_locale(text, ui_locale)
            with (
                use_locale(locale),
                measure_turn(request_id=request_id_var.get(), locale=locale),
            ):
                identify(session.user_name)
                turn = Turn(text, session)
                too_long = len(text) > get_settings().max_message_length
                if text:
                    kept = f"{text[:200]}..." if too_long else text
                    session.add_message("user", kept, message_id=client_message_id)
                reply = (
                    Reply(t("session.message_too_long"))
                    if too_long
                    else await self._safely(session, self._answer(turn))
                )
                response = await self._responder.respond(session, reply, turn)
            session.remember_answer(client_message_id, response)
            return response

    async def act(
        self, session_id: str, action_id: str, *, confirm: bool, ui_locale: Locale | None = None
    ) -> ChatResponse:
        """O botão do cartão. O mesmo clique repetido recebe a mesma resposta."""
        key = f"action:{action_id}:{confirm}"
        async with self._locked(session_id) as known:
            session = known or self._new_session(session_id, ui_locale)
            if key in session.answers:
                return session.answers[key]
            locale = session.choose_locale("", ui_locale)
            with (
                use_locale(locale),
                measure_turn(request_id=request_id_var.get(), locale=locale),
            ):
                decided_by("button")
                turn = Turn("", session)
                work = self._confirm(turn, action_id) if confirm else self._reject(turn, action_id)
                reply = await self._safely(session, work)
                response = await self._responder.respond(session, reply, turn)
            if reply.decision is not None:
                # Só o que foi decidido fica guardado. Uma falha técnica precisa poder ser repetida.
                session.remember_answer(key, response)
            return response

    async def demo_login(
        self, session_id: str | None, persona: Client, *, ui_locale: Locale | None = None
    ) -> ChatResponse:
        async with self._locked(session_id) as known:
            session = known or self._new_session(None, ui_locale)
            return await self._enter_demo(session, ui_locale, self._sign_in(session, persona))

    async def demo_reset(
        self, session_id: str, *, ui_locale: Locale | None = None
    ) -> ChatResponse:
        async with self._locked(session_id) as session:
            if session is None:
                raise SandboxNotFound()
            return await self._enter_demo(session, ui_locale, self._sign_in.reset(session))

    async def push(self, session: Session, reply: Reply) -> ChatResponse:
        """Uma mensagem que não responde a nada que o cliente escreveu, como a do analista.

        Ela aparece para o cliente na próxima consulta ao snapshot.
        """
        async with session.lock:
            with use_locale(session.locale):
                return await self._responder.respond(session, reply)

    async def end(self, session: Session) -> None:
        """Sair pelo botão: a sessão e a cópia da persona deixam de existir."""
        async with session.lock:
            self._store.remove(session)
            await self._sign_in.sign_out(session)

    def snapshot(self, session: Session) -> SessionSnapshot:
        return self._responder.snapshot(session)

    # ---------------------------------------------------------------- sessão

    @asynccontextmanager
    async def _locked(self, session_id: str | None) -> AsyncGenerator[Session | None, None]:
        """A sessão deste id, só para este turno, ou `None` se o id não abre nenhuma."""
        await self._sweep()
        session = self._store.get(session_id)
        if session is None:
            yield None
            return
        async with session.lock:
            # O id pode ter trocado enquanto esperávamos a vez. Quem mandou o antigo não pode
            # ganhar a sessão identificada só porque estava na fila na hora do login.
            if self._store.get(session_id) is not session:
                yield None
                return
            self._store.touch(session)
            if session.sandboxed:
                await self._sandboxes.touch(session.id)
            yield session

    def _new_session(self, lost_id: str | None, ui_locale: Locale | None) -> Session:
        """Uma sessão nova. Se veio no lugar de outra, a primeira resposta diz que aquela acabou."""
        locale = self._store.last_locale(lost_id) or ui_locale or get_locale()
        session = self._store.create(locale, ui_locale=ui_locale)
        if lost_id:
            session.notice = "session.expired"
        return session

    async def _sweep(self) -> None:
        now = self._store.now()
        if now - self._swept_at < _SWEEP_EVERY_SECONDS:
            return
        self._swept_at = now
        expired = self._store.pop_expired()
        for session in expired:
            if session.sandboxed:
                await self._sandboxes.delete_by_session(session.id)
        await self._sandboxes.purge_expired()
        if expired:
            logger.info("Sessoes vencidas removidas: %s", len(expired))

    async def _enter_demo(
        self, session: Session, ui_locale: Locale | None, entering: Awaitable[Client]
    ) -> ChatResponse:
        locale = session.choose_locale("", ui_locale)
        with use_locale(locale), measure_turn(request_id=request_id_var.get(), locale=locale):
            decided_by("persona")
            turn = Turn("", session)
            client = await entering
            identify(client.nome)
            greeting = Reply(
                t(
                    "demo.greeting",
                    name=client.nome,
                    score=client.score,
                    limit=format_brl(client.limite_atual),
                )
            )
            reply = await self._safely(session, self._after_sign_in(turn, greeting))
            return await self._responder.respond(session, reply, turn)

    async def _safely(self, session: Session, work: Awaitable[Reply]) -> Reply:
        """Uma regra de negócio vira resposta; um erro inesperado não derruba a conversa."""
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
            return self._home(session, t("session.technical_error"))

    @staticmethod
    def _home(session: Session, text: str, **signals: object) -> Reply:
        """Encerra o que estava em curso. Sem login não há menu para onde voltar."""
        return Reply.done(text, **signals) if session.signed_in else Reply(text)

    # ---------------------------------------------------------------- o turno

    async def _answer(self, turn: Turn) -> Reply:
        session = turn.session
        if session.locked:
            return Reply(t("session.locked"))
        if not turn.text:
            return self._ask_again(session)
        reply = self._language_request(turn) or await self._command(turn)
        if reply is None:
            flow = self._by_state.get(session.state)
            reply = await (self._in_flow(flow, turn) if flow else self._at_menu(turn))
        if session.signed_in and not turn.began_signed_in:
            return await self._after_sign_in(turn, reply)
        return reply

    async def _after_sign_in(self, turn: Turn, greeting: Reply) -> Reply:
        """Completa a saudação com o que o cliente pediu antes de entrar, ou com o menu."""
        session = turn.session
        request, session.pending_request = session.pending_request, None
        flow = self._by_intent.get(request.intent) if request else None
        if request is None or flow is None:
            menu = t("menu.how_can_i_help", menu=t("menu.list"))
            return replace(greeting, text=f"{greeting.text}\n\n{menu}", state=State.AUTHENTICATED)
        following = await self._start(flow, request.intent, Turn(request.text, session))
        return replace(following, text=f"{greeting.text}\n\n{following.text}")

    def _ask_again(self, session: Session) -> Reply:
        """A última pergunta outra vez, seja ela de uma proposta, de uma oferta ou de um fluxo."""
        action = self._actions.open_action(session)
        if action and session.action_in_focus:
            return Reply(t("action.confirm", summary=describe_action(action)), action=action)
        if session.offer:
            return self._repeat_offer(session.offer, "offer.yes_or_no")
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
        if turn.rules.intent == "urgent_security" and (reply := await self._open(turn)):
            return reply
        if turn.control == "human" and (reply := await self._open(turn, "human_handoff")):
            return reply
        if turn.control == "goodbye":
            decided_by("rule")
            return await self._goodbye(session)
        if turn.control == "cancel" and flow:
            decided_by("rule")
            return flow.cancel(session)
        if turn.control == "repeat":
            decided_by("rule")
            return self._ask_again(session)
        return None

    async def _open(self, turn: Turn, intent: str | None = None) -> Reply | None:
        """Abre o dono da intenção, se há um e ele pode atender agora."""
        intent = intent or turn.rules.intent
        flow = self._by_intent.get(intent or "")
        if flow is None or intent is None:
            return None
        if not turn.session.signed_in and intent not in flow.before_sign_in:
            return None
        if turn.control != "human":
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
            return reply
        if self._gives_up(flow, turn):
            return flow.cancel(session)
        if turn.rules.intent != session.intent and (other := await self._open(turn)):
            return other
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
        return await flow.start(turn)

    # ---------------------------------------------------------------- no menu

    async def _at_menu(self, turn: Turn) -> Reply:
        session = turn.session
        action = self._actions.open_action(session)
        if action and session.action_in_focus:
            if turn.explicit_yes or turn.rules.intent == "reject":
                self._responder.trace_rule(turn)
                settle = self._confirm if turn.explicit_yes else self._reject
                return await settle(turn, action.id)
            owner = self._by_action[action.type]
            if turn.rules.intent is None and session.intent and owner.accepts(turn):
                # "Na verdade, 9 mil": outro valor para o mesmo pedido.
                return await self._start(owner, session.intent, turn)

        intent = await self._understand(turn)
        if action and session.action_in_focus and intent in (None, "confirm", "off_topic"):
            return Reply(t("action.confirm", summary=describe_action(action)), action=action)
        if session.offer and (reply := await self._answer_offer(turn, session.offer, intent)):
            return reply
        if action and intent == "confirm":
            # O pedido ficou aberto lá atrás. Este "sim" pode ser para ele, então pergunta de novo.
            return Reply(t("action.confirm", summary=describe_action(action)), action=action)
        return await self._dispatch(turn, intent)

    async def _understand(self, turn: Turn) -> str | None:
        """Regras primeiro. O modelo só lê o que elas não leram, e nunca uma frase com número."""
        if turn.rules.intent is not None:
            self._responder.trace_rule(turn)
            return turn.rules.intent
        if has_digits(turn.text):
            return None
        found = await self._llm.gateway.classify(turn.text, locale=turn.locale)
        return found.intent if found else None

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
            return Reply(t("menu.all_good", menu=t("menu.list")), warm=True)
        if intent is None and flow.accepts(turn):
            return await self._start(flow, offer.intent, turn)
        if intent not in self._by_intent and intent not in ("thanks", "greeting", "goodbye"):
            # Assunto de fora não é resposta: a oferta continua valendo, senão o "sim" que vem em
            # seguida não teria a que responder.
            return self._repeat_offer(
                offer, "offer.off_topic" if intent == "off_topic" else "offer.yes_or_no"
            )
        return None

    @staticmethod
    def _repeat_offer(offer: Offer, key: str) -> Reply:
        text = t(key, intent=t(f"intent_label.{offer.intent}"))
        return Reply(text, offer=replace(offer, question=""))

    async def _dispatch(self, turn: Turn, intent: str | None) -> Reply:
        session = turn.session
        name = session.first_name
        flow = self._by_intent.get(intent or "")
        if flow and intent:
            return await self._start(flow, intent, turn)
        if intent == "thanks":
            return Reply(t("closing.thanks", name=name), warm=True)
        if intent == "goodbye":
            # Só o comando reconhecido por regra encerra. Sair apaga a demonstração do visitante, e
            # um palpite do modelo é pouco para isso.
            if turn.rules.intent == "goodbye":
                return await self._goodbye(session)
            return Reply(t("closing.nothing_else", name=name), warm=True)
        if turn.control == "cancel":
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

    async def _confirm(self, turn: Turn, action_id: str) -> Reply:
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

    async def _reject(self, turn: Turn, action_id: str) -> Reply:
        try:
            self._actions.reject(turn.session, action_id)
        except ActionGone as exc:
            return Reply(exc.message)
        return Reply(t("action.rejected"))

