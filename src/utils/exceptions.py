from typing import Any

from fastapi import HTTPException, status

from src.i18n import t


class DomainError(Exception):
    """Falha de regra de negócio, com código estável e texto no idioma do turno.

    Os serviços não conhecem HTTP: `src/main.py` traduz `status_code` em uma resposta só, e
    quem conversa com o cliente usa `message`. O `code` é o que o front compara.
    """

    code = "domain_error"
    status_code = 400
    # Cabeçalhos da resposta de erro, como o `Retry-After` de um 429.
    headers: dict[str, str] | None = None

    def __init__(self, **params: Any) -> None:
        self.params = params
        super().__init__(self.code)

    @property
    def message(self) -> str:
        return t(f"error.{self.code}", **self.params)


class ClientNotFoundError(DomainError):
    """O cliente não existe mais, como a cópia de uma demonstração que já terminou."""

    code = "client_not_found"
    status_code = 404


class InvalidAmount(DomainError):
    """O valor não é dinheiro que se possa pedir: negativo, zero, infinito ou fora da faixa.

    O schema já recusa isso na borda HTTP. Os serviços conferem de novo porque o chat e o MCP
    chegam neles sem passar pelo schema, e uma redução para -500 virava um limite negativo.
    """

    code = "invalid_amount"
    status_code = 422


class InvalidProfile(DomainError):
    """Respostas de entrevista que não existem: renda negativa, vínculo fora da lista."""

    code = "invalid_profile"
    status_code = 422


class SsnNotAccepted(DomainError):
    """O texto parece trazer um Social Security. A resposta não diz se o número é válido."""

    code = "ssn_not_accepted"
    status_code = 422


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


class ReviewReasonTooLong(DomainError):
    """Cortar o texto em silêncio gravaria um motivo que a pessoa não escreveu."""

    code = "review_reason_too_long"
    status_code = 422


class ReviewAlreadyDecided(DomainError):
    code = "already_decided"
    status_code = 409


class ReviewAboveAuthority(DomainError):
    """O analista também tem um limite: sem ele, contestar uma recusa liberaria qualquer valor."""

    code = "above_authority"
    status_code = 409


class ReviewAlreadyOpen(DomainError):
    code = "review_already_open"
    status_code = 409


class ReviewNotAllowed(DomainError):
    code = "review_not_allowed"
    status_code = 409


class SessionNotFound(DomainError):
    code = "session_not_found"
    status_code = 404


class SignInRequired(DomainError):
    code = "sign_in_required"
    status_code = 401


class PersonaNotFound(DomainError):
    code = "persona_not_found"
    status_code = 404


class SandboxNotFound(DomainError):
    code = "sandbox_not_found"
    status_code = 404


class AccountNotDeletable(DomainError):
    """Um cliente do seed é de todo mundo: apagá-lo tiraria a conta dos outros visitantes."""

    code = "account_not_deletable"
    status_code = 409


class ScenarioNotFound(DomainError):
    code = "scenario_not_found"
    status_code = 404


class ReportNotFound(DomainError):
    code = "report_not_found"
    status_code = 404


class CepNotFound(DomainError):
    code = "cep_not_found"
    status_code = 404


class AuthenticationError(HTTPException):
    def __init__(self, remaining_attempts: int) -> None:
        super().__init__(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "invalid_credentials",
                "message": t("error.invalid_credentials"),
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
                "code": "invalid_cpf",
                "message": t("signup_error.cpf_invalid"),
                "remaining_attempts": remaining_attempts,
            },
        )


class MaxAttemptsExceededError(HTTPException):
    """Credencial bloqueada. Como todo 429 daqui, diz quando voltar e traz um `code`."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "cpf_locked",
                "message": t("auth.cpf_locked"),
                "remaining_attempts": 0,
            },
            headers={"Retry-After": str(retry_after)},
        )

