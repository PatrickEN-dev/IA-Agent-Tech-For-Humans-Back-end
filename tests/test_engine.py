"""O que o motor faz igual em todo fluxo: comandos, troca de assunto, fim de conversa e idioma."""

import asyncio

import pytest
from httpx import AsyncClient

from src.api.services import client_repository, engine, llm_service
from src.conversation.flow import Reply
from src.conversation.session import session_store
from src.services.sandbox_service import sandbox_key
from tests.conftest import TEST_CPF, ChatClient, customer_cpf
from tests.credit_helpers import count_decisions
from tests.llm_fakes import FakeProvider, fake_gateway
from tests.test_conversation_ux import authenticate, say, start

LOGIN = (TEST_CPF, "15/05/1990")


async def talk(client: AsyncClient, *messages: str) -> dict:
    session_id = await authenticate(client)
    for message in messages:
        data = await say(client, session_id, message)
    return data


def live(client: ChatClient, session_id: str):
    session = session_store.get(client.current_session(session_id))
    assert session is not None
    return session


# ------------------------------------------------------------------ sair de um fluxo

FLOWS = {
    "credit_increase_flow": ["quero aumentar meu limite"],
    "exchange_from": ["câmbio"],
    "interview_income": ["atualizar perfil"],
    "interview_debts": ["atualizar perfil", "8 mil", "CLT", "3 mil", "nenhum"],
    "interview_confirm": ["atualizar perfil", "8 mil", "CLT", "3 mil", "nenhum", "não"],
}


@pytest.mark.parametrize("state", FLOWS)
@pytest.mark.parametrize("word", ["cancelar", "cancel", "stop", "quit", "never mind", "exit"])
async def test_cancel_works_everywhere_in_both_languages(client, state: str, word: str) -> None:
    session_id = await authenticate(client)
    for message in FLOWS[state]:
        data = await say(client, session_id, message)
    assert data["state"] == state
    data = await say(client, session_id, word)
    assert data["state"] == "authenticated"
    assert await count_decisions(customer_cpf(client, session_id)) == 0


@pytest.mark.parametrize("state", FLOWS)
@pytest.mark.parametrize("word", ["tchau", "bye", "see you later", "I'm done"])
async def test_goodbye_works_everywhere_in_both_languages(client, state: str, word: str) -> None:
    data = await talk(client, *FLOWS[state], word)
    assert data["state"] == "goodbye" and data["authenticated"] is False


@pytest.mark.parametrize("word", ["não", "no", "nope", "não quero"])
async def test_no_to_an_open_question_leaves_the_flow(client, word: str) -> None:
    for opening in ("câmbio", "quero aumentar meu limite"):
        assert (await talk(client, opening, word))["state"] == "authenticated"


@pytest.mark.parametrize(
    ("asked", "answer", "next_state"),
    [
        (["atualizar perfil"], "8 mil, moro no centro", "interview_employment"),
        (["atualizar perfil"], "minha esposa falou que é 8 mil", "interview_employment"),
        (["atualizar perfil", "8 mil"], "sou CLT, vou sair em julho", "interview_expenses"),
    ],
)
async def test_command_words_inside_an_answer_are_not_commands(client, asked, answer, next_state) -> None:
    assert (await talk(client, *asked, answer))["state"] == next_state


@pytest.mark.parametrize("word", ["repete", "say that again"])
async def test_repeat_asks_the_same_question(client, word: str) -> None:
    data = await talk(client, "câmbio", word)
    assert (data["state"], data["expects"]) == ("exchange_from", "currency")


# ------------------------------------------------------------------ trocar de assunto


@pytest.mark.parametrize(
    ("answers", "aside", "accept"),
    [
        (["atualizar perfil", "8 mil"], "cotação do dólar", "sim"),
        (["update my profile", "8k"], "what is the dollar rate?", "yes"),
    ],
)
async def test_an_aside_keeps_what_was_already_answered(client, answers, aside, accept) -> None:
    session_id = await authenticate(client)
    for message in answers:
        await say(client, session_id, message)
    data = await say(client, session_id, aside)
    assert data["message"].startswith("1 USD = ")
    assert data["state"] == "authenticated" and data["pending_offer"] == {"intent": "interview"}

    data = await say(client, session_id, accept)
    assert data["state"] == "interview_employment"
    assert live(client, session_id).data["interview"]["renda_mensal"] == 8000


