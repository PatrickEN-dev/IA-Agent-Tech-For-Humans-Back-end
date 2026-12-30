import logging
import re
import time
import uuid
from datetime import date
from enum import Enum

from src.agents.cambio import ExchangeAgent
from src.agents.credito import CreditAgent
from src.agents.entrevista import InterviewAgent
from src.config import get_settings
from src.db.repositories import ClientRepository
from src.i18n import plural, t
from src.models.domain import Client
from src.models.money import round_money
from src.models.schemas import (
    CreditLimitResponse,
    InterviewRequest,
    LimitIncreaseRequest,
    RedirectAction,
    UnifiedChatRequest,
    UnifiedChatResponse,
)
from src.services.auth_attempts import AuthAttemptTracker, auth_attempt_tracker
from src.services.auth_service import AuthService
from src.services.llm_service import BANKING_INTENTS, GREETING_PHRASES, LLMService
from src.services.signup_service import SignupError, SignupService
from src.services.telemetry import telemetry
from src.utils import clock
from src.utils.cpf import format_cpf, is_valid_cpf, mask_cpf
from src.utils.exceptions import DomainError
from src.utils.formatting import format_brl, format_date, format_datetime_brt
from src.utils.profile_extractor import extract_profile
from src.utils.text_normalizer import (
    contains_any,
    count_digits,
    extract_cpf_from_text,
    has_digits,
    normalize_text,
    parse_boolean_response,
    parse_date_from_text,
)
from src.utils.value_extractor import extract_currency_codes

logger = logging.getLogger(__name__)

CPF_LENGTH = 11
MAX_CUSTOMER_AGE_YEARS = 120

# Depois de tantas respostas nao compreendidas seguidas dentro de um fluxo,
# lembramos o cliente de que ele pode sair com "cancelar".
FLOW_MISSES_BEFORE_HINT = 2

MENU_ACTIONS = [
    "consultar_limite",
    "solicitar_aumento",
    "cotacao_cambio",
    "atualizar_perfil",
]
CANCEL_ACTION = "cancelar"

# Palavras que, no meio de um fluxo (entrevista, aumento, câmbio), significam "quero parar"
CANCEL_PHRASES = [
    "cancelar",
    "cancela",
    "desistir",
    "desisto",
    "deixa pra la",
    "deixa para la",
    "esquece",
    "esqueca",
    "voltar",
    "menu",
    "parar",
    "quero parar",
    "nao quero mais",
    "nao quero continuar",
]

NEGATION_PHRASES = ["nao", "agora nao", "depois", "nunca", "nem", "dispenso"]

# "nao quero aumento", "nao preciso de entrevista": pedido negado logo no inicio da frase
NEGATED_REQUEST_PATTERN = re.compile(r"^(nao|nem)\s+(quero|preciso|desejo|gostaria|vou querer)(?!\w)")

REDIRECT_TARGET_INTENT = {
    "credit_increase": "request_increase",
    "interview": "interview",
    "credit": "credit_limit",
}

MIN_AUTO_LIMIT_VALUE = 100.0


class AgentType(str, Enum):
    TRIAGE = "triage"
    CREDIT = "credit"
    INTERVIEW = "interview"
    EXCHANGE = "exchange"


class OrchestratorState(str, Enum):
    WELCOME = "welcome"
    COLLECTING_CPF = "collecting_cpf"
    COLLECTING_BIRTHDATE = "collecting_birthdate"
    AUTHENTICATED = "authenticated"
    CREDIT_FLOW = "credit_flow"
    CREDIT_INCREASE_FLOW = "credit_increase_flow"
    INTERVIEW_FLOW = "interview_flow"
    INTERVIEW_INCOME = "interview_income"
    INTERVIEW_EMPLOYMENT = "interview_employment"
    INTERVIEW_EXPENSES = "interview_expenses"
    INTERVIEW_DEPENDENTS = "interview_dependents"
    INTERVIEW_DEBTS = "interview_debts"
    INTERVIEW_CONFIRM = "interview_confirm"
    EXCHANGE_FLOW = "exchange_flow"
    EXCHANGE_FROM = "exchange_from"
    EXCHANGE_TO = "exchange_to"
    SIGNUP_NAME = "signup_name"
    SIGNUP_BIRTHDATE = "signup_birthdate"
    SIGNUP_CPF = "signup_cpf"
    SIGNUP_CEP = "signup_cep"
    GOODBYE = "goodbye"


INTERVIEW_STATES = {
    OrchestratorState.INTERVIEW_FLOW,
    OrchestratorState.INTERVIEW_INCOME,
    OrchestratorState.INTERVIEW_EMPLOYMENT,
    OrchestratorState.INTERVIEW_EXPENSES,
    OrchestratorState.INTERVIEW_DEPENDENTS,
    OrchestratorState.INTERVIEW_DEBTS,
    OrchestratorState.INTERVIEW_CONFIRM,
}

EXCHANGE_STATES = {
    OrchestratorState.EXCHANGE_FLOW,
    OrchestratorState.EXCHANGE_FROM,
    OrchestratorState.EXCHANGE_TO,
}

CREDIT_STATES = {
    OrchestratorState.CREDIT_FLOW,
    OrchestratorState.CREDIT_INCREASE_FLOW,
}

SIGNUP_STATES = {
    OrchestratorState.SIGNUP_NAME,
    OrchestratorState.SIGNUP_BIRTHDATE,
    OrchestratorState.SIGNUP_CPF,
    OrchestratorState.SIGNUP_CEP,
}

# Frases que abrem o auto-cadastro. Ficam separadas das intenções bancárias porque
# valem antes da autenticação, que é justamente onde o visitante trava.
SIGNUP_PHRASES = [
    "criar conta",
    "criar uma conta",
    "abrir conta",
    "abrir uma conta",
    "quero criar conta",
    "quero me cadastrar",
    "me cadastrar",
    "cadastrar",
    "cadastro",
    "nao tenho conta",
    "nao tenho cadastro",
    "nao sou cliente",
    "sou novo",
    "sou nova",
    "novo cliente",
    "criar perfil",
    "quero testar",
]

# "gera um pra mim": o visitante não quer inventar um CPF válido na mão.
GENERATE_CPF_PHRASES = [
    "gera",
    "gere",
    "gerar",
    "qualquer um",
    "tanto faz",
    "escolhe",
    "escolha",
    "voce escolhe",
    "pode gerar",
    "nao sei",
    "nao tenho",
    "pula",
    "pular",
]

SKIP_PHRASES = ["pular", "pula", "nao quero", "prefiro nao", "deixa", "sem cep", "nao"]

# Ordem em que a entrevista pergunta o que ainda falta. Dirigir o fluxo por campo (e não
# por estado fixo) é o que permite pular perguntas já respondidas na frase de abertura.
INTERVIEW_QUESTIONS: list[tuple[str, OrchestratorState, str]] = [
    ("renda_mensal", OrchestratorState.INTERVIEW_INCOME, "interview.ask_income"),
    ("tipo_emprego", OrchestratorState.INTERVIEW_EMPLOYMENT, "interview.ask_employment"),
    ("despesas", OrchestratorState.INTERVIEW_EXPENSES, "interview.ask_expenses"),
    ("num_dependentes", OrchestratorState.INTERVIEW_DEPENDENTS, "interview.ask_dependents"),
    ("tem_dividas", OrchestratorState.INTERVIEW_DEBTS, "interview.ask_debts"),
]

