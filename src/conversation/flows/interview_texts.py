"""O que a entrevista diz ao cliente: a pergunta, a ajuda, o aviso do começo e o que foi entendido."""

from collections.abc import Sequence

from src.conversation.flows.interview_reading import MONEY_FIELDS, TOPIC, Guess, missing
from src.conversation.session import Session
from src.i18n import plural, t
from src.nlu import lexicon
from src.nlu.profile import MAX_DEPENDENTS, MAX_INCOME, FieldName, ProfileDraft
from src.nlu.text import clean
from src.services.decision_service import CreditStanding
from src.utils import clock
from src.utils.formatting import format_brl, format_date

# Por que um valor citado não serviu, e o que perguntar no lugar.
_PROBLEMS = {
    "too_low": "parser.value_too_low",
    "currency": "parser.value_in_reais",
    "period": "parser.value_monthly",
    "relative": "parser.value_total",
    "ambiguous": "parser.value_single",
}
_UNSURE = lexicon.alternatives(rf"{lexicon.UNCERTAIN}|varia|varies|it depends")


def paragraphs(parts: Sequence[str | None]) -> str:
    return "\n\n".join(part for part in parts if part)


def ask_for(name: FieldName) -> str:
    return t(f"interview.ask_{TOPIC[name]}")


def check_guess(guess: Guess) -> str:
    key = "guess_yearly" if guess.yearly else "guess_thousands"
    return t(f"interview.{key}", said=format_brl(guess.said), value=format_brl(guess.value))


def explain_problem(name: FieldName, heard: ProfileDraft) -> str:
    problem = heard.problems[name]
    if problem == "too_high":
        if name == "num_dependentes":
            return t("interview.too_many_dependents", maximum=MAX_DEPENDENTS)
        return t("interview.too_high", maximum=format_brl(MAX_INCOME))
    return t(_PROBLEMS.get(problem, f"parser.{TOPIC[name]}_{problem}"))


def explain_question(asked: FieldName, text: str) -> str:
    """A mensagem não respondeu: explica o que se espera, e não só repete a pergunta."""
    if asked == "tipo_emprego":
        return t("parser.employment_options")
    unsure = _UNSURE.search(clean(text)) is not None
    if asked in MONEY_FIELDS:
        return t(f"parser.{TOPIC[asked]}_{'unsure' if unsure else 'missing'}")
    return t(f"parser.{TOPIC[asked]}_{'explained' if unsure else 'missing'}")


def answer_doubt(topic: str, data: dict) -> str:
    if topic == "duration":
        return plural("interview.about.duration", len(missing(data)))
    return t(f"interview.about.{topic}")


def facts(data: dict, names: Sequence[str]) -> str:
    """As respostas em uma frase, para o cliente ver o que foi entendido e poder corrigir."""
    known = [_fact(name, data[name]) for name in names if data.get(name) is not None]
    if len(known) < 2:
        return "".join(known)
    return ", ".join(known[:-1]) + t("interview.and") + known[-1]


def _fact(name: str, value: object) -> str:
    if name == "tipo_emprego":
        return t(f"employment.{value}")
    if name == "tem_dividas":
        return t("interview.fact_with_debts" if value else "interview.fact_without_debts")
    if name == "num_dependentes":
        assert isinstance(value, int)
        return plural("interview.fact_dependents", value) if value else t("interview.fact_no_dependents")
    return t(f"interview.fact_{TOPIC[name]}", value=format_brl(value))  # type: ignore[index, arg-type]


def intro(standing: CreditStanding, session: Session, *, complete: bool) -> str:
    """O que a entrevista pode fazer por este cliente hoje, dito antes das perguntas."""
    if standing.next_interview_at:
        date = format_date(clock.to_br_date(standing.next_interview_at))
        return paragraphs([t("interview.intro_cooldown", date=date), reset_hint(session)])
    if not standing.interview_can_help:
        top = max(standing.ceiling, standing.client.limite_atual)
        return t("interview.intro_no_gain", top=format_brl(top))
    return t("interview.intro_complete" if complete else "interview.intro")


def reset_hint(session: Session) -> str | None:
    """Só a cópia de demonstração tem como recomeçar."""
    return t("interview.reset_hint") if session.sandboxed else None


def score_change(delta: int) -> str:
    if delta == 0:
        return t("interview.score_same")
    return plural(f"interview.score_{'up' if delta > 0 else 'down'}", abs(delta))
