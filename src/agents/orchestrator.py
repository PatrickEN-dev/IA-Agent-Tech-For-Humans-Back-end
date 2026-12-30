"""Os fluxos que ainda não têm módulo próprio em `src/conversation/flows`.

Crédito e entrevista seguem aqui até serem movidos. O motor da conversa os alcança por
`src/conversation/legacy.py`; sessão, idioma, comandos e troca de assunto já não são assunto deste
arquivo.
"""

from src.agents.credito import CreditAgent
from src.agents.entrevista import InterviewAgent
from src.conversation.flow import Reply
from src.conversation.session import Offer, Session, State
from src.i18n import plural, t
from src.models.money import round_money
from src.models.schemas import CreditLimitResponse, InterviewRequest, LimitIncreaseRequest
from src.services.llm_service import BANKING_INTENTS, LLMService
from src.utils.formatting import format_brl
from src.utils.profile_extractor import extract_profile
from src.utils.text_normalizer import parse_boolean_response

MIN_AUTO_LIMIT_VALUE = 100.0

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
    State.CREDIT_INCREASE_FLOW: "credit.ask_value",
    State.INTERVIEW_CONFIRM: "interview.confirm_short",
    **{state: question for _, state, question in INTERVIEW_QUESTIONS},
}


def menu() -> str:
    return t("menu.list")


def intent_label(intent: str | None) -> str:
    return t(f"intent_label.{intent if intent in BANKING_INTENTS else 'fallback'}")


class Orchestrator:
    """Os dois fluxos ainda não movidos. Cada método público atende uma mensagem de um deles."""

    def __init__(
        self,
        *,
        credit_agent: CreditAgent | None = None,
        interview_agent: InterviewAgent | None = None,
        llm_service: LLMService | None = None,
    ):
        self._llm_service = llm_service or LLMService()
        self._parser = self._llm_service.parser

        self._credit_agent = credit_agent or CreditAgent()
        self._interview_agent = interview_agent or InterviewAgent()

    # ---------------------------------------------------------------- entradas do adaptador

    async def start_credit(self, session: Session, intent: str, message: str) -> Reply:
        if intent == "credit_limit":
            return await self._show_limit(session)
        return await self._start_increase(session, message)

    def states_a_limit(self, message: str) -> bool:
        value, _ = self._parser.parse_limit_value(message)
        return value is not None and value >= MIN_AUTO_LIMIT_VALUE

    async def start_interview(self, session: Session, intent: str, message: str) -> Reply:
        return self._start_interview(session, message)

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
