"""A régua também tem que estar certa: um avaliador que se engana aprova qualquer coisa."""

import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "eval_intents", ROOT / "scripts" / "eval_intents.py"
)
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)


@pytest.mark.parametrize(
    ("slot", "expected", "found", "same"),
    [
        ("dependents", 0, False, False),  # `False == 0` em Python
        ("debts", False, False, True),
        ("dependents", None, 0, False),
        ("employment", "CLT", "MEI", False),
    ],
)
def test_slot_comparison_is_strict(slot: str, expected: object, found: object, same: bool) -> None:
    assert runner.slot_matches(slot, expected, found) is same


def test_an_amount_with_an_unexpected_period_is_wrong() -> None:
    """Acertar o número e errar que é por ano grava uma renda doze vezes maior."""
    yearly = runner.SLOT_READERS["amount"]("120 mil por ano")
    assert runner.slot_matches("amount", {"value": "120000", "period": "year"}, yearly)
    assert not runner.slot_matches("amount", "120000", yearly)


def test_refining_other_counts_only_for_the_legacy_labels() -> None:
    legacy = runner.Result("regras", legacy_labels=True)
    legacy.record("other", "urgent_security", "perdi meu cartão")
    assert (legacy.accuracy, legacy.strict_accuracy) == (1.0, 0.0)

    current = runner.Result("regras")
    current.record("other", "urgent_security", "perdi meu cartão")
    assert current.accuracy == 0.0


def test_the_report_does_not_print_holdout_sentences() -> None:
    """Ver a frase que errou é o primeiro passo para escrever a regra dela."""
    report = runner.run_all()
    holdouts = [suite for suite in report["suites"] if suite["role"] == "holdout"]
    assert [(suite["file"], suite["lang"], suite["total"]) for suite in holdouts] == [
        ("intents_blind_2.jsonl", "pt-BR", 60),
        ("intents_blind_2.jsonl", "en", 60),
        ("intents_blind_3.jsonl", "pt-BR", 110),
        ("intents_blind_3.jsonl", "en", 110),
    ]
    assert all(suite["misses"] is None for suite in holdouts)

    validation = [suite for suite in report["suites"] if suite["role"] == "validation"]
    assert [(suite["file"], suite["total"]) for suite in validation] == [("pool_val.jsonl", 160)] * 2
    assert all(suite["misses"] is None for suite in validation)


def test_a_score_question_has_its_own_label_in_the_older_sets() -> None:
    """A troca acontece em um lugar só, e a conta com o rótulo do arquivo continua à vista."""
    assert runner.current_label("qual meu score?", "credit_limit") == "score_info"
    assert runner.current_label("meu score e meu limite", "credit_limit") == "credit_limit"
    assert runner.current_label("como melhoro meu score?", "interview") == "interview"

    result = runner.Result("regras")
    result.record("score_info", "score_info", "qual meu score?", "credit_limit")
    assert (result.accuracy, result.strict_accuracy) == (1.0, 0.0)


def test_too_many_wrong_labels_fail_a_set_that_is_above_its_floor() -> None:
    cases = [runner.Case("oi", "greeting"), runner.Case("aumenta", "other")]
    result = runner.Result("regras")
    result.record("greeting", "greeting", "oi")
    result.record("other", "request_increase", "aumenta")
    suite = runner.Suite("x.jsonl", "pt-BR", "development", floor=50)
    strict = runner.Suite("x.jsonl", "pt-BR", "development", floor=50, wrong_ceiling=10)
    assert runner.suite_report(suite, cases, result, [])["passed"]
    assert not runner.suite_report(strict, cases, result, [])["passed"]


def test_every_set_is_above_its_floor() -> None:
    report = runner.run_all()
    below = [suite["file"] for suite in report["suites"] if not suite["passed"]]
    assert below == []
    assert report["slots"]["passed"]


def test_the_published_report_matches_the_code() -> None:
    """A página "como funciona" mostra este arquivo. Mudou uma regra ou uma frase:
    `python scripts/eval_intents.py --all --report evals/report.json`."""
    published = json.loads((ROOT / "evals" / "report.json").read_text(encoding="utf-8"))
    assert published == json.loads(json.dumps(runner.run_all(), ensure_ascii=False))


def test_holdout_sentences_are_not_in_the_development_sets() -> None:
    """O `blind_3` foi escrito por quem nunca viu este repositório, e autores diferentes escrevem "yes",
    "tchau" e "whats my score" igual. Ali a coincidência é honesta, e `unseen` já a desconta."""

    def texts(names: list[str]) -> set[str]:
        return {case.text.lower() for name in names for case in runner.load_cases(ROOT / "evals" / name)}

    development = [suite.file for suite in runner.SUITES if suite.role == "development"]
    holdout = [suite.file for suite in runner.SUITES if suite.role == "holdout"]
    independent = ["intents_blind_3.jsonl"]
    assert texts(development) & texts([name for name in holdout if name not in independent]) == set()
    repeated = texts(development) & texts(independent)
    assert len(repeated) <= 0.2 * len(texts(independent)), repeated


def test_a_paraphrase_of_a_development_sentence_is_not_unseen() -> None:
    """O conjunto cego acertava "bolo de banana" porque a regra nasceu de "bolo de cenoura"."""
    texts = ["me passa uma receita de bolo de banana", "vocês financiam carro?", "manda um pix pra ela"]
    cases = [runner.Case(text, "other") for text in texts]
    result = runner.Result("regras")
    for text in texts:
        result.record("other", "other" if "pix" in text or "bolo" in text else "thanks", text)
    seen = [runner._content("me passa uma receita de bolo de cenoura")]
    assert runner.unseen_score(cases, result, seen) == {"total": 2, "correct": 1, "accuracy": 0.5}


@pytest.mark.parametrize(
    "document",
    ["README.md", "README.pt-BR.md", "README-RECRUTADOR.md", "docs/DOCUMENTACAO-TECNICA.md"],
)
def test_the_documents_quote_the_numbers_of_the_report(document: str) -> None:
    """Um deles anunciava 83,3% em "frases reservadas" que já tinham sido lidas."""
    text = (ROOT / document).read_text(encoding="utf-8").replace(",", ".")
    report = json.loads((ROOT / "evals" / "report.json").read_text(encoding="utf-8"))
    blind = [suite for suite in report["suites"] if suite["role"] == "holdout"]
    assert blind
    scores = [*blind, *(suite["unseen"] for suite in blind)]
    if document != "README-RECRUTADOR.md":  # este só cita o conjunto cego
        main = ("intents.jsonl", "intents_en.jsonl")
        scores += [suite for suite in report["suites"] if suite["file"] in main]
    for score in scores:
        quoted = rf"(?<!\d){score['correct']}(?:/| of | de ){score['total']}(?!\d)"
        assert re.search(quoted, text), quoted
        # Pela contagem: `accuracy` já vem arredondada, e 28 de 34 virava 82,3% em vez de 82,4%.
        share = f"{score['correct'] / score['total']:.1%}"
        assert share.replace("100.0%", "100%") in text
