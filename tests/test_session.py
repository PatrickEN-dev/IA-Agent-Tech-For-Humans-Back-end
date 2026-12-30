"""A sessão como credencial: quem emite o id, quando ele deixa de valer e o que ela não guarda."""

from datetime import date

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from src.api.conversation_routes import CurrentCustomer, CurrentSession
from src.config import Settings
from src.conversation.session import SessionStore, State, session_store
from src.main import domain_error_handler
from src.utils.exceptions import DomainError
from tests.llm_fakes import Clock


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store(clock: Clock) -> SessionStore:
    return SessionStore(Settings(_env_file=None, max_live_sessions=5), now=clock)


def test_ids_are_issued_by_the_server_and_long(store: SessionStore) -> None:
    ids = {store.create("en").id for _ in range(3)}
    assert len(ids) == 3
    assert all(len(session_id) >= 43 for session_id in ids)  # 256 bits em base64
    assert store.get("a") is None and store.get(None) is None


def test_the_old_id_dies_when_it_rotates(store: SessionStore) -> None:
    session = store.create("en")
    old = session.id
    store.rotate(session)
    assert session.id != old
    assert store.get(old) is None
    assert store.get(session.id) is session


def test_reading_does_not_renew_the_session(store: SessionStore, clock: Clock) -> None:
    session = store.create("en")
    clock.now += 29 * 60
    assert store.get(session.id) is session
    clock.now += 2 * 60
    assert store.get(session.id) is None
    # O idioma sobrevive, para o aviso de expiração.
    assert store.last_locale(session.id) == "en"
    assert store.pop_expired() == [session]
    assert len(store) == 0 and store.last_locale(session.id) == "en"


def test_activity_cannot_stretch_a_sign_in_forever(store: SessionStore, clock: Clock) -> None:
    session = store.create("pt-BR")
    session.identify("12345678909", "Maria Silva", ())
    store.mark_signed_in(session)
    for _ in range(12):
        clock.now += 10 * 60
        store.touch(session)
    assert store.get(session.id) is session
    clock.now += 60
    store.touch(session)
    assert store.get(session.id) is None


def test_memory_is_bounded_and_anonymous_sessions_leave_first(
    store: SessionStore, clock: Clock
) -> None:
    customer = store.create("en")
    customer.identify("12345678909", "Maria Silva", ())
    anonymous = []
    for _ in range(20):
        clock.now += 1
        anonymous.append(store.create("en"))
    assert len(store) == 5
    assert store.get(customer.id) is customer
    assert store.get(anonymous[0].id) is None and store.get(anonymous[-1].id) is anonymous[-1]


def test_a_full_store_does_not_push_out_who_has_just_arrived(
    store: SessionStore, clock: Clock
) -> None:
    """Cheio de clientes identificados, cada visita nova derrubava a anterior antes do login."""
    signed_in = [store.create("en") for _ in range(5)]
    for session in signed_in:
        session.identify("12345678909", "Maria Silva", ())
        store.mark_signed_in(session)
        clock.now += 1
        store.touch(session)
    arriving = store.create("en")
    clock.now += 60
    store.create("en")
    assert store.get(arriving.id) is arriving
    # Quem saiu foram os dois que estavam parados há mais tempo.
    assert [store.get(session.id) is None for session in signed_in] == [True, True, False, False, False]


def test_starting_over_keeps_only_what_belongs_to_the_visitor(store: SessionStore) -> None:
    session = store.create("en", ui_locale="en")
    visitor, lock = session.visitor, session.lock
    session.identify("12345678909", "Maria Silva", ())
    session.flow_data("interview")["renda_mensal"] = 8000
    session.add_message("user", "my limit")
    session.start_over()
    assert (session.cpf, session.user_name, session.data, session.messages) == (None, None, {}, [])
    assert session.state is State.COLLECTING_CPF
    assert (session.locale, session.visitor, session.lock) == ("en", visitor, lock)


