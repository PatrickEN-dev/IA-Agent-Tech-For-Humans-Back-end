from fastapi import HTTPException, status

from src.i18n import t


class DomainError(Exception):
    """Falha de regra de negócio, com código estável e texto no idioma do turno.

    Os serviços não conhecem HTTP: `src/main.py` traduz `status_code` em uma resposta só, e
    quem conversa com o cliente usa `message`. O `code` é o que o front compara.
    """

    code = "domain_error"
    status_code = 400

    def __init__(self, **params: object) -> None:
        self.params = params
        super().__init__(self.code)

    @property
    def message(self) -> str:
        return t(f"error.{self.code}", **self.params)


class RateUnavailable(DomainError):
    """Nenhum provedor respondeu e não há cotação real nem de referência para o par."""

    code = "rate_unavailable"
    status_code = 503


class UnsupportedCurrency(DomainError):
    code = "unsupported_currency"
    status_code = 422


class DecisionNotFound(DomainError):
    code = "decision_not_found"
    status_code = 404


class IdempotencyConflict(DomainError):
    """A mesma chave chegou com outro pedido: repetir a resposta antiga esconderia um erro."""

    code = "idempotency_conflict"
    status_code = 409


class LimitChanged(DomainError):
    """O limite mudou entre a proposta que o cliente leu e a confirmação dele."""

    code = "limit_changed"
    status_code = 409


class ConcurrentUpdate(DomainError):
    code = "concurrent_update"
    status_code = 409


class ReviewReasonRequired(DomainError):
    code = "review_reason_required"
    status_code = 422


class ReviewAlreadyDecided(DomainError):
    code = "review_already_decided"
    status_code = 409


class ReviewAlreadyOpen(DomainError):
    code = "review_already_open"
    status_code = 409


class ReviewNotAllowed(DomainError):
    code = "review_not_allowed"
    status_code = 409


class PersonaNotFound(DomainError):
    code = "persona_not_found"
    status_code = 404


class SandboxNotFound(DomainError):
    code = "sandbox_not_found"
    status_code = 404


class AuthenticationError(HTTPException):
    def __init__(self, remaining_attempts: int) -> None:
        super().__init__(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "message": "Invalid CPF or birthdate",
                "remaining_attempts": remaining_attempts,
            },
        )


class InvalidCPFError(HTTPException):
    """CPF sintaticamente invalido: nao chega a consultar a base.

    Separado de `AuthenticationError` de proposito: "esse numero nao e um CPF"
    e uma informacao util e nao revela nada sobre quem esta cadastrado.
    """

    def __init__(self, remaining_attempts: int) -> None:
        super().__init__(
            # 422 literal: o nome da constante foi depreciado no Starlette recente.
            status_code=422,
            detail={
                "message": "CPF is not valid (check digits failed)",
                "remaining_attempts": remaining_attempts,
            },
        )


class MaxAttemptsExceededError(HTTPException):
    def __init__(self) -> None:
        super().__init__(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "message": "Maximum authentication attempts exceeded",
                "remaining_attempts": 0,
            },
        )


class ClientNotFoundError(HTTPException):
    def __init__(self, cpf: str) -> None:
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Client not found: {cpf[:3]}***",
        )
