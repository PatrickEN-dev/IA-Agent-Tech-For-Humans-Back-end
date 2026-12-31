"""Configuração de log com id de requisição e saída opcional em JSON.

Em desenvolvimento, texto alinhado é mais legível. Em produção (Render, ou qualquer
coletor), JSON em uma linha é o que permite filtrar por `request_id` — que é como se
reconstrói uma conversa específica no meio do log de todo mundo.

Sem dependência nova: `json.dumps` no `format` resolve.

O log também é um lugar de onde dado de cliente vaza, e quem escreve a linha quase nunca é quem
lembra disso. Por isso as duas proteções moram no formatador, por onde tudo passa:

- da exceção saem só o tipo e a pilha. O texto dela repete valores (um cadastro duplicado
  escrevia nome, nascimento e e-mail), e nome de pessoa não tem formato que se possa mascarar;
- na mensagem e nos campos extras, CPF, Customer ID, Social Security, e-mail e data de nascimento são
  mascarados pelo formato. É a rede de baixo: quem loga um CPF continua devendo chamar `mask_document`.

A máscara olha campo por campo, e não a linha pronta. Na linha pronta ela trocava onze dígitos
seguidos em qualquer lugar: um id de requisição em cada 240 virava "[cpf]", e procurar por ele não
achava nada; e um número mascarado sem aspas deixava de ser JSON.
"""

import json
import logging
import re
import sys
import traceback
from contextvars import ContextVar
from types import TracebackType

from src.country.document import hide_ssn

# Preenchido pelo middleware em src/main.py; vazio em tarefas de fundo e scripts.
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_RESERVED = {
    "args", "asctime", "created", "exc_info", "exc_text", "filename", "funcName",
    "levelname", "levelno", "lineno", "module", "msecs", "message", "msg", "name",
    "pathname", "process", "processName", "relativeCreated", "stack_info", "thread",
    "threadName", "taskName",
    # O uvicorn repete aqui a mensagem com os códigos de cor do terminal.
    "color_message",
}


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


_PERSONAL_DATA = (
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[email]"),
    (re.compile(r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)"), "[cpf]"),
    (re.compile(r"(?<!\w)AG-?\d{4}-?\d{4}(?!\d)", re.IGNORECASE), "[customer id]"),
    # Só anos em que nasce um cliente adulto: a data de uma cotação ou de um deploy fica legível.
    (re.compile(r"(?<!\d)(?:19\d\d|200\d|201[0-2])-\d{2}-\d{2}(?!\d)"), "[date]"),
    (re.compile(r"(?<!\d)\d{1,2}[/.-]\d{1,2}[/.-](?:19\d\d|200\d|201[0-2])(?!\d)"), "[date]"),
)


def mask_personal_data(text: str) -> str:
    text = hide_ssn(text, "[ssn]")
    for pattern, replacement in _PERSONAL_DATA:
        text = pattern.sub(replacement, text)
    return text


def _masked_field(value: object) -> object:
    """O próprio valor, ou o texto mascarado quando ele tem dado pessoal."""
    if isinstance(value, float):
        # Uma duração tem dígitos de sobra para parecer um CPF, e CPF não é número quebrado.
        return value
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    masked = mask_personal_data(text)
    return value if masked == text else masked


def safe_traceback(error: BaseException | None) -> str:
    """A pilha de uma exceção e das que a causaram, com o tipo de cada uma e sem a mensagem."""
    parts: list[str] = []
    seen: set[int] = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        stack = "".join(traceback.format_tb(error.__traceback__))
        name = f"{type(error).__module__}.{type(error).__qualname__}"
        parts.append(f"Traceback (most recent call last):\n{stack}{name}")
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    # Da causa para o efeito, como o Python escreve.
    return "\n\n".join(reversed(parts))


ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None] | tuple[None, None, None]


class SafeFormatter(logging.Formatter):
    """Texto para desenvolvimento, e a base das duas proteções."""

    def formatException(self, ei: ExcInfo) -> str:  # noqa: N802
        return mask_personal_data(safe_traceback(ei[1]))

    def formatMessage(self, record: logging.LogRecord) -> str:  # noqa: N802
        record.message = mask_personal_data(record.message)
        return super().formatMessage(record)

    def format(self, record: logging.LogRecord) -> str:
        # Outro handler pode ter deixado aqui a pilha dele, com a mensagem da exceção.
        record.exc_text = None
        text = super().format(record)
        record.exc_text = None
        return text


class JsonFormatter(SafeFormatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", "-"),
            "message": mask_personal_data(record.getMessage()),
        }

        # Campos passados via `extra=` viram chaves de primeiro nível, que é o que
        # torna o log consultável (`llm_used=true`, `state=interview_income`).
        for key, value in record.__dict__.items():
            if key not in _RESERVED and key not in payload and not key.startswith("_"):
                payload[key] = _masked_field(value)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging(level: str = "INFO", json_logs: bool = False) -> None:
    log_level = getattr(logging, level.upper(), logging.INFO)

    if json_logs:
        formatter: logging.Formatter = JsonFormatter()
    else:
        formatter = SafeFormatter(
            fmt="%(asctime)s | %(levelname)-8s | [%(request_id)s] | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    handler.addFilter(RequestIdFilter())

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    root_logger.handlers.clear()
    root_logger.addHandler(handler)

    # O uvicorn instala handlers próprios e escreveria a exceção que escapasse da aplicação do
    # jeito dele, com a mensagem inteira. Sem eles, a linha sobe para o nosso formatador.
    for name in ("uvicorn", "uvicorn.error"):
        server_logger = logging.getLogger(name)
        server_logger.handlers.clear()
        server_logger.propagate = True

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("aiosqlite").setLevel(logging.WARNING)
    # Em INFO o SDK repete o nome da ferramenta e o texto da recusa, que vêm do assistente de fora. O
    # nosso registro já guarda cada chamada, sem texto livre (`agent_calls`).
    logging.getLogger("mcp").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
