"""Contadores do /health, lidos de `src/observability/metrics.py`.

O número que interessa é a fração de turnos que precisou chamar o modelo: é ele que sustenta
a afirmação de custo da arquitetura híbrida. Quem conta agora é o trace de cada turno, que
não mistura clientes simultâneos e inclui a chamada que estourou o tempo. Este módulo ficou
só como a porta que o /health e os testes já usavam.
"""

from src.observability.metrics import metrics


class Telemetry:
    @staticmethod
    def snapshot() -> dict:
        return metrics.totals()

    @staticmethod
    def reset() -> None:
        metrics.reset()


telemetry = Telemetry()