async def test_refusing_to_resume_forgets_the_answers(client) -> None:
    session_id = await authenticate(client)
    for message in ("atualizar perfil", "8 mil", "cotação do dólar", "não"):
        await say(client, session_id, message)
    assert live(client, session_id).data == {}
    data = await say(client, session_id, "atualizar perfil")
    assert data["state"] == "interview_income"


async def test_a_finished_flow_leaves_no_data_behind(client) -> None:
    session_id = await authenticate(client)
    for message in ("câmbio", "500 reais", "euro"):
        await say(client, session_id, message)
    assert live(client, session_id).data == {}


# ------------------------------------------------------------------ fim de conversa


@pytest.mark.parametrize(
    "message",
    [
        "quero sair do vermelho",
        "minha esposa falou que o banco dá desconto",
        "quero encerrar minha conta",
        "já terminei de pagar, posso finalizar a compra no cartão?",
        "I want to get out of debt",
        "my wife said you give discounts",
        "I want to close my account",
        "I finished paying, can I end the installment plan?",
    ],
)
async def test_ordinary_sentences_do_not_end_the_session(client, message: str) -> None:
    session_id = await authenticate(client)
    data = await say(client, session_id, message)
    assert data["state"] != "goodbye" and data["authenticated"] is True
    assert (await say(client, session_id, "meu limite"))["authenticated"] is True


@pytest.mark.parametrize("message", ["não", "não, obrigado", "nada", "por enquanto não", "no", "no thanks", "not right now"])
async def test_no_to_anything_else_closes_warmly_and_does_not_loop(client, message: str) -> None:
    session_id = await authenticate(client)
    await say(client, session_id, "meu limite")
    refused = await say(client, session_id, "não")
    assert "Posso ajudar com mais alguma coisa?" in refused["message"]
    for _ in range(2):
        data = await say(client, session_id, message)
        # Não oferece o menu nem pergunta de novo.
        assert "?" not in data["message"] and "Maria" in data["message"]
        assert data["state"] == "authenticated"


@pytest.mark.parametrize(
    ("message", "says"),
    [("obrigado", "Por nada, Maria!"), ("valeu", "Por nada, Maria!"),
     ("thanks", "You're welcome, Maria!"), ("thank you so much", "You're welcome, Maria!")],
)  # fmt: skip
async def test_thanks_is_welcomed(client, message: str, says: str) -> None:
    data = await talk(client, "meu limite", "não", message)
    assert data["message"].startswith(says) and "?" not in data["message"]


@pytest.mark.parametrize("message", ["era isso, obrigado", "that's all, thanks"])
async def test_a_real_farewell_ends_the_session(client, message: str) -> None:
    assert (await talk(client, message))["state"] == "goodbye"


async def test_a_guess_of_the_model_does_not_end_the_session(client, monkeypatch) -> None:
    """Sair apaga a demonstração. "Quero sair do vermelho" não pode custar isso."""
    monkeypatch.setattr(llm_service, "gateway", fake_gateway(FakeProvider(intent="goodbye")))
    data = await talk(client, "quero sair do vermelho")
    assert data["state"] == "authenticated" and data["trace"]["decided_by"] == "model"


# ------------------------------------------------------------------ idioma


@pytest.mark.parametrize(
    ("ask", "locale", "question"),
    [("fala inglês", "en", "What are your total monthly expenses?"),
     ("speak English please", "en", "What are your total monthly expenses?")],
)  # fmt: skip
async def test_changing_language_midway_keeps_the_answers(client, ask, locale, question) -> None:
    session_id = await authenticate(client)
    for message in ("atualizar perfil", "8 mil", "CLT"):
        await say(client, session_id, message)
    data = await say(client, session_id, ask)
    assert data["locale"] == locale and question in data["message"]
    assert data["state"] == "interview_expenses"
    assert live(client, session_id).data["interview"]["renda_mensal"] == 8000


