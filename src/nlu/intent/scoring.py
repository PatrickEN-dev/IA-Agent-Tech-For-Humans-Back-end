"""Aplica as pistas e as construções à mensagem, e anota em `Evidence` o que valeu.

Uma pista que casa ainda pode ser descartada: a oração recusa, fala de outra pessoa, comenta uma
mudança em vez de pedir. `score_clause` é a lista desses descartes, um por parágrafo, com a frase que
motivou cada um.
"""

import re

from src.country import get_country
from src.nlu import constructions, framing, lexicon
from src.nlu.constructions import ALREADY_ASKED, OTHER_LIMIT, Said
from src.nlu.fields import extract_currencies
from src.nlu.intent.change_requests import (
    FEARS_A_CUT,
    ONLY_TALKS_ABOUT,
    PAY_RISE,
    is_asked_for,
    is_just_talk,
)
from src.nlu.intent.cue import Mood
from src.nlu.intent.cues_en import CUES_EN, CUES_IN_DOLLARS
from src.nlu.intent.cues_pt import CUES_PT
from src.nlu.intent.evidence import CHANGES_SOMETHING, CHANGES_THE_LIMIT, REFUSABLE, Evidence
from src.nlu.intent.ownership import is_someone_elses
from src.nlu.intent.questions import is_question, is_question_clause, wants_something
from src.nlu.intent.refusals import refuses
from src.nlu.intent.vocabulary import ANY_NEGATION, LIMIT_WORD, LOWER, PROFILE_STATEMENT, RAISE
from src.nlu.text import clean, marked_clauses

_CUES = {"BR": [*CUES_PT, *CUES_EN], "US": [*CUES_PT, *CUES_EN, *CUES_IN_DOLLARS]}

# "Meu cartão não foi roubado" tranquiliza. Só a negação colada ao fato conta: "não sei se
# perdi meu cartão" continua urgente, porque aqui o erro caro é não atender.
_LOSS_DENIED = re.compile(
    r"(?<!\w)(?:nao|not|never|nunca) (?:(?:foi|fui|been|got|esta|quero|preciso|want to|need to|been) )?"
    r"(?:perdi|roubad\w+|roubaram|furtad\w+|clonad\w+|bloquear|bloqueia|bloqueie|travar|trava|trave"
    r"|congelar|congela|suspender|suspende|lose|lost|stolen|cloned|hacked|scammed|block|freeze|lock"
    r"|suspend|deactivate)(?!\w)"
)

_STARTS_IT = re.compile(r"(?:^| )(?:faz(?:er|emos)?|comec\w+|inici\w+|respond\w+|continu\w+|start|do|begin|take|resume)(?: (?:a|the|an|my|minha))? $")


def score_clause(
    clause: str, evidence: Evidence, mood: Mood, *, backs_off: bool
) -> None:
    refused = backs_off or refuses(clause)
    # "Pedi aumento ontem" conta um pedido feito; quem espera a resposta não pede de novo.
    only_talk = (
        ONLY_TALKS_ABOUT.search(clause) is not None or ALREADY_ASKED.search(clause) is not None
    )
    for cue in _CUES[get_country().code]:
        if cue.when not in (None, mood):
            continue
        match = cue.pattern.search(clause)
        if match is None:
            continue
        if cue.nameless and not is_asked_for(clause, match):
            continue
        if cue.strict and (mood == "asks" or ANY_NEGATION.search(clause[: match.end()])):
            continue
        if (cue.intent in REFUSABLE or cue.intent == "score_info") and is_someone_elses(clause, match.start()):
            continue
        # "Se baixarem meu limite eu fecho a conta" ameaça; não é um pedido de encerramento.
        if cue.intent == "unsupported_service" and only_talk and LIMIT_WORD.search(clause):
            continue
        # "Quem disse que eu quero mais limite?" não quer nem ver.
        if cue.intent == "credit_limit" and cue.weight > 1 and framing.is_told_or_supposed(clause, match.start()):
            continue
        # "As perguntas da entrevista são chatas" comenta; para começar uma é preciso querer ou perguntar.
        if cue.intent == "interview" and cue.weight == 2 and mood == "tells":
            before, after = clause[: match.start()], clause[match.end() :]
            if not (framing.has_a_lead_in(before) or _STARTS_IT.search(before) or framing.is_a_fragment(before, after)):
                continue
        # "Minha renda não mudou" e "quero aumento de salário" têm as palavras, e não a novidade.
        if cue.intent == "interview" and ANY_NEGATION.search(match.group()):
            continue
        if cue.intent == "request_increase" and LIMIT_WORD.search(clause) is None and PAY_RISE.search(clause):
            evidence.only_mentioned = True
            continue
        if (
            cue.intent in CHANGES_THE_LIMIT
            and not refused
            and cue.weight < 5
            and (not is_asked_for(clause, match) or (cue.intent == "decrease_limit" and FEARS_A_CUT.search(clause)))
        ):
            evidence.only_mentioned = True
            continue
        if cue.intent in CHANGES_SOMETHING and not refused:
            if only_talk and cue.intent in CHANGES_THE_LIMIT:
                evidence.only_mentioned = True
                continue
            if is_just_talk(cue.intent, clause, match, evidence.quoted):
                evidence.only_mentioned = True
                continue
        if cue.intent == "urgent_security" and _LOSS_DENIED.search(clause):
            continue
        terms = [term for term in match.groups() if term]
        # Peso 5 ou mais já tem a negação dentro ("não preciso de tanto limite").
        if refused and cue.intent in REFUSABLE and cue.weight < 5:
            evidence.refuse(cue.intent, terms)
        else:
            evidence.add(cue.intent, cue.weight, terms)


