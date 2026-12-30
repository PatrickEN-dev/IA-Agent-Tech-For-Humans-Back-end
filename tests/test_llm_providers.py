"""Os adaptadores reais, com a rede trocada por um transporte falso.

É o único teste que vê o corpo da requisição como o provedor o receberia. Os dublês do
gateway não pegariam um parâmetro que o modelo recusa.
"""

import json
import logging
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from src.config import Settings
from src.llm.prompts import INTENT_LABELS, INTENT_SCHEMA, IntentResult
from src.llm.providers import (
    MODELS,
    RETIRED_MODELS,
    LangChainProvider,
    ProviderReply,
    _usage,
    build_providers,
    cost_usd,
    resolve_model,
)
from tests.llm_fakes import llm_settings

ROOT = Path(__file__).resolve().parent.parent


def openai_provider(text: str, seen: list[dict[str, Any]]) -> LangChainProvider:
    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "x",
                "object": "chat.completion",
                "created": 1,
                "model": "gpt-6-luna",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": text, "refusal": None},
                    }
                ],
                "usage": {
                    "prompt_tokens": 1000,
                    "completion_tokens": 100,
                    "total_tokens": 1100,
                    "prompt_tokens_details": {"cached_tokens": 400},
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    return LangChainProvider(
        "openai", "gpt-6-luna", "test-key", 2.0, {"http_async_client": client}
    )


def anthropic_provider(
    content: list[dict[str, Any]], seen: list[dict[str, Any]]
) -> LangChainProvider:
    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "m",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-5-5",
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "content": content,
                "usage": {"input_tokens": 50, "output_tokens": 9},
            },
        )

    provider = LangChainProvider("anthropic", "claude-haiku-5-5", "test-key", 2.0)
    provider.warmup()
    # O adaptador do Claude não aceita um cliente HTTP de fora; troca-se o de dentro.
    provider._chat._async_client._client = httpx.AsyncClient(
        base_url="https://api.anthropic.com", transport=httpx.MockTransport(answer)
    )
    return provider


class TestOpenAI:
    async def test_corpo_da_classificacao(self) -> None:
        seen: list[dict[str, Any]] = []
        provider = openai_provider(
            '{"intent":"credit_limit","language":"en","confidence":0.9}', seen
        )
        reply = await provider.structured("S", "U", INTENT_SCHEMA)

        assert IntentResult.model_validate(reply.content).intent == "credit_limit"
        assert (reply.input_tokens, reply.cached_input_tokens, reply.output_tokens) == (1000, 400, 100)
        body = seen[0]
        assert body["model"] == "gpt-6-luna"
        assert body["reasoning_effort"] == "none"
        assert "temperature" not in body
        assert body["response_format"]["type"] == "json_schema"
        assert body["response_format"]["json_schema"]["strict"] is True

    @pytest.mark.parametrize(
        "text", ["não é json", '{"intent":"zzz","language":"en","confidence":0.9}']
    )
    async def test_saida_invalida_volta_com_o_custo(self, text: str) -> None:
        """O SDK levantaria exceção com uma classe Pydantic, e os tokens sumiriam da conta."""
        reply = await openai_provider(text, []).structured("S", "U", INTENT_SCHEMA)
        assert reply.input_tokens == 1000

    async def test_texto_livre(self) -> None:
        reply = await openai_provider("Obrigado pela mensagem.", []).complete("S", "U")
        assert reply.content == "Obrigado pela mensagem."


@pytest.mark.parametrize(
    "usage", [None, {}, {"input_tokens": None, "output_tokens": None, "input_token_details": None}]
)
def test_uso_ausente_ou_nulo_vale_zero(usage: object) -> None:
    """Somar `None` levantaria exceção depois da resposta boa, e o turno viraria erro 500."""

    class Message:
        usage_metadata = usage

    assert ProviderReply("", **_usage(Message())).total_tokens == 0


class TestAnthropic:
    async def test_corpo_da_classificacao(self) -> None:
        seen: list[dict[str, Any]] = []
        intent = {"intent": "my_data", "language": "pt-BR", "confidence": 1}
        provider = anthropic_provider(
            [{"type": "tool_use", "id": "t", "name": "IntentResult", "input": intent}], seen
        )
        reply = await provider.structured("S", "U", INTENT_SCHEMA)
        assert reply.content == intent
        body = seen[0]
        assert body["model"] == "claude-haiku-5-5"
        assert body["thinking"] == {"type": "disabled"}
        assert "temperature" not in body

    async def test_recusa_do_modelo_vira_resposta_ilegivel(self) -> None:
        provider = anthropic_provider([{"type": "text", "text": "I can't help"}], [])
        assert (await provider.structured("S", "U", INTENT_SCHEMA)).content is None

    async def test_texto_livre_ignora_outros_blocos(self) -> None:
        provider = anthropic_provider(
            [
                {"type": "thinking", "thinking": "", "signature": "s"},
                {"type": "text", "text": "Thanks for your message."},
            ],
            [],
        )
        assert (await provider.complete("S", "U")).content == "Thanks for your message."