async def test_language_survives_goodbye_and_expiry(client) -> None:
    session_id = await authenticate(client)
    await say(client, session_id, "what is my limit?")
    assert (await say(client, session_id, "bye"))["locale"] == "en"
    # "10k" não diz o idioma de ninguém.
    assert (await say(client, session_id, "10k"))["locale"] == "en"

    session = live(client, session_id)
    session.last_activity -= 10_000
    data = await say(client, session_id, "10k")
    assert data["locale"] == "en" and "previous session expired" in data["message"]


async def test_interface_language_opens_the_conversation(client) -> None:
    for locale, says in (("en", "Welcome to Banco Ágil"), ("pt-BR", "Bem-vindo ao Banco Ágil")):
        data = (await client.post("/unified/init", json={"locale": locale})).json()
        assert data["locale"] == locale and says in data["message"]


# ------------------------------------------------------------------ credencial da sessão


async def test_an_invented_id_is_never_adopted(raw_client: AsyncClient) -> None:
    for invented in ("a", "00000000-0000-4000-8000-000000000000"):
        data = await say(raw_client, invented, "oi")
        assert data["session_id"] != invented and "expirou" in data["message"]
        headers = {"X-Session-Id": invented}
        assert (await raw_client.get("/unified/session", headers=headers)).status_code == 404


async def test_the_id_from_before_the_login_opens_nothing(raw_client: AsyncClient) -> None:
    before = await start(raw_client)
    await say(raw_client, before, LOGIN[0])
    signed_in = await say(raw_client, before, LOGIN[1])
    assert signed_in["authenticated"] and signed_in["session_id"] != before
    assert signed_in["token"]

    stolen = await say(raw_client, before, "meu limite")
    assert stolen["authenticated"] is False and "R$" not in stolen["message"]
    later = await say(raw_client, signed_in["session_id"], "meu limite")
    assert "R$ 5.000,00" in later["message"] and later["token"] is None


async def test_a_message_waiting_during_the_login_does_not_get_the_session(raw_client) -> None:
    """Quem plantou o id podia deixar um envio na fila e receber a sessão identificada."""
    before = await start(raw_client)
    await say(raw_client, before, LOGIN[0])
    mine, theirs = await asyncio.gather(
        say(raw_client, before, LOGIN[1]), say(raw_client, before, "meu limite")
    )
    assert mine["authenticated"] is True
    assert theirs["authenticated"] is False and theirs["session_id"] != mine["session_id"]


async def test_snapshot_never_shows_the_credential(raw_client: AsyncClient) -> None:
    before = await start(raw_client)
    await say(raw_client, before, "meu cpf é 123.456.789-09")
    data = await say(raw_client, before, "nasci em 15 de maio de 1990")
    headers = {"X-Session-Id": data["session_id"]}
    response = await raw_client.get("/unified/session", headers=headers)
    for secret in ("123.456", "12345678909", "1990", "15 de maio", '"token"'):
        assert secret not in response.text
    snapshot = response.json()
    assert snapshot["authenticated"] is True and snapshot["revision"] == data["revision"]
    assert snapshot["messages"][-1]["id"] == data["message_id"]


async def test_goodbye_signs_out_and_deletes_the_private_copy(client: ChatClient) -> None:
    session_id = await authenticate(client)
    cpf = customer_cpf(client, session_id)
    assert cpf != TEST_CPF and await client_repository.get_by_cpf(cpf)
    data = await say(client, session_id, "tchau")
    assert data["authenticated"] is False and "Maria" in data["message"]
    assert await client_repository.get_by_cpf(cpf) is None
    assert len(live(client, session_id).messages) == 1


async def test_ending_from_the_button_kills_the_session(client: ChatClient) -> None:
    session_id = await authenticate(client)
    cpf = customer_cpf(client, session_id)
    headers = {"X-Session-Id": client.current_session(session_id)}
    assert (await client.delete("/unified/session", headers=headers)).status_code == 204
    assert (await client.get("/unified/session", headers=headers)).status_code == 404
    assert await client_repository.get_by_cpf(cpf) is None


