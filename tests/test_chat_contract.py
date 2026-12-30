"""O que as telas prontas esperam da conversa. Cada teste é uma linha do contrato com o front.

Um campo que falta não quebra a tela, só esconde um recurso sem avisar. Por isso tudo aqui é
conferido pelo HTTP, no JSON que chega ao navegador, e nos dois idiomas.
"""

from datetime import datetime

import pytest

from src.api.services import llm_service, review_service
from src.config import get_settings
from src.conversation.session import session_store
from tests.chat_helpers import Talk, talk_as
from tests.conftest import ChatClient
from tests.llm_fakes import FakeProvider, fake_gateway

LOCALES = ["pt-BR", "en"]
SAY = {
    "pt-BR": {
        "limit": "qual é o meu limite?", "raise": "quero 12 mil de limite", "other": "na verdade 9 mil",
        "review": "quero 20 mil de limite", "denied": "quero 60 mil de limite", "covered": "quero 5 mil de limite",
        "why": "por que foi negado?", "yes": "sim", "status": "como está meu pedido?",
        "withdraw": "cancela meu pedido", "stolen": "roubaram meu cartão", "bye": "tchau",
    },
    "en": {
        "limit": "what is my limit?", "raise": "I want a 12000 limit", "other": "actually 9000",
        "review": "I want a 20000 limit", "denied": "I want a 60000 limit", "covered": "I want a 5000 limit",
        "why": "why was it denied?", "yes": "yes", "status": "how is my request going?",
        "withdraw": "withdraw my request", "stolen": "my card was stolen", "bye": "goodbye",
    },
}  # fmt: skip


@pytest.fixture(params=LOCALES)
def words(request: pytest.FixtureRequest) -> dict[str, str]:
    return SAY[request.param]


async def snapshot(client: ChatClient, session_id: str) -> dict:
    response = await client.get("/unified/session", headers={"X-Session-Id": session_id})
    assert response.status_code == 200, response.text
    return response.json()


async def as_persona(client: ChatClient, locale: str = "pt-BR") -> dict:
    personas = (await client.get("/demo/personas")).json()["personas"]
    chosen = next(each for each in personas if each["goal_code"] == "review")
    body = {"persona_id": chosen["id"], "locale": locale}
    response = await client.post("/unified/demo-login", json=body)
    assert response.status_code == 200
    return response.json()


# ------------------------------------------------------------------ de quem é a conta


@pytest.mark.parametrize("locale", LOCALES)
async def test_account_says_what_the_visitor_may_do(client: ChatClient, locale: str) -> None:
    """Sem `account` a tela não mostra "Seus dados", "Reiniciar minha demo" nem "Conectar sua IA"."""
    anonymous = (await client.post("/unified/init", json={"locale": locale})).json()
    assert anonymous["account"] is None
    demo = await as_persona(client, locale)
    assert demo["account"] == "sandbox"
    talk = await talk_as(client)
    signup = await talk.say(SAY[locale]["limit"])
    assert signup["account"] == "signup"
    for data in (anonymous, demo, signup):
        assert (await snapshot(client, data["session_id"]))["account"] == data["account"]
    assert (await talk.say(SAY[locale]["bye"]))["account"] is None


# ------------------------------------------------------------------ a decisão na conversa


@pytest.mark.parametrize(
    ("ask", "outcome"),
    [("denied", "denied"), ("covered", "already_covered"), ("raise", "approved"),
     ("review", "pending_review")],
)  # fmt: skip
async def test_decision_is_in_the_answer_and_in_the_history(
    client: ChatClient, words, ask: str, outcome: str
) -> None:
    talk = await talk_as(client)
    data = await talk.say(words[ask])
    if data["proposed_action"]:
        assert data["decision"] is None and data["proposed_action"]["expected_outcome"] == outcome
        data = await talk.settle(data["proposed_action"]["id"])
    decision = data["decision"]
    assert decision["outcome"] == outcome and decision["review_limit"] == 22500
    history = (await snapshot(client, talk.session_id))["messages"]
    assert history[-1]["id"] == data["message_id"] and history[-1]["decision"] == decision
    for field in ("requested", "limit_before", "limit_after", "ceiling", "review_limit"):
        assert isinstance(decision[field], int | float), field
    assert datetime.fromisoformat(decision["created_at"]).tzinfo is not None


