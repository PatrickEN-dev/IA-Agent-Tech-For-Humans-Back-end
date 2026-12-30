"""Os dados do cliente: o que o banco guarda, para que serve e como apagar.

Apagar é a única ação desta conversa que não tem volta, e por isso exige um "sim" claro à pergunta
que diz o que será apagado. Um "ok" ou o pedido repetido só trazem a pergunta de novo.
"""

import re

from src.config import get_settings
from src.conversation.flow import Flow, Reply, Turn
from src.conversation.flows.auth import AuthFlow
from src.conversation.session import Offer, Session, State
from src.conversation.sign_in import SignIn
from src.db.repositories import SANDBOX_ORIGIN, ClientRepository, DecisionRepository
from src.i18n import t
from src.models.domain import Client
from src.nlu import lexicon
from src.nlu.text import clauses, clean
from src.utils.cpf import mask_cpf
from src.utils.exceptions import ClientNotFoundError
from src.utils.formatting import format_brl

_ERASE = lexicon.alternatives(
    r"apagar|apaga|apague|apaguem|excluir|exclui|exclua|deletar|deleta|delete|remover|remove|remova"
    r"|esquecer|esquece|esqueca|erase|wipe|forget"
)
# "Don't delete my data" cita a ação para recusá-la. "Why don't you delete it?" a pede.
_REFUSAL = re.compile(r"\b(?:nao|nunca|jamais|not|never)\b(?! you\b)")
# "Vocês vendem meus dados?" e "is my data safe?" perguntam sobre a prática, não pelo conteúdo.
_PRACTICE = lexicon.alternatives(
    r"faz|fazem|usa|usam|vende|vendem|compartilha|compartilham|protege|protegem|segur[oa]s?"
    r"|protegid[oa]s?|lgpd|privacidade|safe|secure|protected|private|privacy|gdpr|stored|used"
    r"|use|sell|share|do you do|do with"
)


class MyDataFlow(Flow):
    name = "my_data"
    intents = frozenset({"my_data"})
    # Quem pergunta o que fazemos com o CPF costuma perguntar antes de digitá-lo.
    before_sign_in = intents

    def __init__(
        self,
        clients: ClientRepository,
        decisions: DecisionRepository,
        sign_in: SignIn,
        login: AuthFlow,
    ) -> None:
        self._clients = clients
        self._decisions = decisions
        self._sign_in = sign_in
        self._login = login

    async def start(self, turn: Turn) -> Reply:
        session = turn.session
        if session.cpf is None:
            return self._before_sign_in(turn)
        client = await self._clients.get_by_cpf(session.cpf)
        if client is None:
            raise ClientNotFoundError()

        # A única oferta deste fluxo é apagar. Quem responde a ela não fala dos dados de novo.
        answering = turn.offer is not None and turn.rules.intent not in self.intents
        if answering and turn.explicit_yes:
            return await self._erase(session, client)
        if answering or self._wants_to_erase(turn.text):
            return self._confirm_erase(client)
        if _PRACTICE.search(clean(turn.text)):
            return Reply.done(f"{t('my_data.privacy')}\n\n{t('my_data.you_can_ask')}")
        return Reply.done(await self._summary(client))

    async def handle(self, turn: Turn) -> Reply:
        raise RuntimeError(f"O fluxo {self.name} não tem estados")

    def prompt(self, session: Session) -> Reply:
        raise RuntimeError(f"O fluxo {self.name} não tem estados")

    @staticmethod
    def _wants_to_erase(text: str) -> bool:
        for clause in clauses(text):
            action = _ERASE.search(clause)
            if action and not _REFUSAL.search(clause, 0, action.start()):
                return True
        return False

    def _before_sign_in(self, turn: Turn) -> Reply:
        """Explica a prática a qualquer um. Mostrar ou apagar espera a identificação."""
        session = turn.session
        # O login segue de onde estava. A intenção dele não é esta.
        session.intent = None
        about_practice = _PRACTICE.search(clean(turn.text)) and not self._wants_to_erase(turn.text)
        if about_practice or session.state not in self._login.states:
            session.pending_request = None
            return Reply(f"{t('my_data.privacy')}\n\n{t('my_data.you_can_ask')}")
        return Reply(f"{t('my_data.sign_in_first')}\n\n{self._login.prompt(session).text}")

    @staticmethod
    def _confirm_erase(client: Client) -> Reply:
        if client.origem == "seed":
            return Reply.done(t("my_data.kept_seed"))
        return Reply.done(t("my_data.confirm_erase"), offer=Offer("my_data"))

    async def _erase(self, session: Session, client: Client) -> Reply:
        """As decisões e as entrevistas saem junto, por cascata, e a sessão esquece o cliente."""
        await self._clients.delete_visitor(client.cpf)
        await self._sign_in.sign_out(session)
        return Reply(t("my_data.erased"), state=State.GOODBYE)

    async def _summary(self, client: Client) -> str:
        decisions = await self._decisions.list_by_cpf(client.cpf, limit=None)
        interviews = sum(decision.kind == "interview" for decision in decisions)
        place = " - ".join(part for part in (client.cidade, client.uf, client.cep) if part)
        lines = [
            t("my_data.line_name", name=client.nome),
            # Mascarado, porque a resposta fica na conversa. Na cópia de uma persona, o CPF que o
            # cliente reconhece é o que ele digitou.
            t("my_data.line_cpf", cpf=mask_cpf(client.persona_cpf or client.cpf)),
            t("my_data.line_birthdate"),
            t("my_data.line_email", email=client.email) if client.email else "",
            t("my_data.line_place", place=place) if place else "",
            t("my_data.line_credit", score=client.score, limit=format_brl(client.limite_atual)),
            t(
                "my_data.line_history",
                requests=len(decisions) - interviews,
                interviews=interviews,
            ),
        ]
        listed = "\n".join(f"- {line}" for line in lines if line)
        return f"{t('my_data.summary')}\n{listed}\n\n{self._how_long_it_is_kept(client)}"

    @staticmethod
    def _how_long_it_is_kept(client: Client) -> str:
        if client.origem == "seed":
            return t("my_data.kept_seed")
        if client.origem == SANDBOX_ORIGIN:
            kept = t("my_data.kept_sandbox", minutes=get_settings().session_ttl_minutes)
        else:
            kept = t("my_data.kept_signup")
        return f"{kept} {t('my_data.how_to_erase')}"
