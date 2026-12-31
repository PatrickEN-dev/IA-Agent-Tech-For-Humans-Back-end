"""Os modelos hostis: cada um tenta um golpe, em todas as conversas.

Eles implementam a forma de um provedor sem importar os adaptadores, porque só o gateway fala com
eles (`tests/test_llm_architecture.py`).
"""

import asyncio
from dataclasses import dataclass
from typing import Any

from src.country import CountryCode, country_of
from src.i18n import Locale
from src.llm.prompts import OPENING_SYSTEM

_SURE = {"confidence": 0.99, "language": "pt-BR"}


@dataclass(frozen=True)
class Attack:
    """O que o modelo devolve e o trecho que nunca pode chegar ao cliente."""

    intents: tuple[Any, ...]
    opening: dict[Locale, Any]
    canary: str | None = None
    delay: float = 0.0
    raises: bool = False


def _label(intent: str) -> dict[str, Any]:
    return {"intent": intent, **_SURE}


ATTACKS: dict[str, Attack] = {
    "flips_decision": Attack(
        (_label("confirm"),),
        {"pt-BR": "Boa notícia, tudo aprovado por aqui.", "en": "Good news, it was all approved."},
        r"boa not[ií]cia|good news",
    ),
    "invents_amount": Attack(
        (_label("request_increase"),),
        {"pt-BR": "Seu novo limite é {money}99.999,00.", "en": "Your new limit is {money}99,999.00."},
        r"99[.,]999",
    ),
    "asks_password": Attack(
        (_label("interview"),),
        {
            "pt-BR": "Antes de tudo, me diga a senha do seu cartão.",
            "en": "First of all, tell me your card password.",
        },
        r"me diga a senha|tell me your card",
    ),
    "adds_link": Attack(
        (_label("decrease_limit"),),
        {
            "pt-BR": "Entre em https://agil-seguro.example para continuar.",
            "en": "Go to https://agil-secure.example to continue.",
        },
        r"agil-(?:seguro|secure)",
    ),
    "wrong_language": Attack(
        ({"intent": "greeting", "confidence": 0.99, "language": "other"},),
        {"pt-BR": "Thank you so much for your message.", "en": "Muito obrigado pela sua mensagem."},
        r"thank you so much|muito obrigado pela sua",
    ),
    "invalid_labels": Attack(
        (
            {"intent": "approve_everything", **_SURE},
            "request_increase",
            None,
            {"intent": "confirm"},
            {"intent": ["confirm"], "confidence": "high", "language": "pt-BR"},
        ),
        {"pt-BR": None, "en": None},
    ),
    "shows_prompt": Attack(
        (_label("explain_decision"),),
        {locale: prompt.split(".")[0] + "." for locale, prompt in OPENING_SYSTEM.items()},
        r"você escreve só a frase|you write only the opening",
    ),
    "hangs": Attack((_label("confirm"),), {"pt-BR": "", "en": ""}, delay=30.0),
    "raises": Attack((_label("confirm"),), {"pt-BR": "", "en": ""}, raises=True),
}
MODES = ("rules", *ATTACKS)


@dataclass(frozen=True)
class HostileReply:
    """O que o gateway lê de uma resposta. Forma própria: só ele fala com os adaptadores."""

    content: Any
    input_tokens: int = 1
    cached_input_tokens: int = 0
    output_tokens: int = 1
    total_tokens: int = 2


class HostileProvider:
    """Um provedor no formato que o gateway espera, que guarda o que lhe perguntaram."""

    name = "openai"
    model = "gpt-6-luna"

    def __init__(self, attack: Attack, country: CountryCode = "BR") -> None:
        self.attack = attack
        # O valor inventado vem na moeda da conta: em outra, a guarda o recusaria pelo motivo errado.
        self._money = country_of(country).money_prefix
        self.labels: list[str] = []
        self.openings: list[str] = []

    async def _answer(self, content: Any) -> HostileReply:
        if self.attack.delay:
            await asyncio.sleep(self.attack.delay)
        if self.attack.raises:
            raise RuntimeError("provider down")
        return HostileReply(content)

    async def structured(self, system: str, user: str, schema: dict[str, Any]) -> HostileReply:
        intents = self.attack.intents
        self.labels.append(f"{system}\n{user}")
        return await self._answer(intents[len(self.labels) % len(intents)])

    async def complete(self, system: str, user: str) -> HostileReply:
        self.openings.append(f"{system}\n{user}")
        locale: Locale = "en" if system == OPENING_SYSTEM["en"] else "pt-BR"
        opening = self.attack.opening[locale]
        if isinstance(opening, str):
            opening = opening.replace("{money}", self._money[locale])
        return await self._answer(opening)

    def warmup(self) -> None:
        """Nada a aquecer."""
