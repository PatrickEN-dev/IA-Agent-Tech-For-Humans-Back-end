"""Por que foi assim, o que mudaria, em que pé está e quem pode rever: tudo do registro gravado."""

import pytest
from httpx import AsyncClient

from src.api.services import llm_service
from src.services.review_service import ReviewService
from tests.chat_helpers import talk_as
from tests.llm_fakes import FakeProvider, fake_gateway

reviews = ReviewService()

ASK = {"pt": "quero 2 mil de limite", "en": "I want a 2000 limit"}
YES = {"pt": "sim", "en": "yes"}


async def denied_maria(client: AsyncClient, language: str = "pt"):
    """315 de score e limite 500: 2.000 é recusado, e um analista pode aprovar até 3.000."""
    talk = await talk_as(client, score=315, limit="500")
    denied = await talk.say(ASK[language])
    assert denied["decision"]["outcome"] == "denied"
    return talk, denied["decision"]["protocol"]


# ------------------------------------------------------------------------ explicar


@pytest.mark.parametrize(
    ("question", "reason", "change"),
    [
        ("por que foi negado?", "passa do teto de R$ 1.000,00", "até R$ 1.000,00 seria aprovado"),
        (
            "pode me dizer por que?",
            "passa do teto de R$ 1.000,00",
            "até R$ 1.000,00 seria aprovado",
        ),
        ("por quê?", "passa do teto de R$ 1.000,00", "até R$ 1.000,00 seria aprovado"),
        ("why was I denied?", "above R$ 1,000.00", "up to R$ 1,000.00 would be approved"),
        ("why?", "above R$ 1,000.00", "up to R$ 1,000.00 would be approved"),
    ],
)
async def test_why_it_was_denied(client: AsyncClient, question, reason, change) -> None:
    talk, protocol = await denied_maria(client, "en" if question.startswith("why") else "pt")
    data = await talk.say(question)
    assert reason in data["message"] and change in data["message"] and protocol in data["message"]
    # Explicar não é decidir de novo.
    assert data["decision"] is None and len(await talk.decisions()) == 1


@pytest.mark.parametrize(
    ("question", "points"),
    [
        ("o que mudaria isso?", "527 pontos"),
        ("o que eu preciso fazer para ser aprovado?", "527 pontos"),
        ("what would change it?", "527 points"),
        ("what do I need to get approved?", "527 points"),
    ],
)
async def test_what_would_change_it(client: AsyncClient, question, points) -> None:
    talk, _ = await denied_maria(client, "en" if question.startswith("what") else "pt")
    data = await talk.say(question)
    assert points in data["message"], data["message"]
    assert "maior que o" not in data["message"]


async def test_the_explanation_survives_the_session_and_the_language(client: AsyncClient) -> None:
    """A mesma decisão, lida em outra sessão e em inglês, com os mesmos motivos."""
    talk, protocol = await denied_maria(client)
    talk.session_id = None
    await talk.sign_in()
    data = await talk.say("why was my request denied?")
    assert protocol in data["message"] and "score of 315" in data["message"]
    assert protocol in (await talk.say(protocol.lower()))["message"]


async def test_only_the_last_denial_answers_for_a_denial(client: AsyncClient) -> None:
    talk, protocol = await denied_maria(client)
    await talk.say("quero mil de limite", "sim")
    assert await talk.limit() == 1000
    assert protocol in (await talk.say("por que foi negado?"))["message"]
    changed = (await talk.say("quem aumentou meu limite?"))["message"]
    assert protocol not in changed and "R$ 1.000,00" in changed


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("por que meu limite não é 12 mil?", "nenhuma decisão registrada"),
        ("why is my limit not 900 anymore?", "no decision on record"),
        ("I never asked to increase my limit to 900, who did that?", "no decision on record"),
    ],
)
async def test_without_a_decision_nothing_is_invented(
    client: AsyncClient, question, expected
) -> None:
    talk = await talk_as(client)
    data = await talk.say(question)
    assert expected in data["message"] and data["proposed_action"] is None
    assert await talk.limit() == 8000


@pytest.mark.parametrize("question", ["por que BA-2026-ZZZZZZ foi negado?", "BA-2026-ZZZZZZ"])
async def test_a_protocol_of_nobody_opens_nothing(client: AsyncClient, question: str) -> None:
    talk, _ = await denied_maria(client)
    assert "Não encontrei nenhuma decisão" in (await talk.say(question))["message"]


