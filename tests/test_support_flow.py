"""Urgência antes de tudo, um caso de verdade para quem pede uma pessoa, e honestidade no resto."""

import pytest
from httpx import AsyncClient

from src.api.services import sandbox_service, support_service
from tests.chat_helpers import BIRTHDATE, Talk, talk_as
from tests.conftest import TEST_CPF, ChatClient, customer_cpf
from tests.credit_helpers import make_client
from tests.test_conversation_ux import authenticate, say

URGENT = {
    "pt": ["roubaram meu cartão", "tem uma compra que eu não fiz na minha fatura",
           "fizeram um pix da minha conta", "clonaram meu cartão", "caí em um golpe"],
    "en": ["my card was stolen", "there is a charge I didn't make", "my account was hacked",
           "I lost my card"],
}  # fmt: skip
WHERE = {
    "menu": [],
    "offer": ["meu limite"],
    "amount": ["quero aumentar meu limite"],
    "decrease": ["quero reduzir meu limite"],
    "card": ["quero 12 mil de limite"],
    "denied": ["quero 100 mil de limite"],
    "exchange": ["câmbio"],
    "interview": ["atualizar perfil", "8 mil", "CLT"],
    "interview_confirm": ["atualizar perfil", "8 mil", "CLT", "3 mil", "nenhum", "não"],
}


def urgent_words(language: str) -> str:
    return "Vamos cuidar disso primeiro" if language == "pt" else "deal with it first"


# ------------------------------------------------------------------------ urgência


@pytest.mark.parametrize("place", WHERE)
@pytest.mark.parametrize("language", ["pt", "en"])
async def test_fraud_comes_first_everywhere_and_never_sells(
    client: AsyncClient, place, language
) -> None:
    talk = await talk_as(client)
    for text in URGENT[language]:
        if WHERE[place]:
            await talk.say(*WHERE[place])
        data = await talk.say(text)
        assert urgent_words(language) in data["message"], (text, data["message"])
        assert data["pending_offer"] is None and data["proposed_action"] is None, text
        assert data["state"] == "authenticated" and data["expects"] is None
    [case] = await talk.cases()
    assert case.kind == "security" and case.protocol in data["message"]
    assert await talk.limit() == 8000


async def test_a_theft_closes_the_open_proposal(client: AsyncClient) -> None:
    """Quem está com o aparelho pode não ser o cliente. O cartão antigo não confirma mais nada."""
    talk = await talk_as(client)
    action = (await talk.say("quero 12 mil de limite"))["proposed_action"]
    data = await talk.say("roubaram meu cartão")
    assert "cancelei a proposta" in data["message"]
    await talk.settle(action["id"])
    await talk.say("sim")
    assert await talk.limit() == 8000 and await talk.decisions() == []


@pytest.mark.parametrize(
    ("text", "ask", "case"),
    [("roubaram meu cartão", "CPF", "caso urgente"), ("my card was stolen", "CPF", "urgent case")],
)
async def test_urgency_before_sign_in_is_kept_until_the_login(
    client: AsyncClient, text, ask, case
) -> None:
    talk = Talk(client, await make_client())
    data = await talk.say(text)
    assert urgent_words("en" if "stolen" in text else "pt") in data["message"]
    assert ask in data["message"] and data["expects"] == "cpf" and data["authenticated"] is False
    # Pedir um atendente em seguida não apaga o roubo.
    await talk.say(
        "I want to talk to a person" if "stolen" in text else "quero falar com um atendente"
    )
    entered = await talk.sign_in()
    assert case in entered["message"]
    assert [item.kind for item in await talk.cases()] == ["security"]


async def test_urgency_at_the_birthdate_keeps_the_question(client: AsyncClient) -> None:
    talk = Talk(client, await make_client())
    data = await talk.say(talk.customer.cpf, "roubaram meu cartão")
    assert data["expects"] == "date" and "nascimento" in data["message"]
    assert (await talk.say(BIRTHDATE))["authenticated"] is True
    assert len(await talk.cases()) == 1


