import logging
import secrets

from src.config import get_settings
from src.db.repositories import ClientRepository
from src.models.schemas import AuthRequest, AuthResponse
from src.services.auth_attempts import AuthAttemptTracker, auth_attempt_tracker
from src.services.auth_service import AuthService
from src.services.llm_service import LLMService
from src.services.sandbox_service import SandboxService
from src.utils.cpf import mask_cpf
from src.utils.exceptions import (
    AuthenticationError,
    InvalidCPFError,
    MaxAttemptsExceededError,
)

logger = logging.getLogger(__name__)


class TriageAgent:
    """Autenticação do endpoint REST: traduz o resultado do `AuthService` em resposta HTTP.

    A conferência em si é a mesma do chat, com o mesmo contador de tentativas.
    """

    def __init__(
        self,
        client_repository: ClientRepository | None = None,
        auth_service: AuthService | None = None,
        llm_service: LLMService | None = None,
        attempt_tracker: AuthAttemptTracker | None = None,
        sandboxes: SandboxService | None = None,
    ) -> None:
        self._settings = get_settings()
        self._attempts = attempt_tracker or auth_attempt_tracker
        self._auth_service = auth_service or AuthService(
            client_repository=client_repository, attempt_tracker=self._attempts
        )
        self._llm_service = llm_service or LLMService()
        self._sandboxes = sandboxes or SandboxService(client_repository)

    async def authenticate(
        self, request: AuthRequest, *, visitor: str | None = None
    ) -> AuthResponse:
        check = await self._auth_service.verify_credentials(
            request.cpf, request.birthdate, visitor=visitor
        )

        if check.status == "locked":
            raise MaxAttemptsExceededError()
        if check.status == "invalid_cpf":
            raise InvalidCPFError(remaining_attempts=check.remaining_attempts)
        if check.client is None:
            # A mesma resposta para CPF desconhecido e data errada: a diferença diria a um
            # estranho quem é cliente do banco.
            raise AuthenticationError(remaining_attempts=check.remaining_attempts)

        # Um token para a linha do seed deixaria qualquer visitante mudar a Maria de todos. Aqui não
        # há sessão que dê nome à cópia: cada login ganha a sua, que vence sozinha depois do token.
        own = await self._sandboxes.private_copy(check.client, secrets.token_urlsafe(32))
        cpf = own.cpf
        token = self._auth_service.create_token(cpf)

        # Só regras: este pedido traz CPF e data de nascimento, e turno de identidade não vai
        # ao modelo, nem com a mensagem mascarada.
        intent = await self._llm_service.classify_intent(request.user_message, allow_llm=False)

        logger.info("Authentication successful for CPF: %s, intent: %s", mask_cpf(cpf), intent)

        return AuthResponse(
            authenticated=True,
            token=token,
            redirect_intent=intent,
            remaining_attempts=check.remaining_attempts,
        )
