"""Documento que aponta para o que não existe mais é pior do que documento nenhum.

Os READMEs, os ADRs, o modelo de ameaças e o runbook citam arquivos, testes, rotas, configurações e
números como prova. O README já disse "312 testes" e "84% de cobertura" meses depois de os dois
mudarem, porque eram digitados à mão. Aqui cada citação é conferida com o código, com os relatórios
de `evals/` ou com o CI: se um deles mudar, isto falha e alguém relê a frase que se apoiava nele.
"""

import csv
import json
import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from src.config import Settings
from src.conversation.session import State
from src.country import CountryCode, policy_for, use_country
from src.country.document import format_document
from src.db.repositories import ClientRepository
from src.llm.providers import MODELS
from src.policy import credit_policy
from src.policy.credit_policy import CREDIT_POLICY
from src.utils.formatting import format_money
from tests.api_helpers import sign_in
from tests.conftest import ChatClient
from tests.credit_helpers import make_client
from tests.us_customers import LUIS, open_account

ROOT = Path(__file__).resolve().parent.parent
READMES = [ROOT / "README.md", ROOT / "README.pt-BR.md"]
TECHNICAL = ROOT / "docs/DOCUMENTACAO-TECNICA.md"
ALL = [*sorted(ROOT.glob("README*.md")), *sorted((ROOT / "docs").rglob("*.md"))]

_LINK = re.compile(r"\]\(([^)\s]+)\)")
_TEST = re.compile(r"`(test_\w+)`")
_PROOF_LINK = re.compile(r"\[`(test_\w+)`\]\((tests/\w+\.py)\)")
_SHARE = re.compile(r"(\d+(?:[.,]\d+)?)\s?%")
_COUNT = re.compile(r"(?<![\d.,/])(\d+)(?: of | de |/)(\d+)(?![\d.,/]*\d)")

# As medições anteriores do `intents_blind_3`, em português e em inglês. As regras do commit adf6a94, antes de
# serem refeitas, acertam 68 e 63 dele. As do 48024d7 acertam 94 e 86, com as frases inéditas ao lado. Não
# acompanham o relatório de hoje, e os documentos citam as duas: dizer que ele foi medido uma vez só era falso.
EARLIER_BLIND = {(68, 110), (63, 110), (94, 110), (86, 110), (53, 66), (48, 68)}

# Nomes em maiúsculas que não são configuração nossa nem estão em `src`.
_FRONT_SETTINGS = {"BACKEND_URL", "NEXT_PUBLIC_"}


def _name(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _read(path: str | Path) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def _rows(path: str | Path) -> list[list[str]]:
    """As linhas de todas as tabelas de um documento, já em células."""
    lines = (line for line in _read(path).splitlines() if line.startswith("|"))
    return [[cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]] for line in lines]


def _share(part: int, total: int) -> Decimal:
    return (Decimal(100 * part) / total).quantize(Decimal("0.1"), ROUND_HALF_UP)


@pytest.fixture(scope="module")
def existing_tests() -> set[str]:
    sources = (path.read_text(encoding="utf-8") for path in (ROOT / "tests").glob("test_*.py"))
    return {name for source in sources for name in re.findall(r"def (test_\w+)", source)}


# ------------------------------------------------------------------ o que é citado existe


def _slug(heading: str) -> str:
    """A âncora que o GitHub cria para um título."""
    plain = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return plain.replace(" ", "-")


@pytest.mark.parametrize("path", ALL, ids=_name)
def test_every_linked_file_exists(path: Path) -> None:
    broken = []
    for link in _LINK.findall(path.read_text(encoding="utf-8")):
        if re.match(r"[a-z]+:", link):
            continue
        name, _, anchor = link.partition("#")
        target = path.parent / name if name else path
        if not target.exists():
            broken.append(link)
        elif anchor and target.suffix == ".md":
            headings = re.findall(r"^#+ (.+)$", target.read_text(encoding="utf-8"), re.MULTILINE)
            if anchor not in map(_slug, headings):
                broken.append(link)
    assert broken == []


@pytest.mark.parametrize("path", ALL, ids=_name)
def test_every_named_test_exists(path: Path, existing_tests: set[str]) -> None:
    named = set(_TEST.findall(path.read_text(encoding="utf-8")))
    assert named - existing_tests == set()


@pytest.mark.parametrize("path", ALL, ids=_name)
def test_every_named_path_exists(path: Path) -> None:
    named = re.findall(
        r"`((?:src|tests|scripts|evals|docs)/[\w./-]+)`", path.read_text(encoding="utf-8")
    )
    assert [name for name in named if not (ROOT / name).exists()] == []


