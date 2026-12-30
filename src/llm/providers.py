"""Os provedores de modelo, atrás dos adaptadores do LangChain.

Único módulo que importa um SDK de modelo, e só `gateway` importa este módulo; quem garante
as duas coisas é `tests/test_llm_architecture.py`. O import do LangChain é tardio porque
custa segundos no boot e o assistente funciona sem ele.
"""

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol

from src.config import Settings

logger = logging.getLogger(__name__)

# O mesmo teto serve às duas tarefas: um rótulo em JSON ou uma frase curta.
MAX_OUTPUT_TOKENS = 200


@dataclass(frozen=True)
class ModelSpec:
    """Preço em dólar por milhão de tokens e os parâmetros que o modelo exige.

    `temperature` não aparece em nenhum: o Claude Haiku 5.5 pede que seja omitida e a OpenAI
    não documenta suporte no gpt-6-luna. Os dois raciocinam por padrão, o que aqui só gasta
    tempo e tokens, porque a tarefa é escolher um rótulo ou escrever uma frase.
    """

    input_usd: float
    cached_input_usd: float
    output_usd: float
    options: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))


# Conferido em 30/12/2026:
# https://developers.openai.com/api/docs/models/gpt-6-luna
# https://platform.claude.com/docs/en/models/haiku-5-5/overview
# https://platform.claude.com/docs/en/models/haiku-4-5/overview
MODELS: Mapping[str, ModelSpec] = MappingProxyType(
    {
        "gpt-6-luna": ModelSpec(0.10, 0.01, 0.50, {"reasoning_effort": "none"}),
        "claude-haiku-5-5": ModelSpec(0.10, 0.01, 0.50, {"thinking": {"type": "disabled"}}),
        "claude-haiku-4-5-20251001": ModelSpec(1.00, 0.10, 5.00),
    }
)

# Modelos com desligamento anunciado (ou já feito) e quem entra no lugar: o menor modelo atual
# do mesmo provedor. É o que a OpenAI indica para todos, menos gpt-5-mini (gpt-6.1-terra) e
# gpt-4.1-nano (gpt-5.6-luna), que para escolher um rótulo dariam no mesmo.
# gpt-4o e gpt-4.1 saem em 14/01/2027; gpt-4.1-nano saiu em 23/10/2026 e os gpt-5, em 11/12/2026:
# https://developers.openai.com/api/docs/deprecations
# https://platform.claude.com/docs/en/models/haiku-5-5/migration-guide
RETIRED_MODELS: Mapping[str, str] = MappingProxyType(
    {
        "gpt-4o": "gpt-6-luna",
        "gpt-4o-2024-08-06": "gpt-6-luna",
        "gpt-4o-2024-11-20": "gpt-6-luna",
        "gpt-4o-mini": "gpt-6-luna",
        "gpt-4o-mini-2024-07-18": "gpt-6-luna",
        "gpt-4.1": "gpt-6-luna",
        "gpt-4.1-2025-04-14": "gpt-6-luna",
        "gpt-4.1-mini": "gpt-6-luna",
        "gpt-4.1-mini-2025-04-14": "gpt-6-luna",
        "gpt-4.1-nano": "gpt-6-luna",
        "gpt-4.1-nano-2025-04-14": "gpt-6-luna",
        "gpt-5-mini": "gpt-6-luna",
        "gpt-5-mini-2025-08-07": "gpt-6-luna",
        "gpt-5-nano": "gpt-6-luna",
        "gpt-5-nano-2025-08-07": "gpt-6-luna",
        "claude-3-haiku-20240307": "claude-haiku-5-5",
        "claude-3-5-haiku-20241022": "claude-haiku-5-5",
        "claude-3-5-haiku-latest": "claude-haiku-5-5",
    }
)


def resolve_model(configured: str) -> str:
    """Troca um modelo desligado pelo substituto, avisando no log.

    A variável de ambiente mora no painel do provedor de hospedagem, onde ninguém lê aviso
    de depreciação. Sem a troca, a demo cairia para "só regras" em silêncio na data.
    """
    replacement = RETIRED_MODELS.get(configured)
    if replacement:
        logger.warning(
            "Model %s is retired or has an announced shutdown; using %s instead. "
            "Update the model setting.",
            configured,
            replacement,
        )
    model = replacement or configured
    if model not in MODELS:
        logger.warning("No price for model %s: its calls will be reported as US$ 0", model)
    return model