# O que repetir quando o cliente manda uma mensagem vazia no meio de uma etapa.
STATE_PROMPTS: dict[OrchestratorState, str] = {
    OrchestratorState.COLLECTING_CPF: "auth.ask_cpf",
    OrchestratorState.COLLECTING_BIRTHDATE: "auth.ask_birthdate",
    OrchestratorState.CREDIT_INCREASE_FLOW: "credit.ask_value",
    OrchestratorState.INTERVIEW_CONFIRM: "interview.confirm_short",
    OrchestratorState.EXCHANGE_FROM: "exchange.ask_from_list",
    OrchestratorState.EXCHANGE_TO: "exchange.ask_to",
    **{state: question for _, state, question in INTERVIEW_QUESTIONS},
}


def menu() -> str:
    return t("menu.list")


def intent_label(intent: str | None) -> str:
    return t(f"intent_label.{intent if intent in BANKING_INTENTS else 'fallback'}")


class OrchestratorSession:
    def __init__(self, max_history: int = 20):
        self.state = OrchestratorState.WELCOME
        self.cpf: str | None = None
        self.birthdate: date | None = None
        self.token: str | None = None
        self.user_name: str | None = None
        self.current_agent: AgentType = AgentType.TRIAGE
        self.collected_data: dict = {}
        self.pending_redirect: RedirectAction | None = None
        # Intencao dita antes da autenticacao ("quero ver meu limite" -> pede CPF -> mostra limite)
        self.pending_intent: str | None = None
        self.pending_intent_message: str | None = None
        self.conversation_history: list[dict] = []
        self.auth_attempts = 0
        self.locked = False
        # Respostas seguidas nao compreendidas dentro do fluxo atual
        self.flow_misses = 0
        # Aviso a ser prefixado na proxima resposta (ex.: sessao expirada)
        self.pending_notice: str | None = None
        self.last_activity = time.monotonic()
        self._max_history = max_history

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def remember(self, role: str, content: str) -> None:
        self.conversation_history.append({"role": role, "content": content})
        if len(self.conversation_history) > self._max_history:
            del self.conversation_history[: -self._max_history]

    def reset_flow(self) -> None:
        self.state = OrchestratorState.AUTHENTICATED
        self.collected_data = {}
        self.flow_misses = 0

    @property
    def in_flow(self) -> bool:
        return self.state in CREDIT_STATES | INTERVIEW_STATES | EXCHANGE_STATES

    @property
    def first_name(self) -> str | None:
        return self.user_name.split()[0] if self.user_name else None


