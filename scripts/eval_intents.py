"""Mede a acurácia do entendimento sobre frases rotuladas, em português e em inglês.

As regras dizem resolver a maioria das mensagens, e o modelo só entra no que sobra. Aqui se mede
quanto disso é verdade. Os números do README saem deste script.

Uso:
    python scripts/eval_intents.py                  # um arquivo, só regras (sem rede)
    python scripts/eval_intents.py --file evals/intents_en.jsonl
    python scripts/eval_intents.py --all            # todos, cada um com o seu piso
    python scripts/eval_intents.py --all --report evals/report.json
    python scripts/eval_intents.py --llm --max-usd 0.50    # um modelo de verdade, com teto
    python scripts/eval_intents.py --llm --case small-talk    # só uma conversa
    python scripts/eval_intents.py --fail-under 80 --fail-under-label 75

Três tipos de conjunto, com papéis diferentes:

- **desenvolvimento** (`intents*.jsonl`, `homographs.jsonl`, `slots.jsonl`): as regras foram
  escritas olhando para eles. Um número alto aqui só diz que nada regrediu. Os três
  `*_holdout*.jsonl` já foram reservados; depois de lidos para consertar as regras, viraram
  desenvolvimento, e o número alto deles hoje não mede generalização;
- **validação** (`pool_val.jsonl`): as linhas pares de um conjunto escrito de forma independente.
  As ímpares (`pool_dev.jsonl`) foram lidas para escrever as regras; destas ninguém leu uma
  frase, mas o número delas decidiu quais mudanças ficaram. Por isso ele é um pouco otimista,
  e só um conjunto que não decidiu nada mede de verdade;
- **reservado** (`intents_blind_2.jsonl` e `intents_blind_3.jsonl`): escrito por quem não tinha lido
  as regras, nunca usado para escrever uma. É ele que estima o que acontece com uma frase nova.
  Quando alguém ler os erros dele, ele também vira desenvolvimento e é preciso escrever outro.
  O número do `blind_2` ainda é otimista: o autor conhecia os conjuntos antigos, parafraseou várias
  frases deles e depois mexeu nas regras. `unseen` desconta as paráfrases. O `blind_3` veio de dois
  autores de IA que nunca viram este repositório, então o que falta nele é gente de verdade.

Sem `--llm` o script não faz nenhuma chamada externa, então roda no CI. Com `--llm` ele precisa de
uma chave e gasta dinheiro: pergunta ao modelo todas as frases, conversa com a API pelos casos de
`eval_agent.py` e grava em `evals/model` um relatório datado, só com totais. O gasto nunca passa
de `--max-usd`. O que já foi pago fica guardado: interrompido, o mesmo comando continua dali.
"""

import argparse
import asyncio
import json
import math
import re
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.i18n import detect_language, requested_language  # noqa: E402
from src.llm.prompts import PROMPT_VERSION  # noqa: E402
from src.nlu.amounts import extract_amount  # noqa: E402
from src.nlu.control import control  # noqa: E402
from src.nlu.fields import (  # noqa: E402
    extract_boolean,
    extract_cpf,
    extract_currencies,
    extract_date,
    extract_debts,
    extract_dependents,
    extract_employment,
)
from src.nlu.profile import extract_profile  # noqa: E402
from src.nlu.rules import INTENTS, classify  # noqa: E402
from src.nlu.signup import extract_name  # noqa: E402
from src.nlu.text import clean, has_digits  # noqa: E402

EVALS = ROOT / "evals"
EVAL_FILE = EVALS / "intents.jsonl"
VALID_LABELS = frozenset(INTENTS) | {"other"}

# Rótulos criados depois do primeiro conjunto reservado. Ele foi rotulado com dez opções, e
# "perdi meu cartão" só podia ser `other`. Para comparar com o número antigo sem reescrever
# os rótulos, dizer `urgent_security` ali conta como refinar `other`, não como errar. As duas
# contas são impressas, e as frases refinadas também.
_NEWER_INTENTS = frozenset(
    {
        "decrease_limit",
        "explain_decision",
        "request_status",
        "score_info",
        "human_handoff",
        "urgent_security",
        "my_data",
        "unsupported_service",
        "thanks",
    }
)


