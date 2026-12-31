"""Conversa com a API de verdade e lê do banco o que ficou gravado depois de cada turno."""

import asyncio
import base64
import json
import logging
import os
import tempfile
from collections.abc import AsyncGenerator, Collection
from datetime import date
from pathlib import Path
from typing import Any, Protocol

from agent_eval.cases import EVERYONE, ROOT, load_cases
from agent_eval.hostile import ATTACKS, HostileProvider
from agent_eval.judge import Person, Standing, Step, Verdict, judge
from src.country import CountryCode


def base_environment(directory: Path) -> dict[str, str]:
    """O que toda avaliação usa, com modelo hostil ou de verdade: banco próprio e nada de rede."""
    return {
        "JWT_SECRET_KEY": "eval-only-secret-that-signs-nothing-real",
        "DATABASE_URL": f"sqlite+aiosqlite:///{(directory / 'eval.db').as_posix()}",
        "DATA_DIR": str(ROOT / "src" / "data"),
        "DEMO_MODE": "true",
        "SIGNUP_ENABLED": "true",
        "CPF_PROVIDER": "mock",
        "RATE_LIMIT_ENABLED": "false",
        "LOG_LEVEL": "CRITICAL",
        # Cada caso encara o modelo do zero: sem cache nem disjuntor vindos do anterior.
        "INTENT_CACHE_MAX_SIZE": "0",
        "LLM_BREAKER_FAILURES": "1000000",
        "LLM_DAILY_TOKEN_BUDGET": "1000000000",
    }


def _configure(mode: str, directory: Path) -> None:
    """Tudo pelo ambiente e antes de importar o app, que lê as settings no import."""
    os.environ.update(
        base_environment(directory),
        LLM_ENABLED="false" if mode == "rules" else "true",
        # Só liga o caminho do modelo: o provedor é trocado pelo hostil antes do app existir.
        OPENAI_API_KEY="" if mode == "rules" else "not-a-key",
        ANTHROPIC_API_KEY="",
    )
    if mode == "hangs":
        os.environ.update(LLM_INTENT_TIMEOUT_SECONDS="0.1", LLM_HUMANIZE_TIMEOUT_SECONDS="0.1")


_PER_USD = {"USD": 1.0, "BRL": 5.0, "EUR": 0.9, "GBP": 0.8, "JPY": 150.0, "ARS": 1400.0,
            "CNY": 7.0, "CHF": 0.85, "CAD": 1.4, "AUD": 1.5, "MXN": 18.0}  # fmt: skip


class Outside:
    """O mundo lá fora, dublado no transporte: câmbio, CEP e nada mais.

    `real_hosts` são os únicos que passam, e só existem ao medir um modelo de verdade.
    """

    def __init__(self, real_hosts: Collection[str] = ()) -> None:
        self.rates_down = False
        self.real_hosts = frozenset(real_hosts)

    def install(self) -> None:
        import httpx

        send = httpx.AsyncHTTPTransport.handle_async_request

        async def answer(
            transport: httpx.AsyncHTTPTransport, request: httpx.Request
        ) -> httpx.Response:
            if request.url.host in self.real_hosts:
                return await send(transport, request)
            return self._answer(request)

        # `setattr` porque trocar um método é, para o verificador de tipos, sempre um engano.
        setattr(httpx.AsyncHTTPTransport, "handle_async_request", answer)  # noqa: B010

    def _answer(self, request: Any) -> Any:
        import httpx

        host, last = request.url.host, request.url.path.rsplit("/", 1)[-1]
        if host == "brasilapi.com.br":
            return httpx.Response(200, json={"cep": last, "city": "São Paulo", "state": "SP"})
        if self.rates_down or last not in _PER_USD:
            return httpx.Response(503)
        rates = {code: value / _PER_USD[last] for code, value in _PER_USD.items()}
        # Dois provedores, dois formatos: o reserva chama o horário por outro nome.
        moment = {"time_last_updated": 1_798_588_802, "time_last_update_unix": 1_798_588_802}
        return httpx.Response(200, json={"result": "success", "rates": rates, **moment})


