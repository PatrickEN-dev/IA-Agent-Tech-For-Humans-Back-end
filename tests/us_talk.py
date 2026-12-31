"""Uma conversa de um cliente americano, já dentro da conta. O login tem os testes dele."""

from httpx import AsyncClient

from src.i18n import Locale
from tests.api_helpers import sign_in
from tests.chat_helpers import Talk
from tests.us_customers import UsCustomer, open_account


async def talk_as_american(
    http: AsyncClient, customer: UsCustomer, locale: Locale = "en"
) -> Talk:
    visitor = sign_in(await open_account(customer), locale)
    talk = Talk(http, visitor.client)
    talk.session_id = visitor.session.id
    return talk
