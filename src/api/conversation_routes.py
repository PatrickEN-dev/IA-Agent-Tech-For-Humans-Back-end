"""As rotas da conversa e a sessão que as outras rotas usam.

Uma rota que precisa do cliente pede `current_customer`; uma que só precisa da sessão pede
`current_session`. As duas leem o mesmo lugar que o chat, então não existe um segundo conceito de
"estar identificado".
"""

from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status

from src.conversation.session import Session, session_store
from src.i18n import t


async def _session_id_in_body(request: Request) -> str | None:
    if request.method == "GET":
        return None
    try:
        body = await request.json()
    except ValueError:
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
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=t("api.session_not_found"))
    return session


CurrentSession = Annotated[Session, Depends(current_session)]


def current_customer(session: CurrentSession) -> str:
    """O CPF do cliente desta sessão. 401 se ninguém se identificou nela."""
    if session.cpf is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail=t("api.sign_in_required"))
    return session.cpf


CurrentCustomer = Annotated[str, Depends(current_customer)]
