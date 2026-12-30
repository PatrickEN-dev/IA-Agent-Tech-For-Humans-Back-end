"""Limite de requisições: por visitante em toda rota, e por sessão no chat.

São três freios, e cada um cobre o ponto cego do outro:

- por visitante (`src/services/visitor.py`), em toda rota, com cota menor nas caras;
- por sessão, para quem troca de endereço no meio da conversa, e para quando o endereço do
  visitante não chega até aqui;
- o de chamadas ao modelo, um só para todos, em `src/llm/gateway.py`. Esse não devolve erro: o
  assistente passa a responder só com regras.

As configurações são lidas a cada requisição, e não no import: assim os testes ligam o limite
para um caso só, e a suíte inteira não leva 429 na segunda dezena.
"""

import functools
import hashlib
import inspect
import logging
import math
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.requests import HTTPConnection

from src.config import get_settings
from src.services.visitor import visitor_key
from src.utils.exceptions import DomainError
from src.utils.rate_window import RateWindow, parse_rule

logger = logging.getLogger(__name__)

Endpoint = Callable[..., Awaitable[Any]]

SESSION_HEADER = "X-Session-Id"

# Tipo de rota -> configuração com a regra. `default` vale para tudo, além da regra própria.
_RULES = {
    "default": "rate_limit_default",
    "chat": "rate_limit_chat",
    "auth": "rate_limit_auth",
    "signup": "rate_limit_signup",
    "init": "rate_limit_init",
    "demo": "rate_limit_demo",
    "address": "rate_limit_address",
    "guard_lab": "rate_limit_guard_lab",
    "simulate": "rate_limit_simulate",
    "session": "rate_limit_session",
}

# Tipos que também contam pela sessão. O simulador fica fora: ele leva a sessão no cabeçalho e
# consulta a cada movimento do controle, o que gastaria a cota de quem só quer conversar.
_PER_SESSION = frozenset({"chat"})

# Uma janela por tipo e regra: mudar a regra (só os testes mudam) começa uma contagem nova.
_windows: dict[tuple[str, str], RateWindow] = {}


class RateLimited(DomainError):
    """Pedidos demais. A espera, em segundos inteiros, vai no texto e no `Retry-After`."""

    code = "rate_limited"
    status_code = 429

    def __init__(self, retry_after: int) -> None:
        super().__init__(seconds=retry_after)
        self.headers = {"Retry-After": str(retry_after)}


def _rule(kind: str) -> str:
    return getattr(get_settings(), _RULES[kind])


def check_rules() -> None:
    """Confere todas as regras no boot: um limite com erro de digitação não pode virar nenhum."""
    for kind in _RULES:
        parse_rule(_rule(kind))


def reset() -> None:
    _windows.clear()


def enforce(kind: str, key: str) -> None:
    """Conta um pedido de `key`, ou levanta `RateLimited`."""
    if not get_settings().rate_limit_enabled:
        return
    rule = _rule(kind)
    window = _windows.get((kind, rule))
    if window is None:
        window = _windows[(kind, rule)] = RateWindow(*parse_rule(rule))
    wait = window.hit(key)
    if wait > 0:
        # Sem a chave: endereço e sessão identificam alguém, e o tipo basta para diagnosticar.
        logger.warning("Rate limit reached (%s)", kind)
        raise RateLimited(math.ceil(wait))


def _session_key(request: HTTPConnection, arguments: dict[str, Any]) -> str | None:
    in_body = (getattr(value, "session_id", None) for value in arguments.values())
    session_id = next(filter(None, in_body), None) or request.headers.get(SESSION_HEADER)
    # O resumo dá tamanho fixo a um texto que o cliente escolhe, e não guarda a credencial.
    return hashlib.sha256(session_id.encode()).hexdigest() if session_id else None


def limit(kind: str) -> Callable[[Endpoint], Endpoint]:
    """Aplica a regra de `kind` ao endpoint, que precisa receber `request: Request`.

    Nos tipos de `_PER_SESSION`, conta também pela sessão, que vem no corpo ou no cabeçalho.
    """

    def decorator(func: Endpoint) -> Endpoint:
        if "request" not in inspect.signature(func).parameters:
            raise TypeError(f"{func.__name__} precisa de `request: Request` para ter limite")

        @functools.wraps(func)
        async def limited(*args: Any, **kwargs: Any) -> Any:
            request = kwargs["request"]
            enforce(kind, visitor_key(request))
            session = _session_key(request, kwargs) if kind in _PER_SESSION else None
            if session:
                enforce("session", session)
            return await func(*args, **kwargs)

        return limited

    return decorator