# "Não quero mais esse limite, abaixa": a ordem é o verbo sozinho, e o objeto ficou para trás.
_JUST_THE_VERB = re.compile(
    rf"(?:(?:entao|so|pode|podem|please|can you|could you|por favor|just|e|and) )*"
    rf"(?:(?P<up>{RAISE}|make it (?:bigger|higher|larger)|deixa (?:ele )?maior)|(?P<down>{LOWER}|make it (?:smaller|lower)|deixa (?:ele )?menor))"
    r"(?: (?:ai|it|isso|ele|esse|para mim|for me|please|por favor|logo|um pouco|a bit|a little|now|agora|entao|then))*"
)


def score_bare_orders(
    parts: list[str], whole: str, evidence: Evidence, *, backs_off: bool
) -> None:
    if backs_off or not LIMIT_WORD.search(whole) or OTHER_LIMIT.search(whole):
        return
    for clause in parts:
        if (order := _JUST_THE_VERB.fullmatch(clause)) and " " in whole:
            verb = order["up"] or order["down"]
            evidence.add("request_increase" if order["up"] else "decrease_limit", 3, [verb])


# "Meu score caiu ou eu li errado": no chat a alternativa pergunta sem precisar do "?".
_EITHER_OR = re.compile(r"(?<!\w)(?:ou (?:nao|eu|foi|e|esta|ainda)|or (?:not|am i|is it|did i|was it|no))(?!\w)")


def listen(text: str) -> list[Said]:
    """As orações com o que as construções precisam saber de cada uma."""
    return [
        Said(
            clause,
            asks=is_question_clause(clause, marked=marked) or _EITHER_OR.search(clause) is not None,
            marked=marked,
            ignored=is_someone_elses(clause, len(clause)) or refuses(clause),
        )
        for clause, marked in marked_clauses(text)
    ]


def score_constructions(said: list[Said], evidence: Evidence) -> None:
    """O que a mensagem pergunta. Motivo ganha de andamento, que ganha de consulta: "por que
    meu pedido foi negado?" tem as palavras dos três."""
    for intent, weight, terms in (
        ("explain_decision", 6, constructions.asks_the_reason(said)),
        ("urgent_security", 6, constructions.disowns_a_transaction(said)),
        ("request_status", 5, constructions.asks_the_progress(said)),
        ("my_data", 5, constructions.asks_about_my_data(said)),
        ("interview", 3, constructions.wants_to_update_the_profile(said)),
        ("unsupported_service", 3, constructions.wants_to_update_the_contact(said)),
        ("credit_limit", 5, constructions.asks_the_value_apart(said, score=False)),
        ("score_info", 5, constructions.asks_the_value_apart(said, score=True)),
        # A pergunta sobre o score que cita o aumento ("meu score cai se subir o limite?") é do score.
        ("score_info", 4 if constructions.the_question_is_the_score(said) else 3, constructions.asks_the_score(said)),
        ("credit_limit", 2, constructions.asks_the_limit(said)),
    ):
        if terms:
            evidence.add(intent, weight, list(terms))


_BODY_WEIGHT = lexicon.alternatives(r"(?:perder|perdi|diminuir|reduzir|controlar|ganhar|ganhei|baixar) (?:o |de |meu )?peso")

_ABOUT_A_RATE = lexicon.alternatives(
    r"cambio|cotacao|cotacoes|converter|converte|conversao|trocar|vale|valendo|valor|preco|taxa|quantos"
    r"|exchange|rates?|convert|conversion|price|worth|swap|how many"
)

# "Canadian dollars to brazilian reais".
_LONGEST_PAIR = 6

_ASKS_OWN_RATE = {
    code: lexicon.alternatives(words.asks_own_rate) for code, words in lexicon.DIALECTS.items()
}


def score_currencies(text: str, evidence: Evidence) -> None:
    request, country = extract_currencies(text), get_country()
    foreign = [code for code in request.codes if code != country.currency]
    # "ganho em dólar" conta uma renda; é a moeda sozinha que pergunta a cotação.
    whole = clean(text)
    names_its_own = _ASKS_OWN_RATE[country.code].search(whole) is not None
    own_rate = names_its_own and (is_question(text) or _ABOUT_A_RATE.search(whole) is not None)
    if not (foreign or request.unsupported or own_rate) or _BODY_WEIGHT.search(whole):
        return
    if PROFILE_STATEMENT.search(whole) and not is_question(text):
        return
    # "Se o dólar continuar subindo ninguém viaja" comenta a moeda; ninguém pediu a cotação.
    # "South african rand to dollars" não tem verbo nem é curta, e só pode ser uma conversão.
    is_pair = request.is_pair or (request.unsupported is not None and len(request.codes) > 0)
    only_a_pair = is_pair and len(whole.split()) <= _LONGEST_PAIR
    asks = only_a_pair or wants_something(text, whole) or _ABOUT_A_RATE.search(whole)
    weight = 2 if asks else 1
    evidence.add("exchange_rate", weight, list(request.codes) or [request.unsupported or ""])