async def test_the_protocol_of_someone_else_opens_nothing(client: AsyncClient) -> None:
    _, theirs = await denied_maria(client)
    mine = await talk_as(client)
    assert "Não encontrei nenhuma decisão" in (await mine.say(theirs))["message"]


@pytest.mark.parametrize("question", ["por que meu score caiu?", "why did my score drop?"])
async def test_a_score_drop_is_explained_by_what_was_lost(client: AsyncClient, question) -> None:
    """Uma queda era explicada por fatores que "contribuíram"."""
    talk = await talk_as(client, score=580, limit="3000")
    english = question.startswith("why")
    await talk.say(*(("update my profile", "3000", "unemployed", "2900", "3", "yes", "yes")
                     if english else ("atualizar perfil", "3000", "desempregado", "2900", "3", "sim", "sim")))  # fmt: skip
    message = (await talk.say(question))["message"]
    assert ("97% of your income" if english else "97% da sua renda") in message
    assert "580" in message and "348" in message


# ---------------------------------------------------------------------- acompanhar


@pytest.mark.parametrize(
    ("language", "question", "expected"),
    [
        ("pt", "qual o status do meu pedido?", "está em análise desde"),
        ("pt", "e aí, meu pedido foi aprovado?", "está em análise desde"),
        ("pt", "qual o status do meu pedido de aumento?", "está em análise desde"),
        ("pt", "meu pedido ja foi analisado?", "está em análise desde"),
        ("pt", "o time de credito respondeu?", "está em análise"),
        ("en", "what is the status of my request?", "under review since"),
        ("en", "was my request approved?", "under review since"),
    ],
)
async def test_status_of_a_request_in_the_queue(
    client: AsyncClient, language, question, expected
) -> None:
    """A pergunta abria outro pedido de aumento, ou caía na saudação."""
    talk = await talk_as(client)
    ask = "quero 20 mil de limite" if language == "pt" else "I want a 20000 limit"
    protocol = (await talk.say(ask, YES[language]))["decision"]["protocol"]
    data = await talk.say(question)
    assert expected in data["message"] and protocol in data["message"]
    # Nenhuma promessa de prazo que ninguém cumpre.
    assert "dias" not in data["message"] and "days" not in data["message"]
    assert len(await talk.decisions()) == 1


@pytest.mark.parametrize(
    ("language", "ask", "question", "reason"),
    [
        ("pt", "quero 20 mil de limite", "qual o status do meu pedido?", "Renda confirmada"),
        ("en", "I want a 20000 limit", "what is the status of my request?", "Income confirmed"),
    ],
)
async def test_status_after_a_person_answered(
    client: AsyncClient, language, ask, question, reason
) -> None:
    talk = await talk_as(client)
    protocol = (await talk.say(ask, YES[language]))["decision"]["protocol"]
    await reviews.approve(talk.customer.cpf, protocol, reason)
    data = await talk.say(question)
    assert reason in data["message"] and protocol in data["message"]
    assert await talk.limit() == 20000


@pytest.mark.parametrize(
    ("language", "ask", "cancel", "done"),
    [
        ("pt", "quero 20 mil de limite", "cancela meu pedido", "cancelei o pedido"),
        ("en", "I want a 20000 limit", "withdraw my request", "I cancelled the request"),
    ],
)
async def test_withdrawing_asks_first(client: AsyncClient, language, ask, cancel, done) -> None:
    talk = await talk_as(client)
    await talk.say(ask, YES[language])
    asked = await talk.say(cancel)
    assert asked["pending_offer"] == {"intent": "withdraw_request"}
    assert len(await reviews.list_cases(talk.customer.cpf)) == 1
    assert done in (await talk.say(YES[language]))["message"]
    assert await reviews.list_cases(talk.customer.cpf) == []
    # E o registro conta que foi o cliente, sem chamar de recusa.
    status = (await talk.say(cancel, "qual o status do meu pedido?"))["message"]
    assert "Você cancelou este pedido" in status and "recusado" not in status


@pytest.mark.parametrize("vague", ["ok", "beleza"])
async def test_ok_does_not_withdraw(client: AsyncClient, vague) -> None:
    """ "Ok" também quer dizer "li", e tirava da fila um pedido que a pessoa queria manter."""
    talk = await talk_as(client)
    await talk.say("quero 20 mil de limite", "sim", "cancela meu pedido")
    data = await talk.say(vague)
    assert len(await reviews.list_cases(talk.customer.cpf)) == 1
    assert data["pending_offer"] == {"intent": "withdraw_request"}
    await talk.say("pode cancelar")
    assert await reviews.list_cases(talk.customer.cpf) == []


