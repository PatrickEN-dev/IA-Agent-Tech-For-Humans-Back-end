import logging
import re
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded

from src.api.health_routes import router as health_router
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
from src.i18n import negotiate_locale, t, use_locale
from src.models.schemas import HealthResponse
from src.services.rate_limit import limiter
from src.services.telemetry import telemetry
from src.utils.exceptions import DomainError
from src.utils.logging_config import request_id_var, setup_logging

APP_VERSION = "0.3.0"
REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9-]{8,64}")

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

    if settings.uses_default_jwt_secret():
        logger.warning(
            "JWT_SECRET_KEY is using the development default; set a real secret in production"
        )

    # O disco do Render gratuito é efêmero, então o banco precisa existir a cada boot.
    # Com DEMO_RESET_ON_START a demo também volta sempre a um estado conhecido.
    await seed_database(reset=settings.demo_reset_on_start)

    logger.info(
        "Starting %s v%s (llm=%s, model=%s, demo=%s, cpf_provider=%s)",
        app.title,
        APP_VERSION,
        settings.llm_enabled(),
        llm_service.gateway.status()["model"],
        settings.demo_mode,
        settings.cpf_provider,
    )

    llm_service.warmup()
    async with mcp_channel(app):
        yield

    await exchange_agent.aclose()
    await address_service.aclose()
    await cpf_provider.aclose()
    await dispose_engine()


app = FastAPI(
    title="Agente Bancário Inteligente",
    description="Intelligent Banking Agent API",
    version=APP_VERSION,
    lifespan=lifespan,
)

app.state.limiter = limiter
app.include_router(router, prefix="/api")
app.include_router(health_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
    """Um id por requisição, propagado para todos os logs daquele turno.

    Sem ele, investigar "a conversa do fulano travou" em um log concorrente é
    impossível: as linhas de várias sessões se intercalam.
    """
    # O id do cliente só vale se tiver cara de id: ele vai para toda linha de log e para o
    # trace, e um cabeçalho livre permitia forjar uma linha inteira.
    received = request.headers.get("X-Request-ID", "")
    request_id = received if REQUEST_ID_PATTERN.fullmatch(received) else uuid.uuid4().hex[:12]
    token = request_id_var.set(request_id)
    try:
        with use_locale(negotiate_locale(request.headers.get("Accept-Language"))):
            response = await call_next(request)
    finally:
        request_id_var.reset(token)
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    logger.warning("Rate limit atingido em %s", request.url.path)
    return JSONResponse(
        status_code=429,
        content={
            "detail": t("api.rate_limited", negotiate_locale(request.headers.get("Accept-Language")))
        },
    )


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
    """Um tradutor só para as regras de negócio, no lugar de um `try` por rota."""
    # O idioma já é o da requisição, ou o que o corpo dela pediu: ver `src/api/dependencies.py`.
    content = {"detail": {"code": exc.code, "message": exc.message}}
    return JSONResponse(status_code=exc.status_code, content=content)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Diz qual campo falhou, sem devolver o que foi enviado.

    O padrão do FastAPI repete o valor na resposta: um `Infinity` virava erro 500, porque não
    existe em JSON, e um CPF digitado errado voltava em claro.
    """
    detail = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Erro inesperado: registra o traceback e devolve um JSON previsivel para o front."""
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "detail": t(
                "api.internal_error", negotiate_locale(request.headers.get("Accept-Language"))
            )
        },
    )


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
