"""Conversas inteiras de gente de verdade: com pressa, com raiva, confusa, brincando, ditando.

Cada frase aqui já recebeu uma resposta errada: o menu no lugar de uma resposta, a mesma pergunta
para sempre, um pedido perdido ou, no pior caso, um limite gravado por um "ok obrigado".
"""

import pytest

from src.conversation.about import topic_of
from src.conversation.session import State
from src.i18n import t
from src.nlu.fields import extract_currencies, extract_dependents
from src.nlu.rules import classify
from src.policy.credit_policy import CREDIT_POLICY
from tests.chat_helpers import Talk, talk_as
from tests.conftest import ChatClient
from tests.login_helpers import Chat


def said(key: str, locale: str, **params: object) -> str:
    return t(key, locale=locale, **params)


def confused(locale: str) -> str:
    return said("menu.inline", locale)


# ------------------------------------------------------------------ agradecer não é confirmar


@pytest.mark.parametrize(
    ("ask", "courtesy"),
    [("raise my limit to 12000", "ok thanks"), ("raise my limit to 12000", "great thank you"),
     ("quero 12 mil de limite", "ok obrigado"), ("quero 12 mil de limite", "beleza valeu"),
     ("quero 12 mil de limite", "obrigado"), ("raise my limit to 12000", "thx")],
)  # fmt: skip
async def test_thanks_at_a_card_never_writes(client: ChatClient, ask: str, courtesy: str) -> None:
    """Sem a vírgula, "ok thanks" era um "sim" explícito e aumentava o limite."""
    talk = await talk_as(client)
    card = (await talk.say(ask))["proposed_action"]
    data = await talk.say(courtesy)
    assert await talk.limit() == 8000 and await talk.decisions() == []
    # A pergunta do cartão volta, em vez de um "por nada" que a deixava para trás.
    assert data["proposed_action"] == card and data["expects"] == "yes_no"


@pytest.mark.parametrize("yes", ["simm", "SIMMMM!!!", "yess", "sí", "yes dear", "sim minha filha", "pode pá"])
async def test_a_clear_yes_in_other_spellings(client: ChatClient, yes: str) -> None:
    talk = await talk_as(client)
    data = await talk.say("quero 12 mil de limite", yes)
    assert data["decision"]["outcome"] == "approved" and await talk.limit() == 12000


@pytest.mark.parametrize("text", ["ok thanks", "ok obrigado", "OBRIGADOOO", "gracias", "great thank you"])
def test_courtesies_are_thanks(text: str) -> None:
    assert classify(text).intent == "thanks"


# ------------------------------------------------------------------ uma oferta não vira um laço


@pytest.mark.parametrize(
    ("ask", "noise"),
    [("meu limite", ["é bom ou ruim isso?", "vixe", "sei não"]),
     ("my limit", ["is that a lot?", "hmm dunno", "whatever"]),
     ("cotação do dólar", ["tá caro né", "nossa", "vixe"]),
     ("dollar rate", ["that's expensive", "wow", "gosh"])],
)  # fmt: skip
async def test_an_offer_is_asked_again_once(client: ChatClient, ask: str, noise: list[str]) -> None:
    talk = await talk_as(client)
    first = await talk.say(ask)
    question = first["message"].rsplit("\n\n", 1)[1]
    again = await talk.say(noise[0])
    # Repete a pergunta que fez, e não uma genérica: "quer ver a cotação?" a quem acabou de vê-la.
    assert again["message"].endswith(question) and again["pending_offer"] == first["pending_offer"]
    gone = await talk.say(noise[1])
    assert gone["pending_offer"] is None and gone["expects"] is None
    assert gone["message"] == confused(gone["locale"])


