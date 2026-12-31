"""O login pelo chat: documento e data de nascimento, juntos ou separados, na ordem em que vierem.

O documento é o CPF ou o Customer ID, e o nome `cpf` aqui vale para os dois, como na coluna do banco.
Um que existe abre a conta dele, seja qual for o país da conversa.

Quatro regras que este arquivo existe para cumprir:

- só conta como tentativa um documento completo recusado ou uma data comparada com o cadastro. Não
  entender o formato é problema nosso, e trancar o cliente por isso era punir quem acertou;
- o pedido que veio junto ("quero 12 mil de limite, meu cpf é...") é atendido depois do login;
- quem errou o CPF volta e corrige, e quem não tem conta é levado ao cadastro;
- nada daqui passa pelo modelo: são os turnos em que o cliente digita a credencial.

No modo de demonstração a resposta diz quando um CPF não existe, porque o visitante precisa saber
que os dados reais dele não estão aqui. É uma troca consciente: fora dele, um CPF desconhecido
segue até a data e recebe a mesma recusa de uma data errada, para o chat não revelar quem é cliente.
"""

import re

from src.config import get_settings
from src.conversation.flow import Flow, Reply, Turn
from src.conversation.session import PendingRequest, Session, State
from src.conversation.sign_in import SignIn
from src.country import get_country
from src.country.document import country_of_document, document_length, find_typed_id
from src.db.repositories import ClientRepository
from src.i18n import plural, t
from src.nlu.control import goes_back
from src.nlu.dates import DateMatch, extract_date, find_dates
from src.nlu.fields import CpfMatch, extract_cpf, without_identity
from src.nlu.signup import field_to_correct, is_existing_customer, wants_login, wants_signup
from src.nlu.text import clean, count_digits
from src.observability.trace import add_step
from src.services.auth_service import AuthService, opens_by_typing
from src.utils import clock
from src.utils.formatting import format_date

_MAX_AGE_YEARS = 120
_DIGITS_OF_AN_ATTEMPT = 4

# O que não vira pedido para depois do login: conversa, e o que o banco não faz.
_NOT_A_REQUEST = frozenset(
    {"thanks", "greeting", "goodbye", "confirm", "reject", "off_topic", "unsupported_service"}
)
# "Não tenho" só quer dizer "não tenho CPF" porque a pergunta era essa.
_HAS_NONE = re.compile(r"(?:eu )?nao tenho(?: nenhum| um)?|(?:i )?do not have (?:one|any)")


def remember_request(turn: Turn) -> str | None:
    """Guarda o que o cliente pediu antes de se identificar e devolve a intenção.

    O CPF e a data saem do texto guardado: só o pedido interessa ao fluxo que vai atendê-lo.
    """
    intent = turn.rules.intent
    if intent is None or intent in _NOT_A_REQUEST:
        return None
    if intent == "interview" and set(turn.rules.terms) == {"cadastro"}:
        # "Já tenho cadastro" e "quero fazer cadastro" falam da conta, não da entrevista.
        return None
    turn.session.pending_request = PendingRequest(intent, without_identity(turn.text))
    return intent


def _read_document(turn: Turn) -> tuple[CpfMatch | None, Turn]:
    """O documento da mensagem, e a mensagem sem o que só o login sabe que é um documento.

    `extract_cpf` lê o que é documento em qualquer lugar. O resto é ambíguo fora daqui: deixados no
    texto, os oito dígitos virariam uma data ou um valor. Uma tela que nunca informou o país não abre
    conta americana, então para ela um Customer ID segue sem ser lido.
    """
    session = turn.session
    found = extract_cpf(turn.text)
    if found is not None or not session.sends_country:
        return found, turn
    typed = find_typed_id(turn.text, session.country, asked=session.is_asking_customer_id)
    if typed is None:
        return None, turn
    rest = f"{turn.text[: typed.start]} {turn.text[typed.end :]}".strip()
    return CpfMatch(typed.value, typed.valid), Turn(rest, session, sent_unaware=turn.sent_unaware)


def _may_choose(document: CpfMatch) -> bool:
    """Quem abre a conta escolhe este documento? Só um CPF, no Brasil: o Customer ID é o banco que dá."""
    country = get_country()
    return country.document_kind == "cpf" and country_of_document(document.value) == country.code


def _label(intent: str) -> str:
    # O rótulo de `my_data` é o da oferta de apagar, e o pedido pode ser só para ver.
    return t(f"intent_label.{'fallback' if intent == 'my_data' else intent}")


def _can_sign_up() -> bool:
    settings = get_settings()
    return settings.demo_mode and settings.signup_enabled