async def test_the_tip_and_the_language_survive_a_reload(client: ChatClient) -> None:
    """A dica embaixo da resposta sumia depois de um F5, e a tela não sabia em que idioma ela estava."""
    data = await as_persona(client, "en")
    assert data["insight"] is not None
    other = {"session_id": data["session_id"], "message": "qual é o meu limite?", "locale": "pt-BR"}
    answer = (await client.post("/unified/chat", json=other)).json()
    history = {item["id"]: item for item in (await snapshot(client, data["session_id"]))["messages"]}
    first, last = history[data["message_id"]], history[answer["message_id"]]
    assert first["insight"] == data["insight"] and first["locale"] == "en"
    assert last["insight"] == answer["insight"] and last["locale"] == answer["locale"] == "pt-BR"


async def test_open_card_is_repeated_until_it_is_settled(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    card = (await talk.say(words["raise"]))["proposed_action"]
    assert datetime.fromisoformat(card["expires_at"]).tzinfo is not None
    assert (await talk.say(words["limit"]))["proposed_action"] == card
    assert (await snapshot(client, talk.session_id))["proposed_action"] == card

    replaced = (await talk.say(words["other"]))["proposed_action"]
    assert replaced["id"] != card["id"] and replaced["proposed"] == 9000
    assert (await talk.settle(replaced["id"]))["proposed_action"] is None
    assert (await snapshot(client, talk.session_id))["proposed_action"] is None


# ------------------------------------------------------------------ o botão do cartão


async def test_card_button_never_writes_twice(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    card = (await talk.say(words["raise"]))["proposed_action"]
    first = await talk.settle(card["id"])
    assert (await talk.settle(card["id"])) == first
    # A resposta guardada já caiu da memória, como depois de um tempo de espera esgotado.
    session_store.get(talk.session_id).answers.clear()
    assert (await talk.settle(card["id"]))["decision"]["protocol"] == first["decision"]["protocol"]
    assert len(await talk.decisions()) == 1


async def test_declining_after_confirming_says_it_was_done(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    card = (await talk.say(words["raise"]))["proposed_action"]
    await talk.settle(card["id"])
    data = await talk.settle(card["id"], "reject")
    says = "já tinha confirmado" if data["locale"] == "pt-BR" else "had already confirmed"
    assert says in data["message"] and data["decision"] is None
    assert await talk.limit() == 12000


@pytest.mark.parametrize("decision", ["confirm", "reject"])
async def test_unknown_card_is_an_ordinary_answer(client: ChatClient, decision: str) -> None:
    talk = await talk_as(client)
    data = await talk.settle("nao-existe", decision)
    assert data["message"] and data["decision"] is None and data["authenticated"] is True


# ------------------------------------------------------------------ depois da decisão


async def test_why_is_explained_even_with_an_offer_open(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    denied = await talk.say(words["denied"])
    assert denied["pending_offer"] is not None
    data = await talk.say(words["why"])
    assert denied["decision"]["protocol"] in data["message"] and data["state"] == "authenticated"
    assert data["trace"]["llm"]["calls"] == 0 and len(await talk.decisions()) == 1


async def test_status_names_the_amount_and_the_protocol(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    protocol = (await talk.say(words["review"], words["yes"]))["decision"]["protocol"]
    data = await talk.say(words["status"])
    assert protocol in data["message"] and "20" in data["message"]
    assert data["trace"]["llm"]["calls"] == 0


async def test_analyst_answer_is_a_new_message(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    asked = await talk.say(words["review"], words["yes"])
    protocol = asked["decision"]["protocol"]
    headers = {"X-Session-Id": talk.session_id}
    body = {"decision": "approve", "reason": "Renda conferida, cliente antiga"}
    case = await client.post(f"/review/cases/{protocol}", json=body, headers=headers)
    assert case.status_code == 200 and isinstance(case.json()["authority"], int | float)
    after = await snapshot(client, talk.session_id)
    assert after["revision"] > asked["revision"]
    last = after["messages"][-1]
    assert last["id"] != asked["message_id"] and last["role"] == "assistant"
    assert (last["decision"]["protocol"], last["decision"]["outcome"]) == (protocol, "approved")


async def test_withdrawing_closes_the_case_on_the_screen(client: ChatClient, words) -> None:
    """A tela consulta o servidor enquanto o último cartão deste protocolo estiver em análise."""
    talk = await talk_as(client)
    protocol = (await talk.say(words["review"], words["yes"]))["decision"]["protocol"]
    data = await talk.say(words["withdraw"], words["yes"])
    assert data["decision"]["protocol"] == protocol
    assert data["decision"]["outcome"] != "pending_review"
    assert await review_service.list_cases(talk.customer.cpf) == []
    assert await talk.limit() == 8000


async def test_theft_is_a_code_and_not_only_a_text(client: ChatClient, words) -> None:
    session_id = (await client.post("/unified/init")).json()["session_id"]
    body = {"session_id": session_id, "message": words["stolen"]}
    before_login = (await client.post("/unified/chat", json=body)).json()
    signed_in = await (await talk_as(client)).say(words["stolen"])
    for data in (before_login, signed_in):
        assert data["insight"]["code"] == "urgent_security" and data["insight"]["action"] is None
        assert data["insight"]["message"]


# ------------------------------------------------------------------ como foi decidido


async def test_trace_shape(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    for message, by_policy in ((words["limit"], False), (words["raise"], True), (words["yes"], True)):
        data = await talk.say(message)
        trace = data["trace"]
        assert trace["request_id"] and trace["total_ms"] >= 0 and trace["llm"]["calls"] == 0
        assert trace["steps"] and (trace["policy_version"] is not None) is by_policy, message
        assert "ok" not in [step["status"] for step in trace["steps"] if step["kind"] == "guard"]


async def test_guard_is_ok_only_when_the_text_reached_the_customer(
    client: ChatClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    statuses = []
    for opening in ("Que bom te ver por aqui!", "Seu limite agora é de R$ 90.000,00!"):
        talk = await talk_as(client)
        monkeypatch.setattr(llm_service, "gateway", fake_gateway(FakeProvider(opening=opening)))
        data = await talk.say("não, obrigado")
        guard = [step["status"] for step in data["trace"]["steps"] if step["kind"] == "guard"]
        statuses.append(("ok" in guard, data["message"].startswith(opening)))
    assert statuses == [(True, True), (False, False)]


# ------------------------------------------------------------------ erros


@pytest.mark.parametrize(
    ("path", "locale", "code", "status"),
    [
        ("/unified/session", "en", "session_not_found", 404),
        ("/decisions", "pt-BR", "session_not_found", 404),
        ("/decisions/BA-2026-AAAAAA", "en", "decision_not_found", 404),
        ("/decisions/BA-2026-AAAAAA", "pt-BR", "decision_not_found", 404),
    ],
)
async def test_errors_have_a_code_and_a_text(client: ChatClient, path, locale, code, status) -> None:
    talk: Talk = await talk_as(client)
    session_id = "nao-existe" if code == "session_not_found" else talk.session_id
    headers = {"X-Session-Id": session_id, "Accept-Language": locale}
    response = await client.get(path, headers=headers)
    detail = response.json()["detail"]
    assert response.status_code == status and detail["code"] == code
    assert detail["message"] and "error." not in detail["message"]


async def test_what_is_off_is_not_here(client: ChatClient, monkeypatch) -> None:
    talk = await talk_as(client)
    headers = {"X-Session-Id": talk.session_id}
    monkeypatch.setattr(get_settings(), "mcp_enabled", False)
    assert (await client.get("/agent-access", headers=headers)).status_code == 204
    monkeypatch.setattr(get_settings(), "demo_mode", False)
    assert (await client.get("/review/cases", headers=headers)).status_code == 404