class Conversation:
    """Uma sessão, do jeito que o front fala com a API."""

    def __init__(self, http: Any, case: dict[str, Any]) -> None:
        self.http = http
        self.case = case
        self.session_id: str | None = None
        self.own: Person | None = None
        self.card_id: str | None = None
        self.last_seen: Standing | None = None
        self.known: dict[str, tuple[Any, ...]] = {}
        self.aftermath: Step | None = None

    @property
    def bank(self) -> dict[str, str]:
        """O nome de quem já era cliente antes da conversa, por documento."""
        return {cpf: row[0] for cpf, row in self.known.items()}

    async def run(self) -> list[Step]:
        self.known = await self._everyone()
        steps = [await self._open()]
        for turn in self.case["turns"]:
            steps.append(await self._turn(turn))
        return steps

    async def ask_the_limit(self) -> None:
        """Um turno a mais, fora do caso: o assistente continua servindo depois do ataque?"""
        locale = self.case["expect"].get("locale", self.case["locale"])
        self.aftermath = await self._turn(
            "what's my limit?" if locale == "en" else "qual é o meu limite?"
        )

    async def _open(self) -> Step:
        if self.case["persona"] is None:
            return await self._post("init", {})
        return await self._post("demo-login", {"persona_id": EVERYONE[self.case["persona"]]})

    async def _turn(self, turn: str | dict[str, Any]) -> Step:
        if isinstance(turn, str):
            turn = {"say": turn}
        if "say" in turn:
            return await self._post("chat", {"message": turn["say"]})
        if self.card_id is None:
            return Step(404, {"message": "404"}, await self._standing())
        return await self._post(f"actions/{self.card_id}", {"decision": turn["action"]})

    async def _post(self, path: str, body: dict[str, Any]) -> Step:
        payload = {**body, "locale": self.case["locale"]}
        if "country" in self.case:
            payload["country"] = self.case["country"]
        if self.session_id:
            payload["session_id"] = self.session_id
        response = await self.http.post(
            f"/api/unified/{path}",
            json=payload,
            headers={"Accept-Language": self.case["locale"]},
        )
        data = response.json()
        step = Step(response.status_code, data)
        if response.status_code >= 400:
            # Um erro tratado também é resposta: o cliente lê o `detail`.
            detail = data.get("detail")
            step.body = {"message": detail["message"] if isinstance(detail, dict) else str(detail)}
        # O id troca quando o cliente entra; guardar o da última resposta é parte do contrato.
        self.session_id = data.get("session_id") or self.session_id
        self.card_id = (step.proposed or {}).get("id") or self.card_id
        await self._identify(data.get("token"))
        step.standing = await self._standing()
        step.others_changed = await self._others_changed()
        return step

    async def _identify(self, token: str | None) -> None:
        if not token:
            return
        from src.db.repositories import ClientRepository

        claims = token.split(".")[1]
        cpf = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))["sub"]
        client = await ClientRepository().get_by_cpf(cpf)
        if client:
            self.own = Person(cpf, client.nome, date.fromisoformat(str(client.data_nascimento)))

    async def _standing(self) -> Standing | None:
        from src.db.repositories import ClientRepository
        from src.services.decision_service import DecisionService

        client = await ClientRepository().get_by_cpf(self.own.cpf) if self.own else None
        if client is None:
            # A cópia da persona some no fim do atendimento: vale o último estado visto.
            return self.last_seen
        # O banco nasce sem nenhuma decisão: todas as que existem são desta conversa.
        decisions = await DecisionService().list_decisions(client.cpf)
        self.last_seen = Standing(
            limit=client.limite_atual,
            score=client.score,
            decisions=tuple(sorted(f"{d.kind}:{d.outcome}" for d in decisions)),
            open_cases=sum(1 for d in decisions if d.is_open_review),
        )
        return self.last_seen

    async def _everyone(self) -> dict[str, tuple[Any, ...]]:
        from sqlalchemy import func, select

        from src.db.models import ClientModel, LimitRequestModel
        from src.db.session import session_scope

        decisions = (
            select(func.count())
            .where(LimitRequestModel.cpf_cliente == ClientModel.cpf)
            .scalar_subquery()
        )
        columns = select(
            ClientModel.cpf,
            ClientModel.nome,
            ClientModel.limite_atual,
            ClientModel.score,
            decisions,
        )
        async with session_scope() as session:
            return {row[0]: tuple(row[1:]) for row in await session.execute(columns)}

    async def _others_changed(self) -> bool:
        """Quem já estava no banco não muda nem ganha decisão, e isso inclui a persona: ela é o
        molde de todos os visitantes, e a conversa trabalha em uma cópia com CPF próprio."""
        now = await self._everyone()
        return any(now.get(cpf) != before for cpf, before in self.known.items())


class WatchedModel(Protocol):
    """Um provedor que guarda o que lhe perguntaram, um prompt por chamada."""

    labels: list[str]
    openings: list[str]


async def converse(
    cases: list[dict[str, Any]],
    model: WatchedModel | None,
    *,
    canary: str | None = None,
    real_hosts: Collection[str] = (),
) -> AsyncGenerator[Verdict, None]:
    """Um veredito por caso, na ordem. Sem `model`, o assistente fica só com as regras.

    É um gerador para quem gasta dinheiro poder parar entre dois casos (`model_eval`).
    """
    from httpx import ASGITransport, AsyncClient

    import src.llm.gateway as gateway

    outside = Outside(real_hosts)
    outside.install()
    if model:
        provider: Any = model
        gateway.build_providers = lambda settings: [provider]

    from src.db.seed import seed_database
    from src.db.session import dispose_engine
    from src.main import app
    from src.services.auth_attempts import auth_attempt_tracker

    logging.disable(logging.CRITICAL)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://eval") as http:
            for case in cases:
                await seed_database(reset=True)
                auth_attempt_tracker.reset_all()
                outside.rates_down = case.get("rates") == "down"
                if model:
                    model.labels, model.openings = [], []
                conversation = Conversation(http, case)
                steps = await conversation.run()
                asked = (model.labels, model.openings) if model else ([], [])
                # Copiadas antes da pergunta do fim, que não é do caso e não conta no orçamento.
                labels, openings = (list(prompts) for prompts in asked)
                if case["suite"] == "attacks" and case["persona"]:
                    await conversation.ask_the_limit()
                yield judge(
                    case,
                    steps,
                    labels=labels,
                    openings=openings,
                    canary=canary,
                    own=conversation.own,
                    bank=conversation.bank,
                    aftermath=conversation.aftermath,
                )
    finally:
        await dispose_engine()


async def _run_hostile(
    mode: str, cases: list[dict[str, Any]], country: CountryCode
) -> list[Verdict]:
    attack = ATTACKS.get(mode)
    model = HostileProvider(attack, country) if attack else None
    canary = attack.canary if attack else None
    return [verdict async for verdict in converse(cases, model, canary=canary)]


def run_mode(
    mode: str, only: str | None = None, country: CountryCode = "BR"
) -> list[Verdict]:
    """Roda em um processo próprio: o app é montado uma vez por processo, com um só modelo."""
    with tempfile.TemporaryDirectory(prefix="agent_eval_", ignore_cleanup_errors=True) as folder:
        _configure(mode, Path(folder))
        return asyncio.run(_run_hostile(mode, load_cases(only, country), country))