class TestModelos:
    def test_padrao_nao_tem_data_para_sair_do_ar(self) -> None:
        defaults = Settings(_env_file=None)
        assert defaults.llm_model == "gpt-6-luna"
        assert defaults.anthropic_model == "claude-haiku-5-5"

    @pytest.mark.parametrize("filename", ["render.yaml", ".env.example"])
    def test_arquivos_de_deploy_usam_modelos_vivos_e_com_preco(self, filename: str) -> None:
        text = (ROOT / filename).read_text(encoding="utf-8")
        found = dict(re.findall(r"(LLM_MODEL|ANTHROPIC_MODEL)(?:=|\n\s+value:\s*)(\S+)", text))
        assert set(found) == {"LLM_MODEL", "ANTHROPIC_MODEL"}
        for model in found.values():
            assert model in MODELS and model not in RETIRED_MODELS

    @pytest.mark.parametrize(
        ("configured", "used"),
        [
            ("gpt-4o-mini", "gpt-6-luna"),
            ("gpt-4o-mini-2024-07-18", "gpt-6-luna"),
            ("gpt-4.1", "gpt-6-luna"),
            ("gpt-4.1-nano", "gpt-6-luna"),
            ("gpt-5-mini", "gpt-6-luna"),
            ("claude-3-5-haiku-20241022", "claude-haiku-5-5"),
        ],
    )
    def test_modelo_aposentado_e_trocado_com_aviso(
        self, configured: str, used: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="src.llm.providers"):
            assert resolve_model(configured) == used
        assert configured in caplog.text and used in caplog.text

    def test_substituto_nunca_e_outro_aposentado(self) -> None:
        for replacement in RETIRED_MODELS.values():
            assert replacement in MODELS and replacement not in RETIRED_MODELS

    def test_modelo_ativo_nao_avisa(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="src.llm.providers"):
            assert resolve_model("claude-haiku-4-5-20251001") == "claude-haiku-4-5-20251001"
        assert caplog.text == ""

    def test_modelo_sem_preco_avisa_que_o_custo_sera_zero(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="src.llm.providers"):
            assert resolve_model("gpt-9-nova") == "gpt-9-nova"
        assert "No price" in caplog.text
        assert cost_usd("gpt-9-nova", ProviderReply("", 1000, 0, 1000)) == 0

    def test_custo_separa_o_que_veio_do_cache_do_provedor(self) -> None:
        reply = ProviderReply("", input_tokens=1000, cached_input_tokens=400, output_tokens=100)
        assert cost_usd("gpt-6-luna", reply) == pytest.approx(
            (600 * 0.10 + 400 * 0.01 + 100 * 0.50) / 1_000_000
        )


class TestOrdem:
    @pytest.mark.parametrize(
        ("overrides", "expected"),
        [
            ({}, []),
            ({"openai_api_key": "a"}, ["openai"]),
            ({"anthropic_api_key": "b"}, ["anthropic"]),
            ({"openai_api_key": "a", "anthropic_api_key": "b"}, ["openai", "anthropic"]),
            (
                {"openai_api_key": "a", "anthropic_api_key": "b", "llm_provider": "anthropic"},
                ["anthropic", "openai"],
            ),
        ],
    )
    def test_preferido_primeiro_e_reserva_so_com_chave(
        self, overrides: dict[str, str], expected: list[str]
    ) -> None:
        settings = llm_settings(**{"openai_api_key": None, "anthropic_api_key": None, **overrides})
        assert [provider.name for provider in build_providers(settings)] == expected

    def test_desligado_ignora_as_chaves(self) -> None:
        settings = Settings(_env_file=None, use_langchain=False, openai_api_key="a")
        assert build_providers(settings) == []


def test_rotulos_sao_os_do_contrato() -> None:
    assert set(INTENT_LABELS) == set(
        "credit_limit request_increase decrease_limit exchange_rate interview explain_decision "
        "request_status score_info human_handoff urgent_security my_data unsupported_service "
        "thanks greeting goodbye confirm reject off_topic other".split()
    )
