"""A sessão da conversa e onde ela mora.

O id da sessão é a credencial do visitante: quem o tem fala como o cliente. Por isso:

- só o servidor emite ids, com 256 bits. Um id desconhecido, inventado ou vencido ganha uma
  sessão nova, nunca é adotado;
- o id troca no login. Quem conhecia o de antes, por ter plantado ou visto, fica com um id que
  não abre nada;
- a conversa guardada não tem o documento nem a data de nascimento. A tela é redesenhada a partir dela
  depois de um F5, e os dois juntos são a senha do cliente.

Tudo vive em memória, em um processo só, com prazo e tamanho máximo.
"""

import asyncio
import re
import secrets
import time
import weakref
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal

from src.config import Settings, get_settings
from src.country import BRAZIL, CountryCode, DateOrder, country_of, get_country
from src.country.document import EXAMPLE_CUSTOMER_ID, format_document
from src.i18n import Locale, detect_language, get_locale, requested_language
from src.llm.redaction import mask_identity
from src.models.credit_schemas import DecisionView
from src.models.domain import VisitorAccount
from src.utils import clock

if TYPE_CHECKING:
    from src.conversation.actions import ProposedAction
    from src.models.chat_schemas import ChatResponse, InsightView, TraceView


class AgentType(str, Enum):
    TRIAGE = "triage"
    CREDIT = "credit"
    INTERVIEW = "interview"
    EXCHANGE = "exchange"


class State(str, Enum):
    COLLECTING_CPF = "collecting_cpf"
    COLLECTING_BIRTHDATE = "collecting_birthdate"
    AUTHENTICATED = "authenticated"
    CREDIT_FLOW = "credit_flow"
    CREDIT_INCREASE_FLOW = "credit_increase_flow"
    INTERVIEW_INCOME = "interview_income"
    INTERVIEW_EMPLOYMENT = "interview_employment"
    INTERVIEW_EXPENSES = "interview_expenses"
    INTERVIEW_DEPENDENTS = "interview_dependents"
    INTERVIEW_DEBTS = "interview_debts"
    INTERVIEW_CONFIRM = "interview_confirm"
    EXCHANGE_FROM = "exchange_from"
    EXCHANGE_TO = "exchange_to"
    SIGNUP_NAME = "signup_name"
    SIGNUP_BIRTHDATE = "signup_birthdate"
    SIGNUP_CPF = "signup_cpf"
    SIGNUP_CEP = "signup_cep"
    GOODBYE = "goodbye"


Expects = Literal[
    "cpf", "date", "cep", "name", "yes_no", "amount", "currency", "employment", "integer", "free_text",
    "customer_id", "state",
]  # fmt: skip

# O que cada estado pergunta. O front escolhe o teclado e os botões por aqui, nunca pelo texto.
EXPECTED_ANSWER: dict[State, Expects] = {
    State.COLLECTING_CPF: "cpf",
    State.COLLECTING_BIRTHDATE: "date",
    State.SIGNUP_NAME: "name",
    State.SIGNUP_BIRTHDATE: "date",
    State.SIGNUP_CPF: "cpf",
    State.SIGNUP_CEP: "cep",
    State.CREDIT_FLOW: "amount",
    State.CREDIT_INCREASE_FLOW: "amount",
    State.INTERVIEW_INCOME: "amount",
    State.INTERVIEW_EMPLOYMENT: "employment",
    State.INTERVIEW_EXPENSES: "amount",
    State.INTERVIEW_DEPENDENTS: "integer",
    State.INTERVIEW_DEBTS: "yes_no",
    State.INTERVIEW_CONFIRM: "yes_no",
    State.EXCHANGE_FROM: "currency",
    State.EXCHANGE_TO: "currency",
}


def expected_answer(state: State) -> Expects | None:
    """O mesmo passo pede um CPF a um brasileiro e um Customer ID a um americano."""
    asked, country = EXPECTED_ANSWER.get(state), get_country()
    if asked == "cpf":
        return country.document_kind
    return country.postal if asked == "cep" else asked


