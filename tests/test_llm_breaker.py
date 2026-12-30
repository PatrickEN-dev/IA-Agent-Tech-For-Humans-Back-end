"""Disjuntor e orçamento: as duas formas de parar de chamar o modelo."""

from datetime import date

from src.llm.breaker import CircuitBreaker, DailyBudget
from tests.llm_fakes import Clock


def _breaker(clock: Clock) -> CircuitBreaker:
    return CircuitBreaker(failure_threshold=3, cooldown_seconds=30, clock=clock)


class TestCircuitBreaker:
    def test_abre_so_com_falhas_seguidas(self) -> None:
        breaker = _breaker(Clock())
        for _ in range(2):
            breaker.record_failure()
        breaker.record_success()
        for _ in range(2):
            breaker.record_failure()
        assert breaker.state == "closed"
        breaker.record_failure()
        assert breaker.state == "open"
        assert not breaker.allow()

    def test_depois_da_pausa_deixa_passar_uma_sonda_so(self) -> None:
        clock = Clock()
        breaker = _breaker(clock)
        for _ in range(3):
            breaker.record_failure()
        clock.now += 29
        assert breaker.state == "open"
        clock.now += 1
        assert breaker.state == "half_open"
        assert breaker.allow()
        # Dez clientes esperando não viram dez chamadas a um provedor que mal voltou.
        assert not breaker.allow()

    def test_sonda_que_falha_reabre_na_hora(self) -> None:
        clock = Clock()
        breaker = _breaker(clock)
        for _ in range(3):
            breaker.record_failure()
        clock.now += 30
        assert breaker.allow()
        breaker.record_failure()
        assert breaker.state == "open"

    def test_sonda_que_responde_fecha(self) -> None:
        clock = Clock()
        breaker = _breaker(clock)
        for _ in range(3):
            breaker.record_failure()
        clock.now += 30
        assert breaker.allow()
        breaker.record_success()
        assert breaker.state == "closed"

    def test_sonda_abandonada_devolve_a_vez(self) -> None:
        """O cliente fechou a aba no meio da sonda: outro precisa poder tentar."""
        clock = Clock()
        breaker = _breaker(clock)
        for _ in range(3):
            breaker.record_failure()
        clock.now += 30
        assert breaker.allow()
        breaker.release()
        assert breaker.allow()


class TestDailyBudget:
    def test_reserva_conta_antes_da_resposta(self) -> None:
        budget = DailyBudget(1000)
        assert budget.reserve(600)
        assert budget.reserve(600)  # ainda havia saldo quando pediu
        assert not budget.reserve(1)
        assert budget.exhausted

    def test_acerto_troca_a_estimativa_pelo_gasto_real(self) -> None:
        budget = DailyBudget(1000)
        budget.reserve(600)
        budget.settle(600, 110)
        assert budget.spent == 110

    def test_zera_na_virada_do_dia(self) -> None:
        today = [date(2027, 1, 13)]
        budget = DailyBudget(100, today=lambda: today[0])
        budget.reserve(100)
        assert budget.exhausted
        today[0] = date(2027, 1, 14)
        assert not budget.exhausted
        assert budget.spent == 0

    def test_teto_zero_nunca_chama(self) -> None:
        assert not DailyBudget(0).reserve(1)
