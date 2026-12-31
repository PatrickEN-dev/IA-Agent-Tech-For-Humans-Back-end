"""O país da conta: Brasil ou Estados Unidos.

`table` tem o que muda de um para o outro, `context` diz qual é o do turno, e `document` cuida do
número que identifica o cliente. O código do país ("BR", "US") é o que viaja entre as camadas.
"""

from src.country.context import get_country, set_country, use_country
from src.country.table import (
    BRAZIL,
    UNITED_STATES,
    Country,
    CountryCode,
    Currency,
    DateOrder,
    country_for_version,
    country_of,
    policy_for,
    policy_for_version,
)

__all__ = [
    "BRAZIL",
    "UNITED_STATES",
    "Country",
    "CountryCode",
    "Currency",
    "DateOrder",
    "country_for_version",
    "country_of",
    "get_country",
    "policy_for",
    "policy_for_version",
    "set_country",
    "use_country",
]