# Um lugar em cada tantos fica para quem ainda vai se identificar, mesmo com o armazém cheio.
_ARRIVALS_SHARE = 5
# Quantas respostas ficam guardadas para devolver a um reenvio.
_ANSWERS_KEPT = 20
# O id do envio, que o cliente escolhe, ou a ação e a escolha de um botão. São tipos diferentes para
# uma mensagem não ocupar o lugar da resposta de um botão que ainda não foi clicado.
AnswerKey = str | tuple[str, bool]
_DOCUMENT_IN_TEXT = re.compile(
    r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)|(?<!\w)AG-?\d{4}-?\d{4}(?!\d)"
)
_MASK_TAG = re.compile(r"\[[A-Z]+_\d+\]")
_HIDDEN = "•••"
# Os exemplos das perguntas de cada país, que não são de ninguém. Escondidos, a pergunta relida depois de
# um F5 dizia "it starts with AG, like •••" ou "for example •••". O de um país pode ser a data de alguém
# do outro, então cada conta só poupa os seus.
_EXAMPLES = {
    "cpf": re.compile(r"(25 March 1992|25 de março de 1992)"),
    "customer_id": re.compile(rf"({format_document(EXAMPLE_CUSTOMER_ID)}|05/15/1990|15/05/1990)"),
}


def _hide_identity(content: str) -> str:
    return _MASK_TAG.sub(_HIDDEN, mask_identity(content))


@dataclass(frozen=True)
class Offer:
    """Uma pergunta de sim ou não que ficou em aberto, e o que o "sim" abre.

    `question` é a frase da oferta, que o motor põe no fim da resposta. `params` é o contexto
    para a continuação: depois de "100 dólares em reais", "e em euro?" precisa saber do 100.
    """

    intent: str
    question: str = ""
    params: Mapping[str, Any] = field(default_factory=dict)
    # A pergunta foi escrita neste idioma. Depois de uma troca ela não pode ser repetida como está.
    locale: Locale = field(default_factory=get_locale)
    # Quantas respostas seguidas não disseram sim nem não.
    misses: int = 0


@dataclass(frozen=True)
class PendingRequest:
    """O que o cliente pediu antes de se identificar, para atender logo depois do login."""

    intent: str
    text: str


@dataclass
class Paused:
    """Um fluxo interrompido no meio por outro assunto. Os dados dele seguem em `Session.data`."""

    flow: str
    state: State
    intent: str
    offered: bool = False


@dataclass(frozen=True)
class Message:
    id: str
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    locale: Locale
    decision: DecisionView | None = None
    insight: "InsightView | None" = None
    trace: "TraceView | None" = None


