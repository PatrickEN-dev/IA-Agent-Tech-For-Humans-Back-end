"""Um turno de conversa, do id recebido à resposta tipada.

A ordem é sempre a mesma: acha e tranca a sessão, escolhe o idioma, abre o trace, entrega a mensagem
ao `Dispatcher` e monta a resposta. Aqui moram também o reenvio, a expiração e a demonstração.
"""

import logging
from collections.abc import AsyncGenerator, Awaitable
from contextlib import asynccontextmanager

from src.config import get_settings
from src.conversation.dispatcher import Dispatcher
from src.conversation.flow import Reply, Turn
from src.conversation.responses import Responder
from src.conversation.session import Session, SessionStore, State
from src.conversation.sign_in import SignIn
from src.country import CountryCode, use_country
from src.country.document import looks_like_ssn, only_nine_digits
from src.i18n import Locale, get_locale, t, use_locale
from src.models.chat_schemas import ChatResponse, SessionSnapshot
from src.models.domain import Client
from src.nlu.text import as_oneself, british
from src.observability.metrics import measure_turn
from src.observability.trace import decided_by, identify
from src.services.sandbox_service import SandboxService
from src.utils import clock
from src.utils.exceptions import SandboxNotFound
from src.utils.formatting import format_money
from src.utils.logging_config import request_id_var

logger = logging.getLogger(__name__)

_SWEEP_EVERY_SECONDS = 60.0


def _as_meant(text: str, session: Session) -> str:
    """O que as regras leem. No histórico fica o que a pessoa escreveu."""
    if session.locale == "en":
        text = british(text)
    return as_oneself(text, session.user_name or "")


def _brings_ssn(text: str, session: Session) -> bool:
    """Há um Social Security na mensagem? No lugar do ID, bastam nove dígitos em qualquer agrupamento."""
    if session.is_asking_customer_id and only_nine_digits(text):
        return True
    return looks_like_ssn(text, session.country)


