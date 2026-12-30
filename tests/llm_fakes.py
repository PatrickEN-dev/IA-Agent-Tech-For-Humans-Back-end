"""Dublês de provedor: tudo que o gateway precisa, sem rede e com o que foi enviado à vista."""

import asyncio
from typing import Any

from src.config import Settings
from src.llm.gateway import LLMGateway
from src.llm.providers import ProviderReply


class FakeProvider:
    def __init__(
        self,
        *,
        name: str = "openai",
        model: str = "gpt-6-luna",
        intent: Any = "credit_limit",
        confidence: float = 0.9,
        opening: str = "Obrigado pela mensagem.",
        delay: float = 0.0,
        error: Exception | None = None,
        input_tokens: int = 100,
        output_tokens: int = 10,
    ) -> None:
        self.name = name
        self.model = model
        self.intent = intent
        self.confidence = confidence
        self.opening = opening
        self.delay = delay
        self.error = error
        self.usage = {"input_tokens": input_tokens, "output_tokens": output_tokens}
        self.prompts: list[tuple[str, str]] = []

    @property
    def sent(self) -> str:
        return "\n".join(f"{system}\n{user}" for system, user in self.prompts)

    async def _answer(self, system: str, user: str, content: Any) -> ProviderReply:
        self.prompts.append((system, user))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return ProviderReply(content=content, **self.usage)

    async def structured(self, system: str, user: str, schema: dict[str, Any]) -> ProviderReply:
        content = self.intent
        if isinstance(content, str):
            content = {"intent": content, "language": "pt-BR", "confidence": self.confidence}
        return await self._answer(system, user, content)

    async def complete(self, system: str, user: str) -> ProviderReply:
        return await self._answer(system, user, self.opening)

    def warmup(self) -> None:
        pass


def llm_settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, use_langchain=True, **overrides)


def fake_gateway(*providers: FakeProvider, clock: Any = None, **overrides: Any) -> LLMGateway:
    extra = {"clock": clock} if clock else {}
    return LLMGateway(llm_settings(**overrides), providers=providers, **extra)


class Clock:
    """Relógio que só anda quando o teste manda."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now
