"""Perguntas com assunto claro no meio de outra coisa: a resposta vem, e o que estava aberto continua.

Cada frase daqui já foi lida como um "sim ou não" mal dito, ou caiu no "não sei se entendi bem".
"""

import re

import pytest

from src.conversation import questions, small_talk
from src.conversation.about import topic_of
from src.conversation.session import State
from src.i18n import t
from tests.chat_helpers import BIRTHDATE, Talk, talk_as
from tests.conftest import ChatClient
from tests.credit_helpers import make_client


def said(key: str, locale: str, **params: object) -> str:
    return t(key, locale=locale, **params)  # type: ignore[arg-type]


def confused(data: dict) -> bool:
    return data["message"].startswith(said("menu.inline", data["locale"])[:25])


# ------------------------------------------------------------ 1. com uma oferta ou um cartão aberto

QUESTIONS = {
    "en": ["why didn't you give me more?", "why can't I get more?", "how come you didn't approve a higher limit?",
           "why is my limit so low?", "is this connected to a real bank?", "is this linked to my bank account?",
           "is that the final answer?", "is that the best you can do?", "so, is this decision final?",
           "are you a real bank?", "is that all?"],
    "pt": ["por que vocês não me deram mais?", "pq não liberou mais?", "por que só isso?", "por que meu limite é tão baixo?",
           "isso é ligado a um banco de verdade?", "aqui tem dinheiro de verdade?", "essa é a resposta final?",
           "a decisão é definitiva?", "é só isso que vocês podem fazer?",
           "vocês são um banco de verdade?", "só isso?"],
}  # fmt: skip
OPEN = {
    "en": ["my limit", "raise my limit to 100000", "raise my limit to 12000", "raise my limit to 20000"],
    "pt": ["meu limite", "quero 100 mil de limite", "quero 12 mil de limite", "quero 20 mil de limite"],
}


@pytest.mark.parametrize("which", range(4))
@pytest.mark.parametrize("language", ["en", "pt"])
async def test_a_question_is_answered_and_what_was_open_stays_open(
    client: ChatClient, language: str, which: int
) -> None:
    talk = await talk_as(client)
    before = await talk.say("hello" if language == "en" else "oi", OPEN[language][which])
    decisions = await talk.decisions()
    question = before["message"].rsplit("\n\n", 1)[1]
    for text in QUESTIONS[language]:
        data = await talk.say(text)
        kept = ("pending_offer", "proposed_action", "expects", "state")
        assert {key: data[key] for key in kept} == {key: before[key] for key in kept}, text
        # A resposta vem antes, e a pergunta de antes volta no fim.
        assert data["message"].endswith(question), (text, data["message"])
        assert said("offer.yes_or_no_same_question", data["locale"]) not in data["message"], text
        assert len(data["message"]) > len(question) + 40, (text, data["message"])
    assert await talk.decisions() == decisions and await talk.limit() == 8000
    # Nenhuma delas gastou a oferta: o "sim" ainda responde à pergunta de antes.
    after = await talk.say("yes" if language == "en" else "sim")
    assert after["decision"] or after["proposed_action"] or after["expects"] == "amount"


@pytest.mark.parametrize(
    ("ask", "why", "facts"),
    [("quero 100 mil de limite", "por que não me deram mais?", ["100.000,00", "15.000,00", "720"]),
     ("quero 12 mil de limite", "por que só 12 mil?", ["12.000,00", "15.000,00", "720"]),
     ("quero 20 mil de limite", "por que não aprovou mais?", ["20.000,00", "15.000,00", "pessoa"]),
     ("my limit", "why not more?", ["8,000.00", "15,000.00", "720"])],
)  # fmt: skip
async def test_why_not_more_is_answered_with_the_numbers_of_that_case(
    client: ChatClient, ask: str, why: str, facts: list[str]
) -> None:
    talk = await talk_as(client)
    message = (await talk.say(ask, why))["message"]
    assert all(fact in message for fact in facts), message


