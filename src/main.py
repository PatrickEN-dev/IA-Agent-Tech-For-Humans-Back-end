import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from src.api.health_routes import router as health_router
from src.api.middleware import error_response, install_middleware
from src.api.routes import (
    address_service,
    cpf_provider,
    exchange_agent,
    llm_service,
    router,
)
from src.api.services import agent_access_service, decision_service
from src.config import get_settings
from src.db.seed import seed_database
from src.db.session import dispose_engine
from src.models.schemas import HealthResponse
from src.services.rate_limit import check_rules
from src.services.telemetry import telemetry
from src.utils.exceptions import DomainError
from src.utils.logging_config import setup_logging

APP_VERSION = "0.3.0"

logger = logging.getLogger(__name__)


@asynccontextmanager
async def mcp_channel(app: FastAPI) -> AsyncGenerator[None, None]:
    """A porta do assistente do cliente. O import fica aqui dentro: desligada, ela não custa nada."""
    settings = get_settings()
    if not settings.mcp_enabled:
        yield
        return
    from src.mcp_server import serve

    async with serve(app, agent_access_service, decision_service, settings):
        logger.info("MCP server at %s", settings.mcp_url())
        yield


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    settings = get_settings()
    setup_logging(settings.log_level, json_logs=settings.json_logs)

    if settings.jwt_secret_was_drawn:
        logger.warning("JWT_SECRET_KEY is missing or weak: using a random one until the next restart")
    if settings.rate_limit_enabled and not settings.proxy_secret:
        logger.warning("PROXY_SECRET is not set: visitors behind the same proxy share one quota")

    check_rules()

    # O disco do Render gratuito é efêmero, então o banco precisa existir a cada boot.
    # Com DEMO_RESET_ON_START a demo também volta sempre a um estado conhecido.
    await seed_database(reset=settings.demo_reset_on_start)

    logger.info(
        "Starting %s v%s (llm=%s, model=%s, demo=%s, cpf_provider=%s)",
        app.title,
        APP_VERSION,
        settings.has_model(),
        llm_service.gateway.status()["model"],
        settings.demo_mode,
        settings.cpf_provider,
    )

    warmup = asyncio.create_task(llm_service.warmup())
    async with mcp_channel(app):
        yield

    # O import que já começou termina na linha dele; aqui só se deixa de esperar por ele.
    warmup.cancel()
    await exchange_agent.aclose()
    await address_service.aclose()
    await cpf_provider.aclose()
    await dispose_engine()


app = FastAPI(
    title="Banco Ágil",
    description=(
        "Credit assistant of a fictional bank, in Portuguese and English: code decides, the customer "
        "confirms, a person can review."
    ),
    version=APP_VERSION,
    lifespan=lifespan,
    # Uma barra a mais no fim virava um desvio montado com o `Host` do pedido e, atrás do proxy da
    # hospedagem, com http: quem o seguisse mandaria o token ou o id da sessão em claro.
    redirect_slashes=False,
)

app.include_router(router, prefix="/api")
app.include_router(health_router)
install_middleware(app, get_settings())


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
    """Um tradutor só para as regras de negócio, no lugar de um `try` por rota."""
    # O idioma já é o da requisição: `RequestContextMiddleware` o deixou no contexto.
    return error_response(exc)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Diz qual campo falhou, sem devolver o que foi enviado.

    O padrão do FastAPI repete o valor na resposta: um `Infinity` virava erro 500, porque não
    existe em JSON, e um CPF digitado errado voltava em claro.
    """
    detail = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": detail})


@app.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    settings = get_settings()
    snapshot = telemetry.snapshot()
    return HealthResponse(
        status="healthy",
        version=APP_VERSION,
        # Falso também com o orçamento do dia gasto ou o provedor fora: é o estado de agora,
        # não o que a configuração promete.
        llm_enabled=llm_service.gateway.enabled,
        demo_mode=settings.demo_mode,
        signup_enabled=settings.signup_enabled,
        cpf_provider=settings.cpf_provider,
        turns_total=snapshot["turns_total"],
        llm_turns_total=snapshot["llm_turns_total"],
        llm_turn_ratio=snapshot["llm_turn_ratio"],
    )
