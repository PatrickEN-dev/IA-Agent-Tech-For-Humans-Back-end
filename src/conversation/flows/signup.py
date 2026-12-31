"""O cadastro pelo chat: nome, data de nascimento, documento e lugar.

O brasileiro escolhe um CPF e pode dar o CEP. Ao americano o banco dá o ID, então ele não é perguntado,
e no lugar do CEP vem o estado. Os passos têm o mesmo nome nos dois países.

O fluxo não é uma fila de telas. Cada mensagem pode trazer mais de um campo ("sou a Ana Lima, nasci
em 25/03/1992") ou corrigir um já dado ("errei minha data, é 11/10/1990"), e a próxima pergunta é
sempre o primeiro campo que ainda falta. Cada resposta é conferida na hora, e uma recusa apaga só o
campo recusado: descobrir a idade errada depois do CEP jogava o cadastro inteiro fora.

Duas coisas não podem acontecer aqui: um comando ou um "bom dia" virar o nome do cliente, e quem já
tem conta ser obrigado a abrir outra.
"""

import re
from datetime import date

from src.conversation.flow import Flow, Reply, Turn
from src.conversation.flows.auth import AuthFlow, remember_request
from src.conversation.session import Session, State
from src.conversation.sign_in import SignIn
from src.country import get_country
from src.country.document import format_document
from src.i18n import t
from src.nlu import lexicon
from src.nlu.control import goes_back
from src.nlu.dates import extract_date, find_dates
from src.nlu.fields import extract_cpf, without_identity
from src.nlu.signup import (
    SignupField,
    extract_cep,
    extract_name,
    field_to_correct,
    is_existing_customer,
    wants_generated_cpf,
    wants_login,
    wants_signup,
    wants_to_skip,
)
from src.nlu.states import StateMatch, extract_state, gives_a_zip
from src.nlu.text import clean, fold
from src.services.signup_service import SignupError, SignupResult, SignupService
from src.utils.formatting import format_date, format_money
from src.utils.person_name import strip_lead_in

# Na ordem em que são perguntados.
_STATES: dict[SignupField, State] = {
    "name": State.SIGNUP_NAME,
    "birthdate": State.SIGNUP_BIRTHDATE,
    "cpf": State.SIGNUP_CPF,
    "cep": State.SIGNUP_CEP,
}
_ALL_FIELDS = tuple(_STATES)
_ASKED = {state: field for field, state in _STATES.items()}

# A data e o estado que ainda esperam o "é isso mesmo?", e o CPF que o cliente deu e já tem conta.
_UNCONFIRMED = "unconfirmed_birthdate"
_UNCONFIRMED_STATE = "unconfirmed_state"
_TAKEN = "taken_cpf"
_DRAWN = "cpf_was_drawn"

_FIELD_OF_ERROR: dict[str, SignupField] = {
    "name_too_short": "name",
    "name_too_long": "name",
    "name_invalid": "name",
    "name_incomplete": "name",
    "birthdate_future": "birthdate",
    "birthdate_implausible": "birthdate",
    "underage": "birthdate",
    "cpf_invalid": "cpf",
    "cpf_taken": "cpf",
    "cpf_rejected": "cpf",
    "cpf_generation_failed": "cpf",
}

# "Zé" é um nome, só que pela metade.
_NAME_CUT_SHORT = frozenset({"name_incomplete", "name_too_short"})

_SAYS_NAME = lexicon.alternatives(
    r"meu nome(?: completo)? e|me chamo|my (?:full )?name is|call me"
)
# Onde o nome acaba e a frase continua: "João Silva, nasci em...", "Ana Lima e quero...".
_AFTER_THE_NAME = re.compile(
    r"[,;!?\n]|\s(?:e|and)\s+(?=(?:quero|queria|preciso|gostaria|nasci|meu|minha|i|my)\b)",
    re.IGNORECASE,
)


def _bank_gives_the_id() -> bool:
    return get_country().document_kind == "customer_id"


