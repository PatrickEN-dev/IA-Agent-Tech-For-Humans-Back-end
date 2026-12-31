"""Catálogos de mensagens em JSON, um por idioma, com as mesmas chaves.

O que uma conta de outro país lê de um jeito diferente fica em arquivos pequenos, um por assunto, em
`messages/<país>/`. O texto do país vem primeiro e o do catálogo é o de todos: quem escreve uma
resposta não precisa perguntar de onde é a conta.

Os textos ficam fora do código para que revisar uma tradução não exija ler a máquina de
estados. `tests/test_i18n.py` garante que os catálogos têm as mesmas chaves e os mesmos
parâmetros: uma tradução pela metade quebra o CI, não a conversa do cliente.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, get_args

from src.country import CountryCode, get_country

Locale = Literal["pt-BR", "en"]

DEFAULT_LOCALE: Locale = "pt-BR"
SUPPORTED_LOCALES: tuple[Locale, ...] = get_args(Locale)

_MESSAGES_DIR = Path(__file__).parent / "messages"


def _flatten(node: dict, prefix: str = "") -> dict[str, str]:
    flat: dict[str, str] = {}
    for key, value in node.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{path}."))
        else:
            flat[path] = value
    return flat


@lru_cache
def load_catalog(locale: Locale) -> dict[str, str]:
    with open(_MESSAGES_DIR / f"{locale}.json", encoding="utf-8") as f:
        return _flatten(json.load(f))


@lru_cache
def load_country_texts(country: CountryCode, locale: Locale) -> dict[str, str]:
    """Os textos próprios de um país. O Brasil não tem pasta: os dele são os do catálogo."""
    texts: dict[str, str] = {}
    for path in sorted((_MESSAGES_DIR / country.lower()).glob(f"*.{locale}.json")):
        texts.update(_flatten(json.loads(path.read_text(encoding="utf-8"))))
    return texts


def t(key: str, /, locale: Locale | None = None, **params: object) -> str:
    """Texto da chave no idioma do turno (ou no idioma pedido explicitamente).

    Chave inexistente levanta `KeyError` de propósito: é erro de programação, e mostrar
    "credit.denied" para o cliente só o esconderia até a produção.
    """
    if locale is None:
        from src.i18n.context import get_locale

        locale = get_locale()
    own = load_country_texts(get_country().code, locale)
    text = own[key] if key in own else load_catalog(locale)[key]
    return text.format(**params) if params else text


def plural(key: str, count: int, /, **params: Any) -> str:
    """Escolhe entre `key.one` e `key.other`. Os dois idiomas têm só essas duas formas."""
    return t(f"{key}.{'one' if count == 1 else 'other'}", count=count, **params)
