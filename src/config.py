from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_JWT_SECRET = "dev-secret-key-change-in-production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        # Um `.env` antigo com uma variável já removida não pode impedir o boot.
        extra="ignore",
    )

    jwt_secret_key: str = DEFAULT_JWT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_expiration_minutes: int = 15

    use_langchain: bool = False
    # Provedor preferido. O outro entra como reserva quando a chave dele também existe.
    llm_provider: Literal["openai", "anthropic"] = "openai"
    llm_model: str = "gpt-6-luna"
    anthropic_model: str = "claude-haiku-5-5"

    # Tempo por chamada, e o teto somado de todas as chamadas de um mesmo turno. O teto é
    # menor que a soma para que um provedor pendurado não custe duas esperas inteiras.
    llm_intent_timeout_seconds: float = 2.0
    llm_humanize_timeout_seconds: float = 2.0
    llm_turn_deadline_seconds: float = 3.0
    # Corte aplicado dentro do gateway, para nenhum chamador conseguir esquecer dele.
    llm_max_input_chars: int = 2000
    # Teto diário de tokens (UTC). Gasto o teto, o assistente segue só com regras.
    llm_daily_token_budget: int = 300_000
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

    # Origens permitidas pelo CORS. "*" só faz sentido enquanto a API é pública e sem
    # cookie; em produção com credenciais isso vira a lista de domínios do front.
    cors_origins: str = "*"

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
    # máximo de cópias vivas limita o disco; passando dele, saem as paradas há mais tempo.
    sandbox_ttl_minutes: int = 60
    sandbox_max_live: int = 200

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
    rate_limit_chat: str = "60/minute"
    rate_limit_auth: str = "10/minute"
    rate_limit_signup: str = "5/minute"
    rate_limit_guard_lab: str = "20/minute"
    # O simulador consulta a cada movimento do controle, então a folga é maior.
    rate_limit_simulate: str = "240/minute"

    max_auth_attempts: int = 3
    # Janela de bloqueio por CPF no endpoint /triage/authenticate apos esgotar as tentativas.
    auth_lockout_minutes: int = 15
    session_ttl_minutes: int = 30
    # Prazo desde o login, que atividade nenhuma renova.
    session_max_minutes: int = 120
    max_live_sessions: int = 500
    # Uma proposta não confirmada vence: o cliente decide sobre o que acabou de ler.
    action_ttl_minutes: int = 10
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

    @property
    def clients_csv_path(self) -> Path:
        return self.data_dir / "clientes.csv"

    @property
    def score_limits_csv_path(self) -> Path:
        return self.data_dir / "score_limite.csv"

    def has_llm_api_key(self) -> bool:
        return bool(self.openai_api_key or self.anthropic_api_key)

    def llm_enabled(self) -> bool:
        return self.use_langchain and self.has_llm_api_key()

    def uses_default_jwt_secret(self) -> bool:
        return self.jwt_secret_key == DEFAULT_JWT_SECRET

    def cors_origin_list(self) -> list[str]:
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        return origins or ["*"]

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