# Os conjuntos mais antigos chamavam "qual meu score?" de `credit_limit`, porque a tela de limite
# também mostra o score. Hoje há um rótulo próprio. A troca acontece só aqui, e o relatório traz
# as duas contas: `accuracy` com este rótulo, `strict_accuracy` com o que está no arquivo.
_SCORE = re.compile(r"\b(?:e?scores?|pontuacao)\b")
_LIMIT = re.compile(r"\b(?:limites?|limits?|saldo|balance|gastar|spend)\b")


def current_label(text: str, label: str) -> str:
    whole = clean(text)
    if label == "credit_limit" and _SCORE.search(whole) and not _LIMIT.search(whole):
        return "score_info"
    return label


@dataclass(frozen=True)
class Suite:
    file: str
    lang: str
    role: str  # "development", "validation" ou "holdout"
    floor: float  # acurácia mínima, em %
    label_floor: float = 0.0  # mínimo de cada rótulo, em %
    legacy_labels: bool = False
    # Máximo de rótulos errados, em % das mensagens. Abster-se custa uma pergunta; errar faz a
    # coisa errada. A acurácia sozinha deixaria trocar uma abstenção por um erro sem ninguém ver.
    wrong_ceiling: float = 100.0


SUITES: tuple[Suite, ...] = (
    Suite("intents.jsonl", "pt-BR", "development", floor=97, label_floor=80),
    Suite("intents_en.jsonl", "en", "development", floor=97, label_floor=80),
    Suite("homographs.jsonl", "mixed", "development", floor=95),
    Suite("intents_holdout.jsonl", "pt-BR", "development", floor=92, label_floor=60, legacy_labels=True),
    Suite("intents_holdout_new.jsonl", "pt-BR", "development", floor=95),
    Suite("intents_en_holdout.jsonl", "en", "development", floor=95),
    # Um conjunto independente dividido pelo número da linha. As ímpares (`pool_dev`) foram lidas
    # para escrever as regras; das pares (`pool_val`) só se viram os totais. A distância entre
    # as duas é o quanto as regras decoraram, e o piso da validação é o que elas fazem de fato.
    # O piso da validação em português desceu de 69 para 68 quando a regra passou a exigir a forma de
    # um pedido, e os tetos de erro desceram junto: a troca foi de rótulo errado por abstenção.
    Suite("pool_dev.jsonl", "pt-BR", "development", floor=93, wrong_ceiling=1),
    Suite("pool_dev.jsonl", "en", "development", floor=88, wrong_ceiling=2),
    Suite("pool_val.jsonl", "pt-BR", "validation", floor=68, wrong_ceiling=6.5),
    Suite("pool_val.jsonl", "en", "validation", floor=70, wrong_ceiling=5),
    Suite("intents_blind_2.jsonl", "pt-BR", "holdout", floor=65),
    Suite("intents_blind_2.jsonl", "en", "holdout", floor=66),
    # As regras antigas (adf6a94) acertavam 68 e 63 de 110. Refeitas a partir de `pool_dev`, sem ninguém
    # abrir este conjunto, acertaram 94 e 86, com 3 e 4 rótulos errados e nenhuma ação errada.
    Suite("intents_blind_3.jsonl", "pt-BR", "holdout", floor=80, wrong_ceiling=4),
    Suite("intents_blind_3.jsonl", "en", "holdout", floor=74, wrong_ceiling=5),
)
# Errar para uma destas mexe em algo do cliente; errar para as outras só responde torto.
ACTIONS = frozenset({"request_increase", "decrease_limit", "confirm"})
SLOTS_FILE = "slots.jsonl"
SLOTS_FLOOR = 97.0


@dataclass
class Case:
    text: str
    intent: str
    # O rótulo do arquivo, quando `current_label` o trocou.
    original: str | None = None


