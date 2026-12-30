"""O que só existe na demonstração."""

from fastapi import APIRouter, Depends

from src.api.dependencies import require_demo_mode
from src.api.services import demo_service
from src.config import get_settings
from src.i18n import t
from src.models.schemas import DemoPersonasResponse

router = APIRouter(prefix="/demo", dependencies=[Depends(require_demo_mode)])


@router.get("/personas", response_model=DemoPersonasResponse)
async def list_demo_personas() -> DemoPersonasResponse:
    return DemoPersonasResponse(
        demo_mode=True,
        signup_enabled=get_settings().signup_enabled,
        aviso=t("demo.notice"),
        personas=await demo_service.list_personas(),
    )
