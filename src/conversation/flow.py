"""O contrato entre o motor da conversa e cada fluxo.

O motor cuida do que é igual em todo lugar: idioma, trava, comandos ("cancelar", "sair", "repete"),
troca de assunto no meio, oferta e proposta em aberto, trace e resposta. O fluxo só sabe do assunto
dele: recebe um `Turn`, devolve uma `Reply`.
"""

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from decimal import Decimal
from functools import cached_property

from src.conversation.actions import (
    ACTION_ECHO,
    ActionType,
    ProposedAction,
    Settled,
    describe_decision,
)
from src.conversation.session import AgentType, Expects, Offer, Session, State
from src.i18n import Locale, t
from src.models.domain import Decision
from src.nlu.control import Control, control, is_plain_yes, is_soft_yes
from src.nlu.rules import RuleMatch, classify
from src.nlu.text import clean
from src.services.insights import Insight

# "Sim, pode confirmar" ainda é curto. Uma frase maior costuma trazer uma condição junto.
_MAX_YES_WORDS = 5


def _echo(verbs: str, objects: str) -> re.Pattern[str]:
    return re.compile(
        rf"(?:(?:sim|yes|isso|pode|podem|quero|please|go ahead and) )*(?:{verbs})"
        rf"(?: (?:sim|isso|esse|este|o|meu|the|my|it|this|{objects}))*(?: (?:por favor|please))?"
    )


# "Quer encerrar o caso?" e a pessoa diz "pode encerrar". Fora daqui a mesma frase é uma despedida,
# e "pode cancelar" abandona o que estiver aberto: o contrário do que ela respondeu.
_OFFER_ECHO = {
    "close_case": _echo(r"encerr(?:a|ar|e)|fech(?:a|ar|e)|close", "caso|atendimento|case"),
    "withdraw_request": _echo(r"cancel(?:a|ar|e)?|withdraw", "pedido|request"),
}


@dataclass
class Turn:
    text: str
    session: Session
    # Por que `start` foi chamado: a intenção lida, ou a da oferta aceita.
    intent: str | None = None
    # A oferta deste fluxo que estava em aberto quando a mensagem chegou.
    offer: Offer | None = None
    # A mensagem foi enviada antes de a última resposta sair: o cliente ainda não a tinha lido.
    sent_unaware: bool = False
    # O turno começou identificado? Se não, nada dele vai para o modelo.
    began_signed_in: bool = field(init=False)
    # O modelo já leu esta mensagem? Ele é chamado uma vez por turno, então não escreve a abertura.
    read_by_model: bool = False

    def __post_init__(self) -> None:
        self.began_signed_in = self.session.signed_in

    @property
    def locale(self) -> Locale:
        return self.session.locale

    @cached_property
    def control(self) -> Control | None:
        return control(self.text)

    @cached_property
    def rules(self) -> RuleMatch:
        """As regras rodam uma vez por turno, e só se alguém perguntar."""
        return classify(self.text)

    @cached_property
    def plain_yes(self) -> bool:
        """Um "sim" sem nada que mude o que foi aceito. "Sim, espera" não é um."""
        card = self.session.action if self.session.action_in_focus else None
        echo = ACTION_ECHO.get(card.type) if card else None
        return "?" not in self.text and is_plain_yes(self.text, repeating=echo)

    @cached_property
    def repeats_the_offer(self) -> bool:
        """Respondeu com o verbo da pergunta que estava aberta."""
        offer = self.offer or self.session.offer
        echo = _OFFER_ECHO.get(offer.intent) if offer else None
        return echo is not None and echo.fullmatch(clean(self.text)) is not None

    @cached_property
    def explicit_yes(self) -> bool:
        """Um "sim" que autoriza gravar: curto, claro, sem ressalva e dado a esta pergunta.

        "Ok" também quer dizer "li", e "pode ser?" devolve a pergunta. Para abrir um fluxo eles
        bastam; para mudar um limite, não. O segundo "sim" de um envio em dobro também não: ele
        respondia à pergunta anterior, e confirmaria uma proposta que ninguém leu.
        """
        if self.repeats_the_offer:
            return not self.sent_unaware and "?" not in self.text
        return (
            self.plain_yes
            and not self.sent_unaware
            and not is_soft_yes(self.text)
            and len(self.text.split()) <= _MAX_YES_WORDS
        )