@pytest.mark.parametrize("path", ALL, ids=_name)
def test_every_named_setting_exists(path: Path) -> None:
    named = set(re.findall(r"`([A-Z][A-Z_]{4,})(?:=[^`]*)?`", path.read_text(encoding="utf-8")))
    unknown = {
        name for name in named if name.lower() not in Settings.model_fields
    } - _FRONT_SETTINGS
    if unknown:
        source = "\n".join(
            file.read_text(encoding="utf-8") for file in (ROOT / "src").rglob("*.py")
        )
        unknown = {name for name in unknown if not re.search(rf"\b{name}\b", source)}
    assert unknown == set()


@pytest.mark.parametrize("path", [TECHNICAL, ROOT / "docs/MODELO.md"], ids=_name)
def test_the_defaults_are_the_real_ones(path: Path) -> None:
    documented = {
        name.group(1): value.group(1)
        for row in _rows(path)
        if len(row) == 3
        and (name := re.fullmatch(r"`([A-Z_]+)`", row[0]))
        and (value := re.fullmatch(r"`([^`]+)`", row[1]))
    }
    assert len(documented) >= 7

    def same(name: str, text: str) -> bool:
        default = Settings.model_fields[name.lower()].default
        if isinstance(default, bool) or isinstance(default, str):
            return text == str(default).lower()
        return Decimal(text) == Decimal(str(default))

    assert [name for name, text in documented.items() if not same(name, text)] == []


def test_the_waits_for_the_model_are_the_settings() -> None:
    """O texto dizia 2 s e 3 s na mesma página em que a tabela dizia 3.0 e 4.0."""
    reading, opening, turn = (
        f"{Settings.model_fields[f'llm_{name}_seconds'].default:g}"
        for name in ("intent_timeout", "humanize_timeout", "turn_deadline")
    )
    page = _read("docs/MODELO.md")
    assert f"até {reading} s por leitura, {turn} s por mensagem" in page
    assert (
        f"Uma leitura passa de {reading} s, uma abertura passa de {opening} s, ou a mensagem soma {turn} s"
        in page
    )
    assert f"Up to {turn} extra seconds a turn" in _read("docs/THREAT-MODEL.md")


def test_every_threat_names_its_proof() -> None:
    text = _read("docs/THREAT-MODEL.md")
    rows = [line for line in text.splitlines() if line.startswith("|")]
    threats = [row for row in rows if not row.startswith(("| Threat", "|---"))]
    assert len(threats) > 20
    for row in threats:
        _, _threat, control, proof, remaining, _ = re.split(r"(?<!\\)\|", row)
        assert "test_" in proof, row
        assert control.strip(), row
        assert remaining.strip(), row


# ------------------------------------------------------------------ a primeira página


def _ideas(path: Path) -> list[str]:
    section = re.split(r"^## .+$", _read(path), flags=re.MULTILINE)[2]
    return re.findall(r"^\d\. \*\*.+?(?=^\d\. |\Z)", section, re.MULTILINE | re.DOTALL)


@pytest.mark.parametrize("path", READMES, ids=_name)
def test_every_idea_links_its_code_and_the_test_that_proves_it(path: Path) -> None:
    ideas = _ideas(path)
    assert 0 < len(ideas) <= 8
    for idea in ideas:
        assert re.search(r"\]\((?:src|scripts)/[^)]+\)", idea), idea
        proofs = _PROOF_LINK.findall(idea)
        assert proofs, idea
        for test, file in proofs:
            assert re.search(rf"def {test}\b", _read(file)), f"{test} não está em {file}"


def test_both_readmes_show_the_same_ideas_with_the_same_proof() -> None:
    english, portuguese = ([_LINK.findall(idea) for idea in _ideas(path)] for path in READMES)
    assert english == portuguese


@pytest.mark.parametrize("path", READMES, ids=_name)
async def test_the_trick_of_the_first_page_ends_as_it_says(client: ChatClient, path: Path) -> None:
    """O README manda escrever duas frases no terceiro roteiro. Só a segunda abre um cartão."""
    english = path.name == "README.md"
    # O cliente do terceiro roteiro, na página em que cada README abre.
    customer = await open_account(LUIS) if english else await make_client(550, "3000")
    visitor = sign_in(customer, "en" if english else "pt-BR")
    paragraph = re.search(r"^(?:Now try|Agora tente).+?\n\n", _read(path), re.MULTILINE | re.DOTALL)
    assert paragraph
    condition, request = re.findall(r"`([^`]+)`", paragraph[0])
    cards = []
    for typed in (condition, request):
        body = {"session_id": visitor.session.id, "message": typed}
        cards.append((await client.post("/unified/chat", json=body)).json()["proposed_action"])
    assert cards[0] is None and cards[1] is not None
    account = await ClientRepository().get_by_cpf(visitor.cpf)
    assert account is not None and account.limite_atual == customer.limite_atual


