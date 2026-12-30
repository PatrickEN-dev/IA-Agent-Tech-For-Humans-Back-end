"""Auto-cadastro: o visitante abre a própria conta de demonstração.

É isto que resolve o problema real do produto — antes, testar o app exigia conhecer um
CPF que só estava num CSV dentro do repositório. Agora o visitante entra com um CPF que
ele mesmo escolhe (ou que o sistema gera para ele) e o fluxo inteiro passa a ser dele.

Nada aqui pede dado pessoal verdadeiro: o ambiente é de demonstração e a interface diz
isso. O CPF é validado pelos dígitos verificadores e passa pelo `CpfVerificationProvider`,
que em produção seria o Serpro.
"""

import logging
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from src.config import get_settings
from src.db.repositories import ClientAlreadyExists, ClientRepository
from src.i18n import get_locale, t
from src.models.domain import Client
from src.models.money import round_money
from src.policy.credit_policy import CREDIT_POLICY
from src.services.address_service import AddressService
from src.services.closed_accounts import closed_accounts
from src.services.cpf_provider import CpfVerificationProvider, MockCpfProvider
from src.utils import clock
from src.utils.cpf import is_valid_cpf, mask_cpf, random_valid_cpf, strip_cpf
from src.utils.person_name import parse_person_name, strip_lead_in

logger = logging.getLogger(__name__)

MAX_CPF_GENERATION_TRIES = 50
MAX_AGE_YEARS = 120
MAX_NAME_LENGTH = 120


class SignupError(Exception):
    """Falha de regra de negócio no cadastro, com mensagem pronta para o cliente."""

    def __init__(self, code: str, message: str | None = None, **params: object) -> None:
        self.code = code
        self.message = message or t(f"signup_error.{code}", get_locale(), **params)
        super().__init__(self.message)


@dataclass
class SignupResult:
    client: Client
    max_limit_for_score: Decimal
    address_label: str | None
    cpf_provider: str
    cpf_verified_externally: bool


class SignupService:
    def __init__(
        self,
        client_repository: ClientRepository | None = None,
        address_service: AddressService | None = None,
        cpf_provider: CpfVerificationProvider | None = None,
    ) -> None:
        self._settings = get_settings()
        self._clients = client_repository or ClientRepository()
        self._addresses = address_service or AddressService()
        self._cpf_provider = cpf_provider or MockCpfProvider()

    async def suggest_cpf(self) -> str:
        """Sorteia um CPF válido e livre, para quem não quer digitar o próprio."""
        for _ in range(MAX_CPF_GENERATION_TRIES):
            candidate = random_valid_cpf()
            if candidate not in closed_accounts and not await self._clients.exists(candidate):
                return candidate
        raise SignupError("cpf_generation_failed")

    # As três conferências abaixo são públicas para o chat recusar cada resposta na hora em que
    # ela é dada. Descobrir a idade só depois do CPF e do CEP jogava o cadastro inteiro fora.

    def validate_birthdate(self, birthdate: date) -> date:
        """Confere a idade pela data de hoje em Brasília, não pela do servidor."""
        today = clock.today_br()
        if birthdate > today:
            raise SignupError("birthdate_future")

        age = today.year - birthdate.year - (
            (today.month, today.day) < (birthdate.month, birthdate.day)
        )
        min_age = self._settings.signup_min_age_years
        if age < min_age:
            raise SignupError("underage", years=min_age)
        if age > MAX_AGE_YEARS:
            raise SignupError("birthdate_implausible")
        return birthdate

    @staticmethod
    def validate_name(nome: str) -> str:
        """O nome da pessoa, sem a introdução da frase e só com letras."""
        candidate = strip_lead_in(nome)
        if len(candidate) < 3:
            raise SignupError("name_too_short")
        if len(candidate) > MAX_NAME_LENGTH:
            raise SignupError("name_too_long")
        words = parse_person_name(candidate)
        if words is None:
            raise SignupError("name_invalid")
        if len(words) < 2:
            raise SignupError("name_incomplete")
        return " ".join(words)

    async def ensure_cpf_available(self, cpf: str) -> str:
        normalized = strip_cpf(cpf)
        if not is_valid_cpf(normalized):
            raise SignupError("cpf_invalid")
        if await self._clients.exists(normalized):
            raise SignupError("cpf_taken")
        if normalized in closed_accounts:
            raise SignupError("cpf_rejected")
        return normalized

    async def register(
        self,
        *,
        nome: str,
        cpf: str | None,
        data_nascimento: date,
        email: str | None = None,
        cep: str | None = None,
    ) -> SignupResult:
        if not self._settings.signup_enabled:
            raise SignupError("disabled")

        nome = self.validate_name(nome)
        self.validate_birthdate(data_nascimento)

        # CPF em branco significa "escolhe um pra mim": é o caminho de menor atrito
        # para quem só quer ver o produto funcionando.
        chosen_by_us = not cpf
        normalized_cpf = strip_cpf(cpf) if cpf else await self.suggest_cpf()

        await self.ensure_cpf_available(normalized_cpf)
        verification = await self._cpf_provider.verify(normalized_cpf)
        if not verification.can_register:
            raise SignupError("cpf_rejected", verification.message)

        address = await self._addresses.lookup(cep) if cep else None

        score = self._settings.signup_initial_score
        ceiling = CREDIT_POLICY.ceiling_for(score)
        # Conta nova não nasce no teto: um banco concede uma parte e deixa o resto para
        # o relacionamento. Aqui isso também é o que torna o produto demonstrável —
        # quem acabou de se cadastrar consegue pedir um aumento e vê-lo ser aprovado.
        ratio = Decimal(str(self._settings.signup_initial_limit_ratio))
        initial_limit = round_money(ceiling * ratio)

        client = await self._insert(
            Client(
                cpf=normalized_cpf,
                nome=nome,
                data_nascimento=data_nascimento.isoformat(),
                score=score,
                limite_atual=initial_limit,
                email=(email or "").strip() or None,
                cidade=address.cidade if address else None,
                uf=address.uf if address else None,
                cep=address.cep if address else (strip_cpf(cep) if cep else None),
                origem="signup",
                is_demo_persona=False,
            ),
            retry_with_new_cpf=chosen_by_us,
        )

        logger.info(
            "Auto-cadastro concluido: %s (score inicial %s, provider=%s)",
            mask_cpf(client.cpf),
            score,
            verification.provider,
        )

        return SignupResult(
            client=client,
            max_limit_for_score=ceiling,
            address_label=address.short() if address else None,
            cpf_provider=verification.provider,
            cpf_verified_externally=verification.verified_externally,
        )

    async def _insert(self, client: Client, *, retry_with_new_cpf: bool) -> Client:
        """Grava a conta. A corrida entre dois cadastros é resolvida pela chave primária.

        Se o CPF foi o cliente que escolheu, quem chega depois é avisado de que ele já existe.
        Se fomos nós que sorteamos, a colisão é problema nosso: sorteia outro.
        """
        for _ in range(MAX_CPF_GENERATION_TRIES):
            try:
                return await self._clients.create(client)
            except ClientAlreadyExists as exc:
                if not retry_with_new_cpf:
                    raise SignupError("cpf_taken") from exc
                client.cpf = random_valid_cpf()
        raise SignupError("cpf_generation_failed")

    async def aclose(self) -> None:
        await self._addresses.aclose()
        await self._cpf_provider.aclose()
