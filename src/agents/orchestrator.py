"""Os fluxos que ainda não têm módulo próprio em `src/conversation/flows`.

Login, cadastro, crédito e entrevista seguem aqui até serem movidos um a um. O motor da conversa os
alcança por `src/conversation/legacy.py`; sessão, idioma, comandos e troca de assunto já não são
assunto deste arquivo.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import date

from src.agents.credito import CreditAgent
from src.agents.entrevista import InterviewAgent
from src.config import get_settings
from src.conversation.flow import Reply
from src.conversation.session import Offer, PendingRequest, Session, State
from src.db.repositories import ClientRepository
from src.i18n import plural, t
from src.models.domain import Client
from src.models.money import round_money
from src.models.schemas import CreditLimitResponse, InterviewRequest, LimitIncreaseRequest
from src.services.auth_attempts import AuthAttemptTracker, auth_attempt_tracker
from src.services.auth_service import AuthService
from src.services.llm_service import BANKING_INTENTS, GREETING_PHRASES, LLMService
from src.services.signup_service import SignupError, SignupService
from src.utils import clock
from src.utils.cpf import format_cpf, is_valid_cpf, mask_cpf
from src.utils.formatting import format_brl, format_date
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

logger = logging.getLogger(__name__)

CPF_LENGTH = 11
MAX_CUSTOMER_AGE_YEARS = 120

MIN_AUTO_LIMIT_VALUE = 100.0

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
INTERVIEW_QUESTIONS: list[tuple[str, State, str]] = [
    ("renda_mensal", State.INTERVIEW_INCOME, "interview.ask_income"),
    ("tipo_emprego", State.INTERVIEW_EMPLOYMENT, "interview.ask_employment"),
    ("despesas", State.INTERVIEW_EXPENSES, "interview.ask_expenses"),
    ("num_dependentes", State.INTERVIEW_DEPENDENTS, "interview.ask_dependents"),
    ("tem_dividas", State.INTERVIEW_DEBTS, "interview.ask_debts"),
]

# O que repetir quando o cliente manda uma mensagem vazia no meio de uma etapa.
STATE_PROMPTS: dict[State, str] = {
    State.COLLECTING_CPF: "auth.ask_cpf",
    State.COLLECTING_BIRTHDATE: "auth.ask_birthdate",
    State.CREDIT_INCREASE_FLOW: "credit.ask_value",
    State.INTERVIEW_CONFIRM: "interview.confirm_short",
    **{state: question for _, state, question in INTERVIEW_QUESTIONS},
}


def menu() -> str:
    return t("menu.list")


def intent_label(intent: str | None) -> str:
    return t(f"intent_label.{intent if intent in BANKING_INTENTS else 'fallback'}")


class Orchestrator:
    """Os quatro fluxos ainda não movidos. Cada método público atende uma mensagem de um deles."""

    def __init__(
        self,
        *,
        sign_in: Callable[[Session, Client], Awaitable[Client]],
        credit_agent: CreditAgent | None = None,
        interview_agent: InterviewAgent | None = None,
        client_repository: ClientRepository | None = None,
        auth_service: AuthService | None = None,
        llm_service: LLMService | None = None,
        attempt_tracker: AuthAttemptTracker | None = None,
        signup_service: SignupService | None = None,
    ):
        self._settings = get_settings()
        self._sign_in = sign_in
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

    # ---------------------------------------------------------------- entradas do adaptador

    async def handle_auth(self, session: Session, message: str) -> Reply:
        # "criar conta" vale antes da autenticação: é exatamente onde o visitante que
        # não tem CPF nesta base fica sem saída.
        if self._signup_available() and self._wants_signup(message):
            return self._start_signup(session)
        if session.state == State.COLLECTING_CPF:
            return await self._handle_cpf_collection(session, message)
        return await self._handle_birthdate_collection(session, message)

    async def start_credit(self, session: Session, intent: str, message: str) -> Reply:
        if intent == "credit_limit":
            return await self._show_limit(session)
        return await self._start_increase(session, message)

    def states_a_limit(self, message: str) -> bool:
        value, _ = self._parser.parse_limit_value(message)
        return value is not None and value >= MIN_AUTO_LIMIT_VALUE

    async def start_interview(self, session: Session, intent: str, message: str) -> Reply:
        return self._start_interview(session, message)

    # ---------------------------------------------------------------- auth flow

    def _classify_pre_auth(self, message: str) -> str | None:
        """Antes da autenticação, só regras: este é o turno em que se digita CPF e nome."""
        return self._llm_service.classify_with_rules(message)

    @staticmethod
    def _is_plausible_birthdate(birthdate: date) -> bool:
        today = clock.today_br()
        if birthdate > today:
            return False
        return today.year - birthdate.year <= MAX_CUSTOMER_AGE_YEARS

    def _register_failed_attempt(
        self,
        session: Session,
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
            session.state = State.GOODBYE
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

    def _locked_response(self, session: Session) -> Reply:
        message = t("auth.locked_now", attempts=self._settings.max_auth_attempts)
        # Bloqueio sem saída é um beco: o visitante fecha a aba e vai embora.
        message += t(
            "auth.locked_now_demo" if self._settings.demo_mode else "auth.locked_now_retry"
        )
        return self._build_response(session, message)

    async def _handle_cpf_collection(
        self, session: Session, message: str
    ) -> Reply:
        cpf = extract_cpf_from_text(message)

        if not cpf:
            intent = self._classify_pre_auth(message)

            if intent in BANKING_INTENTS:
                session.pending_request = PendingRequest(intent, message)
                return await self._build_humanized_response(
                    session,
                    technical_message=t(
                        "auth.ask_cpf_for_intent", intent=intent_label(intent)
                    ),
                    user_message=message,
                )

            if intent == "greeting":
                return await self._build_humanized_response(
                    session,
                    technical_message=t("auth.ask_cpf_greeting"),
                    user_message=message,
                )

            if has_digits(message) and self._register_failed_attempt(session):
                return self._locked_response(session)

            digits = count_digits(message)
            if 0 < digits < CPF_LENGTH:
                # Digitou um CPF incompleto: dizer quantos digitos vieram ajuda mais que "invalido"
                return self._build_response(
                    session,
                    plural("auth.cpf_incomplete", digits, expected=CPF_LENGTH),
                )

            greeted = contains_any(normalize_text(message), GREETING_PHRASES)
            return await self._build_humanized_response(
                session,
                technical_message=t(
                    "auth.cpf_missing_after_greeting" if greeted else "auth.cpf_missing_friendly"
                ),
                user_message=message,
            )

        # Antes de qualquer consulta: um CPF bloqueado não entra nem por uma conversa nova.
        if self._auth_service.is_locked(cpf):
            return self._build_response(session, t("auth.cpf_locked"))

        # Dígitos verificadores antes de consultar a base: "não é um CPF" é uma
        # informação diferente de "não encontrei", e não custa uma ida ao banco.
        if not is_valid_cpf(cpf):
            if self._register_failed_attempt(session, cpf=cpf):
                return self._locked_response(session)
            return await self._build_humanized_response(
                session,
                technical_message=t("auth.cpf_check_digits"),
                user_message=message,
            )

        client = await self._clients.get_by_cpf(cpf)
        if not client:
            if self._register_failed_attempt(session, cpf=cpf):
                return self._locked_response(session)
            return await self._build_humanized_response(
                session,
                technical_message=self._not_found_message(),
                user_message=message,
            )

        session.flow_data("auth")["cpf"] = cpf
        session.state = State.COLLECTING_BIRTHDATE

        return await self._build_humanized_response(
            session,
            technical_message=t("auth.cpf_ok"),
            user_message=message,
        )

    async def _handle_birthdate_collection(
        self, session: Session, message: str
    ) -> Reply:
        date_parts = parse_date_from_text(message)

        if not date_parts:
            intent = self._classify_pre_auth(message)

            if intent in BANKING_INTENTS:
                session.pending_request = PendingRequest(intent, message)
                return await self._build_humanized_response(
                    session,
                    technical_message=t(
                        "auth.ask_birthdate_for_intent", intent=intent_label(intent)
                    ),
                    user_message=message,
                )

            if intent == "greeting":
                return await self._build_humanized_response(
                    session,
                    technical_message=t("auth.ask_birthdate_greeting"),
                    user_message=message,
                )

            if has_digits(message) and self._register_failed_attempt(session):
                return self._locked_response(session)

            return await self._build_humanized_response(
                session,
                technical_message=t("auth.birthdate_format_friendly"),
                user_message=message,
            )

        try:
            day, month, year = date_parts
            birthdate = date(year, month, day)
        except ValueError:
            if self._register_failed_attempt(session):
                return self._locked_response(session)
            return await self._build_humanized_response(
                session,
                technical_message=t("auth.birthdate_format_friendly"),
                user_message=message,
            )

        if not self._is_plausible_birthdate(birthdate):
            # Data no futuro ou idade impossivel: quase sempre erro de digitacao (ano),
            # entao explicamos em vez de so dizer "incorreta".
            if self._register_failed_attempt(session):
                return self._locked_response(session)
            return self._build_response(
                session,
                t("auth.birthdate_implausible", date=format_date(birthdate)),
            )

        cpf = session.flow_data("auth")["cpf"]
        check = await self._auth_service.verify_credentials(
            cpf, birthdate, visitor=session.visitor
        )
        if check.status == "locked":
            session.state = State.COLLECTING_CPF
            return self._build_response(session, t("auth.cpf_locked"))

        if check.client is None:
            if self._register_failed_attempt(session, cpf=cpf, already_counted=True):
                return self._locked_response(session)
            return await self._build_humanized_response(
                session,
                technical_message=t("auth.birthdate_wrong_friendly"),
                user_message=message,
            )

        await self._sign_in(session, check.client)
        return Reply(t("auth.success", name=check.client.nome), warm=True)

    # ---------------------------------------------------------------- signup

    def _signup_available(self) -> bool:
        return self._settings.demo_mode and self._settings.signup_enabled

    @staticmethod
    def _wants_signup(message: str) -> bool:
        return contains_any(normalize_text(message), SIGNUP_PHRASES)

    def _start_signup(self, session: Session) -> Reply:
        session.flow_data("signup").clear()
        session.state = State.SIGNUP_NAME
        session.flow_misses = 0
        return self._build_response(
            session,
            t("signup.start"),
        )

    def cancel_signup(self, session: Session) -> Reply:
        return Reply(t("signup.cancelled"), state=State.COLLECTING_CPF)

    async def handle_signup(
        self, session: Session, message: str
    ) -> Reply:
        data = session.flow_data("signup")
        state = session.state

        if state == State.SIGNUP_NAME:
            try:
                data["nome"] = self._signup_service.validate_name(message)
            except SignupError as exc:
                return self._build_response(session, exc.message)
            session.state = State.SIGNUP_BIRTHDATE
            return self._build_response(
                session,
                t("signup.ask_birthdate", name=data["nome"].split()[0]),
            )

        if state == State.SIGNUP_BIRTHDATE:
            parts = parse_date_from_text(message)
            if not parts:
                return self._build_response(
                    session,
                    t("signup.birthdate_unreadable"),
                )
            try:
                day, month, year = parts
                birthdate = date(year, month, day)
            except ValueError:
                return self._build_response(
                    session,
                    t("signup.birthdate_nonexistent"),
                )
            try:
                self._signup_service.validate_birthdate(birthdate)
            except SignupError as exc:
                return self._build_response(session, exc.message)
            data["data_nascimento"] = birthdate.isoformat()
            session.state = State.SIGNUP_CPF
            return self._build_response(
                session,
                t("signup.ask_cpf"),
            )

        if state == State.SIGNUP_CPF:
            normalized = normalize_text(message)
            cpf: str | None = extract_cpf_from_text(message)

            if cpf is None:
                if not contains_any(normalized, GENERATE_CPF_PHRASES):
                    return self._build_response(
                        session,
                        t("signup.cpf_not_found_in_text"),
                    )
                try:
                    cpf = await self._signup_service.suggest_cpf()
                except SignupError as exc:
                    return self._build_response(session, exc.message)

            if not is_valid_cpf(cpf):
                return self._build_response(
                    session,
                    t("signup.cpf_check_digits"),
                )

            try:
                data["cpf"] = await self._signup_service.ensure_cpf_available(cpf)
            except SignupError as exc:
                return self._build_response(session, exc.message)
            session.state = State.SIGNUP_CEP
            return self._build_response(
                session,
                t("signup.ask_cep", cpf=format_cpf(cpf)),
            )

        if state == State.SIGNUP_CEP:
            normalized = normalize_text(message)
            cep = None if contains_any(normalized, SKIP_PHRASES) else message
            return await self._finish_signup(session, data, cep)

        session.state = State.SIGNUP_NAME
        return self._build_response(
            session, t("signup.restart")
        )

    async def _finish_signup(
        self,
        session: Session,
        data: dict,
        cep: str | None,
    ) -> Reply:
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
                session.state = State.COLLECTING_CPF
                return self._build_response(session, exc.message)
            session.state = State.SIGNUP_NAME
            data.clear()
            return self._build_response(
                session,
                t("signup.retry", error=exc.message),
            )

        client = result.client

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

        await self._sign_in(session, client)
        return Reply(greeting)

    # ---------------------------------------------------------------- credit

    @staticmethod
    def _next_step(result: CreditLimitResponse) -> tuple[str, str | None]:
        """O que dizer depois do limite e o que um "sim" abre, decididos juntos.

        Os dois saíam de lugares diferentes: a frase oferecia a entrevista e o "sim" abria o
        pedido de aumento. E só se oferece o que pode ajudar: quem já está no topo da tabela só
        tem a perder com uma entrevista.
        """
        if result.standing == "below_ceiling":
            return t("credit.hint_increase"), "request_increase"
        above = result.standing == "above_ceiling"
        if result.interview_can_help:
            key = "hint_above_interview" if above else "hint_interview"
            return t(f"credit.{key}"), "interview"
        return t("credit.hint_above" if above else "credit.hint_top"), None

    async def _show_limit(
        self, session: Session
    ) -> Reply:
        result = await self._credit_agent.get_limit(session.cpf)

        hint, target = self._next_step(result)
        # Rótulos curtos no catálogo de propósito: o front monta a tabela de "Rótulo: valor"
        # só até três palavras, para não transformar frases inteiras em linha de tabela.
        response_message = t(
            "credit.limit",
            limit=format_brl(result.current_limit),
            score=result.score,
            ceiling=format_brl(result.max_limit_for_score),
            hint=hint,
        )

        session.state = State.AUTHENTICATED
        return Reply(response_message, offer=Offer(target) if target else None)

    async def _start_increase(
        self, session: Session, message: str
    ) -> Reply:
        # "quero aumentar meu limite para 10 mil" -> ja processa, sem perguntar o valor de novo
        value, _ = self._parser.parse_limit_value(message)
        if value is not None and value >= MIN_AUTO_LIMIT_VALUE:
            return await self._process_increase(session, value)

        session.state = State.CREDIT_INCREASE_FLOW
        return self._build_response(
            session,
            t("credit.ask_value_intro"),
        )

    async def _process_increase(
        self, session: Session, value: float
    ) -> Reply:
        # O parser devolve float; a política só aceita centavos inteiros.
        request = LimitIncreaseRequest(new_limit=round_money(value))
        result = await self._credit_agent.request_increase(session.cpf, request)

        offer = Offer("interview") if result.offer_interview else None
        after = result.interview_message if offer else t("menu.anything_else")
        session.state = State.AUTHENTICATED
        return Reply(f"{result.message}\n\n{after}", offer=offer)

    async def handle_credit(
        self, session: Session, message: str
    ) -> Reply:
        if session.state != State.CREDIT_INCREASE_FLOW:
            session.state = State.AUTHENTICATED
            return Reply(t("menu.inline"))

        value, help_message = self._parser.parse_limit_value(message)

        if value is None:
            return Reply.unclear(help_message)

        return await self._process_increase(session, value)

    # ---------------------------------------------------------------- interview

    def _start_interview(
        self,
        session: Session,
        message: str = "",
    ) -> Reply:
        """Abre a entrevista, já aproveitando o que a frase de abertura disser.

        "quero melhorar meu score, ganho 8 mil e sou CLT" traz duas das cinco respostas.
        Perguntar de novo o que a pessoa acabou de dizer é o que faz um assistente
        parecer um formulário.
        """
        data = session.flow_data("interview")
        extract_profile(message).merge_into(data)

        abertura = t("interview.intro")

        aproveitado = self._describe_collected(data)
        if aproveitado:
            abertura += f"\n\n{t('interview.already_noted', facts=aproveitado)}"

        return self._ask_next_interview_field(session, prefix=f"{abertura}\n\n")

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
        self, session: Session, prefix: str = ""
    ) -> Reply:
        """Pergunta só o que ainda falta; se nada falta, pede confirmação."""
        data = session.flow_data("interview")

        for field_name, state, pergunta in INTERVIEW_QUESTIONS:
            if data.get(field_name) is None:
                session.state = state
                return self._build_response(
                    session, prefix + t(pergunta)
                )

        session.state = State.INTERVIEW_CONFIRM
        return self._build_response(
            session,
            prefix + t("interview.confirm", summary=self._summarize_profile(data)),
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

    async def handle_interview(
        self, session: Session, message: str
    ) -> Reply:
        data = session.flow_data("interview")
        state = session.state

        if state == State.INTERVIEW_CONFIRM:
            resposta = parse_boolean_response(message)

            if resposta is False:
                # Recomeça em vez de tentar adivinhar qual campo está errado: pedir para
                # corrigir "aquele campo ali" por chat custa mais turnos do que refazer.
                data.clear()
                return self._ask_next_interview_field(
                    session,
                    prefix=f"{t('interview.restart')}\n\n",
                )

            if resposta is not True:
                return self._build_response(
                    session,
                    t("interview.confirm_retry", summary=self._summarize_profile(data)),
                )

            return await self._submit_interview(session)

        if state in (State.INTERVIEW_FLOW, State.INTERVIEW_INCOME):
            value, help_message = self._parser.parse_income(message)
            if value is None:
                return Reply.unclear(help_message)
            data["renda_mensal"] = value
            return self._absorb_and_continue(session, message)

        if state == State.INTERVIEW_EMPLOYMENT:
            emp_type, help_message = self._parser.parse_employment_type(message)
            if emp_type is None:
                return Reply.unclear(help_message)
            data["tipo_emprego"] = emp_type
            return self._absorb_and_continue(session, message)

        if state == State.INTERVIEW_EXPENSES:
            value, help_message = self._parser.parse_expenses(message)
            if value is None:
                return Reply.unclear(help_message)
            data["despesas"] = value
            return self._absorb_and_continue(session, message)

        if state == State.INTERVIEW_DEPENDENTS:
            value, help_message = self._parser.parse_dependents(message)
            if value is None:
                return Reply.unclear(help_message)
            data["num_dependentes"] = value
            return self._absorb_and_continue(session, message)

        if state == State.INTERVIEW_DEBTS:
            has_debts, help_message = self._parser.parse_has_debts(message)
            if has_debts is None:
                return Reply.unclear(help_message)
            data["tem_dividas"] = has_debts
            return self._absorb_and_continue(session, message)

        session.state = State.INTERVIEW_INCOME
        return self._build_response(
            session, t("interview.resume")
        )

    def _absorb_and_continue(
        self, session: Session, message: str
    ) -> Reply:
        """Aproveita o resto da frase e pergunta só o que ainda falta.

        A resposta a "qual sua renda?" costuma trazer mais do que a renda
        ("8 mil, sou CLT e tenho dois filhos"). O campo perguntado já foi gravado pelo
        parser específico; aqui recolhemos o excedente.
        """
        extra = extract_profile(message)
        extra.merge_into(session.flow_data("interview"))
        return self._ask_next_interview_field(session)

    async def _submit_interview(
        self, session: Session
    ) -> Reply:
        data = session.flow_data("interview")
        interview_request = InterviewRequest(
            renda_mensal=round_money(data["renda_mensal"]),
            tipo_emprego=data["tipo_emprego"],
            despesas=round_money(data["despesas"]),
            num_dependentes=data["num_dependentes"],
            tem_dividas=data["tem_dividas"],
        )
        result = await self._interview_agent.submit(session.cpf, interview_request)

        session.state = State.AUTHENTICATED

        if not result.scored:
            # Nada mudou: anunciar "entrevista concluída" e oferecer o limite novo seria falso.
            return self._build_response(
                session,
                f"{result.recommendation}\n\n{t('menu.anything_else')}",
            )

        return self._build_response(
            session,
            t(
                "interview.done",
                previous=result.previous_score,
                new=result.new_score,
                change=self._describe_score_change(result.previous_score, result.new_score),
                recommendation=result.recommendation,
            ),
            offer=Offer("credit_limit"),
        )

    # ---------------------------------------------------------------- helpers

    @staticmethod
    def _describe_score_change(previous: int, current: int) -> str:
        delta = current - previous
        if delta > 0:
            return t("interview.score_up", delta=delta)
        if delta < 0:
            return t("interview.score_down", delta=-delta)
        return t("interview.score_same")

    @staticmethod
    def _build_response(session: Session, message: str, offer: Offer | None = None) -> Reply:
        return Reply(message, offer=offer)

    @staticmethod
    async def _build_humanized_response(
        session: Session, technical_message: str, user_message: str
    ) -> Reply:
        return Reply(technical_message, warm=True)