class Orchestrator:
    """Maquina de estados da conversa unificada.

    As dependencias sao injetaveis para que a API compartilhe uma unica instancia
    de cada agente/servico (e para facilitar testes com dubles).
    """

    def __init__(
        self,
        *,
        credit_agent: CreditAgent | None = None,
        interview_agent: InterviewAgent | None = None,
        exchange_agent: ExchangeAgent | None = None,
        client_repository: ClientRepository | None = None,
        auth_service: AuthService | None = None,
        llm_service: LLMService | None = None,
        attempt_tracker: AuthAttemptTracker | None = None,
        signup_service: SignupService | None = None,
    ):
        self._settings = get_settings()
        self._sessions: dict[str, OrchestratorSession] = {}
        self._last_cleanup = time.monotonic()

        self._clients = client_repository or ClientRepository()
        self._attempts = attempt_tracker or auth_attempt_tracker
        self._auth_service = auth_service or AuthService(
            client_repository=self._clients, attempt_tracker=self._attempts
        )
        self._llm_service = llm_service or LLMService()
        self._parser = self._llm_service.parser

        self._signup_service = signup_service or SignupService(self._clients)
        self._credit_agent = credit_agent or CreditAgent()
        self._interview_agent = interview_agent or InterviewAgent()
        self._exchange_agent = exchange_agent or ExchangeAgent()

    def warmup(self) -> None:
        self._llm_service.warmup()

    # ---------------------------------------------------------------- sessions

    def _get_session(self, session_id: str) -> OrchestratorSession:
        session = self._sessions.get(session_id)
        if session is None:
            session = OrchestratorSession(self._settings.max_conversation_history)
            self._sessions[session_id] = session
        return session

    def _resolve_session(self, requested_id: str | None) -> tuple[str, OrchestratorSession]:
        """Recupera a sessao pedida ou cria uma nova.

        Se o cliente mandou um id que nao conhecemos mais (TTL expirado ou reinicio
        do servidor), avisamos que a conversa recomecou em vez de pedir o CPF do nada.
        """
        if requested_id and requested_id in self._sessions:
            return requested_id, self._sessions[requested_id]

        session_id = requested_id or str(uuid.uuid4())
        session = self._get_session(session_id)
        if requested_id:
            session.pending_notice = t("session.expired")
        return session_id, session

    def _restart_session(self, session_id: str) -> OrchestratorSession:
        session = OrchestratorSession(self._settings.max_conversation_history)
        session.state = OrchestratorState.COLLECTING_CPF
        self._sessions[session_id] = session
        return session

    def _cleanup_expired_sessions(self) -> None:
        now = time.monotonic()
        if now - self._last_cleanup < 60:
            return
        self._last_cleanup = now
        ttl = self._settings.session_ttl_minutes * 60
        expired = [
            sid for sid, s in self._sessions.items() if now - s.last_activity > ttl
        ]
        for sid in expired:
            del self._sessions[sid]
        if expired:
            logger.info(f"Expired {len(expired)} idle session(s)")

    # ---------------------------------------------------------------- entrypoints

    async def init_session(self) -> UnifiedChatResponse:
        session_id = str(uuid.uuid4())
        session = self._get_session(session_id)
        session.state = OrchestratorState.COLLECTING_CPF

        welcome_message = t("session.welcome", menu=menu())
        return self._build_response(session_id, session, welcome_message)

    async def process_message(self, request: UnifiedChatRequest) -> UnifiedChatResponse:
        """Um turno de conversa, com o custo do turno medido.

        O envelope de telemetria fica aqui e não em cada handler: é o único ponto por
        onde todo turno passa, então a medição não pode divergir entre caminhos.
        """
        started = time.perf_counter()
        llm_calls_before = self._llm_service.llm_calls
        llm_ms_before = self._llm_service.llm_ms
        try:
            response = await self._process_message(request)
        finally:
            llm_calls = self._llm_service.llm_calls - llm_calls_before
            telemetry.record_turn(
                used_llm=llm_calls > 0,
                turn_ms=(time.perf_counter() - started) * 1000,
                llm_ms=self._llm_service.llm_ms - llm_ms_before,
            )
        return response

    async def _process_message(self, request: UnifiedChatRequest) -> UnifiedChatResponse:
        self._cleanup_expired_sessions()

        session_id, session = self._resolve_session(request.session_id)
        session.touch()
        message = request.message.strip()

        if session.locked:
            return self._build_response(
                session_id,
                session,
                t("session.locked"),
            )

        if session.state == OrchestratorState.GOODBYE:
            session = self._restart_session(session_id)

        if session.state == OrchestratorState.WELCOME:
            session.state = OrchestratorState.COLLECTING_CPF

        if len(message) > self._settings.max_message_length:
            return self._build_response(
                session_id,
                session,
                t("session.message_too_long"),
                authenticated=bool(session.token),
            )

        session.remember("user", message)

        if not message:
            return self._build_response(
                session_id, session, self._current_prompt(session), authenticated=bool(session.token)
            )

        try:
            return await self._route(session_id, session, message)
        except DomainError as exc:
            # Uma regra de negócio já sabe se explicar ao cliente: outra operação em andamento,
            # uma demonstração que terminou. "Problema técnico" esconderia o motivo.
            logger.info("Regra de negocio interrompeu o turno: %s", exc.code)
            if session.token:
                session.reset_flow()
            return self._build_response(
                session_id, session, exc.message, authenticated=bool(session.token)
            )
        except Exception:
            # Falha em CSV, API externa ou bug interno: nao derruba a conversa com um 500.
            logger.exception("Unhandled error while processing message (state=%s)", session.state)
            if session.token:
                session.reset_flow()
            return self._build_response(
                session_id,
                session,
                t("session.technical_error"),
                authenticated=bool(session.token),
            )

    async def _route(
        self, session_id: str, session: OrchestratorSession, message: str
    ) -> UnifiedChatResponse:
        # "criar conta" vale antes da autenticação: é exatamente onde o visitante que
        # não tem CPF nesta base fica sem saída.
        if (
            session.state
            in (OrchestratorState.COLLECTING_CPF, OrchestratorState.COLLECTING_BIRTHDATE)
            and self._signup_available()
            and self._wants_signup(message)
        ):
            return self._start_signup(session_id, session)

        if session.state == OrchestratorState.COLLECTING_CPF:
            return await self._handle_cpf_collection(session_id, session, message)

        if session.state == OrchestratorState.COLLECTING_BIRTHDATE:
            return await self._handle_birthdate_collection(session_id, session, message)

        if session.state == OrchestratorState.AUTHENTICATED:
            return await self._handle_authenticated_message(session_id, session, message)

        if session.state in CREDIT_STATES:
            return await self._handle_credit_flow(session_id, session, message)

        if session.state in INTERVIEW_STATES:
            return await self._handle_interview_flow(session_id, session, message)

        if session.state in EXCHANGE_STATES:
            return await self._handle_exchange_flow(session_id, session, message)

        if session.state in SIGNUP_STATES:
            return await self._handle_signup_flow(session_id, session, message)

        session.reset_flow()
        return self._build_response(
            session_id, session, t("menu.not_understood", inline=t("menu.inline")), authenticated=True
        )

    def _current_prompt(self, session: OrchestratorSession) -> str:
        prompt = STATE_PROMPTS.get(session.state)
        return t(prompt) if prompt else t("menu.how_can_i_help", menu=menu())

    # ---------------------------------------------------------------- auth flow

    async def _classify_pre_auth(self, message: str) -> str | None:
        """Antes da autenticacao: regras sempre; LLM apenas se nao houver digitos."""
        intent = self._llm_service.classify_with_rules(message)
        if intent is None and not has_digits(message):
            intent = await self._llm_service.classify_intent(message)
        return intent

    @staticmethod
    def _is_plausible_birthdate(birthdate: date) -> bool:
        today = clock.today_br()
        if birthdate > today:
            return False
        return today.year - birthdate.year <= MAX_CUSTOMER_AGE_YEARS

    def _register_failed_attempt(
        self,
        session: OrchestratorSession,
        cpf: str | None = None,
        *,
        already_counted: bool = False,
    ) -> bool:
        """Conta uma tentativa falha. Retorna True se o atendimento travou.

        A contagem é dupla de propósito: por sessão (para encerrar esta conversa) e,
        quando há um CPF na jogada, por CPF no tracker compartilhado — assim abrir uma
        aba nova não zera o contador de quem está chutando CPF alheio. `already_counted` diz
        que o `AuthService` já gastou a tentativa do CPF ao conferir a data.
        """
        session.auth_attempts += 1

        if cpf and not already_counted:
            self._attempts.register_failure(cpf)

        cpf_locked = bool(cpf) and self._attempts.is_locked(cpf)
        session_locked = session.auth_attempts >= self._settings.max_auth_attempts

        if session_locked or cpf_locked:
            session.locked = True
            session.state = OrchestratorState.GOODBYE
            logger.warning(
                "Atendimento bloqueado (sessao=%s, cpf=%s)",
                session_locked,
                mask_cpf(cpf) if cpf else "-",
            )
            return True
        return False

    def _not_found_message(self) -> str:
        demo = self._settings.demo_mode and self._settings.signup_enabled
        return t("auth.cpf_not_found_demo" if demo else "auth.cpf_not_found")

    def _locked_response(self, session_id: str, session: OrchestratorSession) -> UnifiedChatResponse:
        message = t("auth.locked_now", attempts=self._settings.max_auth_attempts)
        # Bloqueio sem saída é um beco: o visitante fecha a aba e vai embora.
        message += t(
            "auth.locked_now_demo" if self._settings.demo_mode else "auth.locked_now_retry"
        )
        return self._build_response(session_id, session, message)

    async def _handle_cpf_collection(
        self, session_id: str, session: OrchestratorSession, message: str
    ) -> UnifiedChatResponse:
        cpf = extract_cpf_from_text(message)

        if not cpf:
            intent = await self._classify_pre_auth(message)

            if intent == "goodbye":
                return await self._say_goodbye(session_id, session, message)

            if intent in BANKING_INTENTS:
                session.pending_intent = intent
                session.pending_intent_message = message
                return await self._build_humanized_response(
                    session_id,
                    session,
                    technical_message=t(
                        "auth.ask_cpf_for_intent", intent=intent_label(intent)
                    ),
                    user_message=message,
                )

            if intent == "greeting":
                return await self._build_humanized_response(
                    session_id,
                    session,
                    technical_message=t("auth.ask_cpf_greeting"),
                    user_message=message,
                )

            if has_digits(message) and self._register_failed_attempt(session):
                return self._locked_response(session_id, session)

            digits = count_digits(message)
            if 0 < digits < CPF_LENGTH:
                # Digitou um CPF incompleto: dizer quantos digitos vieram ajuda mais que "invalido"
                return self._build_response(
                    session_id,
                    session,
                    plural("auth.cpf_incomplete", digits, expected=CPF_LENGTH),
                )

            greeted = contains_any(normalize_text(message), GREETING_PHRASES)
            return await self._build_humanized_response(
                session_id,
                session,
                technical_message=t(
                    "auth.cpf_missing_after_greeting" if greeted else "auth.cpf_missing_friendly"
                ),
                user_message=message,
            )

        # Antes de qualquer consulta: um CPF bloqueado não entra nem por uma conversa nova.
        if self._auth_service.is_locked(cpf):
            return self._build_response(session_id, session, t("auth.cpf_locked"))

        # Dígitos verificadores antes de consultar a base: "não é um CPF" é uma
        # informação diferente de "não encontrei", e não custa uma ida ao banco.
        if not is_valid_cpf(cpf):
            if self._register_failed_attempt(session, cpf=cpf):
                return self._locked_response(session_id, session)
            return await self._build_humanized_response(
                session_id,
                session,
                technical_message=t("auth.cpf_check_digits"),
                user_message=message,
            )

        client = await self._clients.get_by_cpf(cpf)
        if not client:
            if self._register_failed_attempt(session, cpf=cpf):
                return self._locked_response(session_id, session)
            return await self._build_humanized_response(
                session_id,
                session,
                technical_message=self._not_found_message(),
                user_message=message,
            )

        session.cpf = cpf
        session.user_name = client.nome
        session.state = OrchestratorState.COLLECTING_BIRTHDATE

        return await self._build_humanized_response(
            session_id,
            session,
            technical_message=t("auth.cpf_ok"),
            user_message=message,
        )

    async def _handle_birthdate_collection(
        self, session_id: str, session: OrchestratorSession, message: str
    ) -> UnifiedChatResponse:
        date_parts = parse_date_from_text(message)

        if not date_parts:
            intent = await self._classify_pre_auth(message)

            if intent == "goodbye":
                return await self._say_goodbye(session_id, session, message)

            if intent in BANKING_INTENTS:
                session.pending_intent = intent
                session.pending_intent_message = message
                return await self._build_humanized_response(
                    session_id,
                    session,
                    technical_message=t(
                        "auth.ask_birthdate_for_intent", intent=intent_label(intent)
                    ),
                    user_message=message,
                )

            if intent == "greeting":
                return await self._build_humanized_response(
                    session_id,
                    session,
                    technical_message=t("auth.ask_birthdate_greeting"),
                    user_message=message,
                )

            if has_digits(message) and self._register_failed_attempt(session):
                return self._locked_response(session_id, session)

            return await self._build_humanized_response(
                session_id,
                session,
                technical_message=t("auth.birthdate_format_friendly"),
                user_message=message,
            )

        try:
            day, month, year = date_parts
            birthdate = date(year, month, day)
        except ValueError:
            if self._register_failed_attempt(session):
                return self._locked_response(session_id, session)
            return await self._build_humanized_response(
                session_id,
                session,
                technical_message=t("auth.birthdate_format_friendly"),
                user_message=message,
            )

        if not self._is_plausible_birthdate(birthdate):
            # Data no futuro ou idade impossivel: quase sempre erro de digitacao (ano),
            # entao explicamos em vez de so dizer "incorreta".
            if self._register_failed_attempt(session):
                return self._locked_response(session_id, session)
            return self._build_response(
                session_id,
                session,
                t("auth.birthdate_implausible", date=format_date(birthdate)),
            )

        check = await self._auth_service.verify_credentials(
            session.cpf, birthdate, visitor=session_id
        )
        if check.status == "locked":
            session.cpf = None
            session.user_name = None
            session.state = OrchestratorState.COLLECTING_CPF
            return self._build_response(session_id, session, t("auth.cpf_locked"))

        if check.client is None:
            if self._register_failed_attempt(session, cpf=session.cpf, already_counted=True):
                return self._locked_response(session_id, session)
            return await self._build_humanized_response(
                session_id,
                session,
                technical_message=t("auth.birthdate_wrong_friendly"),
                user_message=message,
            )

        return await self._complete_authentication(
            session_id, session, check.client, birthdate, user_message=message
        )

    async def _complete_authentication(
        self,
        session_id: str,
        session: OrchestratorSession,
        client: Client,
        birthdate: date,
        *,
        user_message: str | None = None,
        greeting: str | None = None,
    ) -> UnifiedChatResponse:
        """Fecha a autenticação e entrega o menu (ou a intenção que ficou pendente).

        Extraído porque três caminhos chegam aqui — o chat, o login por persona e o
        auto-cadastro — e duplicar emissão de token e transição de estado entre eles é
        como uma sessão acaba autenticada pela metade.
        """
        session.cpf = client.cpf
        session.user_name = client.nome
        session.birthdate = birthdate
        self._attempts.reset(client.cpf)
        session.token = self._auth_service.create_token(client.cpf)
        session.state = OrchestratorState.AUTHENTICATED
        session.current_agent = AgentType.TRIAGE
        session.auth_attempts = 0
        session.locked = False

        greeting = greeting or t("auth.success", name=client.nome)

        if session.pending_intent:
            intent = session.pending_intent
            original_message = session.pending_intent_message or user_message or ""
            session.pending_intent = None
            session.pending_intent_message = None
            return await self._dispatch_intent(
                session_id, session, intent, original_message, prefix=greeting
            )

        technical_message = f"{greeting}\n\n{t('menu.how_can_i_help', menu=menu())}"

        if user_message is None:
            # Login por persona ou cadastro: não há frase do usuário para humanizar,
            # e chamar o LLM sem contexto só gastaria token.
            return self._build_response(
                session_id, session, technical_message, authenticated=True
            )

        return await self._build_humanized_response(
            session_id,
            session,
            technical_message=technical_message,
            user_message=user_message,
            authenticated=True,
        )

    async def login_as_client(
        self, session_id: str | None, client: Client, *, greeting: str | None = None
    ) -> UnifiedChatResponse:
        """Autentica direto a partir de um cliente já conhecido (persona ou recém-criado).

        Não é um atalho que burla a autenticação: quem chama já provou conhecer o
        cliente — a persona é pública por definição e o cadastro acabou de criá-lo.
        """
        resolved_id, session = self._resolve_session(session_id)
        session.pending_notice = None
        session.touch()
        birthdate = date.fromisoformat(client.data_nascimento)
        return await self._complete_authentication(
            resolved_id, session, client, birthdate, greeting=greeting
        )

    def get_snapshot(self, session_id: str) -> dict | None:
        """Estado atual da conversa, para o front retomar após um reload."""
        session = self._sessions.get(session_id)
        if session is None:
            return None
        return {
            "session_id": session_id,
            "state": session.state.value,
            "authenticated": bool(session.token),
            "user_name": session.first_name,
            "current_agent": session.current_agent.value,
            "available_actions": self._get_available_actions(session),
            "messages": list(session.conversation_history),
        }

    # ---------------------------------------------------------------- signup

    def _signup_available(self) -> bool:
        return self._settings.demo_mode and self._settings.signup_enabled

    @staticmethod
    def _wants_signup(message: str) -> bool:
        return contains_any(normalize_text(message), SIGNUP_PHRASES)

    def _start_signup(
        self, session_id: str, session: OrchestratorSession, prefix: str = ""
    ) -> UnifiedChatResponse:
        session.collected_data = {"signup": {}}
        session.state = OrchestratorState.SIGNUP_NAME
        session.flow_misses = 0
        return self._build_response(
            session_id,
            session,
            f"{prefix}{t('signup.start')}",
        )

    def _cancel_signup(
        self, session_id: str, session: OrchestratorSession
    ) -> UnifiedChatResponse:
        session.collected_data = {}
        session.state = OrchestratorState.COLLECTING_CPF
        return self._build_response(
            session_id,
            session,
            t("signup.cancelled"),
        )

    async def _handle_signup_flow(
        self, session_id: str, session: OrchestratorSession, message: str
    ) -> UnifiedChatResponse:
        if contains_any(normalize_text(message), CANCEL_PHRASES):
            return self._cancel_signup(session_id, session)

        data = session.collected_data.setdefault("signup", {})
        state = session.state

        if state == OrchestratorState.SIGNUP_NAME:
            try:
                data["nome"] = self._signup_service.validate_name(message)
            except SignupError as exc:
                return self._build_response(session_id, session, exc.message)
            session.state = OrchestratorState.SIGNUP_BIRTHDATE
            return self._build_response(
                session_id,
                session,
                t("signup.ask_birthdate", name=data["nome"].split()[0]),
            )

        if state == OrchestratorState.SIGNUP_BIRTHDATE:
            parts = parse_date_from_text(message)
            if not parts:
                return self._build_response(
                    session_id,
                    session,
                    t("signup.birthdate_unreadable"),
                )
            try:
                day, month, year = parts
                birthdate = date(year, month, day)
            except ValueError:
                return self._build_response(
                    session_id,
                    session,
                    t("signup.birthdate_nonexistent"),
                )
            try:
                self._signup_service.validate_birthdate(birthdate)
            except SignupError as exc:
                return self._build_response(session_id, session, exc.message)
            data["data_nascimento"] = birthdate.isoformat()
            session.state = OrchestratorState.SIGNUP_CPF
            return self._build_response(
                session_id,
                session,
                t("signup.ask_cpf"),
            )

        if state == OrchestratorState.SIGNUP_CPF:
            normalized = normalize_text(message)
            cpf: str | None = extract_cpf_from_text(message)

            if cpf is None:
                if not contains_any(normalized, GENERATE_CPF_PHRASES):
                    return self._build_response(
                        session_id,
                        session,
                        t("signup.cpf_not_found_in_text"),
                    )
                try:
                    cpf = await self._signup_service.suggest_cpf()
                except SignupError as exc:
                    return self._build_response(session_id, session, exc.message)

            if not is_valid_cpf(cpf):
                return self._build_response(
                    session_id,
                    session,
                    t("signup.cpf_check_digits"),
                )

            try:
                data["cpf"] = await self._signup_service.ensure_cpf_available(cpf)
            except SignupError as exc:
                return self._build_response(session_id, session, exc.message)
            session.state = OrchestratorState.SIGNUP_CEP
            return self._build_response(
                session_id,
                session,
                t("signup.ask_cep", cpf=format_cpf(cpf)),
            )

        if state == OrchestratorState.SIGNUP_CEP:
            normalized = normalize_text(message)
            cep = None if contains_any(normalized, SKIP_PHRASES) else message
            return await self._finish_signup(session_id, session, data, cep)

        session.state = OrchestratorState.SIGNUP_NAME
        return self._build_response(
            session_id, session, t("signup.restart")
        )

    async def _finish_signup(
        self,
        session_id: str,
        session: OrchestratorSession,
        data: dict,
        cep: str | None,
    ) -> UnifiedChatResponse:
        try:
            result = await self._signup_service.register(
                nome=data["nome"],
                cpf=data.get("cpf"),
                data_nascimento=date.fromisoformat(data["data_nascimento"]),
                cep=cep,
            )
        except SignupError as exc:
            if exc.code == "cpf_taken":
                # Já existe: o caminho útil é entrar, não cadastrar de novo.
                session.collected_data = {}
                session.state = OrchestratorState.COLLECTING_CPF
                return self._build_response(session_id, session, exc.message)
            session.state = OrchestratorState.SIGNUP_NAME
            session.collected_data = {"signup": {}}
            return self._build_response(
                session_id,
                session,
                t("signup.retry", error=exc.message),
            )

        client = result.client
        session.collected_data = {}

        greeting = t(
            "signup.created_with_place" if result.address_label else "signup.created",
            name=client.first_name,
            place=result.address_label,
            cpf=format_cpf(client.cpf),
            birthdate=format_date(date.fromisoformat(client.data_nascimento)),
            score=client.score,
            limit=format_brl(client.limite_atual),
            ceiling=format_brl(result.max_limit_for_score),
        )

        return await self._complete_authentication(
            session_id,
            session,
            client,
            date.fromisoformat(client.data_nascimento),
            greeting=greeting,
        )

    # ------------------------------------------------------------ authenticated

    async def _handle_authenticated_message(
        self, session_id: str, session: OrchestratorSession, message: str
    ) -> UnifiedChatResponse:
        # Mensagens com digitos ("20 mil", "15000") sao valores, nao frases ambiguas:
        # nao vale pagar uma chamada de LLM por elas.
        intent = await self._llm_service.classify_intent(
            message, allow_llm=not has_digits(message)
        )

        if session.pending_redirect:
            redirect = session.pending_redirect
            target_intent = REDIRECT_TARGET_INTENT.get(redirect.target_agent or "")

            if intent == "confirm":
                session.pending_redirect = None
                return await self._accept_redirect(session_id, session, redirect, message)

            if redirect.target_agent == "credit_increase" and intent in (None, "credit_limit"):
                # "Deseja solicitar aumento?" respondido direto com o valor ("20 mil")
                value, _ = self._parser.parse_limit_value(message)
                if value is not None and value >= MIN_AUTO_LIMIT_VALUE:
                    session.pending_redirect = None
                    session.current_agent = AgentType.CREDIT
                    return await self._process_increase(session_id, session, value)

            if intent == "reject" or (
                intent == target_intent and self._has_negation(message)
            ):
                session.pending_redirect = None
                return await self._build_humanized_response(
                    session_id,
                    session,
                    technical_message=t("menu.all_good", menu=menu()),
                    user_message=message,
                    authenticated=True,
                )

            if intent is None:
                # Nao entendemos; mantem a oferta em pe e pergunta de novo
                return self._build_response(
                    session_id,
                    session,
                    t("offer.yes_or_no", intent=intent_label(target_intent)),
                    authenticated=True,
                )

            if intent == "off_topic":
                # Assunto de fora nao e resposta: a oferta continua valendo, senao o "sim"
                # que vem em seguida nao teria mais a que responder.
                return self._build_response(
                    session_id,
                    session,
                    t("offer.off_topic", intent=intent_label(target_intent)),
                    authenticated=True,
                )

            # Mudou de assunto: descarta a oferta e segue com a nova intencao
            session.pending_redirect = None

        if intent in BANKING_INTENTS and self._is_negated_request(message):
            # "nao quero aumento" sem oferta pendente: a intencao bancaria nao e um pedido
            return await self._build_humanized_response(
                session_id,
                session,
                technical_message=t("menu.all_good", menu=menu()),
                user_message=message,
                authenticated=True,
            )

        return await self._dispatch_intent(session_id, session, intent, message)

    async def _dispatch_intent(
        self,
        session_id: str,
        session: OrchestratorSession,
        intent: str | None,
        message: str,
        prefix: str = "",
    ) -> UnifiedChatResponse:
        prefix_text = f"{prefix}\n\n" if prefix else ""

        if intent == "goodbye":
            return await self._say_goodbye(session_id, session, message)

        if intent == "credit_limit":
            return await self._show_limit(session_id, session, prefix_text)

        if intent == "request_increase":
            return await self._start_increase(session_id, session, message, prefix_text)

        if intent == "interview":
            return self._start_interview(session_id, session, prefix_text, message)

        if intent == "exchange_rate":
            return await self._start_exchange(session_id, session, message, prefix_text)

        if intent == "greeting":
            hello = "session.hello_named" if session.first_name else "session.hello"
            return await self._build_humanized_response(
                session_id,
                session,
                technical_message=prefix_text + t(hello, name=session.first_name, menu=menu()),
                user_message=message,
                authenticated=True,
            )

        if intent == "off_topic":
            return self._build_response(
                session_id,
                session,
                prefix_text + t("menu.off_topic", menu=menu()),
                authenticated=True,
            )

        return self._build_response(
            session_id, session, prefix_text + t("menu.inline"), authenticated=True
        )

    # ---------------------------------------------------------------- credit

    @staticmethod
    def _next_step(result: CreditLimitResponse) -> tuple[str, str | None]:
        """O que dizer depois do limite e o que um "sim" abre, decididos juntos.

        Os dois saíam de lugares diferentes: a frase oferecia a entrevista e o "sim" abria o
        pedido de aumento. E só se oferece o que pode ajudar: quem já está no topo da tabela só
        tem a perder com uma entrevista.
        """
        if result.standing == "below_ceiling":
            return t("credit.hint_increase"), "credit_increase"
        above = result.standing == "above_ceiling"
        if result.interview_can_help:
            key = "hint_above_interview" if above else "hint_interview"
            return t(f"credit.{key}"), "interview"
        return t("credit.hint_above" if above else "credit.hint_top"), None

    async def _show_limit(
        self, session_id: str, session: OrchestratorSession, prefix: str = ""
    ) -> UnifiedChatResponse:
        session.current_agent = AgentType.CREDIT
        result = await self._credit_agent.get_limit(session.cpf)

        hint, target = self._next_step(result)
        # Rótulos curtos no catálogo de propósito: o front monta a tabela de "Rótulo: valor"
        # só até três palavras, para não transformar frases inteiras em linha de tabela.
        response_message = prefix + t(
            "credit.limit",
            limit=format_brl(result.current_limit),
            score=result.score,
            ceiling=format_brl(result.max_limit_for_score),
            hint=hint,
        )

        redirect = None
        if target is not None:
            redirect = RedirectAction(
                should_redirect=True,
                target_agent=target,
                reason="limit_shown",
                suggested_action=REDIRECT_TARGET_INTENT[target],
            )
        session.pending_redirect = redirect
        session.reset_flow()
        return self._build_response(
            session_id, session, response_message, authenticated=True, redirect=redirect
        )

    async def _start_increase(
        self, session_id: str, session: OrchestratorSession, message: str, prefix: str = ""
    ) -> UnifiedChatResponse:
        session.current_agent = AgentType.CREDIT

        # "quero aumentar meu limite para 10 mil" -> ja processa, sem perguntar o valor de novo
        value, _ = self._parser.parse_limit_value(message)
        if value is not None and value >= MIN_AUTO_LIMIT_VALUE:
            return await self._process_increase(session_id, session, value, prefix)

        session.state = OrchestratorState.CREDIT_INCREASE_FLOW
        return self._build_response(
            session_id,
            session,
            prefix + t("credit.ask_value_intro"),
            authenticated=True,
        )

    async def _process_increase(
        self, session_id: str, session: OrchestratorSession, value: float, prefix: str = ""
    ) -> UnifiedChatResponse:
        # O parser devolve float; a política só aceita centavos inteiros.
        request = LimitIncreaseRequest(new_limit=round_money(value))
        result = await self._credit_agent.request_increase(session.cpf, request)

        response_message = f"{prefix}{result.message}"
        redirect: RedirectAction | None = None

        if result.offer_interview:
            redirect = RedirectAction(
                should_redirect=True,
                target_agent="interview",
                reason="credit_denied",
                suggested_action="complete_interview",
            )
            session.pending_redirect = redirect
            response_message += f"\n\n{result.interview_message}"
        else:
            response_message += f"\n\n{t('menu.anything_else')}"

        session.reset_flow()
        return self._build_response(
            session_id, session, response_message, authenticated=True, redirect=redirect
        )

    async def _handle_credit_flow(
        self, session_id: str, session: OrchestratorSession, message: str
    ) -> UnifiedChatResponse:
        if session.state != OrchestratorState.CREDIT_INCREASE_FLOW:
            session.reset_flow()
            return self._build_response(session_id, session, t("menu.inline"), authenticated=True)

        value, help_message = self._parser.parse_limit_value(message)

        if value is None:
            escape = await self._handle_flow_escape(
                session_id, session, message, flow="increase"
            )
            if escape is not None:
                return escape
            return self._flow_help_response(session_id, session, help_message)

        return await self._process_increase(session_id, session, value)

    # ---------------------------------------------------------------- interview

    def _start_interview(
        self,
        session_id: str,
        session: OrchestratorSession,
        prefix: str = "",
        message: str = "",
    ) -> UnifiedChatResponse:
        """Abre a entrevista, já aproveitando o que a frase de abertura disser.

        "quero melhorar meu score, ganho 8 mil e sou CLT" traz duas das cinco respostas.
        Perguntar de novo o que a pessoa acabou de dizer é o que faz um assistente
        parecer um formulário.
        """
        session.current_agent = AgentType.INTERVIEW
        session.collected_data = {}

        draft = extract_profile(message)
        draft.merge_into(session.collected_data)

        abertura = prefix + t("interview.intro")

        aproveitado = self._describe_collected(session.collected_data)
        if aproveitado:
            abertura += f"\n\n{t('interview.already_noted', facts=aproveitado)}"

        return self._ask_next_interview_field(session_id, session, prefix=f"{abertura}\n\n")

    @staticmethod
    def _describe_collected(data: dict) -> str:
        """Lista em uma frase o que já foi entendido, para o cliente poder corrigir."""
        partes = []
        if data.get("renda_mensal") is not None:
            partes.append(t("interview.fact_income", value=format_brl(data["renda_mensal"])))
        if data.get("tipo_emprego"):
            partes.append(t(f"employment.{data['tipo_emprego']}"))
        if data.get("despesas") is not None:
            partes.append(t("interview.fact_expenses", value=format_brl(data["despesas"])))
        if data.get("num_dependentes") is not None:
            n = data["num_dependentes"]
            partes.append(
                plural("interview.fact_dependents", n)
                if n
                else t("interview.fact_no_dependents")
            )
        if data.get("tem_dividas") is not None:
            with_debts = data["tem_dividas"]
            partes.append(
                t("interview.fact_with_debts" if with_debts else "interview.fact_without_debts")
            )

        if len(partes) < 2:
            return "".join(partes)
        return ", ".join(partes[:-1]) + t("interview.and") + partes[-1]

    def _ask_next_interview_field(
        self, session_id: str, session: OrchestratorSession, prefix: str = ""
    ) -> UnifiedChatResponse:
        """Pergunta só o que ainda falta; se nada falta, pede confirmação."""
        data = session.collected_data

        for field_name, state, pergunta in INTERVIEW_QUESTIONS:
            if data.get(field_name) is None:
                session.state = state
                return self._build_response(
                    session_id, session, prefix + t(pergunta), authenticated=True
                )

        session.state = OrchestratorState.INTERVIEW_CONFIRM
        return self._build_response(
            session_id,
            session,
            prefix + t("interview.confirm", summary=self._summarize_profile(data)),
            authenticated=True,
        )

    @staticmethod
    def _summarize_profile(data: dict) -> str:
        return t(
            "interview.summary",
            income=format_brl(data["renda_mensal"]),
            employment=t(f"employment.{data['tipo_emprego']}"),
            expenses=format_brl(data["despesas"]),
            dependents=data.get("num_dependentes", 0),
            debts=t("interview.yes" if data["tem_dividas"] else "interview.no"),
        )

    async def _handle_interview_flow(
        self, session_id: str, session: OrchestratorSession, message: str
    ) -> UnifiedChatResponse:
        data = session.collected_data
        state = session.state

        async def not_understood(help_message: str) -> UnifiedChatResponse:
            escape = await self._handle_flow_escape(
                session_id, session, message, flow="interview"
            )
            if escape is not None:
                return escape
            return self._flow_help_response(session_id, session, help_message)

        if state == OrchestratorState.INTERVIEW_CONFIRM:
            resposta = parse_boolean_response(message)

            if resposta is False:
                # Recomeça em vez de tentar adivinhar qual campo está errado: pedir para
                # corrigir "aquele campo ali" por chat custa mais turnos do que refazer.
                session.collected_data = {}
                return self._ask_next_interview_field(
                    session_id,
                    session,
                    prefix=f"{t('interview.restart')}\n\n",
                )

            if resposta is not True:
                return self._build_response(
                    session_id,
                    session,
                    t("interview.confirm_retry", summary=self._summarize_profile(data)),
                    authenticated=True,
                )

            return await self._submit_interview(session_id, session)

        if state in (OrchestratorState.INTERVIEW_FLOW, OrchestratorState.INTERVIEW_INCOME):
            value, help_message = self._parser.parse_income(message)
            if value is None:
                return await not_understood(help_message)
            data["renda_mensal"] = value
            return self._absorb_and_continue(session_id, session, message)

        if state == OrchestratorState.INTERVIEW_EMPLOYMENT:
            emp_type, help_message = self._parser.parse_employment_type(message)
            if emp_type is None:
                return await not_understood(help_message)
            data["tipo_emprego"] = emp_type
            return self._absorb_and_continue(session_id, session, message)

        if state == OrchestratorState.INTERVIEW_EXPENSES:
            value, help_message = self._parser.parse_expenses(message)
            if value is None:
                return await not_understood(help_message)
            data["despesas"] = value
            return self._absorb_and_continue(session_id, session, message)

        if state == OrchestratorState.INTERVIEW_DEPENDENTS:
            value, help_message = self._parser.parse_dependents(message)
            if value is None:
                return await not_understood(help_message)
            data["num_dependentes"] = value
            return self._absorb_and_continue(session_id, session, message)

        if state == OrchestratorState.INTERVIEW_DEBTS:
            has_debts, help_message = self._parser.parse_has_debts(message)
            if has_debts is None:
                return await not_understood(help_message)
            data["tem_dividas"] = has_debts
            return self._absorb_and_continue(session_id, session, message)

        session.state = OrchestratorState.INTERVIEW_INCOME
        return self._build_response(
            session_id, session, t("interview.resume"), authenticated=True
        )

    def _absorb_and_continue(
        self, session_id: str, session: OrchestratorSession, message: str
    ) -> UnifiedChatResponse:
        """Aproveita o resto da frase e pergunta só o que ainda falta.

        A resposta a "qual sua renda?" costuma trazer mais do que a renda
        ("8 mil, sou CLT e tenho dois filhos"). O campo perguntado já foi gravado pelo
        parser específico; aqui recolhemos o excedente.
        """
        extra = extract_profile(message)
        extra.merge_into(session.collected_data)
        return self._ask_next_interview_field(session_id, session)

    async def _submit_interview(
        self, session_id: str, session: OrchestratorSession
    ) -> UnifiedChatResponse:
        data = session.collected_data
        interview_request = InterviewRequest(
            renda_mensal=round_money(data["renda_mensal"]),
            tipo_emprego=data["tipo_emprego"],
            despesas=round_money(data["despesas"]),
            num_dependentes=data["num_dependentes"],
            tem_dividas=data["tem_dividas"],
        )
        result = await self._interview_agent.submit(session.cpf, interview_request)

        session.reset_flow()

        if not result.scored:
            # Nada mudou: anunciar "entrevista concluída" e oferecer o limite novo seria falso.
            return self._build_response(
                session_id,
                session,
                f"{result.recommendation}\n\n{t('menu.anything_else')}",
                authenticated=True,
            )

        redirect = RedirectAction(
            should_redirect=True,
            target_agent="credit",
            reason="interview_completed",
            suggested_action="check_new_limit",
        )
        session.pending_redirect = redirect

        return self._build_response(
            session_id,
            session,
            t(
                "interview.done",
                previous=result.previous_score,
                new=result.new_score,
                change=self._describe_score_change(result.previous_score, result.new_score),
                recommendation=result.recommendation,
            ),
            authenticated=True,
            redirect=redirect,
        )

    # ---------------------------------------------------------------- exchange

    async def _start_exchange(
        self, session_id: str, session: OrchestratorSession, message: str, prefix: str = ""
    ) -> UnifiedChatResponse:
        session.current_agent = AgentType.EXCHANGE
        session.collected_data = {}

        codes = extract_currency_codes(message)

        if len(codes) >= 2:
            return await self._answer_rate(session_id, session, codes[0], codes[1], prefix)

        if len(codes) == 1:
            if codes[0] != "BRL":
                # "cotação do dólar" -> responde direto em reais, sem duas perguntas
                return await self._answer_rate(session_id, session, codes[0], "BRL", prefix)
            session.collected_data["from_currency"] = "BRL"
            session.state = OrchestratorState.EXCHANGE_TO
            return self._build_response(
                session_id,
                session,
                prefix + t("exchange.ask_to_from_brl"),
                authenticated=True,
            )

        session.state = OrchestratorState.EXCHANGE_FROM
        return self._build_response(
            session_id,
            session,
            prefix + t("exchange.ask_from"),
            authenticated=True,
        )

    async def _answer_rate(
        self,
        session_id: str,
        session: OrchestratorSession,
        from_currency: str,
        to_currency: str,
        prefix: str = "",
    ) -> UnifiedChatResponse:
        try:
            result = await self._exchange_agent.get_rate(from_currency, to_currency)
        except DomainError as exc:
            session.reset_flow()
            return self._build_response(
                session_id, session, prefix + exc.message, authenticated=True
            )

        response_message = prefix + t(
            "exchange.answer",
            rate=result.message,
            timestamp=format_datetime_brt(result.timestamp),
        )

        session.reset_flow()
        return self._build_response(session_id, session, response_message, authenticated=True)

    async def _handle_exchange_flow(
        self, session_id: str, session: OrchestratorSession, message: str
    ) -> UnifiedChatResponse:
        codes = extract_currency_codes(message)

        if not codes:
            escape = await self._handle_flow_escape(
                session_id, session, message, flow="exchange"
            )
            if escape is not None:
                return escape
            with_brl = session.state == OrchestratorState.EXCHANGE_TO
            return self._flow_help_response(
                session_id,
                session,
                t("exchange.unknown_currency_with_brl" if with_brl else "exchange.unknown_currency"),
            )

        if session.state == OrchestratorState.EXCHANGE_TO:
            from_currency = session.collected_data.get("from_currency", "USD")
            to_currency = codes[0]
            if to_currency == from_currency and len(codes) > 1:
                to_currency = codes[1]
            return await self._answer_rate(session_id, session, from_currency, to_currency)

        # EXCHANGE_FROM (ou estado generico de cambio)
        if len(codes) >= 2:
            return await self._answer_rate(session_id, session, codes[0], codes[1])

        if codes[0] == "BRL":
            session.collected_data["from_currency"] = "BRL"
            session.state = OrchestratorState.EXCHANGE_TO
            return self._build_response(
                session_id,
                session,
                t("exchange.ask_to_from_brl"),
                authenticated=True,
            )

        return await self._answer_rate(session_id, session, codes[0], "BRL")

    # ---------------------------------------------------------------- helpers

    def _flow_help_response(
        self, session_id: str, session: OrchestratorSession, help_message: str
    ) -> UnifiedChatResponse:
        """Resposta de ajuda dentro de um fluxo; apos alguns erros seguidos, lembra do 'cancelar'."""
        session.flow_misses += 1
        if session.flow_misses >= FLOW_MISSES_BEFORE_HINT:
            help_message = f"{help_message}\n\n{t('menu.cancel_hint')}"
        return self._build_response(session_id, session, help_message, authenticated=True)

    @staticmethod
    def _describe_score_change(previous: int, current: int) -> str:
        delta = current - previous
        if delta > 0:
            return t("interview.score_up", delta=delta)
        if delta < 0:
            return t("interview.score_down", delta=-delta)
        return t("interview.score_same")

    def _flow_intent(self, state: OrchestratorState) -> str | None:
        if state in CREDIT_STATES:
            return "request_increase"
        if state in INTERVIEW_STATES:
            return "interview"
        if state in EXCHANGE_STATES:
            return "exchange_rate"
        return None

    async def _handle_flow_escape(
        self,
        session_id: str,
        session: OrchestratorSession,
        message: str,
        flow: str,
    ) -> UnifiedChatResponse | None:
        """Permite sair de um fluxo de coleta sem ficar preso em "não entendi o valor".

        Cancelamento explicito ("cancelar", "voltar"), despedida ou uma intencao bancaria
        clara e diferente do fluxo atual encerram a coleta e seguem a nova intencao.
        Usa apenas regras (sem LLM) para manter o fluxo rapido e previsivel.
        """
        normalized = normalize_text(message)

        if contains_any(normalized, CANCEL_PHRASES):
            session.reset_flow()
            return self._build_response(
                session_id,
                session,
                t("menu.cancelled", flow=t(f"flow_label.{flow}"), menu=menu()),
                authenticated=True,
            )

        intent = self._llm_service.classify_with_rules(message)

        if intent == "goodbye":
            session.reset_flow()
            return await self._say_goodbye(session_id, session, message)

        if intent in BANKING_INTENTS and intent != self._flow_intent(session.state):
            session.reset_flow()
            return await self._dispatch_intent(session_id, session, intent, message)

        return None

    async def _accept_redirect(
        self,
        session_id: str,
        session: OrchestratorSession,
        redirect: RedirectAction,
        message: str,
    ) -> UnifiedChatResponse:
        if redirect.target_agent == "interview":
            return self._start_interview(session_id, session)

        if redirect.target_agent == "credit":
            session.current_agent = AgentType.CREDIT
            result = await self._credit_agent.get_limit(session.cpf)
            session.reset_flow()
            return self._build_response(
                session_id,
                session,
                t(
                    "credit.after_interview",
                    limit=format_brl(result.current_limit),
                    score=result.score,
                    ceiling=format_brl(result.max_limit_for_score),
                ),
                authenticated=True,
            )

        if redirect.target_agent == "credit_increase":
            session.current_agent = AgentType.CREDIT

            # "quero 1 milhão" é ao mesmo tempo o aceite da oferta e o valor pedido.
            # Sem isto, "quero" era lido só como confirmação e a pergunta seguinte
            # ignorava o número que o cliente acabara de dizer.
            value, _ = self._parser.parse_limit_value(message)
            if value is not None and value >= MIN_AUTO_LIMIT_VALUE:
                return await self._process_increase(session_id, session, value)

            session.state = OrchestratorState.CREDIT_INCREASE_FLOW
            return self._build_response(
                session_id,
                session,
                t("credit.ask_value"),
                authenticated=True,
            )

        return self._build_response(session_id, session, t("menu.inline"), authenticated=True)

    async def _say_goodbye(
        self, session_id: str, session: OrchestratorSession, message: str
    ) -> UnifiedChatResponse:
        session.state = OrchestratorState.GOODBYE
        key = "session.goodbye_named" if session.first_name else "session.goodbye"
        return await self._build_humanized_response(
            session_id,
            session,
            technical_message=t(key, name=session.first_name),
            user_message=message,
            authenticated=bool(session.token),
        )

    def _has_negation(self, message: str) -> bool:
        return contains_any(normalize_text(message), NEGATION_PHRASES)

    def _is_negated_request(self, message: str) -> bool:
        return NEGATED_REQUEST_PATTERN.match(normalize_text(message)) is not None

    def _get_available_actions(self, session: OrchestratorSession) -> list[str]:
        if not session.token:
            return ["autenticar"]

        if session.in_flow:
            # No meio de uma coleta, o front pode oferecer um atalho de "cancelar"
            return [CANCEL_ACTION, *MENU_ACTIONS]

        return list(MENU_ACTIONS)

    def _build_response(
        self,
        session_id: str,
        session: OrchestratorSession,
        message: str,
        authenticated: bool = False,
        redirect: RedirectAction | None = None,
    ) -> UnifiedChatResponse:
        if session.pending_notice:
            message = f"{session.pending_notice}\n\n{message}"
            session.pending_notice = None

        session.remember("assistant", message)
        return UnifiedChatResponse(
            session_id=session_id,
            message=message,
            state=session.state.value,
            authenticated=authenticated or session.token is not None,
            token=session.token,
            user_name=session.first_name if session.token else None,
            current_agent=session.current_agent.value,
            available_actions=self._get_available_actions(session),
            redirect_suggestion=redirect,
        )

    async def _build_humanized_response(
        self,
        session_id: str,
        session: OrchestratorSession,
        technical_message: str,
        user_message: str,
        authenticated: bool = False,
        redirect: RedirectAction | None = None,
    ) -> UnifiedChatResponse:
        humanized_message = await self._llm_service.humanize_response(
            user_message=user_message,
            technical_response=technical_message,
            conversation_context=session.conversation_history,
            user_name=session.user_name,
        )
        return self._build_response(
            session_id, session, humanized_message, authenticated, redirect
        )