@dataclass
class Session:
    id: str
    locale: Locale
    # O último idioma que a interface informou. Só a MUDANÇA dele conta: quem escreve em
    # português com a tela em inglês não pode ser puxado de volta a cada "ok".
    ui_locale: Locale | None = None
    # O da conta, depois do login. Antes dele, o da tela que abriu a sessão.
    country: CountryCode = BRAZIL.code
    # O cliente já mandou um país alguma vez? Quem nunca mandou escreve "R$" na frente de tudo, e
    # nenhuma conta pode virar americana na tela dele.
    sends_country: bool = False
    # A ordem que a última pergunta pediu. A resposta é lida por ela, mesmo que o idioma troque no meio.
    date_order: DateOrder = "dmy"
    # Quem está tentando entrar, para o bloqueio das personas. Sobrevive a login e recomeço.
    visitor: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    # Um turno por vez. Três "sim" ao mesmo tempo gravavam três entrevistas.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    # Sobe a cada mudança que o snapshot mostra.
    revision: int = 0
    last_activity: float = 0.0

    state: State = State.COLLECTING_CPF
    agent: AgentType = AgentType.TRIAGE
    # Presente só depois do login. O CPF ainda não conferido fica nos dados do fluxo.
    cpf: str | None = None
    user_name: str | None = None
    signed_in_at: float | None = None
    # A tela mostra "Seus dados" e "Reiniciar" por aqui. `None` também é um cliente do seed usado
    # fora da demonstração: esses dados não são do visitante.
    account: VisitorAccount | None = None
    # Só a resposta do turno que fez o login leva o token. O id dele fica: quando a sessão esquece o
    # cliente, o token deixa de valer.
    new_token: str | None = None
    token_id: str | None = None
    auth_attempts: int = 0
    locked: bool = False

    # Dados coletados, um dicionário por fluxo, e a intenção que abriu o último.
    data: dict[str, dict[str, Any]] = field(default_factory=dict)
    intent: str | None = None
    paused: Paused | None = None
    flow_misses: int = 0
    pending_request: PendingRequest | None = None
    offer: Offer | None = None
    expects: Expects | None = "cpf"
    action: "ProposedAction | None" = None
    # A última pergunta foi "confirma?". Sem isto, um "sim" dito a outra coisa minutos depois
    # confirmaria o pedido que ficou aberto na tela.
    action_in_focus: bool = False
    # O valor de que a última resposta falou, para "quanto é isso em dólar?".
    amount: Decimal | None = None
    # Ações já confirmadas: o mesmo id devolve a decisão que existe.
    settled: dict[str, "ProposedAction"] = field(default_factory=dict)
    # Aviso para a próxima resposta (ex.: "sua sessão anterior expirou").
    notice: str | None = None

    messages: list[Message] = field(default_factory=list)
    answers: "OrderedDict[AnswerKey, ChatResponse]" = field(default_factory=OrderedDict, repr=False)
    private_texts: tuple[str, ...] = field(default=(), repr=False)

    @property
    def signed_in(self) -> bool:
        return self.cpf is not None

    @property
    def is_asking_customer_id(self) -> bool:
        """A pergunta em aberto é "qual é o seu ID?", a única em que só números podem ser um."""
        american = country_of(self.country).document_kind == "customer_id"
        return american and self.state is State.COLLECTING_CPF

    @property
    def may_swap_day_and_month(self) -> bool:
        """A pergunta ou a resposta é em inglês: quem escreveu 05/06 pode ter lido na outra ordem."""
        return self.locale == "en" or self.date_order == "mdy"

    @property
    def customer(self) -> str:
        """O CPF de quem está identificado, para o que só existe depois do login."""
        if self.cpf is None:
            raise RuntimeError("Este assunto só abre depois do login")
        return self.cpf

    @property
    def sandboxed(self) -> bool:
        """O cliente é uma cópia, que precisa ser mantida viva e apagada no fim."""
        return self.account == "sandbox"

    @property
    def first_name(self) -> str | None:
        return self.user_name.split()[0] if self.user_name else None

    def flow_data(self, flow: str) -> dict[str, Any]:
        """Os dados coletados por este fluxo. O motor os apaga quando o fluxo termina."""
        return self.data.setdefault(flow, {})

    def has_answers(self, flow: str) -> bool:
        """O cliente já respondeu alguma coisa neste fluxo?"""
        return any(value is not None for value in self.data.get(flow, {}).values())

    def choose_locale(self, text: str, ui_locale: Locale | None) -> Locale:
        """O idioma deste turno: pedido explícito, idioma da frase, troca na interface, o atual."""
        switched = ui_locale if ui_locale and ui_locale != self.ui_locale else None
        self.ui_locale = ui_locale or self.ui_locale
        self.locale = requested_language(text) or detect_language(text) or switched or self.locale
        return self.locale

    def add_message(
        self,
        role: Literal["user", "assistant"],
        content: str,
        *,
        message_id: str | None = None,
        decision: DecisionView | None = None,
        insight: "InsightView | None" = None,
        trace: "TraceView | None" = None,
    ) -> Message:
        """Guarda a mensagem já sem CPF e sem data de nascimento."""
        message = Message(
            id=message_id or secrets.token_urlsafe(12),
            role=role,
            content=self._without_identity(role, content),
            created_at=clock.now_utc(),
            locale=self.locale,
            decision=decision,
            insight=insight,
            trace=trace,
        )
        self.messages.append(message)
        del self.messages[: -get_settings().max_conversation_history]
        self.revision += 1
        return message

    def _without_identity(self, role: str, content: str) -> str:
        if role == "user":
            # Um pedaço de número, sozinho, não tem forma que a máscara reconheça.
            only_digits = not any(char.isalpha() for char in content) and re.search(r"\d", content)
            hidden = self.is_asking_customer_id and only_digits
            return _HIDDEN if hidden else _hide_identity(content)
        if not self.signed_in:
            examples = _EXAMPLES[country_of(self.country).document_kind]
            parts = examples.split(content)
            return "".join(p if examples.fullmatch(p) else _hide_identity(p) for p in parts)
        # A resposta de um cliente identificado tem datas que ele precisa reler (a da cotação, a
        # da próxima entrevista). Só some o que é credencial.
        for private in self.private_texts:
            content = content.replace(private, _HIDDEN)
        return _DOCUMENT_IN_TEXT.sub(_HIDDEN, content)

    def remember_answer(self, key: AnswerKey | None, response: "ChatResponse") -> None:
        """Guarda a resposta pela chave do envio, para um reenvio receber a mesma."""
        if key is None:
            return
        self.answers[key] = response
        while len(self.answers) > _ANSWERS_KEPT:
            self.answers.popitem(last=False)

    def identify(
        self,
        cpf: str,
        name: str,
        private_texts: tuple[str, ...],
        *,
        account: VisitorAccount | None = None,
    ) -> None:
        self.cpf, self.user_name, self.account = cpf, name, account
        self.private_texts = (cpf, format_document(cpf), *private_texts)
        self.state, self.agent, self.expects = State.AUTHENTICATED, AgentType.TRIAGE, None
        self.locked, self.auth_attempts = False, 0
        # O CPF digitado e o rascunho do cadastro já cumpriram o papel deles.
        self.data = {}

    def start_over(self) -> None:
        """Esquece o cliente e a conversa. Fica só o que é do visitante.

        Refaz o objeto em vez de limpar campo por campo: um campo novo é esquecido por padrão, e
        nada de um cliente chega ao próximo porque alguém não lembrou de zerá-lo aqui.
        """
        # O id de antes do login guarda este mesmo dicionário, com o nome do cliente e o token. Um
        # reenvio não pode trazê-los de volta depois da despedida ou de apagar a conta.
        self.answers.clear()
        fresh = Session(
            id=self.id,
            locale=self.locale,
            ui_locale=self.ui_locale,
            country=self.country,
            sends_country=self.sends_country,
            date_order=self.date_order,
            visitor=self.visitor,
            lock=self.lock,
            revision=self.revision + 1,
            last_activity=self.last_activity,
        )
        self.__dict__.update(vars(fresh))