class AuthFlow(Flow):
    name = "auth"
    states = frozenset({State.COLLECTING_CPF, State.COLLECTING_BIRTHDATE})

    def __init__(
        self, auth_service: AuthService, clients: ClientRepository, sign_in: SignIn
    ) -> None:
        self._auth = auth_service
        self._clients = clients
        self._sign_in = sign_in

    async def start(self, turn: Turn) -> Reply:
        """Nenhuma intenção abre o login: ele é o estado em que toda conversa começa."""
        return self.prompt(turn.session)

    async def handle(self, turn: Turn) -> Reply:
        """Aproveita tudo o que a frase trouxe e pergunta só o que falta.

        O cadastro também chama este método, ao descobrir que o visitante já tem conta. Por isso
        toda resposta diz o próximo estado, em vez de contar com o atual.
        """
        session = turn.session
        data = session.flow_data(self.name)
        cpf, turn = _read_document(turn)
        request = remember_request(turn)

        if cpf is not None and await self._is_for_a_new_account(turn, cpf):
            if _may_choose(cpf):
                session.flow_data("signup")["cpf"] = cpf.value
            return Reply.ask(t("signup.start"), State.SIGNUP_NAME)
        if cpf is not None:
            if refusal := await self._take_cpf(session, cpf):
                return refusal
        elif other := self._without_cpf(turn):
            return other

        # Sem CPF, a data de "quero a cotação de 15/05/2024" é do pedido, não do cliente.
        if request is None or "cpf" in data:
            if refusal := self._take_birthdate(turn):
                return refusal
        if "cpf" not in data:
            return self._still_missing(turn, self._ask_cpf(turn, request))
        if "birthdate" not in data:
            question = self._ask_birthdate(turn, request, just_told=cpf is not None)
            return self._still_missing(turn, question, understood=cpf is not None)
        return await self._enter(turn)

    def prompt(self, session: Session) -> Reply:
        has_cpf = "cpf" in session.flow_data(self.name)
        return Reply(t("auth.ask_birthdate" if has_cpf else "auth.ask_cpf"))

    def step_back(self, session: Session) -> Reply | None:
        if session.flow_data(self.name).pop("cpf", None) is None:
            return None
        return Reply.ask(t("auth.back_to_cpf"), State.COLLECTING_CPF)

    def cancel(self, session: Session) -> Reply:
        session.flow_data(self.name).clear()
        session.pending_request = None
        return Reply.ask(t("auth.cancelled"), State.COLLECTING_CPF)

    # ---------------------------------------------------------------- o que a frase trouxe

    async def _is_for_a_new_account(self, turn: Turn, cpf: CpfMatch) -> bool:
        """ "Quero criar conta com o cpf ...": o número é do cadastro, não uma tentativa de login."""
        asks = _can_sign_up() and cpf.valid and wants_signup(without_identity(turn.text))
        return asks and not await self._is_known(cpf.value)

    async def _is_known(self, document: str) -> bool:
        return opens_by_typing(await self._clients.get_by_cpf(document))

    async def _take_cpf(self, session: Session, cpf: CpfMatch) -> Reply | None:
        """Guarda o CPF, no lugar do anterior se havia um. Devolve a recusa, se for o caso."""
        data = session.flow_data(self.name)
        data.pop("cpf", None)
        if not cpf.valid:
            return self._refuse(session, t("auth.cpf_check_digits"))
        if self._auth.is_locked(cpf.value):
            return Reply.ask(t("auth.cpf_locked"), State.COLLECTING_CPF)
        if get_settings().demo_mode and not await self._is_known(cpf.value):
            unknown = "auth.cpf_not_found_demo" if _can_sign_up() else "auth.cpf_not_found"
            return self._refuse(session, t(unknown))
        data["cpf"] = cpf.value
        return None

    def _without_cpf(self, turn: Turn) -> Reply | None:
        """O que a mensagem diz sobre a conta em si: não tenho, errei o número."""
        session, text = turn.session, turn.text
        has_cpf = "cpf" in session.flow_data(self.name)
        if wants_signup(text) or (not has_cpf and _HAS_NONE.fullmatch(clean(text))):
            if _can_sign_up():
                return Reply.ask(t("signup.start"), State.SIGNUP_NAME)
            return Reply(f"{t('signup_error.disabled')} {self.prompt(session).text}")
        if field_to_correct(text) == "cpf" or (has_cpf and goes_back(text)):
            session.flow_data(self.name).pop("cpf", None)
            return Reply.ask(t("auth.back_to_cpf"), State.COLLECTING_CPF)
        return None

    def _take_birthdate(self, turn: Turn) -> Reply | None:
        """Guarda a data, se há uma que possa ser de nascimento. Nada aqui gasta tentativa."""
        # A ordem é a da pergunta: o idioma pode ter trocado junto com a resposta.
        order = turn.session.date_order
        born = extract_date(turn.text, order)
        if born is None:
            impossible = bool(find_dates(turn.text, order))
            return self._still_missing(turn, t("signup.birthdate_nonexistent")) if impossible else None
        today = clock.today_here()
        if born.value > today or today.year - born.value.year > _MAX_AGE_YEARS:
            # Quase sempre é o ano digitado errado: dizer qual data lemos ajuda mais que "incorreta".
            text = t("auth.birthdate_implausible", date=format_date(born.value))
            return self._still_missing(turn, text)
        turn.session.flow_data(self.name)["birthdate"] = born
        return None

    # ---------------------------------------------------------------- perguntas

    def _state(self, session: Session) -> State:
        has_cpf = "cpf" in session.flow_data(self.name)
        return State.COLLECTING_BIRTHDATE if has_cpf else State.COLLECTING_CPF

    def _still_missing(self, turn: Turn, text: str, *, understood: bool = False) -> Reply:
        """Se nada do que foi perguntado veio, o motor ainda pode achar quem atenda sem login."""
        return Reply(text, state=self._state(turn.session), understood=understood)

    def _ask_cpf(self, turn: Turn, request: str | None) -> str:
        text, intent = turn.text, turn.rules.intent
        # Sem a data: os números de "01/01/1990" não são um CPF pela metade.
        rest = without_identity(text)
        digits = count_digits(rest)
        country = get_country()
        expected = document_length(country.code)
        if request:
            return t("auth.ask_cpf_for_intent", intent=_label(request))
        # "Sou cliente há 20 anos" tem dois dígitos e nenhuma tentativa de dizer o CPF.
        tried = digits >= _DIGITS_OF_AN_ATTEMPT or clean(rest).replace(" ", "").isdigit()
        if tried and digits < expected:
            return plural("auth.cpf_incomplete", digits, expected=expected)
        if digits > expected:
            return t("auth.cpf_too_long", count=digits, expected=expected)
        if digits == expected and country.document_kind == "customer_id":
            # Sem as letras não dá para saber que era um ID, então isto não gasta tentativa.
            return t("auth.cpf_check_digits")
        if "birthdate" in turn.session.flow_data(self.name):
            return t("auth.birthdate_noted")
        if is_existing_customer(text) or wants_login(text):
            return t("auth.welcome_back")
        if intent in ("confirm", "thanks"):
            return t("auth.ask_cpf")
        if intent == "greeting":
            return t("auth.ask_cpf_greeting")
        missing = "auth.cpf_missing_demo" if _can_sign_up() else "auth.cpf_missing_friendly"
        return self._out_of_scope(turn) or t(missing)

    def _ask_birthdate(self, turn: Turn, request: str | None, *, just_told: bool) -> str:
        text, intent = turn.text, turn.rules.intent
        if request:
            return t("auth.ask_birthdate_for_intent", intent=_label(request))
        if just_told:
            return t("auth.cpf_ok")
        if intent in ("confirm", "thanks") or is_existing_customer(text) or wants_login(text):
            return t("auth.ask_birthdate")
        if intent == "greeting":
            return t("auth.ask_birthdate_greeting")
        return self._out_of_scope(turn) or t("auth.birthdate_format_friendly")

    def _out_of_scope(self, turn: Turn) -> str | None:
        key = {"off_topic": "menu.off_topic", "unsupported_service": "auth.not_offered"}.get(
            turn.rules.intent or ""
        )
        if key is None:
            return None
        return f"{t(key, menu=t('menu.list'))}\n\n{self.prompt(turn.session).text}"

    # ---------------------------------------------------------------- conferência

    async def _enter(self, turn: Turn) -> Reply:
        session = turn.session
        data = session.flow_data(self.name)
        # A data vale por uma tentativa: guardada, ela seria testada contra o próximo CPF.
        born: DateMatch = data.pop("birthdate")
        check = await self._auth.verify_credentials(
            data["cpf"], born.value, visitor=session.visitor
        )
        if check.client is not None:
            own = await self._sign_in(session, check.client)
            known = "trace.identity_private_copy" if session.sandboxed else "trace.identity_ok"
            add_step("tool", t("trace.identity"), t(known))
            return Reply(t("auth.success", name=own.nome))

        if check.status == "locked":
            add_step("tool", t("trace.identity"), t("trace.identity_locked"), status="rejected")
            data.pop("cpf")
            return Reply.ask(t("auth.cpf_locked"), State.COLLECTING_CPF)

        add_step("tool", t("trace.identity"), t("trace.identity_refused"), status="rejected")
        # Quem escreve em uma ordem vê aqui que lemos na outra. Aceitar as duas daria dois palpites
        # por tentativa a quem está adivinhando.
        swapped = born.ambiguous and session.may_swap_day_and_month
        wrong = (
            t("auth.birthdate_wrong_read_back", date=format_date(born.value))
            if swapped
            else t("auth.birthdate_wrong_friendly")
        )
        return self._refuse(session, wrong, last=check.locked)

    def _refuse(self, session: Session, text: str, *, last: bool = False) -> Reply:
        """Conta a tentativa nesta conversa e a encerra na última.

        O `AuthService` conta por CPF, o que uma aba nova não zera. Esta conta é a outra: a de
        quem troca de CPF a cada palpite.
        """
        session.auth_attempts += 1
        settings = get_settings()
        if not last and session.auth_attempts < settings.max_auth_attempts:
            return Reply.ask(text, self._state(session))
        session.locked = True
        # Bloqueio sem saída é um beco: o visitante fecha a aba e vai embora.
        way_out = "auth.locked_now_demo" if settings.demo_mode else "auth.locked_now_retry"
        closing = t("auth.locked_now", attempts=settings.max_auth_attempts)
        return Reply(closing + t(way_out), state=State.GOODBYE)
