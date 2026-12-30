"""Confere, por fora, se uma instância no ar atende um visitante.

Uso:
    python scripts/smoke_http.py http://localhost:8000

Serve ao CI, contra o container que acabou de ser construído, e a quem publicou uma versão. Usa só
a biblioteca padrão e escreve uma linha por conferência. Espera até dois minutos pela primeira
resposta, porque o plano gratuito dorme. Não usa chave nenhuma, e tudo que cria é de demonstração.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

WAKE_UP_SECONDS = 120
Answer = tuple[int, dict[str, str], Any]


def call(url: str, body: object = None, headers: dict[str, str] | None = None) -> Answer:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        url, data, {"Content-Type": "application/json", **(headers or {})}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status, received, raw = response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        status, received, raw = error.code, error.headers, error.read()
    try:
        content = json.loads(raw)
    except ValueError:
        content = None
    return status, {name.lower(): value for name, value in received.items()}, content


def wait_until_ready(base: str) -> dict[str, Any]:
    deadline = time.monotonic() + WAKE_UP_SECONDS
    last: object = None
    while time.monotonic() < deadline:
        try:
            status, _, body = call(f"{base}/health/ready")
            if status == 200:
                return body
            last = status, body
        except OSError as error:
            last = error
        time.sleep(1)
    raise SystemExit(f"FAIL  /health/ready did not answer 200 in {WAKE_UP_SECONDS} s: {last}")


def checks(base: str) -> dict[str, Callable[[], bool]]:
    api = f"{base}/api"

    def persona_signs_in() -> bool:
        _, _, listed = call(f"{api}/demo/personas")
        _, _, opened = call(f"{api}/unified/init", {})
        chosen = {"session_id": opened["session_id"], "persona_id": listed["personas"][0]["id"]}
        status, _, answer = call(f"{api}/unified/demo-login", chosen)
        return status == 200 and answer["authenticated"] is True

    def security_headers() -> bool:
        _, headers, _ = call(f"{api}/demo/personas", headers={"Origin": "https://evil.example"})
        closed = not any(name.startswith("access-control") for name in headers)
        return closed and headers.get("x-content-type-options") == "nosniff"

    return {
        "the process is alive": lambda: call(f"{base}/health/live")[0] == 200,
        "a demo customer signs in": persona_signs_in,
        "security headers are set and CORS is closed": security_headers,
        "a large body is refused": lambda: call(f"{api}/unified/init", "x" * 200_000)[0] == 413,
        "a forged token is refused": lambda: call(
            f"{api}/credit/limit", headers={"Authorization": "Bearer forged"}
        )[0] == 401,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke test over HTTP")
    parser.add_argument("base_url")
    base = parser.parse_args().base_url.rstrip("/")
    if not base.startswith(("http://", "https://")):
        parser.error("base_url must start with http:// or https://")

    print("ready ", json.dumps(wait_until_ready(base)))
    failed = 0
    for name, check in checks(base).items():
        try:
            passed = check()
        except (KeyError, IndexError, TypeError, OSError) as error:
            print(f"      {type(error).__name__}: {error}")
            passed = False
        failed += not passed
        print("ok    " if passed else "FAIL  ", name)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