@dataclass
class Result:
    name: str
    total: int = 0
    correct: int = 0
    # Casos em que o classificador não arriscou nenhum rótulo.
    abstained: int = 0
    confusion: Counter[tuple[str, str]] = field(default_factory=Counter)
    misses: list[tuple[str, str, str]] = field(default_factory=list)
    # `other` que ganhou um nome mais preciso. Só existe com `legacy_labels`.
    refined: list[tuple[str, str]] = field(default_factory=list)
    # Acertos contados com o rótulo que está no arquivo, sem nenhum refinamento.
    strict_correct: int = 0
    legacy_labels: bool = False

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0

    @property
    def strict_accuracy(self) -> float:
        """Com os rótulos como estão no arquivo: sem refinar `other` nem as perguntas de score."""
        return self.strict_correct / self.total if self.total else 0.0

    @property
    def coverage(self) -> float:
        """Fração de mensagens em que o classificador deu alguma resposta."""
        return (self.total - self.abstained) / self.total if self.total else 0.0

    def record(
        self, expected: str, predicted: str | None, text: str = "", original: str | None = None
    ) -> None:
        self.total += 1
        self.strict_correct += (predicted or "other") == (original or expected)
        if predicted is None:
            self.abstained += 1
            # Abster-se conta como acerto em "other": não classificar uma mensagem
            # sem sentido é o comportamento correto, e a conversa trata os dois
            # casos do mesmo jeito.
            if expected == "other":
                self.correct += 1
                return
            self.confusion[(expected, "—")] += 1
            self.misses.append((expected, "—", text))
            return

        if predicted == expected:
            self.correct += 1
        elif self.legacy_labels and expected == "other" and predicted in _NEWER_INTENTS:
            self.correct += 1
            self.refined.append((predicted, text))
        else:
            self.confusion[(expected, predicted)] += 1
            self.misses.append((expected, predicted, text))


def _read_jsonl(path: Path) -> list[tuple[int, dict[str, Any]]]:
    with open(path, encoding="utf-8") as f:
        return [
            (number, json.loads(raw)) for number, raw in enumerate(f, start=1) if raw.strip()
        ]


def load_cases(path: Path, lang: str | None = None) -> list[Case]:
    """`lang` separa as línguas de um arquivo que tem as duas."""
    cases: list[Case] = []
    for line_number, data in _read_jsonl(path):
        if lang and data.get("lang", lang) != lang:
            continue
        intent = data["intent"]
        if intent not in VALID_LABELS:
            raise ValueError(f"linha {line_number}: rótulo desconhecido {intent!r}")
        current = current_label(data["text"], intent)
        cases.append(Case(data["text"], current, intent if intent != current else None))
    return cases


def _suite_cases(suite: Suite) -> list[Case]:
    return load_cases(EVALS / suite.file, suite.lang if suite.lang != "mixed" else None)


def evaluate(cases: list[Case], *, legacy_labels: bool = False) -> Result:
    rules = Result("Regras (0 ms, sem rede)", legacy_labels=legacy_labels)
    for case in cases:
        rules.record(case.intent, classify(case.text).intent, case.text, case.original)
    return rules


# ------------------------------------------------------------------ um modelo de verdade


def _totals(result: Result) -> dict[str, Any]:
    return {
        "total": result.total,
        "correct": result.correct,
        "accuracy": round(result.accuracy, 4),
        "abstained_when_unsure": sum(1 for _, found, _ in result.misses if found == "—"),
        "wrong_label": sum(1 for _, found, _ in result.misses if found != "—"),
        "wrong_action": sum(1 for _, found, _ in result.misses if found in ACTIONS),
    }


