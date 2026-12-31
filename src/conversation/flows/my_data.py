"""Os dados do cliente: o que o banco guarda, para que serve e como apagar.

Apagar é a única ação desta conversa que não tem volta, e por isso exige um "sim" claro à pergunta
que diz o que será apagado. Um "ok" ou o pedido repetido só trazem a pergunta de novo.
"""

import re

from src.config import get_settings
from src.conversation.flow import OneTurnFlow, Reply, Turn
from src.conversation.flows.auth import AuthFlow
from src.conversation.session import Offer, Session, State
from src.conversation.sign_in import SignIn
from src.country.document import mask_document
from src.i18n import t
from src.models.domain import AccountData, Client
from src.nlu import lexicon
from src.nlu.text import clauses, clean
from src.services.account_service import AccountService
from src.utils.formatting import format_money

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


_EVERYTHING = re.compile(r"(?<!\w)(?:tudo|everything|all of it|it all)(?!\w)")


class MyDataFlow(OneTurnFlow):
    name = "my_data"
    intents = frozenset({"my_data"})
    # Quem pergunta o que fazemos com o CPF costuma perguntar antes de digitá-lo.
    before_sign_in = intents

    def __init__(self, accounts: AccountService, sign_in: SignIn, login: AuthFlow) -> None:
        self._accounts = accounts
        self._sign_in = sign_in
        self._login = login

    async def start(self, turn: Turn) -> Reply:
        session = turn.session
        if session.cpf is None:
            return self._before_sign_in(turn)
        account = await self._accounts.export(session.cpf)

        # A única oferta deste fluxo é apagar. Quem responde a ela não fala dos dados de novo.
        answering = turn.offer is not None and turn.rules.intent not in self.intents
        if answering and turn.explicit_yes:
            return await self._erase(session, session.cpf)
        if answering or self._wants_to_erase(turn.text):
            return self._confirm_erase(account.client)
        if _PRACTICE.search(clean(turn.text)):
            return Reply.done(f"{t('my_data.privacy')}\n\n{t('my_data.you_can_ask')}")
        return Reply.done(self._summary(account))

    def reads(self, turn: Turn) -> str | None:
        """ "Apaga tudo", logo depois de ver o que guardamos. Ainda pergunta antes de apagar."""
        just_saw = turn.session.intent == self.name and turn.rules.intent is None
        everything = _EVERYTHING.search(clean(turn.text)) is not None
        return self.name if just_saw and everything and self._wants_to_erase(turn.text) else None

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
        if client.is_from_seed:
            return Reply.done(t("my_data.kept_seed"))
        return Reply.done(t("my_data.confirm_erase"), offer=Offer("my_data"))

    async def _erase(self, session: Session, cpf: str) -> Reply:
        """As decisões e as entrevistas saem junto, por cascata, e a sessão esquece o cliente."""
        await self._accounts.delete(cpf)
        await self._sign_in.sign_out_everywhere(session)
        return Reply(t("my_data.erased"), state=State.GOODBYE)

    def _summary(self, account: AccountData) -> str:
        client, decisions = account.client, account.decisions
        requests = sum(decision.kind != "interview" for decision in decisions)
        place = " - ".join(part for part in (client.cidade, client.uf, client.cep) if part)
        lines = [
            t("my_data.line_name", name=client.nome),
            # Mascarado, porque a resposta fica na conversa. Na cópia de uma persona, o CPF que o
            # cliente reconhece é o que ele digitou.
            t("my_data.line_cpf", cpf=mask_document(client.persona_cpf or client.cpf)),
            t("my_data.line_birthdate"),
            t("my_data.line_email", email=client.email) if client.email else "",
            t("my_data.line_place", place=place) if place else "",
            t("my_data.line_credit", score=client.score, limit=format_money(client.limite_atual)),
            t(
                "my_data.line_history",
                requests=requests,
                # A entrevista que veio com um cliente de demonstração não tem decisão, e nós a guardamos.
                interviews=len(account.interviews),
            ),
            t("my_data.line_cases", count=len(account.support_cases))
            if account.support_cases
            else "",
        ]
        listed = "\n".join(f"- {line}" for line in lines if line)
        return f"{t('my_data.summary')}\n{listed}\n\n{self._how_long_it_is_kept(client)}"

    @staticmethod
    def _how_long_it_is_kept(client: Client) -> str:
        if client.is_from_seed:
            return t("my_data.kept_seed")
        if client.visitor_account == "sandbox":
            kept = t("my_data.kept_sandbox", minutes=get_settings().session_ttl_minutes)
        else:
            kept = t("my_data.kept_signup")
        return f"{kept} {t('my_data.how_to_erase')}"
