"""O que mais de um router exige antes de atender."""

from typing import Annotated

from fastapi import Depends, HTTPException, status

from src.config import get_settings
from src.services.auth_service import get_current_cpf

# O CPF do dono do JWT, para os endpoints diretos do desafio.
TokenCpf = Annotated[str, Depends(get_current_cpf)]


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