async def test_a_locked_visitor_still_hears_what_to_do(client: AsyncClient) -> None:
    talk = Talk(client, await make_client())
    data = await talk.say("99999999999", "99999999999", "99999999999")
    assert data["state"] == "goodbye"
    data = await talk.say("roubaram meu cartão")
    assert urgent_words("pt") in data["message"] and "CPF" not in data["message"]
    assert "segurança" in (await talk.say(talk.customer.cpf))["message"]


# -------------------------------------------------------------------------- pessoa


@pytest.mark.parametrize(
    ("text", "honest"),
    [("quero falar com um atendente", "não há atendente de plantão"),
     ("I want to talk to a person", "no agent on duty")],
)  # fmt: skip
@pytest.mark.parametrize("place", ["menu", "offer", "amount", "card", "interview"])
async def test_asking_for_a_person_opens_one_case(client: AsyncClient, text, honest, place) -> None:
    talk = await talk_as(client)
    if WHERE[place]:
        await talk.say(*WHERE[place])
    first = await talk.say(text)
    [case] = await talk.cases()
    assert (
        case.kind == "handoff" and case.protocol in first["message"] and honest in first["message"]
    )
    again = await talk.say(text)
    assert case.protocol in again["message"] and await talk.cases() == [case]


async def test_the_case_takes_the_last_decision_and_offers_the_review(client: AsyncClient) -> None:
    talk = await talk_as(client, score=315, limit="500")
    denied = (await talk.say("quero 2 mil de limite"))["decision"]["protocol"]
    data = await talk.say("quero falar com um atendente")
    assert denied in data["message"] and data["pending_offer"] == {"intent": "request_review"}
    assert (await talk.cases())[0].related_protocol == denied
    assert (await talk.say("sim"))["decision"]["outcome"] == "pending_review"


@pytest.mark.parametrize(
    ("ask", "status", "none"),
    [("quero falar com um atendente", "qual o status do meu atendimento?", "nenhum atendimento"),
     ("I want to talk to a person", "any update on my ticket?", "no support case")],
)  # fmt: skip
async def test_the_case_can_be_found_again(client: AsyncClient, ask, status, none) -> None:
    talk = await talk_as(client)
    assert none in (await talk.say(status))["message"]
    await talk.say(ask)
    protocol = (await talk.cases())[0].protocol
    assert protocol in (await talk.say(status))["message"]
    assert protocol in (await talk.say(protocol))["message"]


async def test_two_requests_at_once_open_one_case() -> None:
    customer = await make_client()
    first = await support_service.open_case(customer.cpf, "handoff")
    second = await support_service.open_case(customer.cpf, "handoff")
    assert first.created and not second.created and second.case == first.case


async def test_the_cases_go_away_with_the_demo() -> None:
    """O caso é da cópia do visitante: some com ela e nunca aparece na persona."""
    copy = await sandbox_service.create(TEST_CPF, "sessao")
    await support_service.open_case(copy.cpf, "security")
    assert await support_service.list_cases(TEST_CPF) == []
    await sandbox_service.reset("sessao")
    assert await support_service.list_cases(copy.cpf) == []


# ------------------------------------------------------------------ fora do escopo


@pytest.mark.parametrize(
    ("text", "service"),
    [
        ("quero fazer um pix", "Pix"),
        ("quero aumentar o limite do pix para 10 mil", "Pix"),
        ("quero pagar um boleto", "boletos"),
        ("quero um empréstimo", "empréstimos"),
        ("quero ver minha fatura", "fatura"),
        ("quero mudar meu endereço", "endereço"),
        ("I want a loan", "loans"),
        ("I want a credit card", "cards"),
        ("I forgot my password", "passwords"),
        ("I want to close my account", "accounts"),
    ],
)
async def test_what_we_do_not_do_is_said_by_name(client: AsyncClient, text, service) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert service in data["message"], data["message"]
    assert "Não cuido de" in data["message"] or "I don't handle" in data["message"]
    assert data["pending_offer"] == {"intent": "human_handoff"} and await talk.limit() == 8000
    await talk.say("yes" if data["locale"] == "en" else "sim")
    assert [case.kind for case in await talk.cases()] == ["handoff"]


