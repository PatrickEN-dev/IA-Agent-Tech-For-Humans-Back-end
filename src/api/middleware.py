"""O que vale para toda requisição, antes de qualquer rota.

São middlewares ASGI puros. O `@app.middleware("http")` do Starlette roda a rota em outra tarefa
e deixa a exceção passar por fora: a resposta 500 saía sem os cabeçalhos daqui, e a linha de log
do erro, justamente ela, saía sem o id da requisição.
"""

import logging
import re
import uuid

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.config import Settings
from src.country import BRAZIL, use_country
from src.i18n import negotiate_locale, t, use_locale
from src.services.rate_limit import SESSION_HEADER, RateLimited, enforce
from src.services.visitor import visitor_key
from src.utils.exceptions import DomainError
from src.utils.logging_config import request_id_var

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"
# Com pelo menos uma letra: o id é o único campo do log que não passa pela máscara, e só com
# números e hífens caberia nele um CPF ou uma data.
_REQUEST_ID = re.compile(r"(?=.*[A-Za-z])[A-Za-z0-9-]{8,64}")

# As sondas ficam fora do limite: chegam pelo mesmo endereço de quem ataca direto, e um 429 na
# sonda faria o provedor reiniciar um serviço que está bem.
HEALTH_PATHS = frozenset({"/health", "/health/live", "/health/ready"})
# O Swagger carrega script e estilo de um CDN; com a política da API a página abriria em branco.
DOCS_PATHS = frozenset({"/docs", "/redoc"})

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    # Toda resposta pode ter dado de um cliente: nenhum cache, do navegador ao CDN, a guarda.
    "Cache-Control": "no-store",
}
# A API só devolve JSON. Se um navegador for convencido a abrir uma resposta como página, ela não
# carrega nem executa nada.
API_CONTENT_POLICY = "default-src 'none'; frame-ancestors 'none'"

# Quanto de um corpo recusado ainda se lê, sem guardar, para a resposta chegar a quem errou por
# pouco. Quem manda mais que isso perde a conexão.
DRAIN_BYTES = 1024 * 1024


class BodyTooLarge(DomainError):
    code = "body_too_large"
    status_code = 413


def error_response(error: DomainError) -> JSONResponse:
    """O formato único de erro de negócio. O texto sai no idioma ativo."""
    return JSONResponse(
        status_code=error.status_code,
        content={"detail": {"code": error.code, "message": error.message}},
        headers=error.headers,
    )


def _route_of(scope: Scope) -> str:
    """O modelo da rota ("/api/address/{cep}"), porque o caminho real pode ter o CEP de alguém."""
    return getattr(scope.get("route"), "path", "(unmatched route)")


class RequestContextMiddleware:
    """O mais externo: id, idioma, cabeçalhos de segurança e a última rede para exceções."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        # O id do cliente só vale se tiver cara de id: ele vai para toda linha de log e para o
        # trace, e um cabeçalho livre permitia forjar uma linha inteira.
        received = headers.get(REQUEST_ID_HEADER, "")
        request_id = received if _REQUEST_ID.fullmatch(received) else uuid.uuid4().hex[:12]
        started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                response_headers = MutableHeaders(scope=message)
                response_headers[REQUEST_ID_HEADER] = request_id
                for name, value in SECURITY_HEADERS.items():
                    response_headers.setdefault(name, value)
                if scope["path"] not in DOCS_PATHS:
                    response_headers.setdefault("Content-Security-Policy", API_CONTENT_POLICY)
            await send(message)

        token = request_id_var.set(request_id)
        try:
            # O país também recomeça aqui. Um pedido em fila na mesma conexão nasce dentro do anterior,
            # com as variáveis de contexto dele, e quem não informa o país está no Brasil.
            with (
                use_locale(negotiate_locale(headers.get("Accept-Language"))),
                use_country(BRAZIL.code),
            ):
                try:
                    await self.app(scope, receive, send_with_headers)
                except Exception:
                    logger.exception("Unhandled error on %s %s", scope["method"], _route_of(scope))
                    if started:
                        # Metade da resposta já saiu: só resta derrubar a conexão.
                        raise
                    response = JSONResponse({"detail": t("api.internal_error")}, status_code=500)
                    await response(scope, receive, send_with_headers)
        finally:
            request_id_var.reset(token)


class BodyLimitMiddleware:
    """Recusa corpo grande antes de alguém montar o JSON inteiro em memória.

    O `Content-Length` resolve o caso honesto. Como ele pode faltar ou mentir, os bytes também são
    contados na chegada.
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = Headers(scope=scope).get("Content-Length", "0")
        # O teto de dígitos vem antes do `int`, que levanta erro com milhares deles.
        if not declared.isdecimal() or len(declared) > 15 or int(declared) > self.max_bytes:
            await self._refuse(scope, receive, send)
            return

        # O corpo é lido aqui e entregue de novo para a rota. Contar enquanto a rota lê seria
        # tarde: a recusa teria de interromper uma resposta que talvez já tenha começado.
        buffered: list[Message] = []
        size = 0
        while True:
            message = await receive()
            buffered.append(message)
            size += len(message.get("body", b""))
            if size > self.max_bytes:
                await self._refuse(scope, receive, send)
                return
            if message["type"] != "http.request" or not message.get("more_body", False):
                break

        pending = iter(buffered)

        async def replay() -> Message:
            message = next(pending, None)
            return message if message is not None else await receive()

        await self.app(scope, replay, send)

    async def _refuse(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Responde 413 depois de jogar fora o que ainda está chegando, até um teto.

        Fechar a conexão com o cliente ainda enviando faz o sistema dele descartar a resposta, e a
        tela mostraria "sem conexão" no lugar do motivo.
        """
        discarded = 0
        while discarded <= DRAIN_BYTES:
            message = await receive()
            discarded += len(message.get("body", b""))
            if message["type"] != "http.request" or not message.get("more_body", False):
                break
        await error_response(BodyTooLarge())(scope, receive, send)


class RateLimitMiddleware:
    """O limite que vale para toda rota, inclusive para a que alguém criar e esquecer de limitar."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] not in HEALTH_PATHS:
            try:
                enforce("default", visitor_key(HTTPConnection(scope)))
            except RateLimited as error:
                await error_response(error)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def install_middleware(app: FastAPI, settings: Settings) -> None:
    """Monta a pilha. O último a entrar é o mais externo.

    O limite vem antes do corpo: quem já passou da cota não faz o servidor ler nada.
    """
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.add_middleware(RateLimitMiddleware)
    origins = settings.cors_origin_list()
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            # Nenhuma credencial é ambiente (cookie): a sessão vai no corpo ou em cabeçalho. Com
            # `True`, "*" passaria a refletir qualquer origem.
            allow_credentials=False,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Authorization", "Content-Type", REQUEST_ID_HEADER, SESSION_HEADER],
            expose_headers=[REQUEST_ID_HEADER, "Retry-After"],
        )
    app.add_middleware(RequestContextMiddleware)
