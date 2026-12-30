"""De quem é a requisição, para efeito de limite.

O navegador nunca fala direto com a API: passa pelo proxy do front (Vercel) e pelo do Render.
O endereço da conexão é portanto o de um proxy, igual para todos, e um limite por ele faria um
visitante gastar a cota dos outros.

`X-Forwarded-For` não resolve, porque qualquer um escreve nele: trocando o valor a cada chamada,
cada uma cairia em uma cota nova. Por isso o endereço só vale quando vem do nosso proxy, que se
identifica com um segredo. Sem o segredo, ou com ele errado, vale o endereço da conexão.
"""

import hmac
from ipaddress import IPv6Address, IPv6Network, ip_address

from starlette.requests import HTTPConnection

from src.config import get_settings

PROXY_SECRET_HEADER = "X-Proxy-Secret"
CLIENT_IP_HEADER = "X-Client-IP"


def _from_our_proxy(connection: HTTPConnection) -> bool:
    expected = get_settings().proxy_secret
    received = connection.headers.get(PROXY_SECRET_HEADER, "")
    # Tempo constante: com `==`, quem mede a resposta descobre o segredo letra por letra.
    return bool(expected) and hmac.compare_digest(received.encode(), expected.encode())


def _normalize(value: str) -> str | None:
    """Um endereço só, escrito de um jeito só. `None` se não for endereço.

    Em IPv6 vale a rede /64: é o que um assinante recebe inteiro, então contar por endereço
    daria a ele bilhões de cotas.
    """
    try:
        address = ip_address(value.strip())
    except ValueError:
        return None
    if isinstance(address, IPv6Address):
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(IPv6Network((int(address), 64), strict=False))
    return str(address)


def visitor_key(connection: HTTPConnection) -> str:
    """A chave de limite deste visitante: o endereço dele, ou o da conexão."""
    if _from_our_proxy(connection):
        forwarded = _normalize(connection.headers.get(CLIENT_IP_HEADER, ""))
        if forwarded:
            return forwarded
    peer = connection.client.host if connection.client else ""
    return _normalize(peer) or "unknown"