@dataclass(frozen=True)
class _Retired:
    """O que sobra de um id que deixou de valer. Não abre a sessão.

    O idioma e o país, para o aviso de expiração sair na língua do cliente e pedir o documento certo,
    e a sessão que seguiu com outro id: o reenvio da mensagem que fez o login ainda chega com o
    antigo. A referência é fraca porque as respostas dela acabam com ela. Guardadas aqui, devolviam o
    nome, o token e o id novo do cliente a um reenvio feito depois de a sessão vencer.
    """

    locale: Locale
    country: CountryCode
    sends_country: bool
    became: "weakref.ref[Session] | None" = None

    @classmethod
    def of(cls, session: Session, became: "weakref.ref[Session] | None" = None) -> "_Retired":
        return cls(session.locale, session.country, session.sends_country, became)


class SessionStore:
    def __init__(
        self, settings: Settings | None = None, *, now: Callable[[], float] = time.monotonic
    ) -> None:
        self._settings = settings or get_settings()
        self.now = now
        self._sessions: dict[str, Session] = {}
        self._retired: OrderedDict[str, _Retired] = OrderedDict()

    def __len__(self) -> int:
        return len(self._sessions)

    def create(
        self,
        locale: Locale,
        *,
        ui_locale: Locale | None = None,
        country: CountryCode | None = None,
    ) -> Session:
        """Uma sessão nova. `country` é o que o cliente mandou: sem ele, ela é brasileira."""
        while len(self._sessions) >= self._settings.max_live_sessions:
            self._evict_one()
        account_country = country or BRAZIL.code
        session = Session(
            id=secrets.token_urlsafe(32),
            locale=locale,
            ui_locale=ui_locale,
            country=account_country,
            sends_country=country is not None,
            # A primeira mensagem pode trazer a data antes de qualquer pergunta.
            date_order=country_of(account_country).date_order(locale),
        )
        self._sessions[session.id] = session
        self.touch(session)
        return session

    def get(self, session_id: str | None) -> Session | None:
        """A sessão viva com este id, ou `None`. Consultar não renova o prazo.

        A interface consulta a cada poucos segundos; se isso contasse como atividade, uma aba
        esquecida ficaria identificada para sempre.
        """
        session = self._sessions.get(session_id) if session_id else None
        return session if session and not self._is_expired(session) else None

    def of_customer(self, cpf: str) -> list[Session]:
        """As sessões vivas em que este cliente está identificado."""
        live = self._sessions.values()
        return [each for each in live if each.cpf == cpf and not self._is_expired(each)]

    def touch(self, session: Session) -> None:
        session.last_activity = self.now()

    def mark_signed_in(self, session: Session) -> None:
        session.signed_in_at = self.now()

    def rotate(self, session: Session) -> None:
        """Troca o id da sessão. O antigo deixa de valer na hora."""
        self._sessions.pop(session.id, None)
        self._retire(session.id, _Retired.of(session, weakref.ref(session)))
        session.id = secrets.token_urlsafe(32)
        self._sessions[session.id] = session

    def remove(self, session: Session) -> None:
        if self._sessions.pop(session.id, None) is not None:
            self._retire(session.id, _Retired.of(session))

    def pop_expired(self) -> list[Session]:
        """Remove as vencidas e as devolve, para quem chama apagar o que elas tinham no banco."""
        expired = [session for session in self._sessions.values() if self._is_expired(session)]
        for session in expired:
            self.remove(session)
        return expired

    def replay(self, session_id: str | None, key: str | None) -> "ChatResponse | None":
        """A resposta já dada a este envio, mesmo que o id tenha trocado no meio.

        Só responde a quem mostra a chave do envio, que é sorteada no aparelho do cliente.
        """
        if session_id is None or key is None:
            return None
        session = self.get(session_id) or self._successor(session_id)
        return session.answers.get(key) if session else None

    def last_locale(self, session_id: str | None) -> Locale | None:
        """O idioma da sessão que este id abria, mesmo que ela já tenha vencido."""
        if session_id is None:
            return None
        known = self._sessions.get(session_id) or self._retired.get(session_id)
        return known.locale if known else None

    def last_country(self, session_id: str | None) -> CountryCode | None:
        """O país da sessão que este id abria, se o cliente dela informava um."""
        if session_id is None:
            return None
        known = self._sessions.get(session_id) or self._retired.get(session_id)
        return known.country if known and known.sends_country else None

    def _successor(self, session_id: str) -> Session | None:
        """A sessão, ainda viva, que tinha este id antes do login."""
        retired = self._retired.get(session_id)
        session = retired.became() if retired and retired.became else None
        return self.get(session.id) if session else None

    def _retire(self, session_id: str, record: _Retired) -> None:
        self._retired[session_id] = record
        while len(self._retired) > self._settings.max_live_sessions:
            self._retired.popitem(last=False)

    def seconds_left(self, session: Session) -> float:
        """Quanto falta para a sessão vencer, se ninguém disser mais nada nela."""
        ends = session.last_activity + self._settings.session_ttl_minutes * 60
        # Prazo absoluto: cada mensagem renova a sessão, e sem ele uma identificação de ontem
        # ainda mudaria limite hoje.
        if session.signed_in_at is not None:
            ends = min(ends, session.signed_in_at + self._settings.session_max_minutes * 60)
        return ends - self.now()

    def _is_expired(self, session: Session) -> bool:
        return self.seconds_left(session) < 0

    def _evict_one(self) -> None:
        """Cheio: sai quem está parado há mais tempo, e antes quem nem se identificou.

        Menos quando os não identificados já são poucos. Quem acabou de chegar também é um deles: com 500
        clientes identificados, cada visita nova derrubava a anterior no meio do login, e um endereço
        sozinho consegue abrir esses 500.
        """
        anonymous = [session for session in self._sessions.values() if not session.signed_in]
        kept_for_arrivals = self._settings.max_live_sessions // _ARRIVALS_SHARE
        leaving = anonymous
        if len(anonymous) <= kept_for_arrivals:
            leaving = [session for session in self._sessions.values() if session.signed_in]
        self.remove(min(leaving, key=lambda session: session.last_activity))


session_store = SessionStore()
