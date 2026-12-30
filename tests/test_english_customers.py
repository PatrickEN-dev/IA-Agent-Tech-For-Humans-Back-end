"""Clientes que escrevem inglês como se escreve: britânico, indiano, nigeriano, com pressa no celular.

Cada frase aqui recebeu a resposta errada na tela: o cartão da conta de quem escrevia para "John's
limit", português para "£100 in reais", "I'm not sure I understood" para "waht is my socre".
"""

import pytest
from httpx import AsyncClient

from src.i18n import Locale, detect_language, t
from src.nlu.amounts import scan
from src.nlu.control import control
from src.nlu.fields import extract_currencies, extract_dependents, extract_employment
from src.nlu.rules import classify, is_for_someone_else
from src.nlu.text import MISTYPED, as_oneself, british, clean
from tests.chat_helpers import talk_as
from tests.login_helpers import Chat

# ------------------------------------------------------------------ de quem é o limite


@pytest.mark.parametrize(
    "text",
    [
        "raise John's limit to 5000", "can you increase Sarah's credit limit to 4000?",
        "raise johns limit to 9000", "Could you please raise Mr. Smith's limit to 9000",
        "what is John's limit", "lower james’s limit to 100", "raise Chris' limit",
        "aumenta o limite do João para 5 mil", "qual o limite da Maria Clara?",
    ],
)  # fmt: skip
def test_a_name_is_another_person(text: str) -> None:
    """O apóstrofo some na limpeza, e "raise john limit" era lido como "raise my limit"."""
    assert is_for_someone_else(text)
    assert classify(text).intent not in ("request_increase", "decrease_limit")


@pytest.mark.parametrize(
    "text",
    [
        "raise my card's limit to 5000", "raise today's limit to 5000", "raise this card's limit",
        "let's raise the limit to 5000", "it's limit time, raise it", "raise the account's limit",
        "Raise my limit to 5000, John told me to", "raise my cards limit", "increase plus limit",
        "aumenta o limite do Cartão para 5 mil", "aumenta o limite do Nubank... digo, o meu",
    ],
)  # fmt: skip
def test_a_thing_with_a_limit_is_not_a_person(text: str) -> None:
    assert not is_for_someone_else(text)


async def test_a_name_never_opens_a_card_here(client: AsyncClient) -> None:
    talk = await talk_as(client)
    for message in ("raise John's limit to 12000", "raise johns limit to 12000"):
        data = await talk.say(message)
        assert data["message"].startswith(t("credit.only_yours", locale="en")), message
        assert data["proposed_action"] is None
    # A Fernanda que chama a si mesma pelo nome fala do limite dela.
    data = await talk.say("raise Fernanda's limit to 12000")
    assert data["proposed_action"]["proposed"] == 12000


@pytest.mark.parametrize(
    ("text", "meant"),
    [
        ("raise Camila's limit", "raise my limit"),
        ("what is Camila Souza's credit score", "what is my credit score"),
        ("aumenta o limite da Camila para 5 mil", "aumenta o limite para 5 mil"),
        ("raise Camila's friend's limit", "raise Camila's friend's limit"),
        ("Camila wants her friend's limit up", "Camila wants her friend's limit up"),
        ("aumenta o limite da Camila Prado", "aumenta o limite da Camila Prado"),
    ],
)
def test_only_the_own_name_means_oneself(text: str, meant: str) -> None:
    assert as_oneself(text, "Camila Souza Lima") == meant


