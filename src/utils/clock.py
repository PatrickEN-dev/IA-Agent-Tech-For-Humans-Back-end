"""O relógio do banco: um lugar só para "agora" e para "hoje".

São duas perguntas diferentes. "Agora" é um instante e vive em UTC. "Hoje" é uma data de
negócio e só existe em um fuso: às 21h de Brasília o servidor em UTC já virou o dia, e um
`date.today()` ali aceitava como maior de idade quem só faria 18 anos no dia seguinte.

Quem precisa do tempo chama `clock.now_utc()` pelo módulo (e não importa a função solta):
assim um teste troca `src.utils.clock.now_utc` e o sistema inteiro muda de dia junto.
"""

from datetime import UTC, date, datetime, timedelta, timezone

# Brasil não tem horário de verão desde 2019: offset fixo evita depender de tzdata no Windows.
BRAZIL_TZ = timezone(timedelta(hours=-3), name="BRT")


def now_utc() -> datetime:
    return datetime.now(UTC)


def today_br() -> date:
    """A data de hoje para o cliente, em Brasília."""
    return to_br_date(now_utc())


def to_br_date(moment: datetime) -> date:
    return moment.astimezone(BRAZIL_TZ).date()