@dataclass(frozen=True)
class ProviderReply:
    """`content` é um dict na saída estruturada (ou None, se ilegível) e texto na livre."""

    content: Any
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


def cost_usd(model: str, reply: ProviderReply) -> float:
    spec = MODELS.get(model)
    if spec is None:
        return 0.0
    fresh = reply.input_tokens - reply.cached_input_tokens
    return (
        fresh * spec.input_usd
        + reply.cached_input_tokens * spec.cached_input_usd
        + reply.output_tokens * spec.output_usd
    ) / 1_000_000


class Provider(Protocol):
    """O que o gateway precisa de um provedor; os testes implementam isto sem rede."""

    name: str
    model: str

    async def structured(self, system: str, user: str, schema: dict[str, Any]) -> ProviderReply: ...

    async def complete(self, system: str, user: str) -> ProviderReply: ...

    def warmup(self) -> None: ...


def _usage(message: Any) -> dict[str, int]:
    usage = getattr(message, "usage_metadata", None) or {}
    details = usage.get("input_token_details") or {}
    return {
        "input_tokens": usage.get("input_tokens") or 0,
        "cached_input_tokens": details.get("cache_read") or 0,
        "output_tokens": usage.get("output_tokens") or 0,
    }


class LangChainProvider:
    """Um provedor real. O cliente é criado uma vez, no primeiro uso, e reaproveitado.

    Sem repetição no SDK: insistir aqui dentro esconderia tempo do prazo do turno e falhas
    do disjuntor, que são de quem chama.
    """

    def __init__(
        self,
        name: str,
        model: str,
        api_key: str,
        timeout: float,
        client_options: Mapping[str, Any] | None = None,
    ) -> None:
        self.name = name
        self.model = model
        self._api_key = api_key
        self._timeout = timeout
        self._client_options = dict(client_options or {})
        self._chat: Any = None

    def _client(self) -> Any:
        if self._chat is None:
            # `Any` porque os dois aceitam estes nomes como apelido, e os tipos deles não contam isso.
            chat: Any
            if self.name == "openai":
                from langchain_openai import ChatOpenAI

                chat = ChatOpenAI
            else:
                from langchain_anthropic import ChatAnthropic

                chat = ChatAnthropic
            spec = MODELS.get(self.model)
            self._chat = chat(
                model=self.model,
                api_key=self._api_key,
                max_tokens=MAX_OUTPUT_TOKENS,
                timeout=self._timeout,
                max_retries=0,
                **(dict(spec.options) if spec else {}),
                **self._client_options,
            )
        return self._chat

    def warmup(self) -> None:
        self._client()

    async def structured(self, system: str, user: str, schema: dict[str, Any]) -> ProviderReply:
        # Esquema como dict, não como classe: o SDK da OpenAI levantaria exceção em uma
        # resposta fora do esquema, e perderíamos a contagem de tokens que ela custou.
        options = {"method": "json_schema", "strict": True} if self.name == "openai" else {}
        model = self._client().with_structured_output(schema, include_raw=True, **options)
        result = await model.ainvoke([("system", system), ("human", user)])
        return ProviderReply(content=result["parsed"], **_usage(result["raw"]))

    async def complete(self, system: str, user: str) -> ProviderReply:
        message = await self._client().ainvoke([("system", system), ("human", user)])
        # `.text` junta só os blocos de texto; `.content` do Claude pode trazer outros tipos.
        return ProviderReply(content=str(message.text), **_usage(message))


def build_providers(settings: Settings) -> list[Provider]:
    """Provedores com chave configurada, o preferido primeiro."""
    if not settings.llm_enabled:
        return []
    available = {
        "openai": (settings.openai_api_key, settings.llm_model),
        "anthropic": (settings.anthropic_api_key, settings.anthropic_model),
    }
    order = sorted(available, key=lambda name: name != settings.llm_provider)
    return [
        LangChainProvider(
            name, resolve_model(model), api_key, timeout=settings.llm_turn_deadline_seconds
        )
        for name in order
        for api_key, model in [available[name]]
        if api_key
    ]
