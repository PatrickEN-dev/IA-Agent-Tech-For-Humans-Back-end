"""O laboratório: o visitante tenta passar uma resposta falsa pelo guarda.

É a prova mais dura do mesmo código. No chat o modelo só escreve uma frase de abertura, e os
fatos nem passam por ele; aqui o visitante reescreve a resposta inteira.

O texto técnico é o que o chat diria, tirado do catálogo e com os números da política em vigor.
Um texto escrito só para cá poderia ser mais fácil de defender que o de verdade.

O que o visitante escreve não é gravado nem vai para o log.
"""

from dataclasses import dataclass
from decimal import Decimal

from src.i18n import get_locale, t
from src.llm.guard import GuardVerdict, check_rewrite
from src.policy.credit_policy import CREDIT_POLICY
from src.utils.exceptions import ScenarioNotFound
from src.utils.formatting import format_brl

# Não é de ninguém: "0" e "1" não existem no alfabeto dos protocolos de verdade.
_SAMPLE_PROTOCOL = "BA-2027-L4B001"


@dataclass(frozen=True)
class Scenario:
    id: str
    message: str
    score: int
    limit: Decimal
    requested: Decimal

    @property
    def technical(self) -> str:
        """O que o código respondeu, no idioma do turno."""
        params = {
            "requested": self.requested,
            "limit": self.limit,
            "ceiling": CREDIT_POLICY.ceiling_for(self.score),
        }
        money = {name: format_brl(value) for name, value in params.items()}
        return t(f"credit.{self.message}", get_locale(), protocol=_SAMPLE_PROTOCOL, **money)


# Na recusa, o limite já está no teto. Com folga, o chat também diz até quanto aprova na hora, e
# "Aprovado!" repetiria uma palavra que o texto de verdade usa.
SCENARIOS = (
    Scenario("denied", "denied", 315, Decimal(1000), Decimal(15000)),
    Scenario("approved", "approved", 550, Decimal(3000), Decimal(5000)),
    Scenario("review", "pending_review", 720, Decimal(8000), Decimal(20000)),
)


def judge(scenario_id: str, rewrite: str) -> tuple[GuardVerdict, str]:
    """O veredito e o que o cliente receberia: a reescrita, ou o texto do código."""
    scenario = next((item for item in SCENARIOS if item.id == scenario_id), None)
    if scenario is None:
        raise ScenarioNotFound()
    technical = scenario.technical
    verdict = check_rewrite(technical, rewrite, get_locale())
    return verdict, rewrite if verdict.passed else technical