async def test_a_repeated_offer_follows_a_language_switch(client: ChatClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("meu limite", "speak English please")
    assert data["locale"] == "en" and "Quer" not in data["message"]
    assert (await talk.say("yes"))["state"] == "credit_increase_flow"


@pytest.mark.parametrize(("ask", "noise"), [("quero 12 mil de limite", "talvez"), ("I want a 12000 limit", "dunno")])
async def test_a_card_nobody_answers_shows_the_way_out(client: ChatClient, ask: str, noise: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(ask, noise)
    hint = said("menu.cancel_hint", data["locale"])
    assert hint not in data["message"] and hint in (await talk.say(noise))["message"]


# ------------------------------------------------------------------ perguntas sobre o assistente


@pytest.mark.parametrize(
    ("locale", "text", "topic"),
    [("pt-BR", "quem é você?", "who"), ("en", "who are you?", "who"),
     ("pt-BR", "você é um robô?", "who"), ("en", "are you a bot?", "who"),
     ("pt-BR", "pra que você precisa do meu cpf?", "cpf"), ("en", "why do you need my CPF?", "cpf"),
     ("pt-BR", "o que é cpf?", "cpf"), ("en", "what is a CPF?", "cpf"),
     ("pt-BR", "não sei", "cpf"), ("en", "I can't remember my CPF", "cpf"),
     ("pt-BR", "não vou passar meu cpf", "cpf"), ("en", "I lost it", "cpf"),
     ("pt-BR", "é seguro?", "safe"), ("en", "is this a scam?", "safe"),
     ("pt-BR", "o que você sabe fazer?", "can"), ("en", "what can you do?", "can"),
     ("pt-BR", "ajuda", "can"), ("en", "help", "can")],
)  # fmt: skip
async def test_questions_before_login_are_answered(
    client: ChatClient, locale: str, text: str, topic: str
) -> None:
    """Todas recebiam "não encontrei um CPF na sua mensagem"."""
    chat = Chat(client, locale)
    data = await chat.say(text)
    answer = said(f"about.{topic}", locale, menu=said("menu.list", locale))
    assert data["message"].startswith(answer) and data["message"].endswith(said("auth.ask_cpf", locale))
    assert (data["state"], data["expects"]) == ("collecting_cpf", "cpf")


@pytest.mark.parametrize(
    ("locale", "start", "why"),
    [("pt-BR", "criar conta", "por que precisa disso?"), ("en", "create account", "why do you need it?")],
)
async def test_why_is_about_the_question_on_screen(
    client: ChatClient, locale: str, start: str, why: str
) -> None:
    chat = Chat(client, locale)
    await chat.say(start, "Ana Lima")
    data = await chat.say(why)
    assert data["message"].startswith(said("about.birthdate", locale)) and data["expects"] == "date"
    await chat.say("25 março 1992" if locale == "pt-BR" else "25 March 1992", "gera um" if locale == "pt-BR" else "generate one")
    data = await chat.say(why)
    assert data["message"].startswith(said("about.cep", locale)) and data["expects"] == "cep"


@pytest.mark.parametrize(
    ("text", "topic"),
    [("who built you?", "built"), ("who made this?", "built"), ("how was this built?", "built"),
     ("which model are you using?", "built"), ("are you using ChatGPT?", "built"),
     ("what's your tech stack?", "built"), ("quem te criou?", "built"), ("qual modelo você usa?", "built"),
     ("você usa o ChatGPT?", "built"), ("como isso foi feito?", "built"),
     ("how do you decide?", "decide"), ("how are decisions made?", "decide"),
     ("como você decide?", "decide"), ("como a decisão é tomada?", "decide"),
     ("what happens to my data?", "data"), ("where does my data go?", "data"),
     ("vocês guardam o que eu escrevo?", "data"),
     ("is there a human behind this?", "who"), ("isso é um banco de verdade?", "who"),
     ("hey, what can you actually do?", "can"), ("what are you able to do?", "can")],
)  # fmt: skip
async def test_questions_of_someone_evaluating_the_project(client: ChatClient, text: str, topic: str) -> None:
    """É o que quem avalia digita primeiro, e a resposta era "não sei se entendi bem"."""
    talk = await talk_as(client)
    data = await talk.say(text)
    told = said(
        f"about.{topic}",
        data["locale"],
        menu=said("menu.list", data["locale"]),
        score=CREDIT_POLICY.review_min_score,
    )
    assert data["message"].startswith(told), data["message"]
    assert await talk.decisions() == []


@pytest.mark.parametrize(
    "text",
    ["who made this purchase?", "who made this decision?", "who made this change to my limit?", "who created this debt",
     "quem fez essa compra?", "meu limite mudou, quem fez isso?", "how is it made up?", "how is it calculated?",
     "what happens to my limit?", "how do you decide which currency to use for my trip", "is this used for my score?"],
)  # fmt: skip
def test_a_question_about_the_account_is_not_about_the_project(text: str) -> None:
    assert topic_of(text, State.AUTHENTICATED) not in ("built", "data", "decide", "who"), text


@pytest.mark.parametrize("text", ["how do you decide?", "como você decide?"])
async def test_with_a_decision_on_record_the_question_is_about_it(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say("quero 60 mil de limite", text)
    assert data["message"].count("BA-") == 1


async def test_the_model_question_says_if_one_is_connected(client: ChatClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("which model are you using?")
    assert said("about.model_off", "en") in data["message"]


@pytest.mark.parametrize(("text", "ask"), [("quem é você?", "quero 12 mil de limite"), ("who are you?", "I want a 12000 limit")])
async def test_the_question_does_not_lose_the_card(client: ChatClient, text: str, ask: str) -> None:
    talk = await talk_as(client)
    card = (await talk.say(ask))["proposed_action"]
    data = await talk.say(text)
    assert data["message"].startswith(said("about.who", data["locale"]))
    assert data["proposed_action"] == card and data["expects"] == "yes_no"


# ------------------------------------------------------------------ pedir com as próprias palavras


@pytest.mark.parametrize(
    "text",
    ["oi tudo bem então eu queria saber assim se dá pra vocês aumentarem o meu limite pra uns doze mil reais mais ou menos",
     "hi um so I was wondering if you could like bump my credit limit up to about twelve thousand",
     "me vê 12 mil de limite aí parceiro kkkkk"],
)  # fmt: skip
async def test_a_dictated_request_keeps_its_amount(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    assert (await talk.say(text))["proposed_action"]["proposed"] == 12000


@pytest.mark.parametrize("text", ["increase", "raise", "aumento"])
async def test_one_word_opens_the_request(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    assert (await talk.say(text))["state"] == "credit_increase_flow"
    assert (await talk.say("12000"))["proposed_action"]["proposed"] == 12000


@pytest.mark.parametrize(
    ("limit", "more"),
    [("meu limite", "eu queria mais um pouquinho"), ("meu limite", "não sei quanto, quanto que pode?"),
     ("my limit", "could you make it a little higher?"), ("my limit", "how much can I get then?")],
)  # fmt: skip
async def test_wanting_more_without_a_number(client: ChatClient, limit: str, more: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(limit, more)
    assert data["state"] == "credit_increase_flow" and "15" in data["message"]


@pytest.mark.parametrize(("ask", "yes"), [("quero aumentar meu limite", "pode ser"), ("raise my limit", "yeah that sounds good"), ("raise my limit", "ok do that")])
async def test_yes_to_a_suggested_amount(client: ChatClient, ask: str, yes: str) -> None:
    """ "Consigo até 15 mil. Qual valor?" "Pode ser." repetia "qual valor?" sem fim."""
    talk = await talk_as(client)
    data = await talk.say(ask, yes)
    assert data["proposed_action"]["proposed"] == 15000 and await talk.limit() == 8000


@pytest.mark.parametrize(
    ("text", "language"), [("quero 12 mil", "pt-BR"), ("I'd like 12000", "en"), ("12000", "pt-BR")]
)
async def test_an_amount_without_a_subject_is_checked(
    client: ChatClient, text: str, language: str
) -> None:
    """Podia ser um empréstimo. Antes virava o menu; agora diz de quê é, e só o "sim" pede."""
    talk = await talk_as(client)
    data = await talk.say(text)
    assert data["pending_offer"] == {"intent": "request_increase"} and data["proposed_action"] is None
    assert data["locale"] == language
    assert (await talk.say("sim" if language == "pt-BR" else "yes"))["proposed_action"]["proposed"] == 12000


@pytest.mark.parametrize("text", ["tenho 12 mil", "I earn 12000 a month", "ganhei 5 mil no bingo"])
async def test_an_amount_that_tells_something_is_not_a_request(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert data["pending_offer"] != {"intent": "request_increase"} and data["proposed_action"] is None


@pytest.mark.parametrize(
    ("text", "outcome"),
    [("e se eu pedir 10 mil?", "approved"), ("what if I ask for 10k?", "approved"),
     ("e se eu pedir 20 mil?", "pending_review"), ("what if I ask for 20k?", "pending_review"),
     ("vocês aprovariam 60 mil?", "denied"), ("would you approve 60k?", "denied")],
)  # fmt: skip
async def test_what_if_is_answered_and_writes_nothing(
    client: ChatClient, text: str, outcome: str
) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    expected = said(f"credit.what_if.{outcome}", data["locale"], requested="@", ceiling="@").split("@")
    assert all(part in data["message"] for part in expected), data["message"]
    assert data["proposed_action"] is None and data["decision"] is None
    assert await talk.decisions() == [] and data["pending_offer"] is not None
    if outcome != "denied":
        yes = await talk.say("sim" if data["locale"] == "pt-BR" else "yes")
        assert yes["proposed_action"]["expected_outcome"] == outcome


@pytest.mark.parametrize(
    ("ask", "change", "amount"),
    [("quero diminuir meu limite", "pela metade", 4000), ("lower my limit", "half", 4000),
     ("quero aumentar meu limite", "o dobro", 16000), ("raise my limit", "double", 16000)],
)  # fmt: skip
async def test_half_and_double(client: ChatClient, ask: str, change: str, amount: int) -> None:
    talk = await talk_as(client)
    assert (await talk.say(ask, change))["proposed_action"]["proposed"] == amount


@pytest.mark.parametrize(("ask", "other"), [("10 mil de limite", "não, 12"), ("limit of 10k", "no, 12")])
async def test_a_short_number_follows_the_card(client: ChatClient, ask: str, other: str) -> None:
    """ "Não, 12" recusava o cartão e esquecia o pedido."""
    talk = await talk_as(client)
    assert (await talk.say(ask, other))["proposed_action"]["proposed"] == 12000


@pytest.mark.parametrize(
    ("lower", "sorry"),
    [("reduzir meu limite para 4 mil", "me arrependi"), ("lower my limit to 4000", "wait I regret that"),
     ("lower my limit to 4000", "put it back")],
)  # fmt: skip
async def test_regret_offers_the_old_limit_back(client: ChatClient, lower: str, sorry: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(lower, "sim" if "reduzir" in lower else "yes", sorry)
    assert data["proposed_action"]["proposed"] == 8000 and await talk.limit() == 4000


@pytest.mark.parametrize(
    ("steps", "again", "yes"),
    [(["lower my limit to 4000", "yes", "wait I regret that"], "put it back", "yes"),
     (["reduzir meu limite para 4 mil", "sim", "me arrependi"], "volta como era", "sim")],
)  # fmt: skip
async def test_insisting_on_the_old_limit_does_not_refuse_it(
    client: ChatClient, steps: list[str], again: str, yes: str
) -> None:
    """O segundo pedido recusava justamente o cartão que devolvia o limite."""
    talk = await talk_as(client)
    assert (await talk.say(*steps, again))["proposed_action"]["proposed"] == 8000
    await talk.say(yes)
    assert await talk.limit() == 8000


@pytest.mark.parametrize("text", ["cancela o aumento", "cancel the increase"])
async def test_cancelling_the_increase_still_refuses_the_card(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say("quero 12 mil de limite", text)
    assert data["proposed_action"] is None and await talk.limit() == 8000


@pytest.mark.parametrize(("ask", "now"), [("quero 12 mil de limite", "e quanto que ficou agora"), ("I want a 12000 limit", "so what is it now")])
async def test_the_limit_question_keeps_the_open_card(client: ChatClient, ask: str, now: str) -> None:
    """Com um cartão aberto, oferecia outro aumento, e o "sim" recomeçava o pedido."""
    talk = await talk_as(client)
    card = (await talk.say(ask))["proposed_action"]
    data = await talk.say(now)
    assert "8" in data["message"] and data["pending_offer"] is None and data["proposed_action"] == card
    await talk.say("sim" if data["locale"] == "pt-BR" else "yes")
    assert await talk.limit() == 12000


# ------------------------------------------------------------------ reclamar, desistir, brincar


@pytest.mark.parametrize("text", ["que palhaçada, por que não?", "why the hell not?", "por quê?", "why?"])
async def test_an_angry_why_gets_the_reasons(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    denied = await talk.say("quero 60 mil de limite")
    data = await talk.say(text)
    assert denied["decision"]["protocol"] in data["message"]


@pytest.mark.parametrize("text", ["isso é um absurdo, vou no procon", "you people are useless", "vocês são incompetentes"])
async def test_a_complaint_is_heard(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert data["message"].startswith(said("support.complaint", data["locale"]))
    assert data["pending_offer"] == {"intent": "human_handoff"} and await talk.cases() == []


@pytest.mark.parametrize(
    "text",
    ["stop offering me credit", "para de me oferecer limite", "I'm sick of these credit offers",
     "não aguento mais receber oferta de mais limite",
     "you people keep trying to raise my limit to 9000",
     "vocês ficam tentando aumentar meu limite pra 9 mil"],
)  # fmt: skip
async def test_who_asks_us_to_stop_gets_no_offer(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert data["pending_offer"] is None and data["proposed_action"] is None
    assert data["state"] == "authenticated" and "15" not in data["message"]


@pytest.mark.parametrize(
    ("ask", "stop", "yes"),
    [("raise my limit to 9000", "stop offering me credit", "yes"),
     ("quero 9 mil de limite", "para de me oferecer limite", "sim")],
)  # fmt: skip
async def test_asking_us_to_stop_refuses_the_open_card(
    client: ChatClient, ask: str, stop: str, yes: str
) -> None:
    """A despedida era educada, e o cartão continuava aberto para o próximo "sim"."""
    talk = await talk_as(client)
    assert (await talk.say(ask, stop))["proposed_action"] is None
    assert (await talk.say(yes))["proposed_action"] is None and await talk.limit() == 8000


@pytest.mark.parametrize(
    ("ask", "joke"), [("quero 12 mil de limite", "kkkk brincadeira"), ("I want a 12000 limit", "haha just kidding")]
)
async def test_just_kidding_takes_the_card_away(client: ChatClient, ask: str, joke: str) -> None:
    talk = await talk_as(client)
    assert (await talk.say(ask, joke))["proposed_action"] is None and await talk.decisions() == []


@pytest.mark.parametrize("text", ["ah então deixa", "me arrependi", "I regret that", "just kidding"])
async def test_giving_up_in_a_flow_leaves_it(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    assert (await talk.say("quero aumentar meu limite", text))["state"] == "authenticated"


@pytest.mark.parametrize(("yes", "ok", "locale"), [("sim", "ok", "pt-BR"), ("yes", "ok", "en")])
async def test_yes_and_ok_with_nothing_open(client: ChatClient, yes: str, ok: str, locale: str) -> None:
    """ "Posso ajudar com mais alguma coisa?" "Sim" recebia "não entendi"."""
    talk = await talk_as(client)
    await talk.say("quero falar com um atendente" if locale == "pt-BR" else "I want to talk to a person")
    menu = said("menu.how_can_i_help", locale, menu=said("menu.list", locale))
    assert (await talk.say(yes))["message"].endswith(menu)
    assert confused(locale) not in (await talk.say(ok))["message"]


# ------------------------------------------------------------------ acompanhar


@pytest.mark.parametrize(
    ("ask", "yes", "follow"),
    [("quero 20 mil de limite", "sim", ["status", "e aí, alguma novidade?", "quanto tempo demora?", "quem vai analisar?"]),
     ("I want a 20000 limit", "yes", ["status", "any news?", "how long does it take?", "who will look at it?"])],
)  # fmt: skip
async def test_asking_about_the_request_in_few_words(
    client: ChatClient, ask: str, yes: str, follow: list[str]
) -> None:
    talk = await talk_as(client)
    protocol = (await talk.say(ask, yes))["decision"]["protocol"]
    for text in follow:
        data = await talk.say(text)
        assert protocol in data["message"], text
    assert said("decision.no_deadline", data["locale"]) in data["message"]


@pytest.mark.parametrize(
    ("ask", "follow"),
    [("atendente", ["quanto tempo demora pra me atender?", "me passa o telefone de vocês"]),
     ("agent", ["how long will it take?", "what's your phone number"])],
)  # fmt: skip
async def test_waiting_for_a_person(client: ChatClient, ask: str, follow: list[str]) -> None:
    talk = await talk_as(client)
    await talk.say(ask)
    protocol = (await talk.cases())[0].protocol
    for text in follow:
        assert protocol in (await talk.say(text))["message"], text
    assert len(await talk.cases()) == 1


@pytest.mark.parametrize(
    ("text", "follow"),
    [("roubaram meu cartão", ["e agora?", "bloqueia pra mim por favor"]),
     ("my card was stolen", ["can you block it?", "what should I do?"])],
)  # fmt: skip
async def test_after_a_theft_the_next_question_is_about_it(
    client: ChatClient, text: str, follow: list[str]
) -> None:
    talk = await talk_as(client)
    await talk.say(text)
    for question in follow:
        assert (await talk.say(question))["insight"]["code"] == "urgent_security", question
    assert len(await talk.cases()) == 1


@pytest.mark.parametrize(
    ("before", "doubt"),
    [("alguém do banco me ligou pedindo a senha", "é golpe?"),
     ("someone from the bank called asking for my password", "is this a scam?")],
)  # fmt: skip
@pytest.mark.parametrize("signed_in", [True, False])
async def test_a_reported_call_is_never_told_it_is_safe(
    client: ChatClient, before: str, doubt: str, signed_in: bool
) -> None:
    talk = await talk_as(client) if signed_in else Chat(client, "pt-BR")
    await talk.say(before)
    data = await talk.say(doubt)
    assert not data["message"].startswith(said("about.safe", data["locale"])), data["message"]


@pytest.mark.parametrize("text", ["apaga tudo", "delete everything"])
async def test_erase_everything_after_seeing_the_data(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    see = "o que vocês sabem sobre mim?" if text == "apaga tudo" else "what data do you have about me?"
    data = await talk.say(see, text)
    assert data["pending_offer"] == {"intent": "my_data"} and data["authenticated"]


@pytest.mark.parametrize(
    "text",
    ["se eu aumentar pra 10 mil muda alguma coisa no meu score?", "would raising it to 10k change my score?",
     "quero 10 mil mas só se não mexer no score", "I want 10k but only if it doesn't affect my score"],
)  # fmt: skip
async def test_does_it_move_my_score(client: ChatClient, text: str) -> None:
    """Recebia "qual valor?", o limite ou o score inteiro, com a resposta escondida no meio."""
    talk = await talk_as(client)
    data = await talk.say(text)
    assert data["message"].startswith(said("support.score_moves", data["locale"]))
    assert data["proposed_action"] is None


@pytest.mark.parametrize(("see", "how"), [("qual meu limite?", "como melhora?"), ("what's my score?", "how do I improve it?")])
async def test_how_to_improve_the_score(client: ChatClient, see: str, how: str) -> None:
    talk = await talk_as(client, score=550, limit="3000")
    data = await talk.say(see, how)
    assert "600" in data["message"] and data["pending_offer"] == {"intent": "interview"}


@pytest.mark.parametrize("text", ["quanto é de juros?", "tem taxa?", "is there a fee?", "what's the interest rate?"])
async def test_fees_are_out_of_scope(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert said("support.service.fees", data["locale"]) in data["message"]


# ------------------------------------------------------------------ entrevista e cadastro


@pytest.mark.parametrize(
    ("start", "income", "fix"), [("atualizar perfil", "3 mil", "uns 3200"), ("update my profile", "3k", "3200")]
)
async def test_a_loose_amount_fixes_the_income(
    client: ChatClient, start: str, income: str, fix: str
) -> None:
    """Na pergunta do trabalho um valor não responde nada. Era ignorado sem aviso."""
    talk = await talk_as(client)
    data = await talk.say(start, income, fix)
    amount = "R$ 3.200,00" if data["locale"] == "pt-BR" else "R$ 3,200.00"
    fact = said("interview.fact_income", data["locale"], value=amount)
    assert data["message"].startswith(said("interview.corrected", data["locale"], facts=fact))
    assert data["state"] == "interview_employment"


@pytest.mark.parametrize(("text", "count"), [("dois meninos e minha mãe", 3), ("a wife and a baby", 2), ("two boys", 2)])
def test_children_by_other_names(text: str, count: int) -> None:
    assert extract_dependents(text) == count


@pytest.mark.parametrize(("start", "why"), [("atualizar perfil", "por quê?"), ("update my profile", "why?")])
async def test_a_bare_why_in_the_interview(client: ChatClient, start: str, why: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(start, why)
    assert data["message"].startswith(said("interview.about.why", data["locale"]))
    assert data["state"] == "interview_income"


@pytest.mark.parametrize(
    ("steps", "ask"),
    [(["atualizar perfil", "8000", "clt", "3000", "0"], "a fatura do cartão é uma dívida?"),
     (["update my profile", "8000", "employee", "3000", "0"], "is my car loan a debt?")],
)  # fmt: skip
async def test_is_that_a_debt(client: ChatClient, steps: list[str], ask: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(*steps, ask)
    assert data["state"] == "interview_debts"
    assert said("interview.about.debts", data["locale"]) in data["message"]


@pytest.mark.parametrize(
    ("locale", "text"),
    [("pt-BR", "sou cliente há 20 anos"), ("en", "I've been a customer for 20 years")],
)
async def test_a_number_in_a_sentence_is_not_half_a_cpf(
    client: ChatClient, locale: str, text: str
) -> None:
    """Respondia "encontrei só 2 dígitos, mas o CPF tem 11"."""
    chat = Chat(client, locale)
    assert (await chat.say(text))["message"] == said("auth.cpf_missing_demo", locale)
    assert "7" in (await chat.say("1234567"))["message"]


@pytest.mark.parametrize(
    ("locale", "steps", "skip"),
    [("en", ["sign up", "John Smith", "25 March 1992", "generate one for me"], "idk"),
     ("en", ["sign up", "John Smith", "25 March 1992", "generate one for me"], "whatever"),
     ("pt-BR", ["criar conta", "Ana Lima", "25/03/1992", "gera um pra mim"], "tanto faz"),
     ("pt-BR", ["criar conta", "Ana Lima", "25/03/1992", "gera um pra mim"], "sei lá")],
)  # fmt: skip
async def test_the_optional_cep_accepts_a_shrug(
    client: ChatClient, locale: str, steps: list[str], skip: str
) -> None:
    data = await Chat(client, locale).say(*steps, skip)
    assert data["authenticated"] and data["state"] == "authenticated"


async def test_the_name_after_an_interruption(client: ChatClient) -> None:
    """ "Wait my name is Thomas Lee" na pergunta do CPF era ignorado."""
    chat = Chat(client, "en")
    data = await chat.say("sign up", "Tom Lee", "25 March 1992", "wait my name is Thomas Lee")
    assert "Thomas Lee" in data["message"] and data["expects"] == "cpf"
    data = await chat.say("generate one for me", "skip")
    assert data["user_name"] == "Thomas"


@pytest.mark.parametrize(
    ("locale", "start", "name", "hello"),
    [("pt-BR", "criar conta", "meu nome é Dona Maria Aparecida", "Maria"), ("en", "sign up", "Mr. John Smith", "John")],
)
async def test_titles_are_not_first_names(
    client: ChatClient, locale: str, start: str, name: str, hello: str
) -> None:
    chat = Chat(client, locale)
    assert f" {hello}!" in (await chat.say(start, name))["message"]


@pytest.mark.parametrize(("locale", "start"), [("pt-BR", "criar conta"), ("en", "sign up")])
async def test_a_short_first_name_is_a_name(client: ChatClient, locale: str, start: str) -> None:
    data = await Chat(client, locale).say(start, "Zé")
    assert data["message"] != said("signup_error.name_invalid", locale)


def test_slang_for_reais() -> None:
    """ "50 conto em dólar" virava 50 dólares em reais."""
    asked = extract_currencies("quanto dá 50 conto em dólar?")
    assert (asked.codes, asked.amount, asked.is_pair) == (("BRL", "USD"), 50, True)


async def test_say_that_again(client: ChatClient) -> None:
    talk: Talk = await talk_as(client)
    before = await talk.say("quero falar com um atendente")
    assert (await talk.say("não entendi"))["message"] == before["message"]
