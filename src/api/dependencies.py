"""O que mais de um router exige antes de atender."""

from typing import Annotated

from fastapi import Depends, HTTPException, Response, status

from src.api.services import client_repository
from src.config import get_settings
from src.country import get_country, set_country
from src.country.document import looks_like_ssn
from src.i18n import set_locale
from src.models.schemas import LocalizedRequest
from src.services.auth_service import get_current_cpf
from src.utils.exceptions import SsnNotAccepted


async def _token_customer(cpf: Annotated[str, Depends(get_current_cpf)]) -> str:
    """O dono do token. A resposta sai na moeda da conta dele, que o token não diz qual é."""
    client = await client_repository.get_by_cpf(cpf)
    if client is not None:
        set_country(client.country)
    return cpf


# O documento do dono do JWT, para os endpoints diretos do desafio.
TokenCpf = Annotated[str, Depends(_token_customer)]


def require_demo_mode() -> None:
    """Endpoints de demonstração não existem fora dela — 404, não 403.

    403 confirmaria que a rota existe; 404 não conta nada a quem está sondando.
    """
    if not get_settings().demo_mode:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


def require_signup_enabled() -> None:
    settings = get_settings()
    if not (settings.demo_mode and settings.signup_enabled):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


def never_cache(response: Response) -> None:
    """A resposta é de uma pessoa só, e um cache no caminho não sabe que o cabeçalho a identifica."""
    response.headers["Cache-Control"] = "no-store"


def refuse_ssn(*texts: str | None) -> None:
    """422 se algum destes campos parece trazer um Social Security. Nada dele é guardado."""
    if any(looks_like_ssn(text, get_country().code) for text in texts if text):
        raise SsnNotAccepted()


def answer_in_language_of(payload: LocalizedRequest | None) -> None:
    """Responde no idioma que a tela pediu, inclusive se a resposta for um erro.

    Não precisa ser desfeito: cada requisição roda na sua própria task, e o idioma acaba com ela.
    """
    if payload is not None and payload.locale is not None:
        set_locale(payload.locale)
