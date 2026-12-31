"""Popula o banco a partir dos CSVs do desafio.

Os CSVs deixam de ser o banco de dados e passam a ser o *fixture* de dados iniciais —
é a mesma relação que um `seeds/` tem com um Postgres de produção.

`limite_atual` do CSV é ignorado de propósito quando for incoerente com a tabela de
score: a base original trazia Maria com score 315 e limite R$ 15.000, o que a própria
regra de negócio recusaria. O seed grava o menor entre o valor do CSV e o teto da faixa.

Tudo é lido e conferido antes de tocar no banco, e esquema e dados mudam em uma transação só.
Um CSV ausente ou inválido impede o boot com o banco antigo intacto; antes, ele deixava o banco
sem nenhum cliente e o `/health` respondendo que estava tudo bem.

Os americanos ficam em `clientes_us.csv`, com a entrevista que cada um já fez: uma recusa americana diz
os motivos, e eles saem dela. É o único arquivo que pode faltar, porque uma pasta de dados de antes dele
tem de continuar subindo. A coluna se chama `cpf` nos dois, como no banco: é a chave da conta.
"""

import csv
import logging
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings, get_settings
from src.country import BRAZIL, UNITED_STATES, Country
from src.country.document import EXAMPLE_CUSTOMER_ID, document_key, is_valid_document
from src.db.models import ClientModel, ScoreEventModel, ScoreLimitModel
from src.db.repositories import score_event_row
from src.db.schema import recreate, upgrade
from src.db.session import get_engine
from src.models.domain import ScoreEvent
from src.models.money import as_money
from src.policy.credit_policy import FinancialProfile, ScoreBand
from src.utils import clock
from src.utils.cpf import is_valid_cpf

logger = logging.getLogger(__name__)

US_CLIENTS_CSV = "clientes_us.csv"
# Mais que os 30 dias de intervalo da política: a entrevista de um visitante já conta.
_INTERVIEW_AGE = timedelta(days=45)


class SeedError(RuntimeError):
    """Os dados iniciais não servem para subir o banco."""


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise SeedError(f"CSV de seed ausente: {path}. Confira DATA_DIR: o padrao e src/data")
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise SeedError(f"CSV de seed vazio: {path}")
    return rows


def _read_bands(path: Path) -> tuple[ScoreBand, ...]:
    """Lê a tabela de teto e exige que ela seja a da política em vigor.

    A política tem versão e cada decisão grava qual usou. Se o CSV pudesse divergir, duas
    decisões com a mesma versão teriam seguido regras diferentes.
    """
    bands = tuple(
        ScoreBand(int(row["score_min"]), int(row["score_max"]), as_money(row["limite"]))
        for row in _read_csv(path)
    )
    if bands != BRAZIL.policy.bands:
        raise SeedError(
            f"{path.name} diverge da politica {BRAZIL.policy.version}: "
            "mudar a tabela de teto exige uma versao nova em src/policy/credit_policy.py"
        )
    return bands


def _read_clients(path: Path) -> list[dict[str, str]]:
    rows = _read_csv(path)
    invalid = [row["nome"] for row in rows if not is_valid_cpf(row["cpf"])]
    if invalid:
        # `scripts/fix_client_cpfs.py` existe justamente para isso não acontecer.
        raise SeedError(f"CPF invalido no seed para: {', '.join(invalid)}")
    return rows


def _read_us_clients(path: Path) -> list[dict[str, str]]:
    """Os americanos. O score de cada um tem de ser o que a política dá com as respostas da linha.

    Sem isto, a tela mostraria motivos que não explicam o score que aparece ao lado deles.
    """
    if not path.exists():
        logger.info("Sem %s: a demonstracao sobe so com clientes brasileiros", path.name)
        return []
    rows = _read_csv(path)
    invalid = [row["nome"] for row in rows if not _is_us_document(row["cpf"])]
    if invalid:
        raise SeedError(f"Customer ID invalido no seed para: {', '.join(invalid)}")
    unexplained = [row["nome"] for row in rows if not _score_is_explained(row)]
    if unexplained:
        raise SeedError(
            f"{path.name}: o score nao e o que a politica {UNITED_STATES.policy.version} da com as "
            f"respostas de {', '.join(unexplained)}"
        )
    return rows


def _is_us_document(document: str) -> bool:
    """Um ID certo e que não é o exemplo das perguntas, que muita gente vai digitar."""
    return (
        document.startswith("AG") and is_valid_document(document) and document != EXAMPLE_CUSTOMER_ID
    )


def _score_is_explained(row: dict[str, str]) -> bool:
    profile, policy = _declared(row), UNITED_STATES.policy
    return profile.tipo_emprego in policy.employment_points and int(row["score"]) == (
        policy.score_after(int(row["base_score"]), profile)
    )


