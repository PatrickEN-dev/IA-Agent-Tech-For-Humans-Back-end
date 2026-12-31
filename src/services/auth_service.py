"""Quem é o cliente: a conferência da credencial e o token que ela rende."""

import hmac
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal, TypeGuard

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from src.config import Settings, get_settings
from src.conversation.session import session_store
from src.country import country_of
from src.country.document import is_valid_document, mask_document
from src.db.repositories import ClientRepository
from src.models.domain import Client
from src.services.auth_attempts import AuthAttemptTracker, auth_attempt_tracker

logger = logging.getLogger(__name__)

security = HTTPBearer()


CredentialStatus = Literal["ok", "locked", "invalid_cpf", "unknown_cpf", "wrong_birthdate"]

# Comparada no lugar da data de um CPF que não existe: os dois casos fazem o mesmo trabalho.
_NO_BIRTHDATE = "0000-00-00"


def opens_by_typing(client: Client | None) -> TypeGuard[Client]:
    """Quem digita um documento chega a este cliente?

    A cópia particular de um cliente americano de demonstração não abre assim, nem é admitida: o
    documento dela recebe a resposta de um que ninguém tem. São só dez milhões de IDs, então dá para
    testar todos, e a data de nascimento da cópia é a mesma do cliente público.
    """
    if client is None:
        return False
    typed_ids_are_few = country_of(client.country).document_kind == "customer_id"
    return not (typed_ids_are_few and client.visitor_account == "sandbox")


@dataclass(frozen=True)
class CredentialCheck:
    status: CredentialStatus
    remaining_attempts: int
    # Presente só quando a credencial confere.
    client: Client | None = None
    # Em quantos segundos o bloqueio vence. Só com `locked`.
    retry_after: int = 0

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def locked(self) -> bool:
        """Nenhuma tentativa sobrou, seja porque já não havia ou porque esta foi a última."""
        return not self.ok and self.remaining_attempts == 0


class AuthService:
    def __init__(
        self,
        settings: Settings | None = None,
        client_repository: ClientRepository | None = None,
        attempt_tracker: AuthAttemptTracker | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._clients = client_repository or ClientRepository()
        self._attempts = attempt_tracker or auth_attempt_tracker

    def is_locked(self, cpf: str) -> bool:
        return self._attempts.is_locked(cpf)

    async def verify_credentials(
        self, cpf: str, birthdate: date, *, visitor: str | None = None
    ) -> CredentialCheck:
        """A única conferência de documento e data de nascimento do sistema.

        O chat e o endpoint tinham cada um a sua, e a do chat esquecia de olhar o bloqueio: um
        CPF trancado entrava com a data certa, e a data podia ser chutada até acertar. A ordem
        aqui é o que segura isso: bloqueio, reserva da tentativa e só então a comparação.

        `visitor` identifica quem está tentando (a sessão, o IP) e só pesa nos clientes do seed,
        que são públicos: errar três vezes a data da Maria tranca a Maria para quem errou.
        """
        if self._attempts.is_locked(cpf):
            logger.warning("CPF %s bloqueado: credencial nem foi conferida", mask_document(cpf))
            return CredentialCheck("locked", 0, retry_after=self._attempts.seconds_locked(cpf))

        if not is_valid_document(cpf):
            return CredentialCheck("invalid_cpf", self._attempts.register_failure(cpf))

        found = await self._clients.get_by_cpf(cpf)
        client = found if opens_by_typing(found) else None
        # Fora do modo de demonstração eles são clientes como os outros.
        public = client is not None and client.is_from_seed and self._settings.demo_mode
        owner = (visitor or "") if public else None

        # Daqui até o fim não há `await`: palpites simultâneos entram em fila neste ponto, e só
        # os primeiros têm a data comparada. Um banco fora do ar também não gasta tentativa.
        if not self._attempts.try_reserve(cpf, owner):
            wait = self._attempts.seconds_locked(cpf, owner)
            return CredentialCheck("locked", 0, retry_after=wait)

        expected = client.data_nascimento if client else _NO_BIRTHDATE
        matches = hmac.compare_digest(expected.encode(), birthdate.isoformat().encode())
        if client is not None and matches:
            self._attempts.reset(cpf, owner)
            return CredentialCheck("ok", self._settings.max_auth_attempts, client)

        remaining = self._attempts.remaining(cpf, owner)
        logger.info("Credencial recusada para %s (restam %s)", mask_document(cpf), remaining)
        return CredentialCheck("wrong_birthdate" if client else "unknown_cpf", remaining)

    def create_token(self, cpf: str, *, token_id: str | None = None) -> str:
        """`token_id` amarra o token à conversa que o guarda: quem sai dela sai dele também."""
        expires = datetime.now(UTC) + timedelta(
            minutes=self._settings.jwt_expiration_minutes
        )
        payload = {
            "sub": cpf,
            "exp": expires,
            "iat": datetime.now(UTC),
        }
        if token_id is not None:
            payload["jti"] = token_id
        return jwt.encode(
            payload,
            self._settings.jwt_secret_key,
            algorithm=self._settings.jwt_algorithm,
        )

    def verify_token(self, token: str) -> str | None:
        try:
            payload = jwt.decode(
                token,
                self._settings.jwt_secret_key,
                algorithms=[self._settings.jwt_algorithm],
                # Sem isto, um token assinado mas sem validade valeria para sempre.
                options={"require": ["exp", "sub"]},
            )
        except jwt.InvalidTokenError as error:
            logger.info("Token recusado (%s)", type(error).__name__)
            return None
        cpf: str = payload["sub"]
        return cpf if _conversation_goes_on(cpf, payload.get("jti")) else None


def _conversation_goes_on(cpf: str, token_id: str | None) -> bool:
    """O token do chat vale enquanto o cliente estiver identificado na conversa que o recebeu.

    Sem isto, "tchau" e "encerrar" deixavam por mais quinze minutos uma credencial que ainda mudava o
    limite. O token de `/triage/authenticate` não nasce de conversa nenhuma e só tem o prazo dele.
    """
    if token_id is None:
        return True
    return any(each.token_id == token_id for each in session_store.of_customer(cpf))


def get_current_cpf(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    settings: Settings = Depends(get_settings),
) -> str:
    auth_service = AuthService(settings)
    cpf = auth_service.verify_token(credentials.credentials)

    if cpf is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return cpf
