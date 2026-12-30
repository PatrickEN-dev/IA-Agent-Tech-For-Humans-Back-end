"""CEP e CPF: um provedor que responde lixo não derruba o cadastro."""

import httpx
import pytest
from httpx import AsyncClient

from src.services.address_service import AddressService
from src.services.cpf_provider import SerproCpfProvider

CPF = "52998224725"

GARBAGE = {
    "html com status 200": httpx.Response(200, html="<html>manutenção</html>"),
    "vazio": httpx.Response(200, content=b""),
    "lista": httpx.Response(200, json=["x"]),
    "texto": httpx.Response(200, json="ok"),
    "nulo": httpx.Response(200, content=b"null"),
    "erro 503": httpx.Response(503, html="<html/>"),
}


def http_answering(response: httpx.Response) -> AsyncClient:
    transport = httpx.MockTransport(lambda _request: response)
    return AsyncClient(transport=transport, base_url="https://provedor.test")


@pytest.mark.parametrize("response", GARBAGE.values(), ids=GARBAGE.keys())
async def test_address_lookup_survives_garbage(monkeypatch, response) -> None:
    service = AddressService()
    monkeypatch.setattr(service, "_get_client", lambda: http_answering(response))
    assert await service.lookup("01310-100") is None


async def test_address_with_fields_of_the_wrong_type(monkeypatch) -> None:
    service = AddressService()
    response = httpx.Response(200, json={"city": ["São Paulo"], "state": 1})
    monkeypatch.setattr(service, "_get_client", lambda: http_answering(response))
    assert await service.lookup("01310-100") is None


@pytest.mark.parametrize("response", GARBAGE.values(), ids=GARBAGE.keys())
async def test_cpf_provider_falls_back_on_garbage(monkeypatch, response) -> None:
    provider = SerproCpfProvider()
    monkeypatch.setattr(provider._settings, "serpro_api_token", "token-de-teste")
    monkeypatch.setattr(provider, "_get_client", lambda: http_answering(response))
    result = await provider.verify(CPF)
    assert (result.provider, result.can_register) == ("mock", True)


async def test_cpf_provider_reads_a_valid_answer(monkeypatch) -> None:
    provider = SerproCpfProvider()
    monkeypatch.setattr(provider._settings, "serpro_api_token", "token-de-teste")
    response = httpx.Response(200, json={"situacao": {"codigo": "3", "descricao": "Falecido"}})
    monkeypatch.setattr(provider, "_get_client", lambda: http_answering(response))
    result = await provider.verify(CPF)
    assert (result.status, result.can_register) == ("titular_falecido", False)
