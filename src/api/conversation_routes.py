"""As rotas da conversa e a sessão que as outras rotas usam.

Uma rota que precisa do cliente pede `current_customer`; uma que só precisa da sessão pede
`current_session`. As duas leem o mesmo lugar que o chat, então não existe um segundo conceito de
"estar identificado".
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, status

from src.api.dependencies import require_demo_mode
from src.api.services import demo_service, engine
from src.conversation.session import Session, session_store
from src.country import set_country
from src.i18n import Locale, negotiate_locale
from src.models.chat_schemas import (
    ActionRequest,
    ChatRequest,
    ChatResponse,
    DemoLoginRequest,
    DemoResetRequest,
    InitRequest,
    SessionSnapshot,
)
from src.services.rate_limit import limit
from src.utils.exceptions import PersonaNotFound, SessionNotFound, SignInRequired


async def _session_id_in_body(request: Request) -> str | None:
    if request.method == "GET":
        return None
    try:
        body = await request.json()
    except (ValueError, RecursionError):  # um JSON com dez mil colchetes também não tem sessão
        return None
    value = body.get("session_id") if isinstance(body, dict) else None
    return value if isinstance(value, str) else None


async def current_session(
    request: Request, x_session_id: Annotated[str | None, Header()] = None
) -> Session:
    """A sessão do cabeçalho `X-Session-Id`, ou do `session_id` do corpo. 404 se não existe.

    O id nunca vem na URL, que vai parar em log de proxy e em histórico do navegador.
    """
    session = session_store.get(x_session_id or await _session_id_in_body(request))
    if session is None:
        raise SessionNotFound()
    # O da conta, depois do login: o dinheiro e os textos das rotas do cliente saem dele.
    set_country(session.country)
    if request.method != "GET":
        # Pedir uma revisão é atividade; a consulta automática da tela a cada 5 s não é.
        session_store.touch(session)
    return session


CurrentSession = Annotated[Session, Depends(current_session)]


def current_customer(session: CurrentSession) -> str:
    """O documento do cliente desta sessão. 401 se ninguém se identificou nela."""
    if session.cpf is None:
        raise SignInRequired()
    return session.cpf


CurrentCustomer = Annotated[str, Depends(current_customer)]


# ------------------------------------------------------------------ a conversa

router = APIRouter(prefix="/unified")


def _ui_locale(request: Request, locale: Locale | None) -> Locale | None:
    """O idioma da tela. Quem não manda `locale` é lido pelo `Accept-Language`, se houver um."""
    header = request.headers.get("Accept-Language")
    return locale or (negotiate_locale(header) if header else None)


@router.post("/init", response_model=ChatResponse)
@limit("init")
async def init_conversation(request: Request, payload: InitRequest | None = None) -> ChatResponse:
    asked = payload or InitRequest()
    return await engine.start(_ui_locale(request, asked.locale), country=asked.country)


@router.post("/chat", response_model=ChatResponse)
@limit("chat")
async def chat(request: Request, payload: ChatRequest) -> ChatResponse:
    return await engine.chat(
        payload.session_id,
        payload.message,
        ui_locale=_ui_locale(request, payload.locale),
        country=payload.country,
        client_message_id=payload.client_message_id,
    )


@router.post("/actions/{action_id}", response_model=ChatResponse)
@limit("chat")
async def settle_action(request: Request, action_id: str, payload: ActionRequest) -> ChatResponse:
    return await engine.act(
        payload.session_id,
        action_id,
        confirm=payload.decision == "confirm",
        ui_locale=_ui_locale(request, payload.locale),
        country=payload.country,
    )


@router.get("/session", response_model=SessionSnapshot)
async def read_session(session: CurrentSession) -> SessionSnapshot:
    """A conversa inteira, para a tela se redesenhar depois de um F5."""
    return engine.snapshot(session)


@router.delete("/session", status_code=status.HTTP_204_NO_CONTENT)
async def end_session(session: CurrentSession) -> None:
    """Encerra de verdade: a sessão deixa de valer e a cópia da persona é apagada."""
    await engine.end(session)


@router.post(
    "/demo-login", response_model=ChatResponse, dependencies=[Depends(require_demo_mode)]
)
@limit("demo")
async def demo_login(request: Request, payload: DemoLoginRequest) -> ChatResponse:
    """Entra como uma persona em uma chamada só.

    O front poderia mandar CPF e data como duas mensagens de chat, mas isso exibiria o CPF como se
    o visitante o tivesse digitado e deixaria a sessão pela metade se a segunda chamada falhasse.
    """
    persona = await demo_service.get_persona(payload.persona_id)
    if persona is None:
        raise PersonaNotFound()
    return await engine.demo_login(
        payload.session_id,
        persona,
        ui_locale=_ui_locale(request, payload.locale),
        country=payload.country,
    )


@router.post(
    "/demo-reset", response_model=ChatResponse, dependencies=[Depends(require_demo_mode)]
)
@limit("demo")
async def demo_reset(request: Request, payload: DemoResetRequest) -> ChatResponse:
    """Volta a cópia da persona ao ponto de partida, sem mexer na de nenhum outro visitante."""
    return await engine.demo_reset(
        payload.session_id, ui_locale=_ui_locale(request, payload.locale)
    )