@pytest.mark.parametrize(
    "text",
    [
        "do people usually raise their limit to 9000", "does everyone get 9000",
        "do most customers ask for 9000?", "has anybody asked for 9000", "is everyone on 9000",
        "most people have a 9000 limit", "people usually go for 9000",
    ],
)  # fmt: skip
async def test_a_question_about_people_is_not_a_request(client: AsyncClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert data["proposed_action"] is None and data["decision"] is None, data["message"]
    assert await talk.decisions() == []


async def test_can_anyone_is_still_a_request(client: AsyncClient) -> None:
    talk = await talk_as(client)
    card = (await talk.say("can anyone raise my limit to 12000?"))["proposed_action"]
    assert card is not None and card["proposed"] == 12000


async def test_can_anyone_get_one_asks_about_others(client: AsyncClient) -> None:
    data = await (await talk_as(client)).say("can anyone get a limit of 12000?")
    assert data["proposed_action"] is None and data["decision"] is None


@pytest.mark.parametrize("text", ["raise John's limit to 12000", "raise johns limit to 12000",
                                  "aumenta o limite do João pra 12 mil", "aumenta o limite da joana pra 12 mil"])  # fmt: skip
async def test_somebody_elses_limit_says_whose_it_can_be(client: AsyncClient, text: str) -> None:
    """Calar não basta: sem dizer que só a própria conta muda, a pessoa insiste."""
    data = await (await talk_as(client)).say(text)
    assert data["proposed_action"] is None and data["decision"] is None
    assert ("your own" if data["locale"] == "en" else "sua própria") in data["message"], data["message"]


# ------------------------------------------------------------------ o idioma não muda sozinho


@pytest.mark.parametrize(
    "text",
    [
        "£100 in reais",
        "4000 reais then",
        "indian rupees to reais",
        "ta",
        "ta ta",
        "yes na",
        "um, 5000",
    ],
)
def test_a_word_both_languages_write_does_not_switch(text: str) -> None:
    assert detect_language(text) != "pt-BR"


@pytest.mark.parametrize(
    "text",
    [
        "tá bom",
        "ta bom",
        "tá",
        "um aumento",
        "o limite",
        "quero 5 mil reais",
        "cancelei o pedido",
        "comecei num emprego novo",
        "trabalho na prefeitura",
        "me manda o extrato",
        "e em euro?",
    ],
)
def test_portuguese_is_still_portuguese(text: str) -> None:
    assert detect_language(text) == "pt-BR"


@pytest.mark.parametrize(
    ("text", "meant"),
    [
        ("ta", "thanks"), ("Ta very much!", "thanks very much!"), ("ok ta", "ok thanks"),
        ("ta x", "thanks x"), ("ta ta", "bye"), ("ta-ta for now", "bye"), ("ta bom", "ta bom"),
    ],
)  # fmt: skip
def test_british_ta(text: str, meant: str) -> None:
    assert british(text) == meant


async def test_ta_is_thanks_in_english_and_yes_in_portuguese(client: AsyncClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("raise my limit to 12000", "ta")
    assert (
        data["decision"] is None
        and data["message"].endswith("yes or no.")
        and await talk.limit() == 8000
    )
    assert (await talk.say("no", "ta ta"))["state"] == "goodbye"


# ------------------------------------------------------------------ erros de digitação


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("i wnat to increse my limti", "request_increase"), ("waht is my socre", "score_info"),
        ("whats my limt", "credit_limit"), ("dollar exchnage rate", "exchange_rate"),
    ],
)  # fmt: skip
def test_phone_typos(text: str, intent: str) -> None:
    assert classify(text).intent == intent


def test_yes_and_cancel_with_swapped_letters() -> None:
    assert (control("yse"), control("plesae cancle")) == ("yes", "cancel")