@pytest.mark.parametrize(
    "typed",
    ["meu cpf é 282.615.275-06", "28261527506", "11/03/1989", "nasci em 11 de março de 1989",
     "I was born on March 11, 1989", "1989-03-11"],
)  # fmt: skip
def test_what_is_kept_has_no_cpf_or_birth_date(store: SessionStore, typed: str) -> None:
    kept = store.create("en").add_message("user", typed).content
    for secret in ("282", "28261527506", "1989", "11/03", "março", "March"):
        assert secret not in kept


def test_an_answer_hides_the_credential_and_keeps_other_dates(store: SessionStore) -> None:
    session = store.create("en")
    born = date(1989, 3, 11)
    session.identify("28261527506", "Ana Souza", (born.strftime("%d/%m/%Y"),))
    kept = session.add_message(
        "assistant", "CPF: 282.615.275-06, born 11/03/1989. Next interview: 29/01/2027, R$ 5,000.00"
    ).content
    assert "282" not in kept and "1989" not in kept
    assert "29/01/2027" in kept and "R$ 5,000.00" in kept


@pytest.mark.parametrize(
    ("start", "ui", "text", "expected"),
    [
        # Pedido explícito vence tudo, inclusive o idioma em que foi escrito.
        ("pt-BR", "pt-BR", "fala inglês", "en"),
        ("en", "en", "speak Portuguese please", "pt-BR"),
        # Idioma claro da frase vence a troca na interface.
        ("en", "en", "quero ver meu limite", "pt-BR"),
        ("pt-BR", "pt-BR", "what is my limit?", "en"),
        # Sem sinal na frase, a troca na interface conta.
        ("pt-BR", "en", "ok", "en"),
        ("en", "pt-BR", "10k", "pt-BR"),
        # Homógrafos e siglas não decidem nada.
        ("pt-BR", "pt-BR", "no", "pt-BR"),
        ("en", "en", "CLT", "en"),
        ("en", None, "USD", "en"),
    ],
)
def test_language_priority(store: SessionStore, start, ui, text, expected) -> None:
    session = store.create(start, ui_locale=start)
    assert session.choose_locale(text, ui) == expected
    assert session.locale == expected


def test_only_a_change_of_the_interface_language_counts(store: SessionStore) -> None:
    session = store.create("en", ui_locale="en")
    session.choose_locale("quero ver meu limite", "en")
    # A tela continua em inglês, mas quem escreve em português segue em português.
    assert session.choose_locale("ok", "en") == "pt-BR"
    assert session.choose_locale("ok", "pt-BR") == "pt-BR"
    assert session.choose_locale("ok", "en") == "en"


# ------------------------------------------------------- a dependência das outras rotas

_app = FastAPI(exception_handlers={DomainError: domain_error_handler})


@_app.get("/session")
async def _read_session(session: CurrentSession) -> dict:
    return {"id": session.id}


@_app.api_route("/customer", methods=["GET", "POST"])
async def _read_customer(cpf: CurrentCustomer) -> dict:
    return {"cpf": cpf}


@pytest.fixture
async def api():
    async with AsyncClient(transport=ASGITransport(app=_app), base_url="http://test") as http:
        yield http


async def test_unknown_session_is_404_and_anonymous_is_401(api: AsyncClient) -> None:
    for headers in ({}, {"X-Session-Id": "a"}):
        assert (await api.get("/session", headers=headers)).status_code == 404
        assert (await api.get("/customer", headers=headers)).status_code == 404
    session = session_store.create("en")
    headers = {"X-Session-Id": session.id}
    assert (await api.get("/session", headers=headers)).json() == {"id": session.id}
    assert (await api.get("/customer", headers=headers)).status_code == 401


async def test_customer_comes_from_the_header_or_the_body(api: AsyncClient) -> None:
    session = session_store.create("en")
    session.identify("12345678909", "Maria Silva", ())
    in_header = await api.get("/customer", headers={"X-Session-Id": session.id})
    in_body = await api.post("/customer", json={"session_id": session.id})
    assert in_header.json() == in_body.json() == {"cpf": "12345678909"}
    for body in ("not json", "[1]", '{"session_id": 7}', ""):
        assert (await api.post("/customer", content=body)).status_code == 404
