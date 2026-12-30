import re
import secrets
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import (
    AliasChoices,
    Field,
    NonNegativeInt,
    PositiveInt,
    PrivateAttr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

# O HS256 pede uma chave do tamanho do hash, no mínimo (RFC 7518, seção 3.2).
MIN_SECRET_BYTES = 32
# Um segredo escrito à mão quase sempre diz que é um segredo, e o de exemplo pede para ser trocado.
# Uma lista dos que já estiveram no repositório deixava passar o mesmo texto entre aspas ou em
# maiúsculas. Em um valor sorteado, a chance de aparecer uma destas palavras é desprezível.
_WRITTEN_BY_HAND = re.compile(r"change|secret|segredo|password|example|exemplo", re.IGNORECASE)
_MIN_DISTINCT_CHARACTERS = 8


def is_guessable(secret: str) -> bool:
    """Curto, repetitivo ou escrito à mão: alguém chega a este segredo sem ter visto o nosso."""
    return (
        len(secret.encode()) < MIN_SECRET_BYTES
        or len(set(secret)) < _MIN_DISTINCT_CHARACTERS
        or _WRITTEN_BY_HAND.search(secret) is not None
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        # Um `.env` antigo com uma variável já removida não pode impedir o boot.
        extra="ignore",
        # O erro de validação repete a entrada inteira, e aqui ela são as chaves de API.
        hide_input_in_errors=True,
        # Um valor colado no painel costuma trazer uma quebra de linha no fim. No PROXY_SECRET ela
        # fazia os dois lados nunca baterem, e nada no log dizia isso.
        str_strip_whitespace=True,
    )

    # Vazio de propósito: na demonstração o boot sorteia um; fora dela, recusa subir.
    jwt_secret_key: str = ""
    # Só os que assinam com o segredo acima. "none" subia, e todo login virava erro 500.
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_expiration_minutes: PositiveInt = 15

    # Liga o modelo, se houver chave. `USE_LANGCHAIN` é o nome antigo, de quando o adaptador era o
    # assunto. A implantação ainda o usa, então os dois valem; com os dois, ganha o novo.
    llm_enabled: bool = Field(
        default=False, validation_alias=AliasChoices("llm_enabled", "use_langchain")
    )
    # Provedor preferido. O outro entra como reserva quando a chave dele também existe.
    llm_provider: Literal["openai", "anthropic"] = "openai"
    llm_model: str = "gpt-6-luna"
    anthropic_model: str = "claude-haiku-5-5"

    # Tempo por chamada, e o teto somado de todas as chamadas de um mesmo turno. O teto é
    # menor que a soma para que um provedor pendurado não custe duas esperas inteiras.
    llm_intent_timeout_seconds: float = 3.0
    llm_humanize_timeout_seconds: float = 2.0
    llm_turn_deadline_seconds: float = 4.0
    # Corte aplicado dentro do gateway, para nenhum chamador conseguir esquecer dele.
    llm_max_input_chars: int = 2000
    # Teto diário de tokens (UTC). Gasto o teto, o assistente segue só com regras.
    llm_daily_token_budget: int = 300_000
    # Teto de chamadas por minuto, somando todos os visitantes. Passando dele, só regras.
    llm_calls_per_minute: NonNegativeInt = 60
    # Abaixo disto a classificação do modelo conta como abstenção.
    llm_min_confidence: float = 0.5
    llm_breaker_failures: int = 3
    llm_breaker_cooldown_seconds: float = 30.0
    intent_cache_max_size: int = 500
    intent_cache_ttl_seconds: float = 3600.0

    openai_api_key: str | None = None
    anthropic_api_key: str | None = None

    exchange_api_url: str = "https://api.exchangerate-api.com/v4/latest"
    exchange_api_timeout_seconds: float = 4.0

    log_level: str = "INFO"
    # O Render preenche sozinho com o commit publicado; aparece nas métricas públicas.
    render_git_commit: str | None = None
    # JSON em produção (filtrável por request_id), texto alinhado em desenvolvimento.
    json_logs: bool = False

    # Outras origens autorizadas a chamar a API pelo navegador, separadas por vírgula. Vazio
    # fecha o CORS: o front chama /api no próprio domínio, pelo proxy dele, e não precisa disto.
    cors_origins: str = ""

    # Segredo que só o proxy do front conhece. Com ele, o endereço do visitante que o proxy manda
    # é aceito como chave de limite (src/services/visitor.py). Vazio: vale o endereço da conexão.
    proxy_secret: str = ""

    # CSVs continuam sendo a fonte do seed (o desafio os define); o banco é o que roda.
    data_dir: Path = Path("src/data")
    # Os relatórios que o CI gera e versiona; a página pública lê estes arquivos.
    evals_dir: Path = Path("evals")

    database_url: str = "sqlite+aiosqlite:///./data/banco_agil.db"
    # Apaga e recria o banco a partir do seed a cada boot. É destrutivo, então precisa ser
    # pedido: a demo pede em `render.yaml`, onde o disco é efêmero de qualquer jeito.
    demo_reset_on_start: bool = False
    # Segunda trava: fora do SQLite o reset só roda com este consentimento explícito. Um
    # DATABASE_URL apontado para o Postgres errado não pode custar as tabelas dele.
    demo_reset_allow_non_sqlite: bool = False

    # Liga as personas de demonstração e o auto-cadastro público.
    demo_mode: bool = True
    demo_persona_count: int = 4
    # Cada visitante trabalha em uma cópia da persona, com prazo renovado a cada mensagem. O
    # máximo de cópias vivas limita o disco; passando dele, saem as paradas há mais tempo. É o mesmo de
    # `max_live_sessions`: menor que ele, a conta sumia de conversas que ainda estavam abertas.
    sandbox_ttl_minutes: PositiveInt = 60
    sandbox_max_live: PositiveInt = 500

    # Auto-cadastro: score inicial de quem se cadastra sem entrevista.
    signup_enabled: bool = True
    signup_initial_score: int = 500
    signup_min_age_years: int = 18
    # Fracao do teto concedida na abertura da conta; o resto vem via aumento.
    signup_initial_limit_ratio: float = 0.4

    # "Ganho dois salários" só vira valor com o mínimo vigente. Muda todo janeiro, por
    # decreto, então é configuração e não constante no extrator.
    minimum_wage: Decimal = Decimal("1621.00")

    # Consulta de CEP (BrasilAPI é pública e não exige chave).
    address_api_url: str = "https://brasilapi.com.br/api/cep/v2"
    address_api_timeout_seconds: float = 4.0
    # Provedor de verificação de CPF: "mock" (offline, determinístico) ou "serpro".
    cpf_provider: Literal["mock", "serpro"] = "mock"
    serpro_api_url: str = "https://gateway.apiserpro.serpro.gov.br/consulta-cpf-df/v1"
    serpro_api_token: str | None = None
    cpf_provider_timeout_seconds: float = 4.0

    rate_limit_enabled: bool = True
    # Por visitante. `default` vale para toda rota, somado ao limite próprio das que têm um.
    rate_limit_default: str = "300/minute"
    rate_limit_chat: str = "60/minute"
    rate_limit_auth: str = "10/minute"
    rate_limit_signup: str = "5/minute"
    rate_limit_init: str = "30/minute"
    rate_limit_demo: str = "30/minute"
    # Cada consulta de CEP nossa é uma chamada à BrasilAPI: sem limite, seríamos um relay aberto.
    rate_limit_address: str = "20/minute"
    rate_limit_guard_lab: str = "20/minute"
    # O simulador consulta a cada movimento do controle, então a folga é maior.
    rate_limit_simulate: str = "240/minute"
    # Mensagens por sessão de chat, para o que o endereço não separa.
    rate_limit_session: str = "40/minute"
    # Maior corpo aceito. A mensagem mais longa que o schema permite cabe com folga.
    max_body_bytes: PositiveInt = 64 * 1024

    max_auth_attempts: PositiveInt = 3
    # Janela de bloqueio por CPF no endpoint /triage/authenticate apos esgotar as tentativas.
    auth_lockout_minutes: PositiveInt = 15
    session_ttl_minutes: PositiveInt = 30
    # Prazo desde o login, que atividade nenhuma renova.
    session_max_minutes: PositiveInt = 120
    max_live_sessions: PositiveInt = 500
    # Uma proposta não confirmada vence: o cliente decide sobre o que acabou de ler.
    action_ttl_minutes: PositiveInt = 10
    # O trace de cada turno vai na resposta. Só vale no modo de demonstração.
    trace_public: bool = True

    # Servidor MCP para o assistente do próprio cliente (src/mcp_server.py). Desligado, o pacote
    # `mcp` nem é importado, porque ele pesa na memória do plano gratuito.
    mcp_enabled: bool = False
    # Endereço público desta API, que o cliente cola no assistente dele. No Render a segunda
    # variável vem preenchida, e a primeira só é preciso com domínio próprio.
    mcp_public_url: str = ""
    render_external_url: str = ""
    # Outros nomes aceitos no cabeçalho Host, separados por vírgula; `nome:*` aceita qualquer
    # porta. O do endereço público entra sozinho.
    mcp_allowed_hosts: str = "localhost:*,127.0.0.1:*"
    # Por token, e pedidos de aumento por cliente.
    rate_limit_agent: str = "30/minute"
    rate_limit_agent_proposals: str = "5/day"

    max_conversation_history: int = 20
    # Mensagens maiores que isso nao sao processadas (evita custo de LLM e historico inflado).
    max_message_length: int = 2000

    _jwt_secret_was_drawn: bool = PrivateAttr(default=False)

    @property
    def clients_csv_path(self) -> Path:
        return self.data_dir / "clientes.csv"

    @property
    def score_limits_csv_path(self) -> Path:
        return self.data_dir / "score_limite.csv"

    def has_llm_api_key(self) -> bool:
        return bool(self.openai_api_key or self.anthropic_api_key)

    def has_model(self) -> bool:
        """Ligado e com chave: o assistente vai tentar chamar um modelo."""
        return self.llm_enabled and self.has_llm_api_key()

    @field_validator("database_url")
    @classmethod
    def _require_an_async_address(cls, url: str) -> str:
        """Quem hospeda Postgres entrega `postgres://...?sslmode=require`, e assim ele não abre aqui.

        O boot já parava, mas em um erro do driver que não citava a variável. A mensagem não repete
        o endereço, porque a senha do banco vai dentro dele.
        """
        if not url.startswith(("postgresql+asyncpg://", "sqlite+aiosqlite://")):
            raise ValueError(
                "DATABASE_URL precisa comecar com postgresql+asyncpg:// (ou sqlite+aiosqlite://)."
                " Troque so o comeco do endereco que o provedor deu"
            )
        options = url.partition("?")[2]
        if "sslmode=" in options or "channel_binding=" in options:
            raise ValueError(
                "DATABASE_URL traz sslmode ou channel_binding, que o asyncpg nao le."
                " Tire os dois e, se o banco exige TLS, termine com ?ssl=require"
            )
        return url

    @model_validator(mode="after")
    def _keep_a_copy_for_every_session(self) -> Self:
        """Com menos cópias do que conversas, a conta some no meio da conversa de alguém.

        Subia assim, sem aviso, e só aparecia com a demonstração cheia.
        """
        if self.demo_mode and self.sandbox_max_live < self.max_live_sessions:
            raise ValueError(
                f"SANDBOX_MAX_LIVE ({self.sandbox_max_live}) nao pode ser menor que"
                f" MAX_LIVE_SESSIONS ({self.max_live_sessions}). Use o mesmo valor nos dois, ou"
                " apague as duas variaveis para voltar ao padrao"
            )
        return self

    @model_validator(mode="after")
    def _require_real_secrets(self) -> Self:
        """Segredo que se adivinha não assina token de cliente.

        Na demonstração sorteia um por boot: os dados são fictícios, e um reinício já derruba as
        sessões de qualquer jeito. Fora dela o processo não sobe, porque um aviso no log de um
        serviço que funciona ninguém lê.
        """
        how = (
            f"menor que {MIN_SECRET_BYTES} bytes, repetitivo ou escrito a mao. Gere um com:"
            ' python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )
        if self.proxy_secret and is_guessable(self.proxy_secret):
            raise ValueError(f"PROXY_SECRET {how}")
        if not is_guessable(self.jwt_secret_key):
            return self
        if not self.demo_mode:
            raise ValueError(f"JWT_SECRET_KEY ausente, {how}")
        self.jwt_secret_key = secrets.token_urlsafe(48)
        self._jwt_secret_was_drawn = True
        return self

    @property
    def jwt_secret_was_drawn(self) -> bool:
        """Verdadeiro quando o segredo deste processo foi sorteado, e os tokens morrem com ele."""
        return self._jwt_secret_was_drawn

    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def mcp_url(self) -> str:
        base = self.mcp_public_url or self.render_external_url or "http://localhost:8000"
        return f"{base.rstrip('/')}/mcp"

    def cpf_provider_enabled(self) -> bool:
        """O provedor real só entra em cena com token; sem ele, cai no mock."""
        if self.cpf_provider == "serpro":
            return bool(self.serpro_api_token)
        return True


@lru_cache
def get_settings() -> Settings:
    return Settings()