@pytest.mark.parametrize(
    "text", ["please cancel", "kindly cancel it", "can you cancel it?", "por favor, cancela"]
)
async def test_a_polite_cancel_takes_the_card_down(client: AsyncClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say("raise my limit to 12000", text)
    assert data["proposed_action"] is None and await talk.limit() == 8000
    # O "sim" que chega depois não ressuscita a proposta.
    assert (await talk.say("yes"))["decision"] is None


def test_a_correction_never_replaces_a_real_word() -> None:
    real = "arise rise rate hanks tanks sore core from form who how arte thank dolar aprove".split()
    assert not set(real) & MISTYPED.keys()
    assert clean("arise and rise") == "arise and rise"


# ------------------------------------------------------------------ sim e não de cada lugar


@pytest.mark.parametrize(
    ("text", "meaning"),
    [
        ("yes, kindly proceed", "yes"), ("please do the needful", "yes"), ("yes na", "yes"),
        ("aye", "yes"), ("go on then", "yes"), ("nah leave it", "no"), ("nvm", "cancel"),
    ],
)  # fmt: skip
def test_yes_and_no_around_the_world(text: str, meaning: str) -> None:
    assert control(text) == meaning


# ------------------------------------------------------------------ o cartão em aberto


@pytest.mark.parametrize(
    ("ask", "question", "locale"),
    [
        ("raise my limit to 20000", "what's happening with my request?", "en"),
        ("raise my limit to 20000", "I want a human to look at it", "en"),
        ("quero 20 mil de limite", "como está meu pedido?", "pt-BR"),
    ],
)
async def test_an_open_card_is_not_a_missing_request(
    client: AsyncClient, ask: str, question: str, locale: Locale
) -> None:
    """Com a proposta na tela, "You haven't requested an increase yet" negava o que se via."""
    talk = await talk_as(client)
    card = (await talk.say(ask))["proposed_action"]
    data = await talk.say(question)
    assert data["message"].startswith(t("action.not_sent_yet", locale=locale))
    assert data["proposed_action"] == card and data["expects"] == "yes_no"
    assert (await talk.settle(card["id"]))["decision"]["outcome"] == "pending_review"


@pytest.mark.parametrize(
    "undo",
    ["actually undo that", "put it back please", "nah put it back", "I didn't mean to do that"],
)
async def test_changing_ones_mind_after_the_increase(client: AsyncClient, undo: str) -> None:
    talk = await talk_as(client)
    card = (await talk.say("raise my limit to 12000", "yes", undo))["proposed_action"]
    assert card is not None and (card["type"], card["proposed"]) == ("limit_decrease", 8000)


async def test_undo_still_works_after_asking_about_the_card(client: AsyncClient) -> None:
    talk = await talk_as(client)
    asked = ("raise my limit to 12000", "what's happening with my request?", "go on then")
    card = (await talk.say(*asked, "actually undo that"))["proposed_action"]
    assert card is not None and (card["type"], card["proposed"]) == ("limit_decrease", 8000)


@pytest.mark.parametrize(
    "text", ["what are my chances of getting 12000?", "reckon I could get twelve grand?"]
)
async def test_asking_about_a_chance_is_answered(client: AsyncClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert "R$ 12,000.00" in data["message"] and data["proposed_action"] is None
    assert data["pending_offer"] == {"intent": "request_increase"}


@pytest.mark.parametrize(
    ("text", "intent"), [("show me my data", "my_data"), ("me mostra os meus dados", "my_data")]
)
def test_seeing_my_data(text: str, intent: str) -> None:
    assert classify(text).intent == intent


async def test_past_requests_and_what_can_i_do_here(client: AsyncClient) -> None:
    talk = await talk_as(client)
    sent = await talk.say("raise my limit to 20000", "yes")
    data = await talk.say("show me my past requests")
    assert sent["decision"]["protocol"] in data["message"]
    assert t("menu.list", locale="en") in (await talk.say("what can I do here?"))["message"]


# ------------------------------------------------------------------ as palavras da tela


@pytest.mark.parametrize(
    ("text", "topic"),
    [
        ("what's R$?", "reais"), ("what are reais?", "reais"), ("is that in dollars?", "reais"),
        ("what currency is this?", "reais"), ("what is CLT?", "work"), ("what's MEI?", "work"),
        ("what's a credit limit?", "limit"),
    ],
)  # fmt: skip
async def test_a_word_of_the_screen_is_explained(
    client: AsyncClient, text: str, topic: str
) -> None:
    talk = await talk_as(client)
    explained = t(f"about.{topic}", locale="en")
    assert (await talk.say("hello", text))["message"].startswith(explained)
    # Com um cartão aberto, explica e volta à pergunta, com o cartão de pé.
    card = (await talk.say("raise my limit to 12000"))["proposed_action"]
    data = await talk.say(text)
    assert data["message"].startswith(explained) and data["proposed_action"] == card


@pytest.mark.parametrize("text", ["isso é em dólar?", "o limite é em reais?", "que moeda é essa?"])
async def test_in_portuguese_the_currency_of_the_screen_is_explained_too(client: AsyncClient, text: str) -> None:
    """Só o inglês tinha esta resposta, e "isso é em dólar?" saía com a cotação do dólar."""
    data = await (await talk_as(client)).say("oi", text)
    assert data["message"].startswith(t("about.reais", locale="pt-BR")), data["message"]
    assert "USD" in (await (await talk_as(client)).say("quanto está o dólar?"))["message"]


@pytest.mark.parametrize("text", ["how do I dispute this?", "can I appeal?", "como contesto isso?"])
async def test_asking_how_to_appeal_offers_a_person(client: AsyncClient, text: str) -> None:
    """Quem pergunta ainda não pediu: a resposta oferece, e o "yes" manda."""
    talk = await talk_as(client, score=315, limit="500")
    data = await talk.say("I want a 2000 limit", text)
    assert data["pending_offer"] == {"intent": "request_review"}, data["message"]
    assert (await talk.say("yes"))["decision"]["outcome"] == "pending_review"


async def test_knock_it_down_is_a_decrease(client: AsyncClient) -> None:
    talk = await talk_as(client)
    card = (await talk.say("what's my limit?", "could you knock it down to 5 grand"))[
        "proposed_action"
    ]
    assert card is not None and (card["type"], card["proposed"]) == ("limit_decrease", 5000)


async def test_raising_a_complaint_is_not_raising_a_limit(client: AsyncClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("hello", "I want to raise a complaint")
    assert data["message"].startswith(t("support.complaint", locale="en"))


# ------------------------------------------------------------------ valores e trabalho


@pytest.mark.parametrize(
    ("text", "value"),
    [("2 lakhs", 200_000), ("1.5 lakh", 150_000), ("like 1500ish", 1500), ("15k-ish", 15_000)],
)
def test_amounts_as_people_say_them(text: str, value: int) -> None:
    assert [item.amount.value for item in scan(text).found] == [value]


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("I'm a teacher at a state school", "PUBLICO"), ("I'm a nurse in the NHS", "PUBLICO"),
        ("I run a small shop on my own", "MEI"), ("I own a small cafe", "MEI"),
    ],
)  # fmt: skip
def test_work_as_people_describe_it(text: str, kind: str) -> None:
    assert extract_employment(text) == kind


def test_nah_is_no_dependents() -> None:
    assert extract_dependents("nah") == 0


async def test_me_limit_is_my_limit(client: AsyncClient) -> None:
    talk = await talk_as(client)
    assert "R$ 8,000.00" in (await talk.say("hello", "what's me limit?"))["message"]


# ------------------------------------------------------------------ câmbio


@pytest.mark.parametrize(
    ("text", "codes", "amount"),
    [("$100 in reais", ("USD", "BRL"), 100), ("$ to R$", ("USD", "BRL"), None)],
)
def test_a_bare_dollar_sign_against_the_real(text: str, codes, amount) -> None:
    asked = extract_currencies(text)
    assert (asked.codes, asked.is_pair, asked.amount) == (codes, True, amount)


@pytest.mark.parametrize(
    "text", ["naira to real", "South African rand to US dollars", "1000 inr in reais"]
)
async def test_a_currency_we_do_not_quote_is_said_so(client: AsyncClient, text: str) -> None:
    """ "Rand to dollars" respondia com o real no lugar do rand."""
    talk = await talk_as(client)
    data = await talk.say("hello", text)
    assert data["message"].startswith("I don't work with that currency yet"), data["message"]


async def test_the_country_names_the_currency(client: AsyncClient) -> None:
    talk = await talk_as(client)
    await talk.say("how much is 100 euros in reais?")
    assert "200.00 CAD = " in (await talk.say("200 canadian"))["message"]
    assert "1 CHF = " in (await talk.say("swiss"))["message"]


# ------------------------------------------------------------------ quem não é do Brasil


@pytest.mark.parametrize(
    "text",
    [
        "what's that?",
        "can I try the demo",
        "I'm not Brazilian",
        "can I just look around?",
        "log me in as Camila",
    ],
)
async def test_the_door_explains_the_cpf(raw_client, text: str) -> None:
    data = await Chat(raw_client, "en").say(text)
    assert data["state"] == "collecting_cpf"
    assert t("about.cpf_demo", locale="en") in data["message"]


async def test_what_is_this_is_about_the_site(raw_client) -> None:
    data = await Chat(raw_client, "en").say("what's this?")
    assert data["message"].startswith(t("about.who", locale="en"))


async def test_a_date_at_the_door_is_not_a_short_cpf(raw_client) -> None:
    """Dizia "I found only 0 digits, but a CPF has 11 digits"."""
    data = await Chat(raw_client, "en").say("05/15/1990")
    assert "0 digits" not in data["message"] and data["state"] == "collecting_cpf"


async def test_signing_up_in_plain_english(raw_client) -> None:
    chat = Chat(raw_client, "en")
    data = await chat.say("sign me up", "Bob Smith", "Jan 2nd '91", "create one for me")
    assert data["state"] == "signup_cep"
    for question in ("what's a CEP?", "what's that?"):
        assert (await chat.say(question))["message"].startswith(t("about.cep", locale="en"))
    # "That's it" fecha a resposta anterior. Encerrar aqui apagava o cadastro.
    assert (await chat.say("that's it"))["state"] == "signup_cep"
    assert "2 Jan 1991" in (await chat.say("skip"))["message"]
