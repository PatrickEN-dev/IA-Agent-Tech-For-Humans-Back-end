"""Idiomas do assistente.

O idioma do turno vive em um `ContextVar`, não em parâmetro: ele atravessa agentes,
parsers e formatadores, e passar `locale` em cada assinatura faria toda função do sistema
conhecer um detalhe de apresentação. Um `ContextVar` é isolado por task do asyncio, então
dois clientes conversando ao mesmo tempo em idiomas diferentes não se misturam.
"""

from src.i18n.catalog import DEFAULT_LOCALE, SUPPORTED_LOCALES, Locale, plural, t
from src.i18n.context import get_locale, negotiate_locale, set_locale, use_locale
from src.i18n.detect import detect_language, requested_language

__all__ = [
    "DEFAULT_LOCALE",
    "SUPPORTED_LOCALES",
    "Locale",
    "detect_language",
    "get_locale",
    "negotiate_locale",
    "plural",
    "requested_language",
    "set_locale",
    "t",
    "use_locale",
]
