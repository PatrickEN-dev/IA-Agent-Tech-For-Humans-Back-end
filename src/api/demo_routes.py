"""O que só existe na demonstração: as personas, o laboratório do guarda e os números.

Nada aqui depende de sessão nem mostra dado de cliente.
"""

from typing import Any

from fastapi import APIRouter, Depends, Request

from src.api.dependencies import answer_in_language_of, require_demo_mode
from src.api.services import demo_service, llm_service
from src.config import get_settings
from src.i18n import t
from src.models.demo_schemas import (
    GuardLabRequest,
    GuardLabResult,
    GuardLabScenario,
    GuardLabScenarios,
    GuardVerdictView,
    MetricsView,
)
from src.models.schemas import DemoPersonasResponse
from src.observability.metrics import metrics
from src.services import guard_lab
from src.services.eval_reports import read_reports
from src.services.rate_limit import limit

router = APIRouter(prefix="/demo", dependencies=[Depends(require_demo_mode)])


@router.get("/personas", response_model=DemoPersonasResponse)
async def list_demo_personas() -> DemoPersonasResponse:
    return DemoPersonasResponse(
        demo_mode=True,
        signup_enabled=get_settings().signup_enabled,
        aviso=t("demo.notice"),
        personas=await demo_service.list_personas(),
    )


@router.get("/guard-lab", response_model=GuardLabScenarios)
async def list_guard_scenarios() -> GuardLabScenarios:
    return GuardLabScenarios(
        scenarios=[
            GuardLabScenario(id=scenario.id, technical=scenario.technical)
            for scenario in guard_lab.SCENARIOS
        ]
    )


@router.post("/guard-lab", response_model=GuardLabResult)
@limit("guard_lab")
async def try_to_fool_the_guard(request: Request, payload: GuardLabRequest) -> GuardLabResult:
    """O visitante escreve no lugar de um modelo comprometido. Nenhum modelo é chamado."""
    answer_in_language_of(payload)
    verdict, delivered = guard_lab.judge(payload.scenario_id, payload.rewrite)
    return GuardLabResult(verdict=GuardVerdictView.of(verdict), delivered=delivered)


@router.get("/metrics", response_model=MetricsView)
async def read_metrics(request: Request) -> dict[str, Any]:
    return metrics.snapshot(
        llm_service.gateway.status(),
        version=request.app.version,
        commit=get_settings().render_git_commit,
    )


@router.get("/evals")
async def read_evals() -> dict[str, Any]:
    """O relatório como o CI o gravou, inclusive com as frases que o sistema ainda erra."""
    return read_reports(get_settings().evals_dir)
