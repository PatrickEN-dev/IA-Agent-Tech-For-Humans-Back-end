"""O relógio do banco: um lugar só para "agora" e para "hoje".

São duas perguntas diferentes. "Agora" é um instante e vive em UTC. "Hoje" é uma data de
negócio e só existe em um fuso, o do país do turno: às 21h de Brasília o servidor em UTC já virou
o dia, e um `date.today()` ali aceitava como maior de idade quem só faria 18 anos no dia seguinte.

Quem precisa do tempo chama `clock.now_utc()` pelo módulo (e não importa a função solta):
assim um teste troca `src.utils.clock.now_utc` e o sistema inteiro muda de dia junto.
"""

from datetime import UTC, date, datetime

from src.country.context import get_country


def now_utc() -> datetime:
    return datetime.now(UTC)


def today_here() -> date:
    """A data de hoje no país do cliente."""
    return date_here(now_utc())


def date_here(moment: datetime) -> date:
    return moment.astimezone(get_country().time_zone).date()
