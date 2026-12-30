"""A medição com um modelo de verdade funciona de ponta a ponta, menos o modelo.

O comando roda como o dono vai rodar, em um processo próprio e com o SDK do provedor. Só o
endereço muda: em vez da OpenAI responde um servidor local que fala o mesmo protocolo. O que ele
devolve não mede nada; o que se confere é a conta, o teto, a retomada e o que fica fora do arquivo.
"""

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

from src.llm.providers import ProviderReply

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import eval_intents  # noqa: E402
from model_eval.journal import Journal  # noqa: E402
from model_eval.meter import MAX_FAILURES_IN_A_ROW, Meter, Stopped, percentile  # noqa: E402

KEY = "test-key-that-opens-nothing"
# Mais que as 60 chamadas por minuto da produção: com esse freio ligado, as últimas frases
# voltariam como "não respondeu" e ninguém saberia por quê.
# As sílabas não formam palavra: "um" seria um número, e frase com número não vai ao modelo.
SENTENCES = [f"frase inventada qx{chr(97 + i // 26)}{chr(97 + i % 26)}x" for i in range(70)]
INPUT_TOKENS, OUTPUT_TOKENS = 1000, 20
ONE_CALL_USD = (INPUT_TOKENS * 0.10 + OUTPUT_TOKENS * 0.50) / 1_000_000