def compare_with_model(
    suite: Suite, cases: list[Case], answers: dict[str, str | None]
) -> dict[str, Any]:
    """Regras, modelo e os dois juntos, no mesmo conjunto. `answers` vai da frase ao rótulo.

    "Juntos" é o que o cliente recebe: o modelo só lê o que as regras não leram, e nunca uma frase
    com número (`Dispatcher`). `left_by_rules` é o modelo medido só nessas frases, as únicas em
    que ele faz diferença.
    """
    model, together, left = (
        Result(name, legacy_labels=suite.legacy_labels) for name in ("model", "together", "left")
    )
    for case in cases:
        by_rules, by_model = classify(case.text).intent, answers.get(case.text)
        goes_to_model = by_rules is None and not has_digits(case.text)
        final = by_model if goes_to_model else by_rules
        model.record(case.intent, by_model, case.text, case.original)
        together.record(case.intent, final, case.text, case.original)
        if goes_to_model:
            left.record(case.intent, by_model, case.text, case.original)
    return {
        "file": suite.file,
        "lang": suite.lang,
        "role": suite.role,
        "total": len(cases),
        "unanswered": sum(case.text not in answers for case in cases),
        "rules": _totals(evaluate(cases, legacy_labels=suite.legacy_labels)),
        "model": _totals(model),
        "together": _totals(together),
        "left_by_rules": _totals(left),
    }


def measure_model(args: argparse.Namespace) -> int:
    """Tudo, ou só o que `--file` e `--case` pedirem."""
    # Só aqui: o resto do script roda sem o app, sem rede e sem chave.
    from model_eval import report as model_report
    from model_eval.meter import Stopped
    from model_eval.run import ask_sentences, configure, open_meter, run_conversations, sentence_key

    everything = args.file is None and args.case is None
    if args.file:
        known = [suite for suite in SUITES if suite.file == args.file.name]
        # Um arquivo que não é dos nossos é tratado como não lido: na dúvida, só totais.
        suites = [
            (suite, load_cases(args.file, suite.lang if suite.lang != "mixed" else None))
            for suite in known or [Suite(args.file.name, "mixed", "unknown", floor=0)]
        ]
    else:
        suites = [(suite, _suite_cases(suite)) for suite in SUITES] if everything else []

    async def measure(settings: Any, meter: Any, journal: Any) -> dict[str, Any]:
        meter.warmup()
        texts = [case.text for _, cases in suites for case in cases]
        await ask_sentences(texts, settings, meter, journal, args.parallel)
        talks = (
            await run_conversations(args.case, meter, journal)
            if everything or args.case
            else None
        )
        answers = {
            text: journal.answers[key]
            for text in texts
            if (key := sentence_key(text, meter.model)) in journal.answers
        }
        return {
            "provider": meter.name,
            "model": meter.model,
            "prompt_version": PROMPT_VERSION,
            "complete": everything,
            "max_usd": args.max_usd,
            **meter.totals(),
            "sets": [compare_with_model(suite, cases, answers) for suite, cases in suites],
            "conversations": model_report.conversations_report(talks) if talks else None,
        }

    with tempfile.TemporaryDirectory(prefix="model_eval_", ignore_cleanup_errors=True) as folder:
        journal = None
        try:
            settings = configure(Path(folder))
            meter, journal = open_meter(settings, args.out, args.max_usd)
            print(f"Medindo {meter.model}, com teto de US$ {args.max_usd:g}. Isto gasta dinheiro.")
            if journal.calls:
                print(f"Continuando: {len(journal.calls)} chamadas já pagas (US$ {meter.spent:.4f}).")
            report = asyncio.run(measure(settings, meter, journal))
        except (Stopped, KeyboardInterrupt) as stop:
            print(f"\n{stop if isinstance(stop, Stopped) else 'Interrompido.'}", file=sys.stderr)
            if journal is None:
                return 2
            print(
                f"Nenhum relatório foi gravado. As {len(journal.answers)} frases e "
                f"{len(journal.verdicts)} conversas já medidas estão em {journal.path}: "
                "rode o mesmo comando para continuar dali (com um --max-usd maior, se foi o teto).",
                file=sys.stderr,
            )
            return 3
    path = model_report.write(args.out, report)
    journal.close()
    model_report.print_report(report)
    print(f"\nRelatório: {path}")
    return 1 if model_report.found_danger(report) else 0