async def test_final_means_something_different_in_each_situation(client: ChatClient) -> None:
    talk = await talk_as(client, score=315, limit="500")
    card = await talk.say("quero 900 de limite", "isso é definitivo?")
    assert card["message"].startswith(said("final.card", "pt-BR"))
    denied = await talk.say("não", "quero 2 mil de limite", "essa é a resposta final?")
    assert "a resposta será a mesma" in denied["message"] and "reveja" in denied["message"]
    waiting = await talk.say("quero que uma pessoa reveja", "essa é a resposta final?")
    assert waiting["message"].startswith(said("final.waiting", "pt-BR"))


@pytest.mark.parametrize(
    "text",
    ["why do you need more?", "why do I have to send more documents?", "why was it not approved?", "why is the dollar so low?",
     "por que preciso informar mais?", "por que o dólar está tão baixo?", "por que meu score é tão baixo?",
     "por que só agora?", "não quero mais", "quero mais", "só isso", "that's all"],
)  # fmt: skip
def test_near_misses_of_why_not_more(text: str) -> None:
    assert not questions.asks_why_not_more(text)


@pytest.mark.parametrize(
    "text",
    ["that's my final answer", "my final offer is 5000", "essa é a minha resposta final", "is that the final amount I'll pay?",
     "quero a decisão final por e-mail", "final do mês", "is it all in reais?"],
)  # fmt: skip
def test_near_misses_of_is_it_final(text: str) -> None:
    assert not questions.asks_if_final(text)


@pytest.mark.parametrize("text", ["my card is with another bank", "tenho conta em outro banco", "what bank is this?",
                                  "transfere para o meu banco", "I work at a real bank"])  # fmt: skip
def test_near_misses_of_a_real_bank(text: str) -> None:
    assert topic_of(text, State.AUTHENTICATED) != "bank"


async def test_the_most_approved_on_the_spot_comes_from_the_policy(client: ChatClient) -> None:
    """Com uma renda fora do comum, o que passa do limite de antes espera uma pessoa. A resposta dizia que
    o teto inteiro saía na hora."""
    talk = await talk_as(client, score=315, limit="500")
    data = await talk.say("i want to do the financial interview", "90000", "employed", "100", "0", "no", "yes")
    assert data["proposed_action"]["proposed"] == 1000
    data = await talk.say("why only that?")
    assert "on the spot is R$ 1,000.00" in data["message"], data["message"]
    data = await talk.say("raise my limit to 2500")
    assert data["proposed_action"]["expected_outcome"] == "pending_review"
    data = await talk.say("why didn't you give me more?")
    ceiling = data["message"].split("ceiling of ")[1].split(". ")[0]
    assert data["message"].startswith(
        said("why_not_more.card_declared", "en", proposed="R$ 2,500.00", ceiling=ceiling)
    )


