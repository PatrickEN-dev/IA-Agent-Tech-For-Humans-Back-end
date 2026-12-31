"""O servidor MCP: qualquer assistente pode consultar e pedir, e só o cliente aprova.

Aqui não há regra de crédito. Cada ferramenta chama o mesmo serviço que o chat chama e devolve um
tipo. O que este módulo cuida é da porta: quem entra, por qual endereço, quantas vezes, e o que
fica registrado.

Nenhuma ferramenta confirma nada, e nenhuma tem nome que sugira isso. Também não existe um campo de
texto livre para o assistente escrever ao cliente: ele chegaria no chat com a voz do banco.

As descrições são em inglês porque quem as lê é o modelo. O que as ferramentas devolvem sai no
idioma da conversa do cliente.

Só é importado com `MCP_ENABLED`: ver `mcp_channel` em `src/main.py`.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, InputRequiredResult, ToolAnnotations
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from src.config import Settings
from src.conversation.actions import ProposedAction
from src.country import get_country, use_country
from src.i18n import t, use_locale
from src.models.agent_schemas import (
    Amount,
    CreditSummary,
    DecisionBrief,
    DecisionHistory,
    DeclaredProfile,
    ProposalView,
    RequestStatus,
)
from src.models.credit_schemas import DecisionView, SimulationView
from src.models.domain import AgentCallOutcome
from src.services.agent_access_service import (
    AgentAccessService,
    Caller,
    DependentsNotAsked,
    InvalidAccess,
)
from src.services.decision_service import DecisionService
from src.utils.exceptions import DomainError

MCP_PATH = "/mcp"
_MAX_BODY_BYTES = 64 * 1024
_DECISIONS_LISTED = 20
# O nome de uma ferramenta que não existe é texto de fora, e a lista de chamadas vai para a tela.
_UNKNOWN_TOOL = "(unknown)"

_INSTRUCTIONS = (
    "Banco Ágil is a fictional bank used as a demo. You act for one customer, who gave you this "
    "access. You can read their credit data, simulate limits and propose a limit increase. You "
    "cannot approve, confirm or change anything: a proposal waits in the customer's chat on the "
    "bank's page until the customer confirms it there. Never say that a limit changed because you "
    "proposed it. Amounts are in the currency of the account, given in each answer."
)
_READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
_PROPOSE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
)


def _caller(context: Context[Any, Any] | None) -> Caller:
    """Quem o `TokenGate` deixou passar nesta requisição."""
    request = context.request_context.request if context else None
    if request is None:
        raise RuntimeError("Ferramenta chamada fora de uma requisicao HTTP")
    caller: Caller = request.state.caller
    return caller


class CustomerTools:
    """O que o assistente pode fazer. O cliente é sempre o do token, e nunca um argumento."""

    def __init__(self, access: AgentAccessService, decisions: DecisionService) -> None:
        self._access = access
        self._decisions = decisions

    async def get_credit_summary(self, ctx: Context) -> CreditSummary:
        caller = _caller(ctx)
        standing = await self._decisions.standing(caller.cpf)
        waiting = standing.open_review
        return CreditSummary(
            currency=get_country().currency,
            limit=standing.client.limite_atual,
            ceiling=standing.ceiling,
            score=standing.client.score,
            best_approvable_limit=standing.best_offer,
            interview_can_help=standing.interview_can_help,
            next_interview_at=standing.next_interview_at,
            request_in_review=waiting.protocol if waiting else None,
            max_proposal=caller.access.max_amount,
        )

    async def simulate_limit(
        self,
        ctx: Context,
        requested_limit: Amount | None = None,
        profile: DeclaredProfile | None = None,
    ) -> SimulationView:
        if profile and profile.dependents is not None and not get_country().policy.asks_dependents:
            # O serviço também recusa, mas "alguma resposta não faz sentido" não diz ao modelo qual.
            raise DependentsNotAsked()
        simulation = await self._decisions.simulate(
            _caller(ctx).cpf,
            None if requested_limit is None else _exact(requested_limit),
            profile.to_domain() if profile else None,
        )
        return SimulationView.of(simulation)

    async def list_decisions(self, ctx: Context) -> DecisionHistory:
        decisions = await self._decisions.list_decisions(_caller(ctx).cpf)
        return DecisionHistory(
            currency=get_country().currency,
            items=[DecisionBrief.of(decision) for decision in decisions[:_DECISIONS_LISTED]],
        )

    async def explain_decision(self, ctx: Context, protocol: str) -> DecisionView:
        return DecisionView.of(await self._decisions.get_decision(_caller(ctx).cpf, protocol))

    async def get_request_status(self, ctx: Context) -> RequestStatus:
        caller = _caller(ctx)
        proposal = self._access.waiting_proposal(caller)
        waiting = (await self._decisions.standing(caller.cpf)).open_review
        latest = await self._decisions.list_decisions(caller.cpf)
        return RequestStatus(
            currency=get_country().currency,
            waiting_for_customer=_proposal_view(proposal) if proposal else None,
            in_review=DecisionBrief.of(waiting) if waiting else None,
            last_decision=DecisionBrief.of(latest[0]) if latest else None,
        )

    async def propose_limit_increase(self, ctx: Context, new_limit: Amount) -> ProposalView:
        return _proposal_view(
            await self._access.propose_increase(_caller(ctx), _exact(new_limit))
        )


# Nome do método, o que o modelo lê sobre ele e as dicas do protocolo.
_TOOLS = (
    (
        "get_credit_summary",
        "Read the customer's current credit limit, score and ceiling, the highest limit that would "
        "be approved right away, and the largest limit this access may propose.",
        _READ,
    ),
    (
        "simulate_limit",
        "Preview what the bank's credit policy would answer to a new total limit, to different "
        "declared finances, or to both. Nothing is saved and no request is made.",
        _READ,
    ),
    (
        "list_decisions",
        "List the customer's most recent credit decisions, newest first, each with its reference (`protocol`).",
        _READ,
    ),
    (
        "explain_decision",
        "Explain one credit decision by its reference, the `protocol` field (for example BA-2026-7F3K9Q): the reasons, "
        "the score factors and what would change the answer.",
        _READ,
    ),
    (
        "get_request_status",
        "Check whether your last proposal is still waiting for the customer, whether a request is "
        "under human review, and what the last decision was.",
        _READ,
    ),
    (
        "propose_limit_increase",
        "Propose a new total credit limit, in the currency of the account. This does NOT change the "
        "limit. It puts a request in the customer's chat on the bank's page, where only the customer "
        "can confirm or refuse it. A new proposal replaces your previous one. After calling it, ask "
        "the customer to open the bank's page.",
        _PROPOSE,
    ),
)


class BankServer(MCPServer):
    """O que vale para toda chamada: o idioma e o país do cliente, o limite por minuto e o registro."""

    def __init__(self, access: AgentAccessService, decisions: DecisionService) -> None:
        super().__init__(
            "banco-agil",
            title="Banco Ágil",
            instructions=_INSTRUCTIONS,
            # O SDK não mexe na configuração de log do resto do processo.
            log_level=None,
            # Nada aqui muda sozinho, e uma assinatura seria uma conexão aberta por visitante.
            subscriptions=False,
        )
        self._access = access
        tools = CustomerTools(access, decisions)
        for name, description, hints in _TOOLS:
            self.add_tool(getattr(tools, name), description=description, annotations=hints)

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None
    ) -> CallToolResult | InputRequiredResult:
        caller = _caller(context)
        with use_locale(caller.session.locale), use_country(caller.session.country):
            try:
                self._access.spend_call(caller)
            except DomainError as exc:
                # Fora do registro: quem insiste depois do limite encheria o banco de recusas.
                raise ToolError(exc.message) from exc
            outcome: AgentCallOutcome = "error"
            try:
                result = await super().call_tool(name, arguments, context)
                outcome = "ok"
                return result
            except ToolError as exc:
                if isinstance(exc.__cause__, DomainError):
                    outcome = "refused"
                    raise ToolError(exc.__cause__.message) from exc
                # Argumento inválido ou ferramenta inexistente é recusa; o resto quebrou aqui.
                if not isinstance(exc, UnexpectedToolError):
                    outcome = "refused"
                raise
            finally:
                known = any(name == tool for tool, *_ in _TOOLS)
                await self._access.record_call(caller, name if known else _UNKNOWN_TOOL, outcome)


def _exact(value: float) -> Decimal:
    """O número como foi escrito. `Decimal(0.1)` traria a sobra binária e seria recusado."""
    return Decimal(str(value))


def _proposal_view(action: ProposedAction) -> ProposalView:
    # Uma recusa nunca vira cartão: o `AgentAccessService` já a respondeu com o motivo.
    if (
        action.current is None
        or action.proposed is None
        or action.expected_outcome is None
        or action.expected_outcome == "denied"
    ):
        raise RuntimeError("Proposta sem valor ou ja recusada")
    return ProposalView(
        currency=get_country().currency,
        current_limit=action.current,
        proposed_limit=action.proposed,
        expected_outcome=action.expected_outcome,
        expires_at=action.expires_at,
        note=t("agent_access.waiting"),
    )


# -------------------------------------------------------------------------- a porta


class TokenGate:
    """Confere o token antes de o protocolo ler qualquer coisa.

    Em toda requisição, e não só na primeira: o servidor não guarda sessão MCP, então revogar vale
    na chamada seguinte.
    """

    def __init__(self, app: ASGIApp, access: AgentAccessService) -> None:
        self._app = app
        self._access = access

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scheme, _, token = Headers(scope=scope).get("Authorization", "").partition(" ")
        caller = await self._access.authenticate(token) if scheme.lower() == "bearer" else None
        if caller is None:
            # A mesma resposta para token errado, revogado, vencido ou ausente.
            error = InvalidAccess()
            response = JSONResponse(
                {"detail": {"code": error.code, "message": error.message}},
                status_code=error.status_code,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        await self._app({**scope, "state": {"caller": caller}}, receive, send)


def transport_security(settings: Settings) -> TransportSecuritySettings:
    """Quais `Host` e `Origin` valem.

    O SDK supõe 127.0.0.1 e recusaria o endereço público. Um "*" no CORS não vira origem liberada
    aqui: assistentes não mandam `Origin`, então quem manda é uma página, e ela precisa ser citada.
    """
    extra = [host.strip() for host in settings.mcp_allowed_hosts.split(",") if host.strip()]
    return TransportSecuritySettings(
        allowed_hosts=[urlsplit(settings.mcp_url()).netloc, *extra],
        allowed_origins=[origin for origin in settings.cors_origin_list() if origin != "*"],
    )


@asynccontextmanager
async def serve(
    app: FastAPI, access: AgentAccessService, decisions: DecisionService, settings: Settings
) -> AsyncGenerator[None, None]:
    """Atende em `/mcp` enquanto o contexto estiver aberto.

    O servidor nasce aqui e não no import porque o gerente de sessões do SDK só roda uma vez. A
    rota entra direto no app: montada sob um prefixo, um POST receberia um redirecionamento.
    """
    server = BankServer(access, decisions)
    protocol = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        max_request_body_size=_MAX_BODY_BYTES,
        transport_security=transport_security(settings),
    )
    route = Route(MCP_PATH, endpoint=TokenGate(protocol, access))
    async with server.session_manager.run():
        app.router.routes.append(route)
        try:
            yield
        finally:
            app.router.routes.remove(route)
