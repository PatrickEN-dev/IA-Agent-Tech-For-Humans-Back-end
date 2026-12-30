import random

from src.i18n import get_locale, t
from src.llm.gateway import LLMGateway
from src.llm.guard import check_rewrite
from src.nlu.text import contains_any, normalize_text

GREETING_PHRASES = [
    "oi",
    "ola",
    "bom dia",
    "boa tarde",
    "boa noite",
    "hey",
    "hello",
    "hi",
    "eai",
    "e ai",
    "opa",
    "tudo bem",
    "tudo bom",
    "alo",
]


class LLMService:
    """A abertura cordial de uma resposta, com o modelo por trás do `LLMGateway`.

    Quem classifica a mensagem é o `Dispatcher`: regras primeiro, `gateway` para o que elas não leram.
    """

    def __init__(self, gateway: LLMGateway | None = None) -> None:
        self.gateway = gateway or LLMGateway()

    def _should_use_langchain(self) -> bool:
        return self.gateway.enabled

    def warmup(self) -> None:
        """Pré-carrega os clientes do modelo no startup, sem chamada de rede."""
        self.gateway.warmup()

    async def humanize_response(
        self,
        user_message: str,
        technical_response: str,
        user_name: str | None = None,
        *,
        allow_llm: bool = True,
    ) -> str:
        """A resposta técnica com uma abertura cordial, quando houver uma segura.

        `allow_llm=False` é para turnos que coletam identidade: neles o modelo não é
        chamado, nem com os dados mascarados.
        """
        if allow_llm and self._should_use_langchain():
            humanized = await self._humanize_with_langchain(
                user_message, technical_response, user_name
            )
            # O gateway já conferiu a abertura; esta conferência é sobre o texto final, o
            # que vai para a tela, venha ele de onde vier.
            if humanized and self._preserves_facts(technical_response, humanized):
                return humanized

        return self._humanize_fallback(user_message, technical_response, user_name)

    @staticmethod
    def _preserves_facts(technical: str, humanized: str) -> bool:
        """O texto final diz exatamente o que o código disse? Ver `src/llm/guard.py`."""
        return check_rewrite(technical, humanized, get_locale()).passed

    async def _humanize_with_langchain(
        self, user_message: str, technical_response: str, user_name: str | None
    ) -> str | None:
        rewrite = await self.gateway.rewrite(
            technical_response,
            user_text=user_message,
            locale=get_locale(),
            known_names=(user_name,) if user_name else (),
        )
        return rewrite.text if rewrite.status == "rewritten" else None

    def _humanize_fallback(
        self, user_message: str, technical_response: str, user_name: str | None
    ) -> str:
        """Cumprimento por template, só quando o cliente cumprimentou.

        Resposta que já abre com uma saudação sai como está: "Olá! Tudo bem? Olá! Para
        começar..." é o tipo de detalhe que entrega um robô.
        """
        if not contains_any(normalize_text(user_message), GREETING_PHRASES):
            return technical_response
        first_words = " ".join(normalize_text(technical_response).split()[:2])
        if contains_any(first_words, GREETING_PHRASES):
            return technical_response

        name = f", {user_name.split()[0]}" if user_name else ""
        greeting = t(f"greeting_prefix.{random.choice('abc')}", name=name)
        return f"{greeting}{technical_response}"