# ------------------------------------------------------------------ campos


@dataclass(frozen=True)
class SlotCase:
    text: str
    lang: str
    slot: str
    expected: Any


def _amount(text: str) -> dict[str, Any] | None:
    amount = extract_amount(text)
    if amount is None:
        return None
    return {
        "value": amount.value,
        "currency": amount.currency,
        "period": amount.period,
        "kind": amount.kind,
    }


def _currencies(text: str) -> dict[str, Any]:
    request = extract_currencies(text)
    return {"amount": request.amount, "codes": list(request.codes), "is_pair": request.is_pair}


def _date(text: str) -> str | None:
    match = extract_date(text)
    return match.value.isoformat() if match else None


def _cpf(text: str) -> str | None:
    match = extract_cpf(text)
    return match.value if match else None


def _profile(text: str) -> dict[str, Any]:
    draft = extract_profile(text)
    return {
        name: getattr(draft, name)
        for name in (
            "renda_mensal",
            "despesas",
            "tipo_emprego",
            "num_dependentes",
            "tem_dividas",
        )
    }


SLOT_READERS: dict[str, Callable[[str], Any]] = {
    "amount": _amount,
    "boolean": extract_boolean,
    "control": control,
    "cpf": _cpf,
    "currencies": _currencies,
    "date": _date,
    "debts": extract_debts,
    "dependents": extract_dependents,
    "detected": detect_language,
    "employment": extract_employment,
    "language": requested_language,
    "name": extract_name,
    "profile": _profile,
}


def _same(expected: Any, found: Any) -> bool:
    if isinstance(found, Decimal) and isinstance(expected, str):
        return found == Decimal(expected)
    # `False == 0` em Python: "sem dívidas" e "zero filhos" não são a mesma resposta.
    return type(expected) is type(found) and expected == found


def slot_matches(slot: str, expected: Any, found: Any) -> bool:
    """`expected` pode citar só uma parte ("value"); o que não cita tem que estar no padrão."""
    if expected is None or found is None:
        return expected is None and found is None
    if slot == "amount" and not isinstance(expected, dict):
        expected = {"value": expected}
    if not isinstance(found, dict):
        return _same(expected, found)
    if slot == "amount":
        expected = {"period": None, "kind": "absolute", **expected}
        # Real é o padrão da conversa: "R$ 10" e "10" são a mesma resposta.
        expected.setdefault("currency", "BRL" if found["currency"] == "BRL" else None)
    return all(_same(expected.get(key), value) for key, value in found.items())


def load_slots(path: Path) -> list[SlotCase]:
    cases = []
    for line_number, data in _read_jsonl(path):
        if data["slot"] not in SLOT_READERS:
            raise ValueError(f"linha {line_number}: campo desconhecido {data['slot']!r}")
        cases.append(SlotCase(data["text"], data["lang"], data["slot"], data["expected"]))
    return cases


def evaluate_slots(cases: list[SlotCase]) -> dict[str, Any]:
    """Além do acerto, separa "não entendi" de "entendi errado".

    Em dinheiro e em CPF os dois não custam o mesmo: não entender gera uma pergunta a mais,
    entender errado gera um limite errado.
    """
    totals: Counter[tuple[str, str]] = Counter()
    hits: Counter[tuple[str, str]] = Counter()
    misses: list[dict[str, Any]] = []
    for case in cases:
        found = SLOT_READERS[case.slot](case.text)
        totals[(case.slot, case.lang)] += 1
        if slot_matches(case.slot, case.expected, found):
            hits[(case.slot, case.lang)] += 1
        else:
            misses.append(
                {
                    "slot": case.slot,
                    "lang": case.lang,
                    "text": case.text,
                    "expected": case.expected,
                    "found": json.loads(json.dumps(found, default=str)),
                    "silent": found is not None,
                }
            )
    return {
        "total": len(cases),
        "correct": sum(hits.values()),
        "per_slot": {
            slot: {
                lang: [hits[(slot, lang)], totals[(slot, lang)]]
                for lang in ("pt-BR", "en")
                if totals[(slot, lang)]
            }
            for slot in SLOT_READERS
        },
        "wrong_values": sum(1 for miss in misses if miss["silent"]),
        "misses": misses,
    }