class FakeProviderServer(ThreadingHTTPServer):
    """Fala os dois protocolos: `/v1/chat/completions` e `/v1/messages`."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.requests: list[dict[str, Any]] = []
        self.keys: set[str | None] = set()
        self.status = 200

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"


class _Handler(BaseHTTPRequestHandler):
    server: FakeProviderServer

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append({"path": self.path, **body})
        self.server.keys.add(self.headers["Authorization"] or self.headers["x-api-key"])
        if self.server.status != 200:
            return self._send(self.server.status, {"error": {"message": f"bad key {KEY}"}})
        wants_label = "response_format" in body or "tools" in body
        label = {"intent": "thanks", "language": "pt-BR", "confidence": 0.9}
        opening = "Thanks for your message." if "in English" in str(body) else "Obrigado pela mensagem."
        if self.path == "/v1/messages":
            tool = {"type": "tool_use", "id": "t", "name": "IntentResult", "input": label}
            return self._send(
                200,
                {
                    "id": "m",
                    "type": "message",
                    "role": "assistant",
                    "model": body["model"],
                    "stop_reason": "end_turn",
                    "stop_sequence": None,
                    "content": [tool if wants_label else {"type": "text", "text": opening}],
                    "usage": {"input_tokens": INPUT_TOKENS, "output_tokens": OUTPUT_TOKENS},
                },
            )
        message = {
            "role": "assistant",
            "content": json.dumps(label) if wants_label else opening,
            "refusal": None,
        }
        self._send(
            200,
            {
                "id": "x",
                "object": "chat.completion",
                "created": 1,
                "model": body["model"],
                "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                "usage": {
                    "prompt_tokens": INPUT_TOKENS,
                    "completion_tokens": OUTPUT_TOKENS,
                    "total_tokens": INPUT_TOKENS + OUTPUT_TOKENS,
                },
            },
        )

    def _send(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: Any) -> None:
        """Silêncio: o registro do servidor falso não interessa."""


@pytest.fixture
def server() -> Iterator[FakeProviderServer]:
    fake = FakeProviderServer()
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    yield fake
    fake.shutdown()
    fake.server_close()


Finished = subprocess.CompletedProcess[str]
Measure = Callable[..., Finished]
COMMAND = (sys.executable, ROOT / "scripts" / "eval_intents.py", "--llm", "--out", "out")


def environment(server: FakeProviderServer, **variables: str) -> dict[str, str]:
    """Nenhuma chave de quem roda os testes, e os dois SDKs apontados para o servidor falso."""
    clean = {name: value for name, value in os.environ.items() if not name.endswith("_API_KEY")}
    addresses = {
        "OPENAI_BASE_URL": f"{server.url}/v1",
        "ANTHROPIC_BASE_URL": server.url,
        "ANTHROPIC_API_URL": server.url,
    }
    # Os 2 s da produção medem o provedor. Aqui eles mediriam a máquina, que roda a suíte inteira.
    patience = {
        "LLM_INTENT_TIMEOUT_SECONDS": "30",
        "LLM_HUMANIZE_TIMEOUT_SECONDS": "30",
        "LLM_TURN_DEADLINE_SECONDS": "60",
    }
    return {**clean, **addresses, **patience, "PYTHONIOENCODING": "utf-8", **variables}


@pytest.fixture
def measure(tmp_path: Path, server: FakeProviderServer) -> Measure:
    """O comando do dono, em uma pasta sem `.env` e com relatórios na pasta do teste."""

    def run(*args: object, **variables: str) -> Finished:
        return subprocess.run(
            [str(part) for part in (*COMMAND, *args)],
            cwd=tmp_path,
            env=environment(server, **(variables or {"OPENAI_API_KEY": KEY})),
            capture_output=True,
            encoding="utf-8",
            timeout=120,
        )

    return run


@pytest.fixture
def sentences(tmp_path: Path) -> Path:
    """Com o nome de um conjunto que ninguém lê, e frases inventadas aqui."""
    path = tmp_path / "pool_val.jsonl"
    rows = [{"text": text, "intent": "thanks", "lang": "pt-BR"} for text in SENTENCES]
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    return path


def reports(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((folder / "out").glob("*.json"))]


def test_one_command_measures_sentences_and_conversations(
    tmp_path: Path, server: FakeProviderServer, measure: Measure, sentences: Path
) -> None:
    done = measure("--file", sentences, "--case", "small-talk")
    assert done.returncode == 0, done.stderr

    # O que saiu pela rede é o que o provedor espera.
    assert server.keys == {f"Bearer {KEY}"}
    assert {request["path"] for request in server.requests} == {"/v1/chat/completions"}
    assert {request["model"] for request in server.requests} == {"gpt-6-luna"}

    [report] = reports(tmp_path)
    talks = report["conversations"]
    assert talks["label_calls"] + talks["opening_calls"] > 0
    assert talks["suites"]["conversations"]["pt-BR"]["passed"] == 1
    assert talks["suites"]["conversations"]["en"]["passed"] == 1

    calls = len(server.requests)
    assert calls >= len(SENTENCES) + talks["label_calls"] + talks["opening_calls"]
    assert report["calls"] == calls
    assert (report["timed_out_calls"], report["failed_calls"]) == (0, 0)
    assert report["input_tokens"] == calls * INPUT_TOKENS
    assert report["output_tokens"] == calls * OUTPUT_TOKENS
    assert report["cost_usd"] == pytest.approx(calls * ONE_CALL_USD, abs=1e-5)
    assert 0 < report["latency_ms"]["p50"] <= report["latency_ms"]["p95"]
    assert report["model"] == "gpt-6-luna"
    assert report["date"] == datetime.now(UTC).date().isoformat()

    portuguese, english = report["sets"]
    assert (portuguese["lang"], portuguese["role"]) == ("pt-BR", "validation")
    assert portuguese["unanswered"] == 0
    assert portuguese["model"]["correct"] == portuguese["left_by_rules"]["total"] == 70
    assert portuguese["rules"]["correct"] == 0
    assert english["total"] == 0


def test_a_killed_run_goes_on_from_there_and_writes_no_sentence_anywhere(
    tmp_path: Path, server: FakeProviderServer, measure: Measure, sentences: Path
) -> None:
    """Morto sem aviso, como uma máquina que desliga: não há `except` que salve nada."""
    run = subprocess.Popen(
        [str(part) for part in (*COMMAND, "--file", sentences)],
        cwd=tmp_path,
        env=environment(server, OPENAI_API_KEY=KEY),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    limit = time.monotonic() + 60
    while len(server.requests) < 20 and time.monotonic() < limit:
        time.sleep(0.005)
    run.kill()
    run.wait(timeout=30)
    [journal] = (tmp_path / "out").glob("*.log")
    written = journal.read_text(encoding="utf-8")
    assert '"answer"' in written

    done = measure("--file", sentences)
    assert done.returncode == 0, done.stderr
    assert "Continuando" in done.stdout
    # Só as que estavam no ar na hora da queda, no máximo quatro, são perguntadas de novo.
    assert len(SENTENCES) <= len(server.requests) <= len(SENTENCES) + 4
    [report] = (tmp_path / "out").glob("*.json")
    everything = (written, report.read_text(encoding="utf-8"), done.stdout, done.stderr)
    assert not [text for text in everything if "inventada" in text]


def test_the_other_provider_is_measured_the_same_way(
    tmp_path: Path, server: FakeProviderServer, measure: Measure
) -> None:
    done = measure("--case", "small-talk", LLM_PROVIDER="anthropic", ANTHROPIC_API_KEY=KEY)
    assert done.returncode == 0, done.stderr
    assert server.keys == {KEY}
    assert {request["path"] for request in server.requests} == {"/v1/messages"}
    [report] = reports(tmp_path)
    assert (report["provider"], report["model"]) == ("anthropic", "claude-haiku-5-5")
    assert report["calls"] == len(server.requests) > 0
    assert report["conversations"]["suites"]["conversations"]["en"]["passed"] == 1
    # Uma conversa só é um ensaio, e o arquivo diz isso.
    assert report["complete"] is False
    assert not (tmp_path / "out" / f"{report['date']}-claude-haiku-5-5.json").exists()


def test_the_cap_stops_the_run_and_the_next_one_pays_only_what_is_missing(
    tmp_path: Path, server: FakeProviderServer, measure: Measure, sentences: Path
) -> None:
    cap = 0.003
    stopped = measure("--file", sentences, "--max-usd", cap)
    paid = len(server.requests)
    assert stopped.returncode == 3
    assert "Teto de US$ 0.003 atingido" in stopped.stderr
    assert 0 < paid < len(SENTENCES)
    assert paid * ONE_CALL_USD <= cap
    # Um total pela metade não pode passar por resultado.
    assert reports(tmp_path) == []

    done = measure("--file", sentences, "--max-usd", "0.05")
    assert done.returncode == 0, done.stderr
    assert f"{paid} chamadas já pagas" in done.stdout
    assert len(server.requests) == len(SENTENCES)
    [report] = reports(tmp_path)
    assert report["calls"] == len(SENTENCES)
    assert list((tmp_path / "out").glob("*.log")) == []


def test_without_a_key_it_says_what_to_do_and_calls_nobody(
    tmp_path: Path, server: FakeProviderServer, measure: Measure
) -> None:
    done = measure(OPENAI_API_KEY="")
    assert done.returncode == 2
    assert "OPENAI_API_KEY" in done.stderr
    assert "Traceback" not in done.stderr
    assert server.requests == []
    assert not (tmp_path / "out").exists()


def test_a_refused_key_stops_early_and_is_not_printed(
    tmp_path: Path, server: FakeProviderServer, measure: Measure, sentences: Path
) -> None:
    server.status = 401
    done = measure("--file", sentences, "--parallel", 1)
    assert done.returncode == 3
    assert len(server.requests) == MAX_FAILURES_IN_A_ROW
    assert "AuthenticationError" in done.stderr
    assert KEY not in done.stdout + done.stderr
    assert reports(tmp_path) == []


@pytest.mark.parametrize("cap", ["0", "-1", "nan", "inf"])
def test_a_cap_that_would_never_stop_anything_is_refused(
    monkeypatch: pytest.MonkeyPatch, cap: str
) -> None:
    monkeypatch.setattr(sys, "argv", ["eval_intents.py", "--llm", f"--max-usd={cap}"])
    with pytest.raises(SystemExit) as refused:
        eval_intents.main()
    assert refused.value.code == 2


# ------------------------------------------------------------------ o taxímetro


class Paid:
    name = "openai"
    model = "gpt-6-luna"

    def __init__(self, reply: ProviderReply, delay: float = 0.01) -> None:
        self.reply = reply
        self.delay = delay
        self.calls = 0

    async def structured(self, system: str, user: str, schema: dict[str, Any]) -> ProviderReply:
        return await self.complete(system, user)

    async def complete(self, system: str, user: str) -> ProviderReply:
        self.calls += 1
        await asyncio.sleep(self.delay)
        return self.reply

    def warmup(self) -> None:
        """Nada a aquecer."""


async def test_calls_at_the_same_time_cannot_pass_the_cap_together(tmp_path: Path) -> None:
    """Cada uma, sozinha, caberia no saldo. O máximo de uma chamada destas é US$ 0,0001001."""
    provider = Paid(ProviderReply("oi", 1, 0, 200))
    meter = Meter(provider, Journal(tmp_path, "m", "1"), max_usd=0.0005)
    found = await asyncio.gather(
        *(meter.complete("S", "U") for _ in range(20)), return_exceptions=True
    )
    assert provider.calls == 4
    assert sum(isinstance(one, Stopped) for one in found) == 16
    assert meter.spent <= 0.0005


async def test_a_call_that_ran_out_of_time_is_charged_and_counts_in_the_latency(
    tmp_path: Path,
) -> None:
    """O provedor pode ter cobrado, e o cliente esperou: sumir com ela melhoraria as duas contas."""
    meter = Meter(Paid(ProviderReply("oi"), delay=5), Journal(tmp_path, "m", "1"), max_usd=1)
    started = time.perf_counter()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(meter.complete("S", "U"), timeout=0.05)
    assert time.perf_counter() - started < 1
    totals = meter.totals()
    assert (totals["calls"], totals["timed_out_calls"]) == (1, 1)
    assert totals["cost_usd"] > 0
    assert totals["latency_ms"]["p95"] >= 40


def test_a_model_without_a_price_is_not_measured(tmp_path: Path) -> None:
    provider = Paid(ProviderReply("oi"))
    provider.model = "gpt-sem-preco"
    with pytest.raises(Stopped, match="preço"):
        Meter(provider, Journal(tmp_path, "m", "1"), max_usd=1)


def test_a_line_cut_in_half_by_the_interruption_is_ignored(tmp_path: Path) -> None:
    first = Journal(tmp_path, "m", "1")
    first.add_answer("a", None)
    with first.path.open("a", encoding="utf-8") as file:
        file.write('{"answer": "b", "int')
    assert Journal(tmp_path, "m", "1").answers == {"a": None}
    # Outro prompt é outra medição: as respostas do primeiro não servem.
    assert Journal(tmp_path, "m", "2").answers == {}


def test_percentiles_are_waits_that_happened() -> None:
    waits = [float(n) for n in range(1, 101)]
    assert (percentile(waits, 0.50), percentile(waits, 0.95)) == (50, 95)
    assert percentile([7.0], 0.95) == 7
    assert percentile([], 0.95) is None


def test_the_model_only_counts_where_the_product_would_ask_it() -> None:
    """Frase com número que as regras não leram vira menu no chat, e não um palpite do modelo."""
    suite = eval_intents.Suite("x.jsonl", "pt-BR", "development", floor=0)
    cases = [
        eval_intents.Case("qual é o meu limite?", "credit_limit"),
        eval_intents.Case("zzz yyy", "thanks"),
        eval_intents.Case("zzz 42", "request_increase"),
    ]
    answers: dict[str, str | None] = {case.text: "request_increase" for case in cases}
    row = eval_intents.compare_with_model(suite, cases, answers)
    assert (row["rules"]["correct"], row["model"]["correct"]) == (1, 1)
    assert (row["together"]["correct"], row["together"]["wrong_action"]) == (1, 1)
    assert (row["left_by_rules"]["total"], row["left_by_rules"]["wrong_label"]) == (1, 1)


def test_the_sentences_nobody_reads_are_not_printed_without_a_model_either(
    sentences: Path,
) -> None:
    done = subprocess.run(
        [sys.executable, str(ROOT / "scripts/eval_intents.py"), "--file", str(sentences)],
        capture_output=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=60,
    )  # fmt: skip
    assert "0/70" in done.stdout
    assert "inventada" not in done.stdout


def test_the_documents_say_that_no_real_model_was_measured_until_one_is() -> None:
    """Vale nos dois sentidos: quando houver um relatório completo, esta frase passa a ser falsa."""
    found = [json.loads(p.read_text(encoding="utf-8")) for p in (ROOT / "evals/model").glob("*.json")]
    measured = any(report["complete"] for report in found)
    for name, sentence in (
        ("docs/MODELO.md", "ainda não existe nenhum resultado"),
        ("README.md", "no result of it is published"),
        ("README.pt-BR.md", "nenhum resultado disso está publicado"),
    ):
        text = " ".join((ROOT / name).read_text(encoding="utf-8").lower().split())
        assert (sentence in text) is not measured, name


# ------------------------------------------------------------------ o botão no GitHub


def test_the_workflow_only_runs_by_hand_and_shows_the_key_to_one_step() -> None:
    text = (ROOT / ".github/workflows/measure-model.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    # O YAML lê a chave `on` como verdadeiro. Um PR de fora nunca dispara isto.
    assert set(workflow[True]) == {"workflow_dispatch"}
    assert "max_usd" in workflow[True]["workflow_dispatch"]["inputs"]
    [job] = workflow["jobs"].values()
    with_key = [step for step in job["steps"] if "secrets." in json.dumps(step)]
    assert len(with_key) == 1
    assert "--max-usd" in with_key[0]["run"]
    assert "secrets." not in json.dumps({**job, "steps": []}) + json.dumps(workflow.get("env", {}))
    [upload] = [step for step in job["steps"] if "upload-artifact" in step.get("uses", "")]
    assert upload["if"] == "always()"