@dataclass(frozen=True)
class Reply:
    text: str
    # O próximo estado. `None` fica onde está.
    state: State | None = None
    # Só quando o estado não diz sozinho o que se espera (ver `expected_answer`).
    expects: Expects | None = None
    offer: Offer | None = None
    action: ProposedAction | None = None
    decision: Decision | None = None
    insight: Insight | None = None
    # Falso: a mensagem não respondeu ao que o fluxo perguntou, e `text` é a ajuda. O motor vê
    # antes se o cliente mudou de assunto.
    understood: bool = True
    # Cumprimento, agradecimento, despedida ou menu: as únicas respostas que o modelo pode abrir.
    warm: bool = False
    # O valor em reais de que a resposta fala. "Quanto é isso em dólar?", logo depois, é sobre ele.
    amount: Decimal | None = None

    @classmethod
    def ask(cls, text: str, state: State) -> "Reply":
        """Faz uma pergunta e espera a resposta em `state`."""
        return cls(text, state=state)

    @classmethod
    def done(cls, text: str, **signals: object) -> "Reply":
        """Responde e encerra o fluxo. `offer`, `action`, `decision` e `insight` vão em `signals`."""
        return cls(text, state=State.AUTHENTICATED, **signals)  # type: ignore[arg-type]

    @classmethod
    def unclear(cls, help_text: str) -> "Reply":
        """A mensagem não é resposta para a pergunta atual."""
        return cls(help_text, understood=False)

    def saying(self, lead: str) -> "Reply":
        """A mesma resposta, com `lead` dito antes dela.

        Com um cartão, o primeiro parágrafo são os fatos dele, e o site mostra o cartão no lugar: a
        frase entra logo depois, senão sumiria da tela.
        """
        facts, rest = "", self.text
        if self.action or self.decision:
            facts, _, rest = self.text.partition("\n\n")
        return replace(self, text="\n\n".join(part for part in (facts, lead, rest) if part))


class Flow(ABC):
    # Chave dos dados na sessão e de `flow_label.<name>` nos catálogos.
    name: str
    agent: AgentType = AgentType.TRIAGE
    # Intenções que abrem o fluxo. Cada intenção tem um dono só.
    intents: frozenset[str] = frozenset()
    states: frozenset[State] = frozenset()
    # Intenções atendidas mesmo sem login, como um cartão roubado.
    before_sign_in: frozenset[str] = frozenset()
    # Ações cuja confirmação este fluxo conta ao cliente.
    action_types: frozenset[ActionType] = frozenset()

    @abstractmethod
    async def start(self, turn: Turn) -> Reply:
        """Uma intenção deste fluxo, ou o aceite de uma oferta dele."""

    @abstractmethod
    async def handle(self, turn: Turn) -> Reply:
        """Uma mensagem recebida em um dos estados deste fluxo."""

    @abstractmethod
    def prompt(self, session: Session) -> Reply:
        """Repete a pergunta do estado atual."""

    def accepts(self, turn: Turn) -> bool:
        """A mensagem aceita a oferta deste fluxo sem dizer "sim"? Ex.: a oferta era de aumento
        e o cliente já respondeu "10 mil"."""
        return False

    def step_back(self, session: Session) -> Reply | None:
        """Volta à pergunta anterior deste fluxo, ou `None` se não há uma. Sem ela, "voltar"
        cancela."""
        return None

    def reads(self, turn: Turn) -> str | None:
        """Uma intenção deste fluxo que as regras gerais não leem, porque depende da conversa.

        "Por quê?" e "o que mudaria isso?" só têm assunto depois de uma decisão, e quem acabou de
        contá-la sabe do que se trata. Vale mais que as regras: só responda ao que é inequívoco.
        """
        return None

    async def glance(self, turn: Turn) -> str | None:
        """A resposta de `turn.intent` em um trecho só, sem pergunta no fim e sem mudar nada.

        Serve para quem pediu duas coisas na mesma mensagem. `None` quando o assunto precisa de uma
        conversa própria, e aí o motor diz que ele ficou para depois.
        """
        return None

    def cancel(self, session: Session) -> Reply:
        return Reply.done(t("menu.cancelled", flow=t(f"flow_label.{self.name}")))

    async def note_on(self, action: ProposedAction, session: Session) -> str:
        """O que a proposta em aberto faz, para repetir junto dela. "Por quê?" pergunta isto."""
        return ""

    def answer_about_offer(self, turn: Turn) -> str | None:
        """Uma dúvida sobre o que a oferta deste fluxo abre: "demora?", "isso me prejudica?"."""
        return None

    async def aside(self, turn: Turn) -> str | None:
        """A resposta a uma pergunta com assunto claro, que não aceita nem recusa o que está aberto.

        "Essa é a resposta final?", com uma oferta na tela, recebia "é só responder sim ou não". O
        motor diz este texto e volta à oferta ou ao cartão, que ficam exatamente como estavam.
        """
        return None

    async def declined(self, turn: Turn) -> Reply:
        """O cliente recusou uma proposta deste fluxo, que já saiu da sessão."""
        return Reply(t("action.rejected"))

    async def settled(self, turn: Turn, result: Settled) -> Reply:
        """Conta o resultado de uma ação que o cliente confirmou."""
        return Reply.done(describe_decision(result.decision), decision=result.decision)


class OneTurnFlow(Flow):
    """Responde no mesmo turno e nunca espera: não tem estado para tratar nem pergunta a repetir."""

    async def handle(self, turn: Turn) -> Reply:
        raise RuntimeError(f"O fluxo {self.name} não tem estados")

    def prompt(self, session: Session) -> Reply:
        raise RuntimeError(f"O fluxo {self.name} não tem estados")