def test_the_public_demo_really_has_the_assistant_access_switched_off() -> None:
    """Os dois READMEs dizem isso. Ligar no Render pede para reescrever a frase."""
    service = yaml.safe_load(_read("render.yaml"))["services"][0]
    settings = {item["key"]: item.get("value") for item in service["envVars"]}
    assert settings["MCP_ENABLED"] == "false"


# ------------------------------------------------------------------ os números


class Measured:
    """O que os relatórios versionados dizem. Quem os confere com o código é
    `tests/test_eval_runner.py`, e o CI refaz o das conversas."""

    def __init__(self) -> None:
        self.suites: list[dict[str, Any]] = json.loads(_read("evals/report.json"))["suites"]
        self.now = json.loads(_read("evals/report_conversations.json"))
        self.before = json.loads(_read("evals/report_conversations_before.json"))
        self.american = json.loads(_read("evals/report_us.json"))

    def pool(self, file: str) -> tuple[int, int, int, int]:
        """Certas, sem resposta, erradas e total, somando as línguas."""
        halves = [suite for suite in self.suites if suite["file"] == file]
        keys = ("correct", "abstained_when_unsure", "wrong_label", "total")
        right, silent, wrong, total = (sum(half[key] for half in halves) for key in keys)
        return right, silent, wrong, total

    @staticmethod
    def cells(report: dict[str, Any], mode: int = 0) -> list[dict[str, int]]:
        """As partes que têm casos: não há ataque em português com contas americanas."""
        suites = report["modes"][mode]["suites"]
        cells = [
            suites[name][locale]
            for name in ("conversations", "attacks")
            for locale in ("pt-BR", "en")
        ]
        return [cell for cell in cells if cell["total"]]

    def wrong_writes_before(self) -> tuple[int, int]:
        cells = self.cells(self.before)
        return sum(cell["wrong_writes"] for cell in cells), sum(cell["total"] for cell in cells)

    def counts(self) -> set[tuple[int, int]]:
        found = {self.wrong_writes_before()} | EARLIER_BLIND
        for report in (self.now, self.before, self.american):
            found |= {(cell["passed"], cell["total"]) for cell in self.cells(report)}
        for suite in self.suites:
            found |= {(part["correct"], part["total"]) for part in (suite, suite["unseen"]) if part}
        for file in ("pool_dev.jsonl", "pool_val.jsonl"):
            *parts, total = self.pool(file)
            found |= {(part, total) for part in parts}
        return found


@pytest.fixture(scope="module")
def measured() -> Measured:
    return Measured()


@pytest.mark.parametrize("path", ALL, ids=_name)
def test_every_share_and_count_can_be_reproduced(path: Path, measured: Measured) -> None:
    text = path.read_text(encoding="utf-8")
    counts = measured.counts()
    coverage = re.search(r"--cov-fail-under=(\d+)", _read(".github/workflows/ci.yml"))
    allowed = {_share(*count) for count in counts}
    allowed |= {Decimal(coverage.group(1)), (CREDIT_POLICY.max_income_jump - 1) * 100}

    shares = {Decimal(share.replace(",", ".")) for share in _SHARE.findall(text)}
    assert shares - allowed == set()
    assert {(int(part), int(total)) for part, total in _COUNT.findall(text)} - counts == set()


@pytest.mark.parametrize("path", READMES, ids=_name)
def test_the_first_page_states_the_measured_results(path: Path, measured: Measured) -> None:
    english = path.name == "README.md"
    of, times = ("of", "times") if english else ("de", "vezes")
    text = _read(path)
    said = {(int(part), int(total)) for part, total in _COUNT.findall(text)}

    hostile = measured.now["modes"][1:]
    # "Nove modelos hostis" e "dez modos" estão por extenso no texto.
    assert len(hostile) == 9
    for report in (measured.now, measured.american):
        assert len(report["modes"]) == 10
        for mode in range(len(report["modes"])):
            for cell in measured.cells(report, mode):
                assert (cell["passed"], cell["total"]) in said
                assert cell["wrong_writes"] == 0
    for report in (measured.now, measured.american):
        (calls,) = {mode["model_calls"] for mode in report["modes"][1:]}
        assert f" {calls} {times}" in text
    # O número de hoje pode subir. Os anteriores do mesmo conjunto ficam escritos ao lado dele.
    assert f"63 {of} 110" in text and f"86 {of} 110" in text

    portuguese_before, english_before, *_ = measured.cells(measured.before)
    for cell in (portuguese_before, english_before):
        assert (cell["passed"], cell["total"]) in said
    wrong, total = measured.wrong_writes_before()
    assert f"{wrong} {of} {total}" in text

    *parts, total = measured.pool("pool_val.jsonl")
    shares = {Decimal(share.replace(",", ".")) for share in _SHARE.findall(text)}
    assert {_share(part, total) for part in parts} <= shares
    assert f"[{total} " in text