async def test_an_old_sign_in_stops_working(client: ChatClient) -> None:
    """O chat aprovava aumento com o token vencido. Agora existe um prazo só, o da sessão."""
    session_id = await authenticate(client)
    session = live(client, session_id)
    session.signed_in_at -= 3 * 60 * 60
    data = await say(client, session_id, "quero aumentar para 9000")
    assert data["authenticated"] is False and "expirou" in data["message"]


async def test_expired_sessions_and_their_copies_are_swept(client: ChatClient) -> None:
    session_id = await authenticate(client)
    cpf = customer_cpf(client, session_id)
    session = live(client, session_id)
    session.last_activity -= 10_000
    engine._swept_at -= 1000
    await client.post("/unified/init")
    assert session_store.get(session.id) is None
    assert await client_repository.get_by_cpf(cpf) is None


async def test_a_copy_removed_underneath_ends_politely(client: ChatClient) -> None:
    session_id = await authenticate(client)
    await client_repository.delete_visitor(customer_cpf(client, session_id))
    data = await say(client, session_id, "meu limite")
    assert (data["state"], data["authenticated"]) == ("collecting_cpf", False)
    assert "Não encontrei esta conta" in data["message"]


# ------------------------------------------------------------------ reenvio e concorrência


async def send(client: AsyncClient, session_id: str, message: str, key: str) -> dict:
    payload = {"session_id": session_id, "message": message, "client_message_id": key}
    response = await client.post("/unified/chat", json=payload)
    assert response.status_code == 200
    return response.json()


async def test_a_resend_gets_the_same_answer(client: ChatClient) -> None:
    session_id = await authenticate(client)
    await say(client, session_id, "quero aumentar para 12 mil")
    first = await send(client, session_id, "sim", "chave-0001")
    again = await send(client, session_id, "sim", "chave-0001")
    assert again == first and first["decision"]["outcome"] == "approved"
    assert await count_decisions(customer_cpf(client, session_id)) == 1
    # O id da mensagem do cliente no snapshot é o que ele mandou.
    assert live(client, session_id).messages[-2].id == "chave-0001"


async def test_a_resend_of_the_login_gets_the_new_session(raw_client: AsyncClient) -> None:
    """A resposta do login se perde na rede e o reenvio chega com o id antigo."""
    before = await start(raw_client)
    await say(raw_client, before, LOGIN[0])
    first, waiting = await asyncio.gather(
        send(raw_client, before, LOGIN[1], "chave-0002"),
        send(raw_client, before, LOGIN[1], "chave-0002"),
    )
    later = await send(raw_client, before, LOGIN[1], "chave-0002")
    assert first == waiting == later and first["authenticated"] is True
    # Sem a chave, o id antigo não recebe nada.
    assert (await say(raw_client, before, LOGIN[1]))["authenticated"] is False


async def test_three_yes_at_once_save_one_interview(client: ChatClient) -> None:
    session_id = await authenticate(client)
    for message in FLOWS["interview_confirm"]:
        await say(client, session_id, message)
    await asyncio.gather(*(say(client, session_id, "sim") for _ in range(3)))
    events = await client_repository.list_score_events(customer_cpf(client, session_id))
    assert len(events) == 1


# ------------------------------------------------------------------ demonstração


async def persona(client: AsyncClient, session_id: str | None, index: int = 0) -> dict:
    personas = (await client.get("/demo/personas")).json()["personas"]
    payload = {"session_id": session_id, "persona_id": personas[index]["id"]}
    response = await client.post("/unified/demo-login", json=payload)
    assert response.status_code == 200
    return response.json()