def _fields() -> tuple[SignupField, ...]:
    """O que se pergunta neste país, na ordem."""
    if _bank_gives_the_id():
        return tuple(field for field in _ALL_FIELDS if field != "cpf")
    return _ALL_FIELDS


class _Refused(Exception):
    """Um campo veio e não serve. O cliente continua na pergunta dele."""

    def __init__(self, field: SignupField, message: str) -> None:
        self.field = field
        self.message = message
        super().__init__(field)


class SignupFlow(Flow):
    name = "signup"
    states = frozenset(_ASKED)

    def __init__(self, signup: SignupService, sign_in: SignIn, login: AuthFlow) -> None:
        self._signup = signup
        self._sign_in = sign_in
        self._login = login

    async def start(self, turn: Turn) -> Reply:
        """Quem abre o cadastro é o login, que é onde o visitante sem CPF para."""
        return Reply.ask(t("signup.start"), State.SIGNUP_NAME)

    async def handle(self, turn: Turn) -> Reply:
        session = turn.session
        data = session.flow_data(self.name)
        asked = _ASKED[session.state]
        if self._has_account(turn):
            return await self._login.handle(turn)
        request = remember_request(turn)
        fixing = field_to_correct(turn.text)
        fixing = fixing if fixing in _fields() else None

        try:
            told = await self._take(turn, asked, fixing)
        except _Refused as refusal:
            data.pop(refusal.field, None)
            return Reply.ask(refusal.message, _STATES[refusal.field])

        if fixing and fixing not in told and (fixing == asked or fixing in data):
            return self._fix(session, fixing)
        if told:
            return await self._advance(session, asked, told)
        if goes_back(turn.text):
            return self.step_back(session) or self._fix(session, asked)
        if request and asked == "name":
            # Pediu um serviço em vez de dizer o nome: talvez nem quisesse abrir uma conta.
            return await self._login.handle(turn)
        return self._not_an_answer(turn, asked, request)

    def prompt(self, session: Session) -> Reply:
        return self._ask(session, _ASKED[session.state])

    def step_back(self, session: Session) -> Reply | None:
        asked = _ASKED[session.state]
        if _UNCONFIRMED in session.flow_data(self.name):
            return self._fix(session, "birthdate")
        if _UNCONFIRMED_STATE in session.flow_data(self.name):
            return self._fix(session, "cep")
        fields = _fields()
        position = fields.index(asked)
        return self._fix(session, fields[position - 1]) if position else None

    def cancel(self, session: Session) -> Reply:
        return Reply.ask(t("signup.cancelled"), State.COLLECTING_CPF)

    # ---------------------------------------------------------------- já tem conta

    def _has_account(self, turn: Turn) -> bool:
        """Já é cliente? Se acabou de dar um CPF que tem conta, o login começa com ele."""
        session, text = turn.session, turn.text
        if _bank_gives_the_id():
            # Este cadastro não pede documento: quem digita um está tentando entrar, a não ser que
            # repita o ID que acabou de receber, e ainda não é de conta nenhuma.
            typed = extract_cpf(text)
            if typed is not None:
                return typed.value != session.flow_data(self.name).get("cpf")
        says_so = is_existing_customer(text) or wants_login(text)
        taken = session.flow_data(self.name).get(_TAKEN)
        if taken is None:
            return says_so
        # Avisamos que "é só entrar com o CPF e a data": uma data agora é a do login.
        only_a_date = extract_date(text) is not None and field_to_correct(text) is None
        if says_so or turn.control == "yes" or (only_a_date and extract_cpf(text) is None):
            session.flow_data(self._login.name)["cpf"] = taken
            return True
        return False

    # ---------------------------------------------------------------- o que a frase trouxe

    async def _take(
        self, turn: Turn, asked: SignupField, fixing: SignupField | None
    ) -> dict[SignupField, str]:
        """Guarda os campos que a mensagem trouxe e devolve cada um como o cliente o lê."""
        told: dict[SignupField, str] = {}
        by_state = get_country().postal == "state"
        cep = None if by_state else extract_cep(turn.text)
        # Oito dígitos seguidos são um CEP quando foi ele que perguntamos, e uma data no resto.
        cep_told = cep is not None and fixing != "birthdate" and (
            asked == "cep" or "cep" in clean(turn.text).split()
        )
        self._take_name(turn, asked, fixing, told)
        if not cep_told:
            self._take_birthdate(turn, asked, told)
        if not _bank_gives_the_id():
            await self._take_cpf(turn, asked, fixing, told)
        if by_state and asked == "cep" and not told and not fixing:
            self._take_state(turn, told)

        data = turn.session.flow_data(self.name)
        if cep_told and cep is not None:
            data["cep"] = cep
            told["cep"] = cep
        elif asked == "cep" and not told and not fixing and wants_to_skip(turn.text):
            data["cep"] = None
            told["cep"] = ""
        return told

    def _take_name(
        self, turn: Turn, asked: SignupField, fixing: SignupField | None, told: dict
    ) -> None:
        says_name = fixing == "name" or _SAYS_NAME.search(clean(turn.text)) is not None
        # Comandos não são nomes: "sign up" e "go back" têm duas palavras só de letras.
        command = turn.control or goes_back(turn.text) or wants_signup(turn.text)
        if not says_name and (asked != "name" or fixing or command):
            return
        incomplete: SignupError | None = None
        for part in _AFTER_THE_NAME.split(without_identity(turn.text)):
            # "Wait my name is Thomas Lee": o que vem antes da apresentação não é do nome.
            if lead := _SAYS_NAME.search(fold(part)):
                part = part[lead.start() :]
            candidate = extract_name(strip_lead_in(part))
            if candidate is None or not self._reads_as_name(turn, part, says_name):
                continue
            try:
                name = self._signup.validate_name(candidate)
            except SignupError as exc:
                incomplete = exc if exc.code in _NAME_CUT_SHORT else incomplete
                continue
            turn.session.flow_data(self.name)["name"] = told["name"] = name
            return
        if incomplete and asked == "name" and turn.rules.intent is None:
            raise _Refused("name", incomplete.message)

    @staticmethod
    def _reads_as_name(turn: Turn, part: str, says_name: bool) -> bool:
        """ "Taxa euro" é um pedido e "Rosa Libra" é uma pessoa: o que separa é a maiúscula.
        O mesmo vale para "make one up" e "Any Costa"."""
        no_request = turn.rules.intent in (None, "greeting", "thanks")
        if says_name or (no_request and not wants_generated_cpf(turn.text)):
            return True
        words = [word for word in part.split() if fold(word) not in lexicon.NAME_PARTICLES]
        return all(word[0].isupper() for word in words)

    def _take_birthdate(self, turn: Turn, asked: SignupField, told: dict) -> None:
        data = turn.session.flow_data(self.name)
        order = turn.session.date_order
        found = extract_date(turn.text, order)
        if found is None:
            if find_dates(turn.text, order):
                raise _Refused("birthdate", t("signup.birthdate_nonexistent"))
            if asked == "birthdate" and _UNCONFIRMED in data and turn.control in ("yes", "no"):
                read_back: date = data.pop(_UNCONFIRMED)
                if turn.control == "no":
                    raise _Refused("birthdate", t("signup.birthdate_not_confirmed"))
                data["birthdate"] = read_back
                told["birthdate"] = format_date(read_back)
            return
        data.pop(_UNCONFIRMED, None)
        try:
            born = self._signup.validate_birthdate(found.value)
        except SignupError as exc:
            raise _Refused("birthdate", exc.message) from exc
        told["birthdate"] = format_date(born)
        if found.ambiguous and turn.session.may_swap_day_and_month:
            # A data é a senha do login. Quem quis dizer 6 de maio não veria nada de errado em
            # "05/06/1990", e só descobriria a troca ao não conseguir entrar.
            data.pop("birthdate", None)
            data[_UNCONFIRMED] = born
        else:
            data["birthdate"] = born

    async def _take_cpf(
        self, turn: Turn, asked: SignupField, fixing: SignupField | None, told: dict
    ) -> None:
        data = turn.session.flow_data(self.name)
        found = extract_cpf(turn.text)
        accepts_ours = wants_generated_cpf(turn.text) or (asked == "cpf" and turn.control == "yes")
        try:
            if found is not None:
                if not found.valid:
                    raise _Refused("cpf", t("signup.cpf_check_digits"))
                cpf = await self._signup.ensure_cpf_available(found.value)
            elif accepts_ours and "cpf" in (asked, fixing) and not told:
                cpf = await self._signup.suggest_cpf()
            else:
                return
        except SignupError as exc:
            if exc.code == "cpf_taken" and found is not None:
                data[_TAKEN] = found.value
            raise _Refused("cpf", exc.message) from exc
        data.pop(_TAKEN, None)
        data["cpf"], data[_DRAWN] = cpf, found is None
        told["cpf"] = format_document(cpf)

    def _take_state(self, turn: Turn, told: dict) -> None:
        """O estado, que nos Estados Unidos entra no lugar do CEP. "Ok" pode ser Oklahoma: pergunta."""
        data = turn.session.flow_data(self.name)
        waiting: StateMatch | None = data.get(_UNCONFIRMED_STATE)
        found = extract_state(turn.text)
        if waiting is not None and turn.control == "yes":
            found = StateMatch(waiting.code)
        elif waiting is not None and turn.control == "no" and found is None:
            data.pop(_UNCONFIRMED_STATE)
            raise _Refused("cep", t("signup.state_not_confirmed"))
        if found is None:
            if gives_a_zip(turn.text):
                raise _Refused("cep", t("signup.state_only"))
            return
        data.pop(_UNCONFIRMED_STATE, None)
        told["cep"] = found.name
        if found.sure:
            data["cep"] = found.code
        else:
            data[_UNCONFIRMED_STATE] = found

    # ---------------------------------------------------------------- a próxima pergunta

    async def _advance(
        self, session: Session, asked: SignupField, told: dict[SignupField, str]
    ) -> Reply:
        """Pergunta o primeiro campo que falta, ou abre a conta quando não falta nenhum."""
        data = session.flow_data(self.name)
        if _UNCONFIRMED in data:
            return self._ask(session, "birthdate")
        if _UNCONFIRMED_STATE in data:
            return self._ask(session, "cep")
        missing = next((field for field in _fields() if field not in data), None)
        if missing is None:
            return await self._open_account(session)
        only = next(iter(told)) if len(told) == 1 else None
        if only == "name" and missing == "birthdate":
            text = t("signup.ask_birthdate", name=data["name"].split()[0])
        elif only == "cpf" and missing == "cep":
            text = t("signup.ask_cep", cpf=told["cpf"])
        else:
            text = await self._give_id(session, missing) or self._ask(session, missing).text
            if only != asked:
                # Veio mais, ou outra coisa, do que foi perguntado: mostra como cada campo foi lido.
                text = f"{t('signup.noted', value=', '.join(told.values()))}\n\n{text}"
        return Reply.ask(text, _STATES[missing])

    async def _give_id(self, session: Session, missing: SignupField) -> str | None:
        """Onde o banco dá o ID, a última pergunta é a que o mostra pela primeira vez."""
        data = session.flow_data(self.name)
        if not _bank_gives_the_id() or missing != "cep" or "cpf" in data:
            return None
        try:
            data["cpf"], data[_DRAWN] = await self._signup.suggest_cpf(session.country), True
        except SignupError:
            # Sem um ID livre agora a pergunta segue, e `_register` sorteia de novo.
            return None
        return t("signup.ask_state", document=format_document(data["cpf"]))

    def _ask(self, session: Session, field: SignupField) -> Reply:
        data = session.flow_data(self.name)
        waiting: date | None = data.get(_UNCONFIRMED)
        if field == "birthdate" and waiting is not None:
            text = t("signup.confirm_birthdate", date=format_date(waiting))
            return Reply(text, state=_STATES[field], expects="yes_no")
        state: StateMatch | None = data.get(_UNCONFIRMED_STATE)
        if field == "cep" and state is not None:
            text = t("signup.confirm_state", state=state.name)
            return Reply(text, state=_STATES[field], expects="yes_no")
        key = {
            "name": "signup.ask_name",
            "birthdate": "signup.ask_birthdate_again",
            "cpf": "signup.ask_cpf",
            "cep": f"signup.ask_{get_country().postal}_again",
        }[field]
        return Reply.ask(t(key), _STATES[field])

    def _fix(self, session: Session, field: SignupField) -> Reply:
        """Apaga só este campo e pergunta de novo. Os outros continuam valendo."""
        data = session.flow_data(self.name)
        data.pop(field, None)
        if field == "birthdate":
            data.pop(_UNCONFIRMED, None)
        if field == "cep":
            data.pop(_UNCONFIRMED_STATE, None)
        question = self._ask(session, field)
        return Reply.ask(t("signup.fix_field", question=question.text), _STATES[field])

    def _not_an_answer(self, turn: Turn, asked: SignupField, request: str | None) -> Reply:
        question = self._ask(turn.session, asked)
        intent = turn.rules.intent
        if request:
            text = f"{t('signup.request_noted')}\n\n{question.text}"
        elif intent == "greeting":
            text = t("signup.hello", question=question.text)
        elif intent in ("thanks", "confirm") or question.expects or wants_signup(turn.text):
            text = question.text
        elif asked == "name":
            text = t("signup_error.name_invalid")
        elif asked == "birthdate":
            text = t("signup.birthdate_unreadable")
        elif asked == "cpf":
            text = t("signup.cpf_not_found_in_text")
        else:
            text = t(f"signup.{get_country().postal}_unreadable")
        return Reply(text, state=_STATES[asked], expects=question.expects, understood=False)

    # ---------------------------------------------------------------- a conta

    async def _open_account(self, session: Session) -> Reply:
        data = session.flow_data(self.name)
        try:
            result = await self._register(session)
        except SignupError as exc:
            field = _FIELD_OF_ERROR.get(exc.code)
            if field is None:
                return Reply.ask(exc.message, State.COLLECTING_CPF)
            if exc.code == "cpf_taken":
                data[_TAKEN] = data["cpf"]
            data.pop(field, None)
            if field not in _fields():
                # O ID que o banco deu não valeu: a última resposta de novo é a nova tentativa.
                field = _fields()[-1]
                data.pop(field, None)
            return Reply.ask(exc.message, _STATES[field])

        client = result.client
        greeting = t(
            "signup.created_with_place" if result.address_label else "signup.created",
            name=client.first_name,
            place=result.address_label,
            cpf=format_document(client.cpf),
            birthdate=format_date(date.fromisoformat(client.data_nascimento)),
            score=client.score,
            limit=format_money(client.limite_atual),
            ceiling=format_money(result.max_limit_for_score),
        )
        await self._sign_in(session, client)
        return Reply(greeting)

    async def _register(self, session: Session) -> SignupResult:
        """Grava a conta. Entre a pergunta do CPF e este ponto, outra pessoa pode tê-lo usado."""
        data = session.flow_data(self.name)
        fields = {
            "nome": data["name"],
            "data_nascimento": data["birthdate"],
            # `cep` ou `state`, e `register` tem um parâmetro para cada um.
            get_country().postal: data["cep"],
            "country": session.country,
        }
        try:
            return await self._signup.register(cpf=data.get("cpf"), **fields)
        except SignupError as exc:
            if exc.code != "cpf_taken" or not data.get(_DRAWN):
                raise
            # O número era sugestão nossa, então a colisão também é: sorteia outro. A mensagem
            # final mostra o CPF que valeu.
            return await self._signup.register(cpf=None, **fields)