def _declared(row: dict[str, str]) -> FinancialProfile:
    return FinancialProfile(
        renda_mensal=as_money(row["renda_mensal"]),
        tipo_emprego=row["tipo_emprego"],
        despesas=as_money(row["despesas"]),
        num_dependentes=None,
        tem_dividas=row["tem_dividas"] == "true",
    )


def _pick_persona_cpfs(clients: list[dict[str, str]], targets: tuple[int, ...]) -> set[str]:
    """Escolhe as personas por faixa de score, e não por nome: cada uma mostra um desfecho."""
    chosen: set[str] = set()
    for target in targets:
        candidates = [c for c in clients if c["cpf"] not in chosen]
        if not candidates:
            break
        best = min(candidates, key=lambda c: abs(int(c["score"]) - target))
        chosen.add(best["cpf"])
    return chosen


def _seed_client(row: dict[str, str], country: Country, *, is_persona: bool) -> ClientModel:
    score = int(row["score"])
    ceiling = country.policy.ceiling_for(score)
    csv_limit = as_money(row.get("limite_atual") or 0)
    return ClientModel(
        cpf=document_key(row["cpf"]),
        country=country.code,
        nome=row["nome"],
        data_nascimento=row["data_nascimento"],
        score=score,
        base_score=int(row.get("base_score") or score),
        limite_atual=min(csv_limit, ceiling) if csv_limit else ceiling,
        origem="seed",
        is_demo_persona=is_persona,
    )


def _seed_interview(row: dict[str, str]) -> ScoreEventModel:
    """A entrevista que levou o cliente do score de base ao de hoje."""
    profile, policy = _declared(row), UNITED_STATES.policy
    return score_event_row(
        ScoreEvent(
            cpf_cliente=document_key(row["cpf"]),
            score_anterior=int(row["base_score"]),
            score_novo=int(row["score"]),
            origem="seed",
            criado_em=clock.now_utc() - _INTERVIEW_AGE,
            profile=profile,
            interview_score=policy.interview_points(profile).total,
            scored=True,
            flags=policy.declaration_flags(profile),
        )
    )


def _refuse_unsafe_reset(settings: Settings, dialect: str) -> None:
    if dialect != "sqlite" and not settings.demo_reset_allow_non_sqlite:
        raise SeedError(
            f"Reset recusado: apagaria todas as tabelas de um banco {dialect}. Se e mesmo o que "
            "voce quer, defina DEMO_RESET_ALLOW_NON_SQLITE=true."
        )


async def seed_database(*, reset: bool = False) -> dict[str, int]:
    """Prepara o esquema e carrega os CSVs. Com `reset`, derruba as tabelas antes.

    Sem `reset`, aplica as migrações pendentes e é idempotente: clientes já existentes não são
    sobrescritos, e contas criadas por visitantes sobrevivem a um restart.
    """
    settings = get_settings()
    engine = get_engine()
    if reset:
        _refuse_unsafe_reset(settings, engine.dialect.name)

    bands = _read_bands(settings.score_limits_csv_path)
    client_rows = _read_clients(settings.clients_csv_path)
    us_rows = _read_us_clients(settings.data_dir / US_CLIENTS_CSV)

    inserted_limits = 0
    inserted_clients = 0

    async with engine.begin() as connection:
        if engine.dialect.name == "sqlite":
            # O driver só abre transação no primeiro INSERT, e até lá cada DROP valeria sozinho.
            await connection.exec_driver_sql("BEGIN")
        await connection.run_sync(recreate if reset else upgrade)

        async with AsyncSession(bind=connection, expire_on_commit=False) as session:
            existing = set(
                (await session.execute(select(ScoreLimitModel.score_min))).scalars()
            )
            for band in bands:
                if band.score_min in existing:
                    continue
                session.add(
                    ScoreLimitModel(
                        score_min=band.score_min, score_max=band.score_max, limite=band.limit
                    )
                )
                inserted_limits += 1

            known = set((await session.execute(select(ClientModel.cpf))).scalars())
            for country, rows in ((BRAZIL, client_rows), (UNITED_STATES, us_rows)):
                targets = country.score_targets[: settings.demo_persona_count]
                personas = _pick_persona_cpfs(rows, targets)
                for row in rows:
                    if document_key(row["cpf"]) in known:
                        continue
                    session.add(_seed_client(row, country, is_persona=row["cpf"] in personas))
                    inserted_clients += 1
            await session.flush()
            # Depois dos clientes: a entrevista aponta para a linha do dono.
            session.add_all(
                _seed_interview(row) for row in us_rows if document_key(row["cpf"]) not in known
            )
            await session.flush()

    logger.info(
        "Seed concluido: %s cliente(s), %s faixa(s) de score",
        inserted_clients,
        inserted_limits,
    )
    return {"clients": inserted_clients, "score_limits": inserted_limits}
