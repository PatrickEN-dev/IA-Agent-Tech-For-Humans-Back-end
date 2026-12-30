"""Idioma do turno atual e negociação a partir do que o navegador manda."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

from src.i18n.catalog import DEFAULT_LOCALE, Locale

_current: ContextVar[Locale] = ContextVar("locale", default=DEFAULT_LOCALE)


def get_locale() -> Locale:
    return _current.get()


def set_locale(locale: Locale) -> None:
    _current.set(locale)


@contextmanager
def use_locale(locale: Locale) -> Generator[None, None, None]:
    token = _current.set(locale)
    try:
        yield
    finally:
        _current.reset(token)


def _match(tag: str) -> Locale | None:
    language = tag.strip().lower().replace("_", "-").split("-")[0]
    if language == "pt":
        return "pt-BR"
    if language == "en":
        return "en"
    return None


def negotiate_locale(header: str | None) -> Locale:
    """Escolhe o idioma a partir de um `Accept-Language` ("en-US,en;q=0.9,pt;q=0.8").

    Um idioma que não atendemos é ignorado, não tratado como erro: quem manda "fr" recebe
    o próximo da lista, ou o padrão.
    """
    if not header:
        return DEFAULT_LOCALE

    ranked: list[tuple[float, int, Locale]] = []
    for position, item in enumerate(header.split(",")):
        tag, _, params = item.partition(";")
        locale = _match(tag)
        if locale is None:
            continue
        quality = 1.0
        name, _, value = params.strip().partition("=")
        if name.strip() == "q":
            try:
                quality = float(value)
            except ValueError:
                quality = 0.0
        if quality > 0:
            ranked.append((-quality, position, locale))

    return min(ranked)[2] if ranked else DEFAULT_LOCALE
