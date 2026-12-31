"""Os dois países, lado a lado. O que difere de um para o outro está aqui ou nos textos.

O país é da conta, e não da tela: um cliente americano pode ler tudo em português. Quem precisa de
uma diferença pergunta à linha do país (`country.postal`), e nunca compara o código dele.
"""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta, timezone, tzinfo
from decimal import Decimal
from types import MappingProxyType
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.policy.credit_policy import CREDIT_POLICY, CreditPolicy, EmploymentCode
from src.policy.us_policy import US_CREDIT_POLICY

logger = logging.getLogger(__name__)

CountryCode = Literal["BR", "US"]
Currency = Literal["BRL", "USD"]
DateOrder = Literal["dmy", "mdy"]
InterviewField = Literal[
    "renda_mensal", "tipo_emprego", "despesas", "num_dependentes", "tem_dividas"
]


@dataclass(frozen=True)
class Country:
    code: CountryCode
    currency: Currency
    # O que vem antes do valor, em cada idioma: "$" sozinho não diz a um brasileiro de que dólar se fala.
    money_prefix: Mapping[str, str]
    policy: CreditPolicy
    document_kind: Literal["cpf", "customer_id"]
    # As perguntas da entrevista, na ordem.
    interview_fields: tuple[InterviewField, ...]
    employment_codes: tuple[EmploymentCode, ...]
    # Do código que o léxico lê ("retired" é APOSENTADO) para o deste país. O que falta aqui já é dele.
    employment_from_words: Mapping[str, EmploymentCode]
    time_zone: tzinfo
    # Os idiomas em que a pergunta da data pede o mês antes do dia.
    month_first_in: frozenset[str]
    # O tamanho de um pedido comum, que separa quem vai ver uma recusa de quem vai ver uma aprovação.
    typical_raise: Decimal
    # O score de cada persona da demonstração, na ordem: recusado, aprovado, em análise, no teto.
    score_targets: tuple[int, ...]
    postal: Literal["cep", "state"]
    # Uma recusa do sistema precisa dizer os motivos principais.
    names_reasons: bool
    exchange_buttons: tuple[str, ...]

    def date_order(self, locale: str) -> DateOrder:
        """A ordem que uma pergunta feita neste idioma pede. Ela é da pergunta, e não da resposta."""
        return "mdy" if locale in self.month_first_in else "dmy"


def _eastern_time() -> tzinfo:
    """O fuso de Nova York, com o horário de verão.

    O Windows não traz os fusos, e por isso o `tzdata` está em requirements.txt. Um ambiente antigo,
    sem ele, segue no ar com a hora de inverno: o que falta é americano, e não pode derrubar o Brasil.
    """
    try:
        return ZoneInfo("America/New_York")
    except ZoneInfoNotFoundError:
        logger.warning("Pacote tzdata ausente: a hora dos Estados Unidos fica sem horario de verao")
        return timezone(timedelta(hours=-5), name="ET")


BRAZIL = Country(
    code="BR",
    currency="BRL",
    money_prefix=MappingProxyType({"pt-BR": "R$ ", "en": "R$ "}),
    policy=CREDIT_POLICY,
    document_kind="cpf",
    interview_fields=(
        "renda_mensal", "tipo_emprego", "despesas", "num_dependentes", "tem_dividas",
    ),
    employment_codes=(
        "CLT", "FORMAL", "PUBLICO", "APOSENTADO", "AUTONOMO", "MEI", "DESEMPREGADO",
    ),
    employment_from_words=MappingProxyType({}),
    # O Brasil não tem horário de verão desde 2019: o deslocamento fixo dispensa a tabela de fusos.
    time_zone=timezone(timedelta(hours=-3), name="BRT"),
    month_first_in=frozenset(),
    typical_raise=Decimal("2000"),
    score_targets=(315, 550, 720, 920),
    postal="cep",
    names_reasons=False,
    exchange_buttons=("USD", "EUR", "GBP", "JPY", "ARS"),
)  # fmt: skip

UNITED_STATES = Country(
    code="US",
    currency="USD",
    money_prefix=MappingProxyType({"pt-BR": "US$ ", "en": "$"}),
    policy=US_CREDIT_POLICY,
    document_kind="customer_id",
    interview_fields=("renda_mensal", "tipo_emprego", "despesas", "tem_dividas"),
    employment_codes=(
        "FULL_TIME", "PART_TIME", "SELF_EMPLOYED", "RETIRED", "OTHER_INCOME", "NO_INCOME",
    ),
    employment_from_words=MappingProxyType(
        {
            "CLT": "FULL_TIME",
            "FORMAL": "FULL_TIME",
            "PUBLICO": "FULL_TIME",
            "APOSENTADO": "RETIRED",
            "AUTONOMO": "SELF_EMPLOYED",
            "MEI": "SELF_EMPLOYED",
            "DESEMPREGADO": "NO_INCOME",
        }
    ),
    time_zone=_eastern_time(),
    month_first_in=frozenset({"en"}),
    typical_raise=Decimal("1000"),
    score_targets=(316, 552, 722, 920),
    postal="state",
    names_reasons=True,
    exchange_buttons=("EUR", "GBP", "MXN", "CAD", "JPY"),
)  # fmt: skip

_BY_CODE: Mapping[str, Country] = {each.code: each for each in (BRAZIL, UNITED_STATES)}
_BY_VERSION: Mapping[str, Country] = {each.policy.version: each for each in _BY_CODE.values()}


def country_of(code: CountryCode) -> Country:
    return _BY_CODE[code]


def country_for_version(policy_version: str) -> Country:
    """O país de uma decisão, que guarda a versão da política e não o cliente.

    Uma versão que já saiu do código é brasileira: a política americana nasceu depois.
    """
    return _BY_VERSION.get(policy_version, BRAZIL)


def policy_for(code: CountryCode) -> CreditPolicy:
    """A política de um cliente: sempre `policy_for(client.country)`, e nunca o país do turno."""
    return country_of(code).policy


def policy_for_version(policy_version: str) -> CreditPolicy:
    """A política que tomou uma decisão já gravada, para explicá-la com a mesma tabela."""
    return country_for_version(policy_version).policy