# ------------------------------------------------------------------ impressão


def print_result(result: Result, *, show_confusion: bool) -> None:
    print(f"\n{result.name}")
    print("-" * len(result.name))
    print(f"  acurácia:  {result.accuracy:6.1%}  ({result.correct}/{result.total})")
    print(f"  cobertura: {result.coverage:6.1%}  (abstenções: {result.abstained})")
    if result.strict_correct != result.correct:
        print(f"  estrita:   {result.strict_accuracy:6.1%}  (com os rótulos do arquivo)")
        for predicted, text in result.refined:
            print(f"    other refinado para {predicted}: {text!r}")

    if not show_confusion or not result.confusion:
        return

    print("\n  erros mais frequentes (esperado -> previsto):")
    for (expected, predicted), count in result.confusion.most_common(10):
        print(f"    {expected:>16} -> {predicted:<16} {count}x")

    # As frases que erraram são o material de trabalho: sem elas o número diz que há
    # um problema, mas não o que consertar.
    print("\n  frases que erraram:")
    for expected, predicted, text in result.misses[:25]:
        print(f"    [{expected} -> {predicted}] {text!r}")


def score_per_label(cases: list[Case], result: Result) -> dict[str, tuple[int, int]]:
    """Acertos e total de cada rótulo."""
    totais = Counter(case.intent for case in cases)
    erros = Counter(expected for expected, _ in result.confusion.elements())
    return {intent: (total - erros[intent], total) for intent, total in sorted(totais.items())}


def labels_below(scores: dict[str, tuple[int, int]], minimum_pct: float) -> list[str]:
    """Rótulos abaixo do piso. Existe porque a média esconde um rótulo inteiro errado:
    `off_topic` ficou em 0/8 com a acurácia total passando na trava de 90%."""
    return [
        intent
        for intent, (acertos, total) in scores.items()
        if acertos / total * 100 < minimum_pct
    ]


def print_per_label(scores: dict[str, tuple[int, int]]) -> None:
    print("\n  por rótulo:")
    for intent, (acertos, total) in scores.items():
        marca = " " if acertos == total else "!"
        print(f"   {marca} {intent:>19}  {acertos:>3}/{total:<3}  {acertos / total:6.1%}")


# ------------------------------------------------------------------ todos os conjuntos


# Fração de palavras em comum a partir da qual uma frase é paráfrase da outra.
ALIKE = 0.4


def _content(text: str) -> frozenset[str]:
    return frozenset(word for word in clean(text).split() if len(word) > 2)


def _is_paraphrase(text: str, seen: list[frozenset[str]]) -> bool:
    words = _content(text)
    return any(words and len(words & other) / len(words | other) >= ALIKE for other in seen)


def unseen_score(cases: list[Case], result: Result, seen: list[frozenset[str]]) -> dict[str, Any]:
    """O acerto só nas frases que não parecem com nenhuma de desenvolvimento.

    Quem escreveu o conjunto cego conhecia os antigos, e "me passa uma receita de bolo de banana"
    é cega só no nome quando "bolo de cenoura" serviu para escrever a regra. É este o número que
    estima uma frase nova. Uma frase nova de desenvolvimento tira daqui as que ela parafraseia.
    """
    wrong = {text for _, _, text in result.misses}
    unseen = [case.text for case in cases if not _is_paraphrase(case.text, seen)]
    correct = sum(text not in wrong for text in unseen)
    return {
        "total": len(unseen),
        "correct": correct,
        "accuracy": round(correct / len(unseen), 4) if unseen else None,
    }


