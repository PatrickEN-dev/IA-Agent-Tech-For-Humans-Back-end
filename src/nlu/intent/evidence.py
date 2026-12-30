"""O que a mensagem mostrou de cada intenção, e qual delas ganha.

`Evidence` é o caderno que as regras preenchem; `RuleMatch` é a resposta que sai para fora do pacote.
Vence a pista mais específica, e não a soma: dez palavras soltas não viram um pedido.
"""

from dataclasses import dataclass, field

# O que uma recusa anula. "Não fiz essa compra" não anula a urgência.
REFUSABLE = frozenset(
    {"request_increase", "decrease_limit", "interview", "exchange_rate", "credit_limit"}
)

CHANGES_THE_LIMIT = frozenset({"request_increase", "decrease_limit"})

# O que muda algo do cliente. Só vale quando é ele quem pede, agora e para si.
CHANGES_SOMETHING = CHANGES_THE_LIMIT | {"interview"}

# Em empate de peso, o primeiro da lista ganha: quem teve o cartão roubado não pode cair
# no menu porque a frase também fala de limite.
PRECEDENCE: tuple[str, ...] = (
    "urgent_security",
    "human_handoff",
    "my_data",
    "request_status",
    "explain_decision",
    "unsupported_service",
    "decrease_limit",
    "request_increase",
    "interview",
    "exchange_rate",
    # As duas telas mostram o score. Quem pergunta dos dois quer a que também mostra o limite.
    "credit_limit",
    "score_info",
)


@dataclass(frozen=True)
class RuleMatch:
    intent: str | None  # None = a regra se absteve
    terms: tuple[str, ...] = ()
    scores: dict[str, int] = field(default_factory=dict)
    # O que o cliente disse que NÃO quer, quando `intent` é "reject": permite responder
    # "certo, não vou mexer no seu limite" em vez de um "tudo bem" genérico.
    negated: str | None = None


@dataclass
class Evidence:
    # Intenções que a mensagem inteira cala: o limite é de outra pessoa, ou o tom é de ironia.
    muted: frozenset[str] = frozenset()
    # O que veio entre aspas é fala de outra pessoa.
    quoted: str = ""
    scores: dict[str, int] = field(default_factory=dict)
    terms: dict[str, list[str]] = field(default_factory=dict)
    refused: str | None = None
    # Houve um verbo de mudança que não era pedido. A mensagem tem assunto, então um "yeah" ou um
    # "claro" dela não responde a nada.
    only_mentioned: bool = False

    def add(self, intent: str, weight: int, terms: list[str]) -> None:
        if intent in self.muted:
            self.only_mentioned = True
            return
        self.scores[intent] = max(weight, self.scores.get(intent, 0))
        known = self.terms.setdefault(intent, [])
        known.extend(term for term in terms if term not in known)

    def refuse(self, intent: str, terms: list[str]) -> None:
        if intent in self.muted:
            self.only_mentioned = True
            return
        if self.refused is None or PRECEDENCE.index(intent) < PRECEDENCE.index(self.refused):
            self.refused = intent
        self.terms.setdefault("reject", []).extend(terms)


def winner(evidence: Evidence) -> str | None:
    if not evidence.scores:
        return None
    top = max(evidence.scores.values())
    tied = [intent for intent in PRECEDENCE if evidence.scores.get(intent) == top]
    if top == 1 and len(tied) > 1:
        # Dois assuntos citados de passagem ("perfil ou câmbio?"). A única dupla com leitura
        # óbvia é "limite" com "aumentar": quem fala dos dois quer mudar, não consultar.
        if set(tied) == {"request_increase", "credit_limit"}:
            return "request_increase"
        return None
    return tied[0]
