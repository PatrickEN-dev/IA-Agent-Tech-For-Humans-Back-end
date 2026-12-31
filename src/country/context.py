"""O país do turno, para os textos, o dinheiro e as datas.

Vive em um `ContextVar` pelo mesmo motivo do idioma: quem escreve um valor não precisa saber de quem é
a conta. Quem não informa o país está no Brasil. Uma decisão de crédito não lê isto: a política sai
da linha do cliente (`policy_for`).
"""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

from src.country.table import BRAZIL, Country, CountryCode, country_of

_current: ContextVar[Country] = ContextVar("country", default=BRAZIL)


def get_country() -> Country:
    return _current.get()


def set_country(code: CountryCode) -> None:
    """Vale até o fim da requisição, ou do `use_country` em volta."""
    _current.set(country_of(code))


@contextmanager
def use_country(code: CountryCode) -> Generator[None, None, None]:
    token = _current.set(country_of(code))
    try:
        yield
    finally:
        _current.reset(token)
