"""Popula o banco a partir dos CSVs do desafio.

Os CSVs deixam de ser o banco de dados e passam a ser o *fixture* de dados iniciais —
é a mesma relação que um `seeds/` tem com um Postgres de produção.

`limite_atual` do CSV é ignorado de propósito quando for incoerente com a tabela de
score: a base original trazia Maria com score 315 e limite R$ 15.000, o que a própria
regra de negócio recusaria. O seed grava o menor entre o valor do CSV e o teto da faixa.

Tudo é lido e conferido antes de tocar no banco, e esquema e dados mudam em uma transação só.
Um CSV ausente ou inválido impede o boot com o banco antigo intacto; antes, ele deixava o banco
sem nenhum cliente e o `/health` respondendo que estava tudo bem.
"""

import csv
import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings, get_settings
from src.db.models import ClientModel, ScoreLimitModel
from src.db.schema import recreate, upgrade
from src.db.session import get_engine
from src.models.money import as_money
from src.policy.credit_policy import CREDIT_POLICY, ScoreBand
from src.utils.cpf import is_valid_cpf, strip_cpf

logger = logging.getLogger(__name__)

# Personas escolhidas por faixa de score, não por nome: cobrem os quatro desfechos
# que a demo precisa mostrar (negado, limítrofe, aprovado, premium).
PERSONA_SCORE_TARGETS = [315, 550, 720, 920]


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
    if bands != CREDIT_POLICY.bands:
        raise SeedError(
            f"{path.name} diverge da politica {CREDIT_POLICY.version}: "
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


def _pick_persona_cpfs(clients: list[dict[str, str]], count: int) -> set[str]:
    """Escolhe as personas cujo score é o mais próximo de cada faixa alvo."""
    chosen: set[str] = set()
    for target in PERSONA_SCORE_TARGETS[:count]:
        candidates = [c for c in clients if c["cpf"] not in chosen]
        if not candidates:
            break
        best = min(candidates, key=lambda c: abs(int(c["score"]) - target))
        chosen.add(best["cpf"])
    return chosen


def _seed_client(row: dict[str, str], *, is_persona: bool) -> ClientModel:
    score = int(row["score"])
    ceiling = CREDIT_POLICY.ceiling_for(score)
    csv_limit = as_money(row.get("limite_atual") or 0)
    return ClientModel(
        cpf=strip_cpf(row["cpf"]),
        nome=row["nome"],
        data_nascimento=row["data_nascimento"],
        score=score,
        base_score=score,
        limite_atual=min(csv_limit, ceiling) if csv_limit else ceiling,
        origem="seed",
        is_demo_persona=is_persona,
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
    persona_cpfs = _pick_persona_cpfs(client_rows, settings.demo_persona_count)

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
            for row in client_rows:
                if strip_cpf(row["cpf"]) in known:
                    continue
                session.add(_seed_client(row, is_persona=row["cpf"] in persona_cpfs))
                inserted_clients += 1
            await session.flush()

    logger.info(
        "Seed concluido: %s cliente(s), %s faixa(s) de score",
        inserted_clients,
        inserted_limits,
    )
    return {"clients": inserted_clients, "score_limits": inserted_limits}