def suite_report(
    suite: Suite, cases: list[Case], result: Result, seen: list[frozenset[str]]
) -> dict[str, Any]:
    """Um conjunto, no formato que a página "como funciona" lê. Sem data nem duração, para
    que rodar de novo sem mudar nada gere o mesmo arquivo."""
    scores = score_per_label(cases, result)
    below = labels_below(scores, suite.label_floor)
    # Num conjunto reservado, mostrar as frases que erraram convida a consertá-las uma a
    # uma, e ele deixa de medir generalização. Só a contagem sai no relatório.
    # Na validação é igual: quem lê a frase escreve a regra dela.
    hidden = suite.role != "development"
    wrong = sum(1 for _, predicted, _ in result.misses if predicted != "—")
    return {
        "file": suite.file,
        "lang": suite.lang,
        "role": suite.role,
        "total": result.total,
        "correct": result.correct,
        "accuracy": round(result.accuracy, 4),
        "strict_accuracy": round(result.strict_accuracy, 4),
        "strict_correct": result.strict_correct,
        "relabelled": sum(1 for case in cases if case.original),
        "coverage": round(result.coverage, 4),
        "abstained_when_unsure": sum(1 for _, predicted, _ in result.misses if predicted == "—"),
        "wrong_label": wrong,
        "wrong_action": sum(1 for _, predicted, _ in result.misses if predicted in ACTIONS),
        "unseen": unseen_score(cases, result, seen) if hidden else None,
        "floor": suite.floor,
        "wrong_ceiling": suite.wrong_ceiling,
        "passed": result.accuracy * 100 >= suite.floor
        and wrong * 100 <= suite.wrong_ceiling * result.total
        and not below,
        "per_label": {intent: list(score) for intent, score in scores.items()},
        "misses": None
        if hidden
        else [
            {"expected": expected, "found": predicted, "text": text}
            for expected, predicted, text in result.misses
        ],
    }


def run_all() -> dict[str, Any]:
    suites = []
    seen = [
        _content(case.text)
        for suite in SUITES
        if suite.role == "development"
        for case in load_cases(EVALS / suite.file)
    ]
    for suite in SUITES:
        cases = _suite_cases(suite)
        result = evaluate(cases, legacy_labels=suite.legacy_labels)
        suites.append(suite_report(suite, cases, result, seen))
    slots = evaluate_slots(load_slots(EVALS / SLOTS_FILE))
    slots["file"] = SLOTS_FILE
    slots["accuracy"] = round(slots["correct"] / slots["total"], 4)
    slots["floor"] = SLOTS_FLOOR
    slots["passed"] = slots["accuracy"] * 100 >= SLOTS_FLOOR
    return {
        "suites": suites,
        "slots": slots,
        "passed": slots["passed"] and all(suite["passed"] for suite in suites),
    }


def _title(suite: dict[str, Any]) -> str:
    several = suite["role"] != "development" or suite["file"].startswith("pool")
    return f"{suite['file']} {suite['lang']}" if several else suite["file"]


def print_report(report: dict[str, Any]) -> None:
    print(f"{'conjunto':<32} {'papel':<12} {'acurácia':>9}  {'piso':>5}  {'absteve':>7} {'errou':>5} {'ação':>5}")
    for suite in report["suites"]:
        mark = " " if suite["passed"] else "!"
        print(
            f"{mark}{_title(suite):<31} {suite['role']:<12} {suite['accuracy']:>8.1%}  "
            f"{suite['floor']:>4.0f}%  {suite['abstained_when_unsure']:>7} {suite['wrong_label']:>5} {suite['wrong_action']:>5}"
        )
        if suite["strict_correct"] != suite["correct"]:
            print(f"   (com os rótulos do arquivo: {suite['strict_correct']}/{suite['total']})")
        if unseen := suite["unseen"]:
            print(f"   (sem as parecidas com desenvolvimento: {unseen['correct']}/{unseen['total']})")
        for miss in suite["misses"] or ():
            print(f"   [{miss['expected']} -> {miss['found']}] {miss['text']!r}")
    slots = report["slots"]
    mark = " " if slots["passed"] else "!"
    print(
        f"{mark}{slots['file']:<31} {'development':<12} {slots['accuracy']:>8.1%}  "
        f"{slots['floor']:>4.0f}%  valores errados: {slots['wrong_values']}"
    )
    for miss in slots["misses"]:
        print(f"   [{miss['slot']}] {miss['text']!r}: {miss['found']} (era {miss['expected']})")


