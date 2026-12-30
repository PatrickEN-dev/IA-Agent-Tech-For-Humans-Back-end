"""Pergunta as frases e conversa com a API, com o gateway da produção e um provedor de verdade."""

import asyncio
import os
from collections.abc import Iterable
from contextlib import aclosing
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from agent_eval.cases import load_cases
from agent_eval.conversation import base_environment, converse
from agent_eval.judge import Verdict

import src.llm.gateway as gateway
from model_eval.journal import Journal
from model_eval.meter import Meter, Stopped
from src.config import Settings, get_settings
from src.i18n import Locale, detect_language
from src.observability.trace import start_trace

# Quem falhou por acaso (rede, pico do provedor) ganha uma segunda chance no fim.
ROUNDS = 2

_NO_KEY = """\
Falta a chave do provedor, e sem ela não há modelo para medir.

  1. Crie uma chave na OpenAI ou na Anthropic e ponha um limite de gasto na conta.
  2. Coloque a chave em OPENAI_API_KEY ou ANTHROPIC_API_KEY, no ambiente ou no arquivo .env.
  3. Rode de novo. Com a da Anthropic, inclua LLM_PROVIDER=anthropic.

Sem chave dá para medir as regras: python scripts/eval_intents.py --all"""


def configure(folder: Path) -> Settings:
    """Liga o modelo e tira os freios da produção, que virariam "não respondeu" no relatório.

    Sessenta chamadas por minuto protegem a conta de uma demonstração pública. Aqui quem protege é
    o teto em dólar. Os prazos ficam: esperar mais que o cliente mediria outro produto.
    """
    os.environ.update(
        base_environment(folder),
        LLM_ENABLED="true",
        LLM_CALLS_PER_MINUTE="1000000",
    )
    get_settings.cache_clear()
    return get_settings()


def open_meter(settings: Settings, folder: Path, max_usd: float) -> tuple[Meter, Journal]:
    providers = gateway.build_providers(settings)
    if not providers:
        raise Stopped(_NO_KEY)
    # Só o preferido: com o reserva no meio, o relatório misturaria dois modelos.
    provider = providers[0]
    if provider.name != settings.llm_provider:
        raise Stopped(
            f"LLM_PROVIDER é {settings.llm_provider}, mas a chave que existe é da {provider.name}."
        )
    journal = Journal(folder, provider.model, gateway.PROMPT_VERSION)
    return Meter(provider, journal, max_usd), journal


def _locale(text: str) -> Locale:
    return detect_language(text) or "pt-BR"


def sentence_key(text: str, model: str) -> str:
    return gateway.cache_key(text, _locale(text), model)


async def ask_sentences(
    texts: Iterable[str], settings: Settings, meter: Meter, journal: Journal, parallel: int
) -> None:
    """Deixa em `journal.answers` o rótulo de cada frase. As que já estão lá não custam de novo."""
    door = gateway.LLMGateway(settings, providers=[meter])
    slots = asyncio.Semaphore(parallel)
    # A mesma frase em dois conjuntos é uma pergunta só, como no cache da produção.
    wanted = {sentence_key(text, meter.model): text for text in texts}

    async def ask(key: str, text: str) -> None:
        async with slots:
            if meter.stop:
                return
            locale = _locale(text)
            with start_trace(request_id="eval", locale=locale) as trace:
                found = await door.classify(text, locale=locale)
            # "Não entendi" é uma resposta, e uma chamada que não voltou não é. O trace separa.
            if any(step.kind == "llm" and step.status == "ok" for step in trace.steps):
                journal.add_answer(key, found.intent if found else None)

    for _ in range(ROUNDS):
        pending = {key: text for key, text in wanted.items() if key not in journal.answers}
        await asyncio.gather(*(ask(key, text) for key, text in pending.items()))
        if meter.stop:
            raise meter.stop


def _model_hosts() -> set[str]:
    """Para onde o SDK vai mandar. As variáveis são as que os dois SDKs leem sozinhos."""
    names = ("OPENAI_API_BASE", "OPENAI_BASE_URL", "ANTHROPIC_API_URL", "ANTHROPIC_BASE_URL")
    found = {urlsplit(os.environ.get(name, "")).hostname for name in names}
    return {"api.openai.com", "api.anthropic.com"} | {host for host in found if host}


def _case_key(case: dict[str, Any]) -> str:
    return f"{case['suite']}/{case['id']}/{case['locale']}"


async def run_conversations(only: str | None, meter: Meter, journal: Journal) -> list[Verdict]:
    """As mesmas conversas e o mesmo juiz de `eval_agent.py`, com o modelo de verdade."""
    cases = load_cases(only)
    pending = [case for case in cases if _case_key(case) not in journal.verdicts]
    if pending:
        async with aclosing(converse(pending, meter, real_hosts=_model_hosts())) as verdicts:
            async for verdict in verdicts:
                # A conversa em que o teto venceu terminou só com as regras: não vale como medida.
                if meter.stop:
                    raise meter.stop
                key = f"{verdict.suite}/{verdict.id}/{verdict.locale}"
                journal.add_verdict(key, asdict(verdict))
    return [Verdict(**journal.verdicts[_case_key(case)]) for case in cases]