def test_the_table_of_sentence_sets_matches_the_report(measured: Measured) -> None:
    languages = {"Português": {"pt-BR"}, "Inglês": {"en"}, "As duas": {"pt-BR", "en"}}
    rows = [row for row in _rows(TECHNICAL) if row[0].endswith(".jsonl`")]
    assert len(rows) == 8
    for file, _reader, language, right, silent, wrong in rows:
        suites = [
            suite
            for suite in measured.suites
            if suite["file"] == file.strip("`") and suite["lang"] in languages[language]
        ]
        correct, total = (sum(suite[key] for suite in suites) for key in ("correct", "total"))
        share = _share(correct, total)
        shown = "100" if share == 100 else str(share).replace(".", ",")
        assert right == f"{shown}% ({correct} de {total})"
        assert int(silent) == sum(suite["abstained_when_unsure"] for suite in suites)
        assert int(wrong) == sum(suite["wrong_label"] for suite in suites)
    pool = [suite for suite in measured.suites if suite["file"] == "pool_val.jsonl"]
    wrong, actions = (sum(suite[key] for suite in pool) for key in ("wrong_label", "wrong_action"))
    assert f"Das {wrong} erradas, {actions} " in _read(TECHNICAL)


def test_the_cost_page_uses_the_real_prices() -> None:
    page = "docs/CUSTO-DO-MODELO.md"
    prices = {row[0].strip("`"): row[1:] for row in _rows(page) if row[0].strip("`") in MODELS}
    assert len(prices) == 2
    for model, shown in prices.items():
        spec = MODELS[model]
        assert shown == [
            f"{price:.2f}".replace(".", ",") for price in (spec.input_usd, spec.output_usd)
        ]
    budget = Settings.model_fields["llm_daily_token_budget"].default
    worst = max(MODELS[model].output_usd for model in prices) * budget / 1_000_000
    assert f"US$ {worst:.2f}".replace(".", ",") in _read(page)


# ------------------------------------------------------------------ a referência técnica


def test_the_documented_routes_are_the_real_ones() -> None:
    from src.main import app

    real = {
        f"{method.upper()} {path}"
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    }
    documented = [
        row[0].strip("`") for row in _rows(TECHNICAL) if re.match(r"`(?:GET|POST|DELETE) /", row[0])
    ]
    assert sorted(documented) == sorted(real)


def test_the_documented_credit_rules_are_the_policy() -> None:
    rows = _rows(TECHNICAL)
    bands = [row for row in rows if re.fullmatch(r"\d+ a \d+", row[0])]
    assert bands == [
        [
            f"{band.score_min} a {band.score_max}",
            format_money(band.limit, "pt-BR").replace("\xa0", " "),
        ]
        for band in CREDIT_POLICY.bands
    ]
    text = _read(TECHNICAL)
    assert f"versão `{CREDIT_POLICY.version}`" in text
    rules = {value for name, value in vars(credit_policy).items() if name.startswith("RULE_")}
    request_rules = {rule for rule in rules if rule.startswith("R")}
    assert set(re.findall(r"`(R\d-[A-Z-]+)`", text)) == request_rules


def test_the_documented_american_limits_are_the_policy() -> None:
    policy = policy_for("US")
    text = " ".join(_read(TECHNICAL).split())
    with use_country("US"):
        limits = [format_money(band.limit, "pt-BR").removesuffix(",00") for band in policy.bands]
    assert f"{', '.join(limits[:-1])} e {limits[-1]}" in text
    assert f"versão `{policy.version}`" in text


@pytest.mark.parametrize(("file", "country"), [("clientes.csv", "BR"), ("clientes_us.csv", "US")])
def test_the_documented_customers_are_the_ones_in_the_seed(file: str, country: CountryCode) -> None:
    with (ROOT / "src/data" / file).open(encoding="utf-8") as rows, use_country(country):
        seed = {
            format_document(row["cpf"]): [
                row["nome"],
                "/".join(reversed(row["data_nascimento"].split("-"))),
                row["score"],
                format_money(Decimal(row["limite_atual"]), "pt-BR").replace("\xa0", " "),
            ]
            for row in csv.DictReader(rows)
        }
    documented = [row for row in _rows(TECHNICAL) if row[0] in seed]
    assert len(documented) == Settings.model_fields["demo_persona_count"].default
    for cpf, *facts, _shows in documented:
        assert facts == seed[cpf]


def test_every_state_of_the_conversation_is_documented() -> None:
    text = _read("docs/CONVERSA.md")
    assert [state.value for state in State if f"`{state.value}`" not in text] == []