async def test_a_guess_of_the_model_does_not_withdraw(client: AsyncClient, monkeypatch) -> None:
    """O modelo pode ler um "sim" onde não há. Encerrar um pedido exige a palavra do cliente."""
    talk = await talk_as(client)
    await talk.say("quero 20 mil de limite", "sim", "cancela meu pedido")
    guess = FakeProvider(intent="confirm")
    monkeypatch.setattr(llm_service, "gateway", fake_gateway(guess))
    await talk.say("tanto faz, vocês que sabem")
    assert guess.prompts, "o modelo precisa ter sido consultado para o teste valer"
    assert len(await reviews.list_cases(talk.customer.cpf)) == 1


@pytest.mark.parametrize(
    ("question", "expected"),
    [("qual o status do meu pedido?", "ainda não fez nenhum pedido"),
     ("cancela meu pedido", "nenhum pedido em aberto"),
     ("what is the status of my request?", "haven't requested an increase yet"),
     ("withdraw my request", "no open request")],
)  # fmt: skip
async def test_status_without_any_request(client: AsyncClient, question, expected) -> None:
    talk = await talk_as(client)
    data = await talk.say(question)
    assert expected in data["message"] and data["state"] == "authenticated"


# --------------------------------------------------------------------------- rever


@pytest.mark.parametrize("language", ["pt", "en"])
async def test_yes_after_the_explanation_opens_a_human_review(
    client: AsyncClient, language
) -> None:
    talk, protocol = await denied_maria(client, language)
    why = await talk.say("por que foi negado?" if language == "pt" else "why was it denied?")
    assert why["pending_offer"] == {"intent": "request_review"}
    opened = await talk.say(YES[language])
    assert opened["decision"]["outcome"] == "pending_review" and protocol in opened["message"]
    assert await talk.limit() == 500

    [case] = await reviews.list_cases(talk.customer.cpf)
    assert case.decision.protocol == protocol
    await reviews.approve(talk.customer.cpf, protocol, "Conferi a renda")
    assert await talk.limit() == 2000


@pytest.mark.parametrize(
    ("language", "request_text"),
    [
        ("pt", "quero que uma pessoa revise, minha renda subiu"),
        ("pt", "quero pedir revisão humana"),
        ("pt", "quero contestar a decisão"),
        ("en", "ask for a human review"),
        ("en", "I want a human to review it"),
        ("en", "I want to appeal the decision"),
    ],
)
async def test_a_review_asked_in_the_customers_words(
    client: AsyncClient, language, request_text
) -> None:
    talk, protocol = await denied_maria(client, language)
    data = await talk.say(request_text)
    assert data["decision"]["outcome"] == "pending_review", data["message"]
    [case] = await reviews.list_cases(talk.customer.cpf)
    # Quem analisa lê o motivo como o cliente escreveu.
    assert case.decision.protocol == protocol and case.decision.customer_reason == request_text


@pytest.mark.parametrize(
    ("language", "question"),
    [("pt", "uma pessoa pode rever isso?"), ("en", "can a person review it?")],
)
async def test_asking_whether_a_person_can_review_is_not_asking_for_it(
    client: AsyncClient, language, question
) -> None:
    talk, protocol = await denied_maria(client, language)
    data = await talk.say(question)
    assert data["pending_offer"] == {"intent": "request_review"} and protocol in data["message"]
    assert await reviews.list_cases(talk.customer.cpf) == []
    await talk.say(YES[language])
    assert len(await reviews.list_cases(talk.customer.cpf)) == 1


@pytest.mark.parametrize("text", ["não quero revisão humana", "I don't want a human review"])
async def test_refusing_a_review_does_not_open_one(client: AsyncClient, text: str) -> None:
    talk, _ = await denied_maria(client)
    await talk.say(text)
    assert await reviews.list_cases(talk.customer.cpf) == []


async def test_a_hopeless_review_is_not_suggested_but_is_never_refused(client: AsyncClient) -> None:
    """50.000 passa da alçada do analista: sugerir a espera seria prometer outro "não"."""
    talk = await talk_as(client, score=315, limit="500")
    assert "revisão humana" not in (await talk.say("quero 50 mil de limite"))["message"]
    assert (await talk.say("por que foi negado?"))["pending_offer"] == {
        "intent": "request_increase"
    }
    assert (await talk.say("quero pedir revisão humana"))["decision"]["outcome"] == "pending_review"