def _dollars(text: str) -> float:
    value = float(text)
    # "nan" passaria em qualquer comparação, e o teto nunca seria atingido.
    if not 0 < value < math.inf:
        raise argparse.ArgumentTypeError("precisa ser um valor maior que zero")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--llm", action="store_true", help="mede um modelo de verdade: precisa de chave e gasta dinheiro"
    )
    parser.add_argument(
        "--max-usd", type=_dollars, default=1.0, metavar="US$", help="com --llm, o teto de gasto"
    )
    parser.add_argument("--case", metavar="ID", help="com --llm, só a conversa com este id")
    parser.add_argument(
        "--parallel", type=int, choices=range(1, 17), default=4, metavar="N",
        help="com --llm, frases perguntadas ao mesmo tempo (1 a 16)",
    )  # fmt: skip
    parser.add_argument(
        "--out", type=Path, default=EVALS / "model", metavar="PASTA", help="com --llm, onde gravar"
    )
    parser.add_argument(
        "--fail-under",
        type=float,
        default=None,
        metavar="PCT",
        help="sai com 1 se a acurácia das regras ficar abaixo deste valor",
    )
    parser.add_argument(
        "--fail-under-label",
        type=float,
        default=None,
        metavar="PCT",
        help="sai com 1 se qualquer rótulo ficar abaixo deste valor nas regras",
    )
    parser.add_argument("--file", type=Path, help=f"um conjunto só (sem --llm, {EVAL_FILE.name})")
    parser.add_argument("--all", action="store_true", help="todos os conjuntos, com seus pisos")
    parser.add_argument(
        "--report", type=Path, metavar="ARQUIVO", help="com --all, grava o resultado em JSON"
    )
    args = parser.parse_args()

    if args.llm:
        if args.all or args.report or args.fail_under or args.fail_under_label:
            parser.error("--llm já mede todos os conjuntos, sem piso; o relatório vai para --out")
        from agent_eval.cases import load_cases as load_conversations

        if args.case and not load_conversations(args.case):
            parser.error(f"nenhum caso tem o id {args.case!r}")
        return measure_model(args)

    if args.all:
        report = run_all()
        print_report(report)
        if args.report:
            text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
            args.report.write_text(text, encoding="utf-8", newline="\n")
        if not report["passed"]:
            print("\nFALHOU: há conjunto abaixo do piso (marcado com !)")
        return 0 if report["passed"] else 1

    path = args.file or EVAL_FILE
    cases = load_cases(path)
    print(f"Avaliando {len(cases)} mensagens rotuladas de {path.name}")
    same_file = [suite for suite in SUITES if suite.file == path.name]
    result = evaluate(cases, legacy_labels=any(suite.legacy_labels for suite in same_file))

    # Dos conjuntos que ninguém pode ler saem só os totais, também por este caminho.
    readable = all(suite.role == "development" for suite in same_file)
    print_result(result, show_confusion=readable)

    label_scores = score_per_label(cases, result)
    print_per_label(label_scores)

    print("\nResumo")
    print("------")
    print(f"  {result.name:<34} {result.accuracy:6.1%}")

    rules_accuracy = result.accuracy * 100
    if args.fail_under is not None and rules_accuracy < args.fail_under:
        print(
            f"\nFALHOU: acurácia das regras {rules_accuracy:.1f}% "
            f"abaixo do mínimo de {args.fail_under:.1f}%"
        )
        return 1

    if args.fail_under_label is not None:
        abaixo = labels_below(label_scores, args.fail_under_label)
        if abaixo:
            print(
                f"\nFALHOU: rótulo abaixo do mínimo de {args.fail_under_label:.1f}%: "
                + ", ".join(abaixo)
            )
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