# --------------------------------------------------------------------------- score


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("como funciona o score?", ("720", "60%", "40%", "não muda o score", "792")),
        ("isso vai baixar meu score?", ("720", "não muda o score")),
        ("how does the score work?", ("720", "60%", "40%", "doesn't change your score", "792")),
    ],
)
async def test_score_info_uses_the_real_policy(client: AsyncClient, question, expected) -> None:
    talk = await talk_as(client)
    data = await talk.say(question)
    assert all(part in data["message"] for part in expected), data["message"]
    # A Fernanda não ganha nada com uma entrevista (o melhor caso dela é 792), então ela não aparece.
    assert data["pending_offer"] is None
    # Sem entrevista não há parcelas, e nenhuma é inventada.
    assert "De onde vêm" not in data["message"] and "Where your points" not in data["message"]


# ------------------------------------------------------------------ fim de conversa


@pytest.mark.parametrize(
    ("opening", "words"),
    [
        (
            ["meu limite", "não"],
            ["não", "não, obrigado", "obrigado", "valeu", "nada", "por enquanto não"],
        ),
        (["my limit", "no"], ["no", "no thanks", "thank you", "thanks", "not right now"]),
    ],
)
async def test_the_conversation_can_end(client: AsyncClient, opening, words) -> None:
    """Sete mensagens de despedida seguidas devolviam o mesmo menu."""
    talk = await talk_as(client)
    await talk.say(*opening)
    for word in words:
        data = await talk.say(word)
        assert "- " not in data["message"] and "?" not in data["message"], (word, data["message"])
        assert data["authenticated"] is True


