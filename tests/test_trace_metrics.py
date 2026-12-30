"""Cada turno responde pelo que é dele, mesmo com vários clientes ao mesmo tempo."""

import asyncio

import pytest

from src.observability.metrics import MetricsStore, percentile
from src.observability.trace import (
    TurnTrace,
    add_step,
    current_trace,
    decided_by,
    identify,
    start_trace,
)
from tests.llm_fakes import Clock, FakeProvider, fake_gateway

LLM_OFF = {"model": None, "breaker": "disabled"}


class TestTrace:
    def test_formato_do_contrato(self) -> None:
        with start_trace(request_id="abc", locale="en") as trace:
            decided_by("rule")
            add_step("policy", "Policy", "ceiling R$ 1,000.00", ms=0.04)
            trace.policy_version = "2027.1"
        data = trace.to_dict()
        assert data.pop("total_ms") >= 0
        assert data == {
            "request_id": "abc",
            "locale": "en",
            "decided_by": "rule",
            "steps": [
                {"kind": "policy", "label": "Policy", "detail": "ceiling R$ 1,000.00", "ms": 0.0, "status": "ok"}
            ],
            "llm": {"calls": 0, "model": None, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0},
            "policy_version": "2027.1",
        }

    def test_fora_de_um_turno_nao_faz_nada(self) -> None:
        add_step("tool", "x")
        decided_by("rule")
        identify("Maria")
        assert current_trace() is None

    def test_detalhe_e_mascarado_ao_entrar(self) -> None:
        with start_trace(request_id="abc", locale="pt-BR") as trace:
            identify("Maria Helena Santos", None)
            add_step("tool", "Busca", "cpf 529.982.247-25 de Maria Helena, teto R$ 15.000,00, maria@example.com")
        assert trace.steps[0].detail == "cpf [CPF_1] de [NAME_1], teto R$ 15.000,00, [EMAIL_1]"
        assert "Maria" not in str(trace.to_dict())

    def test_detalhe_longo_e_cortado(self) -> None:
        with start_trace(request_id="abc", locale="pt-BR") as trace:
            add_step("tool", "x", "palavra " * 500)
        assert len(trace.steps[0].detail) == 400

    def test_fecha_mesmo_quando_o_turno_falha(self) -> None:
        with pytest.raises(RuntimeError), start_trace(request_id="abc", locale="pt-BR") as trace:
            raise RuntimeError
        assert trace.total_ms > 0
        assert current_trace() is None

    async def test_dez_turnos_juntos_e_so_um_chamou_o_modelo(self) -> None:
        """O caso que o contador global errava: 1 chamada real virava 10 de 10."""
        gateway = fake_gateway(FakeProvider(delay=0.05))

        async def run(index: int) -> TurnTrace:
            with start_trace(request_id=str(index), locale="pt-BR") as trace:
                if index == 0:
                    await gateway.classify("hm", locale="pt-BR")
                else:
                    await asyncio.sleep(0.01 * (index % 4))
                    add_step("intent", f"passo {index}")
                return trace

        traces = await asyncio.gather(*(run(index) for index in range(10)))
        assert [trace.llm.calls for trace in traces] == [1] + [0] * 9
        for index, trace in enumerate(traces[1:], start=1):
            assert [step.label for step in trace.steps] == [f"passo {index}"]

    async def test_tarefas_do_mesmo_turno_escrevem_no_mesmo_trace(self) -> None:
        async def tool(name: str) -> None:
            await asyncio.sleep(0)
            add_step("tool", name)

        with start_trace(request_id="abc", locale="pt-BR") as trace:
            await asyncio.gather(tool("cotação"), tool("cep"))
        assert {step.label for step in trace.steps} == {"cotação", "cep"}


def closed_trace(ms: float, source: str = "rule", calls: int = 0, guard: str | None = None) -> TurnTrace:
    trace = TurnTrace(request_id="x", locale="pt-BR", decided_by=source, total_ms=ms)
    trace.llm.calls = calls
    trace.llm.ms = calls * 100.0
    trace.llm.cost_usd = calls * 0.001
    if guard:
        trace.add_step("guard", "Guarda", status=guard)
    return trace


class TestMetrics:
    def test_resumo_da_janela(self) -> None:
        clock = Clock()
        store = MetricsStore(clock=clock)
        for ms in range(1, 101):
            store.record(closed_trace(float(ms)))
        store.record(closed_trace(500, "model", calls=2, guard="ok"))
        store.record(closed_trace(600, "model", calls=1, guard="rejected"))
        clock.now += 90

        snapshot = store.snapshot(
            {"model": "gpt-6-luna", "breaker": "closed"}, version="1.0", commit="abc123"
        )
        assert snapshot == {
            "window": 500,
            "turns": 102,
            "decided_by": {"rule": 100, "model": 2},
            "p50_ms": 51.0,
            "p95_ms": 97.0,
            "llm_calls": 3,
            "llm_cost_usd": 0.003,
            "guard": {"passed": 1, "rejected": 1},
            "uptime_s": 90,
            "version": "1.0",
            "commit": "abc123",
            "model": "gpt-6-luna",
            "breaker": "closed",
        }

    def test_janela_esquece_o_antigo_e_o_total_nao(self) -> None:
        store = MetricsStore(window=500)
        store.record(closed_trace(9_000, "model", calls=1))
        for _ in range(500):
            store.record(closed_trace(10))
        snapshot = store.snapshot(LLM_OFF, version="1.0")
        assert (snapshot["turns"], snapshot["llm_calls"], snapshot["p95_ms"]) == (500, 0, 10)
        assert store.totals()["turns_total"] == 501
        assert store.totals()["llm_turns_total"] == 1

    def test_vazio_nao_divide_por_zero(self) -> None:
        snapshot = MetricsStore().snapshot(LLM_OFF, version="1.0")
        assert (snapshot["turns"], snapshot["p50_ms"], snapshot["p95_ms"]) == (0, 0, 0)
        assert snapshot["breaker"] == "disabled"

    @pytest.mark.parametrize(
        ("values", "fraction", "expected"),
        [([], 0.5, 0), ([7], 0.95, 7), ([3, 1, 2], 0.5, 2), (list(range(1, 21)), 0.95, 19)],
    )
    def test_percentil_e_um_tempo_que_aconteceu(
        self, values: list[float], fraction: float, expected: float
    ) -> None:
        assert percentile(values, fraction) == expected