@pytest.mark.parametrize(
    ("text", "expected"),
    [("quero pedir revisão humana", "nenhum pedido recusado"),
     ("I want a human review", "no denied request")],
)  # fmt: skip
async def test_nothing_to_review_offers_a_person(client: AsyncClient, text, expected) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert expected in data["message"] and data["pending_offer"] == {"intent": "human_handoff"}
    assert await talk.decisions() == []


@pytest.mark.parametrize(
    ("ask", "disagree"),
    [("quero 20 mil de limite", "não concordo"), ("quero 20 mil de limite", "discordo, é injusto"),
     ("I want a 20000 limit", "I disagree")],
)  # fmt: skip
async def test_disagreeing_offers_the_review_and_does_not_open_it(
    client: AsyncClient, ask, disagree
) -> None:
    """A recusa diz "se você discorda", e a palavra não era entendida."""
    talk = await talk_as(client, score=650, limit="1000")
    data = await talk.say(ask, disagree)
    assert data["pending_offer"] == {"intent": "request_review"}
    assert await reviews.list_cases(talk.customer.cpf) == []


@pytest.mark.parametrize("ask", ["quero que outra pessoa veja", "não concordo"])
async def test_after_a_person_said_no_there_is_no_second_review(client: AsyncClient, ask) -> None:
    talk = await talk_as(client)
    protocol = (await talk.say("quero 20 mil de limite", "sim"))["decision"]["protocol"]
    await reviews.reject(talk.customer.cpf, protocol, "Valor alto para o histórico")
    data = await talk.say(ask)
    assert "já analisou" in data["message"] and protocol in data["message"]
    assert data["pending_offer"] == {"intent": "request_increase"}


async def test_giving_up_after_all_is_about_the_request(client: AsyncClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("quero 20 mil de limite", "sim", "cancela meu pedido", "não")
    data = await talk.say("desisti, cancela")
    assert data["pending_offer"] == {"intent": "withdraw_request"}


async def test_who_lowered_my_limit(client: AsyncClient) -> None:
    talk = await talk_as(client)
    await talk.say("reduz meu limite para 5 mil", "sim", "quero 6 mil de limite", "não")
    text = (await talk.say("abaixaram meu limite, por quê?"))["message"]
    assert "passou de R$ 8.000,00 para R$ 5.000,00" in text


@pytest.mark.parametrize("words", ["cancela", "desisti", "cancela essa porcaria", "cancela isso"])
async def test_cancel_right_after_the_request_is_about_it(client: AsyncClient, words) -> None:
    """ "Tudo bem!" fazia a pessoa achar que tinha cancelado, e o pedido seguia na fila."""
    talk = await talk_as(client)
    data = await talk.say("quero 20 mil de limite", "sim", words)
    assert data["pending_offer"] == {"intent": "withdraw_request"}
    assert len(await reviews.list_cases(talk.customer.cpf)) == 1


async def test_cancel_right_after_an_approval_offers_the_old_limit(client: AsyncClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("quero 12 mil de limite", "sim", "cancela isso")
    assert data["pending_offer"] == {"intent": "decrease_limit"} and "8.000,00" in data["message"]
    assert await talk.limit() == 12000
    await talk.say("sim", "sim")
    assert await talk.limit() == 8000


async def test_the_limit_told_with_a_waiting_request_is_the_one_of_today(client: AsyncClient) -> None:
    """Com 12 mil já valendo, a resposta dizia "seu limite segue em R$ 8.000,00"."""
    talk = await talk_as(client)
    await talk.say("quero 20 mil de limite", "sim", "quero 12 mil de limite", "sim")
    waiting = await talk.say("como está meu pedido?")
    assert "segue em R$ 12.000,00" in waiting["message"]
    done = await talk.say("cancela meu pedido de 20 mil", "sim")
    assert "segue em R$ 12.000,00" in done["message"] and await talk.limit() == 12000


async def test_cancel_this_is_about_the_last_thing_done(client: AsyncClient) -> None:
    """Oferecia cancelar o pedido antigo da fila a quem queria desfazer o aumento de agora."""
    talk = await talk_as(client)
    data = await talk.say("quero 20 mil de limite", "sim", "quero 12 mil de limite", "sim", "cancela isso")
    assert data["pending_offer"] == {"intent": "decrease_limit"}
    assert "nenhum pedido em aberto" not in data["message"]
    await talk.say("sim", "sim")
    assert await talk.limit() == 8000