class ConversationEngine:
    def __init__(
        self,
        *,
        store: SessionStore,
        dispatcher: Dispatcher,
        responder: Responder,
        sign_in: SignIn,
        sandboxes: SandboxService,
    ) -> None:
        self._store = store
        self._dispatcher = dispatcher
        self._responder = responder
        self._sign_in = sign_in
        self._sandboxes = sandboxes
        self._swept_at = store.now()

    # ---------------------------------------------------------------- entradas

    async def start(
        self, ui_locale: Locale | None = None, *, country: CountryCode | None = None
    ) -> ChatResponse:
        await self._sweep()
        session = self._store.create(
            ui_locale or get_locale(), ui_locale=ui_locale, country=country
        )
        with use_locale(session.locale), use_country(session.country):
            welcome = Reply(t("session.welcome", menu=t("menu.list")))
            return await self._responder.respond(session, welcome)

    async def chat(
        self,
        session_id: str | None,
        text: str,
        *,
        ui_locale: Locale | None = None,
        country: CountryCode | None = None,
        client_message_id: str | None = None,
    ) -> ChatResponse:
        received_at = clock.now_utc()
        async with self._locked(session_id) as known:
            # Depois da trava: o primeiro envio podia estar em andamento. Vale também para o id
            # antigo, porque o login troca o id e o reenvio da data de nascimento chega com ele.
            if replayed := self._store.replay(session_id, client_message_id):
                return replayed
            session = self._opened(known, session_id, ui_locale, country)
            if session.state is State.GOODBYE and not session.locked:
                session.start_over()
            text = text.strip()
            # Antes de tudo: de uma mensagem com um Social Security nada é lido nem guardado.
            refused = _brings_ssn(text, session)
            text = "" if refused else text
            locale = session.choose_locale(text, ui_locale)
            with (
                use_locale(locale),
                use_country(session.country),
                measure_turn(request_id=request_id_var.get(), locale=locale),
            ):
                identify(session.user_name)
                last = session.messages[-1] if session.messages else None
                unaware = last is not None and received_at < last.created_at
                turn = Turn(_as_meant(text, session), session, sent_unaware=unaware)
                if refused:
                    removed = t("session.number_removed")
                    session.add_message("user", removed, message_id=client_message_id)
                    reply = self._dispatcher.refuse_ssn(session)
                else:
                    reply = await self._read(turn, text, client_message_id)
                response = await self._responder.respond(session, reply, turn)
            session.remember_answer(client_message_id, response)
            return response

    async def _read(self, turn: Turn, text: str, message_id: str | None) -> Reply:
        """Guarda o que a pessoa escreveu e entrega a mensagem ao `Dispatcher`."""
        session = turn.session
        too_long = len(text) > get_settings().max_message_length
        if text:
            kept = f"{text[:200]}..." if too_long else text
            session.add_message("user", kept, message_id=message_id)
        if too_long:
            return Reply(t("session.message_too_long"))
        return await self._dispatcher.safely(session, self._dispatcher.answer(turn))

    async def act(
        self,
        session_id: str | None,
        action_id: str,
        *,
        confirm: bool,
        ui_locale: Locale | None = None,
        country: CountryCode | None = None,
    ) -> ChatResponse:
        """O botão do cartão. O mesmo clique repetido recebe a mesma resposta."""
        key = (action_id, confirm)
        async with self._locked(session_id) as known:
            session = self._opened(known, session_id, ui_locale, country)
            if key in session.answers:
                return session.answers[key]
            locale = session.choose_locale("", ui_locale)
            with (
                use_locale(locale),
                use_country(session.country),
                measure_turn(request_id=request_id_var.get(), locale=locale),
            ):
                decided_by("button")
                turn = Turn("", session)
                settle = self._dispatcher.confirm if confirm else self._dispatcher.reject
                reply = await self._dispatcher.safely(session, settle(turn, action_id))
                response = await self._responder.respond(session, reply, turn)
            if reply.decision is not None:
                # Só o que foi decidido fica guardado. Uma falha técnica precisa poder ser repetida.
                session.remember_answer(key, response)
            return response

    async def demo_login(
        self,
        session_id: str | None,
        persona: Client,
        *,
        ui_locale: Locale | None = None,
        country: CountryCode | None = None,
    ) -> ChatResponse:
        async with self._locked(session_id) as known:
            session = self._opened(known, None, ui_locale, country)
            return await self._enter_demo(session, ui_locale, self._sign_in(session, persona))

    async def demo_reset(
        self, session_id: str, *, ui_locale: Locale | None = None
    ) -> ChatResponse:
        async with self._locked(session_id) as session:
            if session is None:
                raise SandboxNotFound()
            return await self._enter_demo(session, ui_locale, self._sign_in.reset(session))

    async def end(self, session: Session) -> None:
        """Sair pelo botão: a sessão e a cópia da persona deixam de existir."""
        async with session.lock:
            self._store.remove(session)
            await self._sign_in.sign_out(session)

    async def end_everywhere(self, session: Session) -> None:
        """Com a conta apagada, nenhuma conversa daquele cliente continua."""
        async with session.lock:
            self._store.remove(session)
            await self._sign_in.sign_out_everywhere(session)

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

    def _opened(
        self,
        known: Session | None,
        lost_id: str | None,
        ui_locale: Locale | None,
        country: CountryCode | None,
    ) -> Session:
        """A sessão do turno: a que já existe, que não muda de país, ou uma nova.

        Se a nova veio no lugar de outra, a primeira resposta diz que aquela acabou.
        """
        if known is not None:
            known.sends_country = known.sends_country or country is not None
            return known
        locale = self._store.last_locale(lost_id) or ui_locale or get_locale()
        session = self._store.create(
            locale, ui_locale=ui_locale, country=country or self._store.last_country(lost_id)
        )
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
        with (
            use_locale(locale),
            use_country(session.country),
            measure_turn(request_id=request_id_var.get(), locale=locale),
        ):
            decided_by("persona")
            turn = Turn("", session)
            client = await entering
            identify(client.nome)
            greeting = Reply(
                t(
                    "demo.greeting",
                    name=client.nome,
                    score=client.score,
                    limit=format_money(client.limite_atual),
                )
            )
            following = self._dispatcher.after_sign_in(turn, greeting)
            reply = await self._dispatcher.safely(session, following)
            return await self._responder.respond(session, reply, turn)