@pytest.mark.parametrize(
    ("question", "goodbye"),
    [("meu limite", "não, obrigado"), ("my limit", "no, thanks"), ("my limit", "no thank you")],
)
async def test_a_polite_no_to_the_offer_ends_it_there(client, question: str, goodbye: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(question, goodbye)
    assert "- " not in data["message"] and "?" not in data["message"], data["message"]


@pytest.mark.parametrize("text", ["vai chover amanhã?", "tell me a joke"])
async def test_off_topic_says_what_this_is_for(client: AsyncClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert "não consigo ajudar" in data["message"] or "can't help with that" in data["message"]


async def test_a_persona_can_be_helped_too(client: ChatClient) -> None:
    session_id = await authenticate(client)
    data = await say(client, session_id, "quero falar com um atendente")
    [case] = await support_service.list_cases(customer_cpf(client, session_id))
    assert case.protocol in data["message"]


# ------------------------------------------------------------------------- encerrar


@pytest.mark.parametrize(
    ("ask", "close", "vague", "yes", "done"),
    [("quero falar com um atendente", "não preciso mais do atendente", "ok", "sim", "encerrei"),
     ("quero falar com um atendente", "já resolvi, pode fechar o chamado", "beleza", "sim", "encerrei"),
     ("roubaram meu cartão", "achei o cartão, estava no bolso", "ok", "sim", "encerrei"),
     ("roubaram meu cartão", "não era golpe não, era minha irmã", "ok", "pode encerrar sim", "encerrei"),
     ("I want to talk to a person", "I don't need an agent anymore", "ok", "yes", "I closed"),
     ("my card was stolen", "false alarm, I found my card", "ok", "yes", "I closed")],
)  # fmt: skip
async def test_the_customer_can_close_a_case(
    client: AsyncClient, ask, close, vague, yes, done
) -> None:
    """Sem isto o caso ficava aberto para sempre, e dispensar o atendente abria outro."""
    talk = await talk_as(client)
    await talk.say(ask)
    asked = await talk.say(close)
    [case] = await talk.cases()
    assert asked["pending_offer"] == {"intent": "close_case"} and case.protocol in asked["message"]
    assert (await talk.say(vague))["pending_offer"] == {"intent": "close_case"}
    assert [each.is_open for each in await talk.cases()] == [True]
    closed = await talk.say(yes)
    assert done in closed["message"] and case.protocol in closed["message"]
    assert [each.is_open for each in await talk.cases()] == [False]


async def test_a_closed_case_makes_room_for_another(client: AsyncClient) -> None:
    talk = await talk_as(client)
    await talk.say("quero falar com um atendente", "não preciso mais do atendente", "sim")
    [old] = await talk.cases()
    status = (await talk.say("tem algum caso aberto?"))["message"]
    assert "nenhum atendimento aberto" in status and old.protocol in status
    assert "foi encerrado" in (await talk.say(old.protocol))["message"]
    again = await talk.say("quero falar com um atendente")
    new, known = await talk.cases()
    assert known == old and new.is_open and new.protocol in again["message"]


async def test_the_sentence_says_which_case(client: AsyncClient) -> None:
    """Com dois abertos, achar o cartão fala do urgente, e o outro continua valendo."""
    talk = await talk_as(client)
    await talk.say("roubaram meu cartão", "quero falar com um atendente")
    handoff, theft = await talk.cases()
    data = await talk.say("achei o cartão", "sim")
    assert theft.protocol in data["message"] and handoff.protocol in data["message"]
    assert [(each.kind, each.is_open) for each in await talk.cases()] == [
        ("handoff", True), ("security", False)
    ]  # fmt: skip


@pytest.mark.parametrize("answer", ["pode encerrar", "encerra", "pode fechar sim"])
async def test_the_verb_of_the_question_is_an_answer(client: AsyncClient, answer) -> None:
    """ "Pode encerrar" também é uma despedida, e apagava a demonstração em vez de fechar o caso."""
    talk = await talk_as(client)
    data = await talk.say("quero falar com um atendente", "não preciso mais do atendente", answer)
    assert data["authenticated"] is True and "encerrei" in data["message"]
    assert (await talk.say("pode encerrar"))["state"] == "goodbye"


@pytest.mark.parametrize("answer", ["não preciso mais", "não precisa mais, obrigada"])
async def test_not_needing_it_anymore_is_about_the_case(client: AsyncClient, answer) -> None:
    """Era lido como despedida: encerrava a conversa e apagava a cópia do cliente."""
    talk = await talk_as(client)
    data = await talk.say("quero falar com um atendente", answer)
    assert data["authenticated"] is True and data["pending_offer"] == {"intent": "close_case"}
    # Sem um caso por perto, continua sendo uma despedida.
    assert (await talk.say("não", "qual meu limite?", "não preciso mais"))["state"] == "goodbye"


async def test_no_does_not_close(client: AsyncClient) -> None:
    talk = await talk_as(client)
    await talk.say("quero falar com um atendente", "cancela o atendimento", "não")
    assert [each.is_open for each in await talk.cases()] == [True]


@pytest.mark.parametrize("text", ["fecha esse caso", "não preciso de um atendente", "close my ticket"])
async def test_closing_without_a_case_opens_none(client: AsyncClient, text) -> None:
    talk = await talk_as(client)
    await talk.say(text)
    assert await talk.cases() == []


@pytest.mark.parametrize("text", ["I have a credit card", "cancela isso e quero falar com um atendente"])
async def test_other_sentences_do_not_close_a_case(client: AsyncClient, text) -> None:
    talk = await talk_as(client)
    await talk.say("roubaram meu cartão")
    assert (await talk.say(text))["pending_offer"] != {"intent": "close_case"}


# ----------------------------------------------------------- o que clientes de verdade dizem


@pytest.mark.parametrize(
    ("text", "says"),
    [("tô devendo muito, me ajuda", "não renegocio dívidas"), ("perdi meu emprego", "reduzir seu limite"),
     ("o que eu faço pra sair das dívidas?", "não renegocio dívidas"),
     ("I lost my job", "lower your limit")],
)  # fmt: skip
async def test_money_trouble_is_heard_and_nothing_is_sold(client: AsyncClient, text, says) -> None:
    data = await (await talk_as(client)).say(text)
    assert says in data["message"] and data["pending_offer"] == {"intent": "human_handoff"}


@pytest.mark.parametrize(
    ("text", "service"),
    [("qual o juros do cartão?", "juros e tarifas"), ("como abro uma conta pra minha filha?", "abertura")],
)  # fmt: skip
async def test_the_service_is_called_by_its_name(client: AsyncClient, text, service) -> None:
    assert service in (await (await talk_as(client)).say(text))["message"]


async def test_the_answers_survive_a_theft_but_are_not_offered(client: AsyncClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("quero fazer a entrevista", "8 mil", "CLT", "perdi meu cartão")
    assert data["pending_offer"] is None
    assert (await talk.say("obrigada"))["pending_offer"] is None
    data = await talk.say("quero continuar a entrevista")
    assert data["state"] == "interview_expenses"


@pytest.mark.parametrize(
    ("text", "says"),
    [("é seguro passar meu cpf aqui?", "Não é golpe"), ("é golpe isso?", "Não é golpe"),
     ("não quero passar meu cpf", "não use o seu de verdade")],
)  # fmt: skip
async def test_doubts_at_the_door(client: AsyncClient, text, says) -> None:
    talk = Talk(client, await make_client())
    data = await talk.say(text)
    assert says in data["message"] and data["expects"] == "cpf" and data["insight"] is None


async def test_a_call_from_someone_else_is_still_a_scam(client: AsyncClient) -> None:
    talk = Talk(client, await make_client())
    data = await talk.say("me ligaram dizendo que era do banco, é golpe?")
    assert data["insight"]["code"] == "urgent_security"


async def test_two_subjects_before_sign_in(client: AsyncClient) -> None:
    talk = Talk(client, await make_client())
    await talk.say("qual meu limite e quanto ta o dolar?")
    entered = await talk.sign_in()
    assert "R$ 8.000,00" in entered["message"] and "1 USD =" in entered["message"]


@pytest.mark.parametrize("text", ["obrigadaa", "Eu não entendi nada, pode explicar mais devagar?"])
async def test_small_talk_is_not_met_with_the_menu(client: AsyncClient, text) -> None:
    data = await (await talk_as(client)).say("qual meu limite?", text)
    assert "Não entendi bem" not in data["message"]


@pytest.mark.parametrize(
    ("before", "confused", "says"),
    [("qual meu limite?", "não entendi nada", "só muda depois que você confirmar"),
     ("quero fazer um pix", "não entendi", "registro seu pedido com um protocolo"),
     ("what is my limit?", "I don't understand", "only changes after you confirm")],
)  # fmt: skip
async def test_not_understanding_an_offer_gets_an_explanation(
    client: AsyncClient, before, confused, says
) -> None:
    """Ouvia "é só responder sim ou não", que é a única parte que ela já tinha entendido."""
    talk = await talk_as(client)
    offered = (await talk.say(before))["pending_offer"]
    data = await talk.say(confused)
    assert says in data["message"] and data["pending_offer"] == offered


async def test_the_copy_of_my_data_has_the_support_cases(client: AsyncClient) -> None:
    """A cópia promete tudo o que guardamos, e os atendimentos ficavam de fora."""
    talk = await talk_as(client)
    data = await talk.say("quero falar com um atendente", "roubaram meu cartão", "achei o cartão", "sim")
    headers = {"X-Session-Id": data["session_id"]}
    cases = (await client.get("/me/data", headers=headers)).json()["support_cases"]
    assert [(each["kind"], each["closed_at"] is None) for each in cases] == [
        ("security", False), ("handoff", True)
    ]  # fmt: skip
    assert "Pedidos de atendimento: 2" in (await talk.say("quais dados vocês têm de mim?"))["message"]