async def test_nothing_crosses_from_one_customer_to_the_next(client: ChatClient) -> None:
    session_id = await authenticate(client)
    first_copy = customer_cpf(client, session_id)
    await say(client, session_id, "quero aumentar meu limite para 100 mil")
    data = await persona(client, session_id)
    assert data["pending_offer"] is None and data["proposed_action"] is None
    messages = live(client, session_id).messages
    assert len(messages) == 1 and "100.000" not in messages[0].content
    assert await client_repository.get_by_cpf(first_copy) is None
    # O "sim" não aceita a entrevista que foi oferecida ao cliente anterior.
    assert (await say(client, session_id, "sim"))["state"] == "authenticated"


async def test_request_made_before_choosing_a_persona_is_served(client: ChatClient) -> None:
    session_id = await start(client)
    await say(client, session_id, "quero ver meu limite")
    data = await persona(client, session_id)
    assert "Teto do score" in data["message"] and data["trace"]["decided_by"] == "persona"


async def test_two_visitors_do_not_share_a_persona(client: ChatClient) -> None:
    first, second = await authenticate(client), await authenticate(client)
    await say(client, first, "quero aumentar para 12 mil")
    assert "R$ 5.000,00" in (await say(client, second, "meu limite"))["message"]
    template = await client_repository.get_by_cpf(TEST_CPF)
    assert template.limite_atual == 5000


async def test_reset_brings_the_demo_back_to_the_start(client: ChatClient) -> None:
    session_id = await authenticate(client)
    await say(client, session_id, "quero aumentar para 12 mil")
    current = client.current_session(session_id)
    response = await client.post("/unified/demo-reset", json={"session_id": current, "locale": "en"})
    data = response.json()
    assert data["session_id"] == current and data["locale"] == "en" and data["authenticated"]
    assert "limit R$ 5,000.00" in data["message"]
    assert await count_decisions(customer_cpf(client, session_id)) == 0


async def test_reset_without_a_demo_is_refused(client: ChatClient) -> None:
    for session_id in ("nao-existe", await start(client)):
        response = await client.post("/unified/demo-reset", json={"session_id": session_id})
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "sandbox_not_found"


async def test_the_copy_is_bound_to_the_new_id(client: ChatClient) -> None:
    from src.db.repositories import SandboxRepository

    session_id = await authenticate(client)
    current = client.current_session(session_id)
    copy = await SandboxRepository().get(sandbox_key(current))
    assert copy is not None and copy.cpf == customer_cpf(client, session_id)


# ------------------------------------------------------------------ sinais e trace


async def test_answer_and_snapshot_send_the_same_signals(client: ChatClient) -> None:
    session_id = await authenticate(client)
    data = await say(client, session_id, "meu limite")
    headers = {"X-Session-Id": client.current_session(session_id)}
    snapshot = (await client.get("/unified/session", headers=headers)).json()
    for signal in ("session_id", "revision", "state", "authenticated", "locale", "user_name",
                   "current_agent", "available_actions", "expects", "pending_offer",
                   "proposed_action"):  # fmt: skip
        assert snapshot[signal] == data[signal], signal
    assert data["pending_offer"] == {"intent": "request_increase"}


async def test_trace_says_what_decided_and_why_the_model_was_not_used(client: ChatClient) -> None:
    data = await talk(client, "what is my limit?")
    trace = data["trace"]
    assert (trace["decided_by"], trace["locale"], trace["llm"]["calls"]) == ("rule", "en", 0)
    steps = {step["kind"]: step for step in trace["steps"]}
    assert steps["intent"]["detail"].startswith("see the limit")
    assert steps["llm"]["status"] == steps["guard"]["status"] == "skipped"


async def test_trace_is_private_outside_the_demo(client: ChatClient, test_settings, monkeypatch) -> None:
    session_id = await authenticate(client)
    monkeypatch.setattr(test_settings, "trace_public", False)
    assert (await say(client, session_id, "meu limite"))["trace"] is None


async def test_a_pushed_message_reaches_the_snapshot(client: ChatClient) -> None:
    session_id = await authenticate(client)
    session = live(client, session_id)
    before = session.revision
    pushed = await engine.push(session, Reply("Uma pessoa respondeu ao seu pedido."))
    assert pushed.revision == before + 1
    assert session.messages[-1].id == pushed.message_id