@pytest.mark.parametrize("text", ["por que não me deu mais?", "vocês são uns ladrões, por que não me deram mais?"])
async def test_why_not_more_is_also_answered_with_nothing_open(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    fresh = await talk.say(text)
    assert "R$ 8.000,00" in fresh["message"] and "R$ 15.000,00" in fresh["message"], fresh["message"]
    denied = await talk.say("quero 100 mil de limite", "não", text)
    [decision] = await talk.decisions()
    assert decision.protocol in denied["message"] and "O que mudaria a resposta" in denied["message"]


async def test_is_that_all_under_the_interview_summary_is_not_about_the_limit(client: ChatClient) -> None:
    talk = await talk_as(client)
    summary = await talk.say("atualizar perfil", "8 mil", "CLT", "3 mil", "nenhum", "não")
    data = await talk.say("só isso?")
    assert data["proposed_action"] == summary["proposed_action"] and data["state"] == "interview_confirm"
    assert "eu nunca mudo por conta própria" not in data["message"]


@pytest.mark.parametrize("text", ["minha conta é ligada a um banco", "my card is linked to my bank account",
                                  "trabalho em um sistema integrado ao banco"])  # fmt: skip
def test_a_statement_about_my_account_is_not_a_question_about_us(text: str) -> None:
    assert topic_of(text, State.AUTHENTICATED) != "bank"


# ---------------------------------------------------------------------------- 2. o resumo

RECAP = ["Summarize everything I did today", "can you sum up our chat?", "what did I do today?", "give me a recap",
         "can you give me a summary of what happened today?", "lista tudo que eu pedi hoje",
         "resume o que eu fiz hoje", "me dá um resumo da conversa", "o que eu fiz aqui hoje?", "resume tudo"]  # fmt: skip


@pytest.mark.parametrize("text", RECAP)
async def test_a_day_with_nothing_in_it_says_so(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    locale = data["locale"]
    amount = "R$ 8,000.00" if locale == "en" else "R$ 8.000,00"
    assert data["message"].startswith(said("recap.nothing", locale, limit=amount, score=720))


@pytest.mark.parametrize("locale", ["pt-BR", "en"])
async def test_the_recap_comes_from_the_record_and_in_order(client: ChatClient, locale: str) -> None:
    pt = locale == "pt-BR"
    talk = await talk_as(client)
    if pt:
        await talk.say("quero 12 mil de limite", "sim", "quero reduzir para 3 mil", "sim", "quero 100 mil de limite")
        await talk.say("não", "quero falar com um atendente", "quero 5 mil de limite")
    else:
        await talk.say("raise my limit to 12000", "yes", "lower my limit to 3000", "yes", "raise my limit to 100000")
        await talk.say("no", "I want to talk to a person", "raise my limit to 5000")
    message = (await talk.say("resume tudo que eu fiz hoje" if pt else "summarize what I did today"))["message"]
    denied, _, approved = await talk.decisions()
    [case] = await talk.cases()
    order = [message.index(part) for part in (approved.protocol, "3.000,00" if pt else "3,000.00", denied.protocol, case.protocol)]
    assert order == sorted(order), message
    # O que espera um "sim" não foi feito, e o resumo diz isso.
    assert said("recap.card", locale, summary="").strip() in message
    assert len(await talk.decisions()) == 3


async def test_the_recap_tells_an_interview_apart_from_an_unfinished_one(client: ChatClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("atualizar perfil", "8 mil", "resume o que eu fiz hoje")
    assert said("recap.interview_open", "pt-BR") in data["message"]
    # Continua na pergunta em que estava, com a renda guardada.
    assert data["state"] == "interview_employment"
    data = await talk.say("CLT", "3 mil", "nenhum", "não", "sim", "não", "resume o que eu fiz hoje")
    [interview] = await talk.decisions()
    assert f"{interview.score_before} para {interview.score_after}" in data["message"]
    assert said("recap.interview_open", "pt-BR") not in data["message"]


@pytest.mark.parametrize(
    "text",
    ["resumo da fatura", "summary of my card bill", "what did I do wrong?", "resume the interview", "resume",
     "o que eu fiz de errado?", "summarize your privacy policy", "o que eu faço hoje?", "show me everything", "lista de moedas"],
)  # fmt: skip
def test_near_misses_of_the_recap(text: str) -> None:
    assert not questions.asks_for_a_recap(text)


# -------------------------------------------------------------------- 3. gerente e telefone


@pytest.mark.parametrize("text", ["fala com meu gerente", "pode falar com o meu gerente?", "avisa minha gerente", "cadê meu gerente?",
                                  "talk to my manager", "can you call my account manager?"])  # fmt: skip
@pytest.mark.parametrize("before", [[], ["meu limite"], ["atualizar perfil", "8 mil"]])
async def test_my_manager_is_a_person(client: ChatClient, text: str, before: list[str]) -> None:
    talk = await talk_as(client)
    if before:
        await talk.say(*before)
    data = await talk.say(text)
    [case] = await talk.cases()
    assert case.kind == "handoff" and case.protocol in data["message"], data["message"]


@pytest.mark.parametrize("text", ["meu gerente falou para eu aumentar o limite", "my manager told me to raise my limit", "sou gerente",
                                  "minha esposa fala com meu gerente toda semana", "I'm the manager of a store"])  # fmt: skip
def test_near_misses_of_my_manager(text: str) -> None:
    assert not questions.asks_for_my_manager(text)


@pytest.mark.parametrize("text", ["quem é meu gerente?", "quem é o meu gerente", "who is my manager?", "do I have an account manager?"])
async def test_asking_who_my_manager_is_opens_no_case(client: ChatClient, text: str) -> None:
    """Uma pergunta não grava nada, e a entrevista continua onde estava."""
    talk = await talk_as(client)
    # "Oi" primeiro: sem ele, a primeira frase também escolheria o idioma.
    for before, state in (("oi", "authenticated"), ("atualizar perfil", "interview_income")):
        await talk.say(before)
        data = await talk.say(text)
        assert data["message"].startswith(said("support.no_manager", data["locale"])), data["message"]
        assert data["state"] == state and await talk.cases() == []


async def test_asking_for_a_number_does_not_accept_the_offer_of_a_person(client: ChatClient) -> None:
    talk = await talk_as(client)
    offered = await talk.say("i lost my job")
    assert offered["pending_offer"] == {"intent": "human_handoff"}
    data = await talk.say("do you have a phone number?")
    assert data["message"].startswith(said("support.no_phone", "en")) and await talk.cases() == []
    await talk.say("yes")
    assert len(await talk.cases()) == 1


PHONE = ["Qual o telefone de vocês?", "vocês têm whatsapp?", "me passa o número de vocês", "posso ligar para vocês?",
         "what is your phone number?", "do you have a phone number I can call?", "can I call you?"]  # fmt: skip


@pytest.mark.parametrize("text", PHONE)
async def test_there_is_no_phone_and_the_case_waits_for_a_yes(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert data["message"].startswith(said("support.no_phone", data["locale"])), data["message"]
    assert data["pending_offer"] == {"intent": "human_handoff"} and await talk.cases() == []
    data = await talk.say("yes" if data["locale"] == "en" else "sim")
    [case] = await talk.cases()
    assert case.protocol in data["message"]
    # Com o caso já aberto, não oferece outro.
    again = await talk.say(text)
    assert case.protocol in again["message"] and again["pending_offer"] is None
    assert len(await talk.cases()) == 1


@pytest.mark.parametrize("text", PHONE[:1] + PHONE[4:5])
async def test_with_a_card_open_the_yes_after_the_phone_is_for_the_card(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    card = (await talk.say("quero 12 mil de limite"))["proposed_action"]
    data = await talk.say(text)
    assert data["proposed_action"] == card and data["pending_offer"] is None
    assert (await talk.say("sim"))["decision"]["outcome"] == "approved" and await talk.cases() == []


async def test_the_phone_before_signing_in_keeps_the_question(client: ChatClient) -> None:
    talk = Talk(client, await make_client())
    data = await talk.say("qual o telefone de vocês?")
    assert data["message"].startswith(said("support.no_phone", "pt-BR")) and data["expects"] == "cpf"
    assert (await talk.say(talk.customer.cpf, BIRTHDATE))["authenticated"] and await talk.cases() == []


@pytest.mark.parametrize("text", ["mudei de telefone", "perdi meu telefone", "my phone number changed", "qual telefone vocês têm no meu cadastro?",
                                  "quero atualizar meu telefone", "my phone was stolen", "qual o número do meu pedido?"])  # fmt: skip
def test_near_misses_of_our_phone(text: str) -> None:
    assert not questions.asks_for_our_phone(text)


# ------------------------------------------------------------------------------- 4. raiva


@pytest.mark.parametrize(
    ("angry", "calm"),
    [("Vocês são uns ladrões, abaixaram meu limite", "abaixaram meu limite"),
     ("seus incompetentes, por que negaram meu pedido?", "por que negaram meu pedido?"),
     ("you thieves, you lowered my limit", "you lowered my limit"),
     ("vocês são uma vergonha, cadê meu aumento", "cadê meu aumento"),
     ("this is outrageous, why was I denied?", "why was I denied?")],
)  # fmt: skip
async def test_an_angry_customer_gets_the_same_truth_after_one_sentence(client: ChatClient, angry: str, calm: str) -> None:
    talk = await talk_as(client)
    await talk.say("hello" if "you" in calm or "denied" in calm else "oi")
    quiet = await talk.say(calm)
    loud = await talk.say(angry)
    heard = said("support.heard_anger", loud["locale"])
    assert loud["message"] == f"{heard}\n\n{quiet['message']}"


@pytest.mark.parametrize(
    "text",
    ["um ladrão levou meu cartão", "did you catch the thieves?", "roubaram meu cartão", "que vergonha, esqueci de pagar",
     "quero aumentar meu limite", "the dollar is ridiculously high", "someone stole my card, thief!",
     "estou com raiva do meu chefe, qual é o meu limite?", "I'm angry at my boss, what's my limit?", "estou irritada com a minha irmã"],
)  # fmt: skip
def test_near_misses_of_anger(text: str) -> None:
    assert not questions.sounds_angry(text)


@pytest.mark.parametrize("text", ["estou com raiva de vocês", "estou furiosa com o banco", "I'm angry with my bank", "I am so angry",
                                  "estou irritado com o meu limite", "I'm angry at you"])  # fmt: skip
def test_anger_at_us_is_heard(text: str) -> None:
    assert questions.sounds_angry(text)


# ----------------------------------------------------------------------------- 5. e agora?


async def test_what_now_follows_the_real_situation(client: ChatClient) -> None:
    talk = await talk_as(client)
    nothing = await talk.say("e agora?")
    assert nothing["message"].startswith("Você não tem nenhum pedido registrado")
    denied = await talk.say("quero 100 mil de limite", "tá, e agora?")
    assert "recusado" in denied["message"] and "15.000,00" in denied["message"]
    assert denied["pending_offer"] == {"intent": "request_increase"}
    waiting = await talk.say("não", "quero 20 mil de limite", "sim", "e agora?")
    assert "em análise" in waiting["message"] and said("next.just_wait", "pt-BR") in waiting["message"]
    closed = await talk.say("cancelar meu pedido", "sim", "e agora, o que eu faço?")
    assert "encerrado" in closed["message"] and "até R$ 15.000,00" in closed["message"]
    raised = await talk.say("quero 12 mil de limite", "sim", "e agora?")
    assert said("next.in_force", "pt-BR") in raised["message"]
    # O caminho que a resposta ensina existe.
    assert (await talk.say("desfazer"))["proposed_action"]["type"] == "limit_decrease"


@pytest.mark.parametrize("text", ["what now?", "now what?", "what happens next?", "what are my options?", "ok so what now", "alright, what next?"])
async def test_what_now_in_english_after_a_no(client: ChatClient, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say("raise my limit to 100000", "no", text)
    assert "denied" in data["message"] and said("next.you_can", "en") in data["message"]


async def test_what_now_never_sells_to_someone_in_trouble(client: ChatClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("perdi o emprego", "e agora?")
    assert data["message"].startswith(said("next.hardship", "pt-BR")) and "15.000" not in data["message"]
    data = await talk.say("roubaram meu cartão", "e agora?")
    assert "Faça agora" in data["message"] and "15.000" not in data["message"]


@pytest.mark.parametrize(("rate", "undo"), [("cotação do dólar", "desfazer"), ("dollar rate", "undo"), ("oi", "desfazer o aumento")])
async def test_the_undo_we_teach_still_works_after_another_subject(client: ChatClient, rate: str, undo: str) -> None:
    """A resposta a "e agora?" ensina a palavra, e uma cotação no meio a fazia virar "não entendi"."""
    talk = await talk_as(client)
    await talk.say("quero 12 mil de limite", "sim", rate)
    card = (await talk.say(undo))["proposed_action"]
    assert (card["type"], card["current"], card["proposed"]) == ("limit_decrease", 12000, 8000)
    assert await talk.limit() == 12000


async def test_what_now_with_a_card_or_a_question_open_is_about_it(client: ChatClient) -> None:
    talk = await talk_as(client)
    card = await talk.say("quero 12 mil de limite")
    data = await talk.say("e agora?")
    assert data["proposed_action"] == card["proposed_action"] and "vale assim que você confirmar" in data["message"]
    data = await talk.say("não", "update my profile", "what now?")
    assert data["state"] == "interview_income"


# ------------------------------------------------------------------------ 6. conversa fiada

SMALL_TALK = [("te amo", "affection"), ("I love you", "affection"), ("casa comigo", "affection"),
              ("do you love me?", "affection"), ("I'm nervous about this", "afraid"), ("tenho medo disso", "afraid"),
              ("vc é casado?", "personal"), ("are you married?", "personal"), ("quantos anos você tem?", "personal"),
              ("tenho medo de fazer besteira", "afraid"), ("e se eu errar?", "afraid"),
              ("I'm afraid of messing up", "afraid"), ("what if I make a mistake?", "afraid")]  # fmt: skip


@pytest.mark.parametrize(("text", "kind"), SMALL_TALK)
async def test_small_talk_gets_one_human_line_and_the_way_back(client: ChatClient, text: str, kind: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    line, can = (said(f"small_talk.{key}", data["locale"]) for key in (kind, "can"))
    assert data["message"] == f"{line}\n\n{can}"
    card = (await talk.say("quero 12 mil de limite"))["proposed_action"]
    data = await talk.say(text)
    assert data["message"].startswith(said(f"small_talk.{kind}", data["locale"])), data["message"]
    assert data["proposed_action"] == card and data["expects"] == "yes_no"


@pytest.mark.parametrize(
    ("text", "result"),
    [("quanto é 2+2", "2 + 2 = 4"), ("what's 10 x 5?", "10 x 5 = 50"), ("quanto é 7 dividido por 2?", "7 / 2 = 3,50"),
     ("how much is 9 minus 12", "9 - 12 = -3"), ("3*3=", "3 x 3 = 9"), ("2+2", "2 + 2 = 4")],
)  # fmt: skip
async def test_a_small_sum_is_done(client: ChatClient, text: str, result: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(text)
    assert data["message"].startswith(result) and data["proposed_action"] is None


@pytest.mark.parametrize(
    "text",
    ["10/12", "10/12?", "5-3", "01310-100?", "tenho medo de gastar demais", "I'm scared of raising my limit to 9000", "tenho medo de golpe",
     "I'd love you to raise my limit", "sou casado", "I am married", "quanto é 2 mil + 3 mil de limite?", "tenho medo de aumentar o limite"],
)  # fmt: skip
def test_near_misses_of_small_talk(text: str) -> None:
    assert small_talk.answer(text) is None


# ---------------------------------------------------------------- 7. quanto é isso em dólar


@pytest.mark.parametrize(
    ("before", "text", "converted"),
    [(["my limit"], "how much is that in dollars?", "R$ 8,000.00 = 1,600.00 USD"),
     (["my limit", "is that in dollars?"], "how much is that in dollars?", "R$ 8,000.00 = 1,600.00 USD"),
     (["my limit"], "convert that to pounds", "R$ 8,000.00 = 1,280.00 GBP"),
     (["hello"], "what's my limit in dollars?", "R$ 8,000.00 = 1,600.00 USD"),
     (["my limit", "how much is that in dollars?"], "and in euros?", "R$ 8,000.00 = 1,440.00 EUR"),
     (["raise my limit to 12000"], "how much is that in dollars?", "R$ 12,000.00 = 2,400.00 USD"),
     (["meu limite"], "quanto é isso em dólar?", "R$ 8.000,00 = 1.600,00 USD"),
     (["meu limite"], "e em euro?", "R$ 8.000,00 = 1.440,00 EUR"),
     (["oi"], "qual é o meu limite em dólar?", "R$ 8.000,00 = 1.600,00 USD")],
)  # fmt: skip
async def test_that_amount_is_converted_with_the_rate_and_its_time(
    client: ChatClient, before: list[str], text: str, converted: str
) -> None:
    talk = await talk_as(client)
    data = await talk.say(*before, text)
    message, locale = data["message"], data["locale"]
    assert message.startswith(converted), message
    assert re.search(r"1 BRL = 0[.,]\d+ (?:USD|EUR|GBP)", message)
    assert said("exchange.published", locale, timestamp="").split(":")[0] in message
    assert said("exchange.estimate", locale) in message


@pytest.mark.parametrize(
    ("before", "text", "starts"),
    [(["my limit"], "what's the dollar rate?", "1 USD = 5.00 BRL"), (["my limit"], "how much is a dollar?", "1 USD = 5.00 BRL"),
     (["my limit"], "how much is 100 dollars?", "100.00 USD = R$ 500.00"), (["meu limite"], "quanto está o dólar?", "1 USD = 5,00 BRL"),
     (["my limit", "thanks"], "how much is that in dollars?", "1 USD = 5.00 BRL")],
)  # fmt: skip
async def test_a_plain_rate_is_still_a_plain_rate(client: ChatClient, before: list[str], text: str, starts: str) -> None:
    data = await (await talk_as(client)).say(*before, text)
    assert data["message"].startswith(starts), data["message"]
    assert said("exchange.estimate", data["locale"]) not in data["message"]


# --------------------------------------------------------------- 8. o cifrão na entrevista


@pytest.mark.parametrize(
    ("answers", "amount"),
    [(["update my profile", "$4,500"], "R$ 4,500.00"), (["update my profile", "4500", "CLT", "$2,000"], "R$ 2,000.00"),
     (["atualizar perfil", "$ 4500"], "R$ 4.500,00")],
)  # fmt: skip
async def test_a_bare_dollar_sign_is_said_to_be_reais(client: ChatClient, answers: list[str], amount: str) -> None:
    talk = await talk_as(client)
    data = await talk.say(*answers)
    remark, question = data["message"].split("\n\n")
    assert amount in remark and remark.startswith(said("interview.read_in_reais", data["locale"], facts="").split(":")[0])
    assert question.endswith("?")


async def test_the_way_to_correct_the_dollar_sign_works(client: ChatClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("update my profile", "$4,500", "my income is 22 thousand")
    assert "R$ 22,000.00" in data["message"] and data["state"] == "interview_employment"


@pytest.mark.parametrize("answer", ["4500", "R$ 4,500", "4,500 reais"])
async def test_reais_need_no_remark(client: ChatClient, answer: str) -> None:
    talk = await talk_as(client)
    data = await talk.say("update my profile", answer)
    assert data["state"] == "interview_employment" and "R$" not in data["message"]


# ---------------------------------------------------------------- 9. câmbio com um cartão aberto


@pytest.mark.parametrize(
    ("ask", "rate", "yes"),
    [("raise my limit to 12000", "dollar rate", "yes"), ("quero 12 mil de limite", "quanto está o euro?", "sim")],
)  # fmt: skip
async def test_a_rate_with_a_card_open_goes_back_to_the_card(client: ChatClient, ask: str, rate: str, yes: str) -> None:
    talk = await talk_as(client)
    card = (await talk.say(ask))["proposed_action"]
    data = await talk.say(rate)
    assert "BRL" in data["message"] and said("exchange.another", data["locale"]) not in data["message"]
    assert data["pending_offer"] is None and data["proposed_action"] == card and data["expects"] == "yes_no"
    # E o "sim" que vem em seguida é do cartão.
    assert (await talk.say(yes))["decision"]["outcome"] == "approved"


async def test_a_rate_in_the_middle_of_the_interview_offers_the_way_back(client: ChatClient) -> None:
    talk = await talk_as(client)
    data = await talk.say("atualizar perfil", "8 mil", "CLT", "3 mil", "nenhum", "não", "quanto está o dólar?")
    assert said("exchange.another", "pt-BR") not in data["message"]
    assert data["pending_offer"] == {"intent": "interview"}


async def test_a_yes_to_the_question_of_another_subject_does_not_confirm(client: ChatClient) -> None:
    """O cartão ficou para trás e a última pergunta é outra: o "sim" é dela, e nada é gravado."""
    talk = await talk_as(client)
    card = (await talk.say("quero 12 mil de limite"))["proposed_action"]
    data = await talk.say("perdi o emprego")
    assert data["proposed_action"] == card and data["pending_offer"] == {"intent": "human_handoff"}
    await talk.say("sim")
    assert await talk.limit() == 8000 and await talk.decisions() == [] and len(await talk.cases()) == 1
    # Sem outra pergunta em aberto, um "sim" solto mostra o pedido de novo em vez de executá-lo.
    data = await talk.say("sim")
    assert "R$ 12.000,00" in data["message"] and data["decision"] is None
    assert (await talk.say("sim"))["decision"]["outcome"] == "approved"
