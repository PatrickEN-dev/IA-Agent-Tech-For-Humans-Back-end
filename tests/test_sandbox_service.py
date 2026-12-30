"""Cópias privadas das personas: um visitante não muda o que o próximo vê."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from src.config import Settings, get_settings
from src.db.models import ClientModel, LimitRequestModel, ScoreEventModel
from src.db.repositories import ClientRepository, SandboxRepository
from src.db.seed import seed_database
from src.db.session import session_scope
from src.services.decision_service import DecisionService
from src.services.sandbox_service import SandboxService, sandbox_key
from src.utils.cpf import is_valid_cpf
from src.utils.exceptions import PersonaNotFound, SandboxNotFound
from tests.conftest import SECOND_TEST_CPF, TEST_CPF
from tests.credit_helpers import answers, make_client, travel_to

sandboxes = SandboxService()
decisions = DecisionService()
clients = ClientRepository()
stored = SandboxRepository()

NOW = datetime(2026, 12, 30, 15, tzinfo=UTC)


async def rows(model) -> int:
    async with session_scope() as session:
        return int(await session.scalar(select(func.count()).select_from(model)) or 0)


async def test_visitors_do_not_affect_each_other_or_the_persona() -> None:
    """O segundo visitante era recebido com o limite que o primeiro tinha aprovado."""
    persona = await clients.get_by_cpf(TEST_CPF)
    one = await sandboxes.create(TEST_CPF, "sessao-1")
    other = await sandboxes.create(TEST_CPF, "sessao-2")
    assert len({TEST_CPF, one.cpf, other.cpf}) == 3
    assert is_valid_cpf(one.cpf) and is_valid_cpf(other.cpf)

    await decisions.apply_increase(one.cpf, Decimal(15000))
    await decisions.apply_interview(one.cpf, answers())

    untouched = await clients.get_by_cpf(other.cpf)
    assert (untouched.score, untouched.limite_atual) == (persona.score, persona.limite_atual)
    assert await clients.get_by_cpf(TEST_CPF) == persona


async def test_copy_is_not_a_persona() -> None:
    copy = await sandboxes.create(TEST_CPF, "sessao")
    assert (copy.origem, copy.is_demo_persona, copy.persona_cpf) == ("sandbox", False, TEST_CPF)
    assert (copy.nome, copy.data_nascimento) == ("Maria Silva", "1990-05-15")
    assert copy.cpf not in [persona.cpf for persona in await clients.list_demo_personas()]


async def test_reset_brings_the_persona_back_and_clears_the_cooldown() -> None:
    copy = await sandboxes.create(TEST_CPF, "sessao")
    await decisions.apply_increase(copy.cpf, Decimal(15000))
    await decisions.apply_interview(copy.cpf, answers())

    fresh = await sandboxes.reset("sessao")
    assert (fresh.score, fresh.limite_atual, fresh.version) == (750, 5000, 0)
    assert await clients.get_by_cpf(copy.cpf) is None
    # O histórico antigo foi junto, por cascata, e a entrevista volta a contar.
    assert (await rows(LimitRequestModel), await rows(ScoreEventModel)) == (0, 0)
    assert (await decisions.apply_interview(fresh.cpf, answers())).scored


async def test_switching_persona_replaces_the_copy() -> None:
    maria = await sandboxes.create(TEST_CPF, "sessao")
    joao = await sandboxes.create(SECOND_TEST_CPF, "sessao")
    assert joao.nome == "João Santos"
    assert await clients.get_by_cpf(maria.cpf) is None
    assert await stored.count() == 1


async def test_double_click_leaves_one_copy() -> None:
    results = await asyncio.gather(*(sandboxes.create(TEST_CPF, "sessao") for _ in range(5)))
    assert await stored.count() == 1
    survivor = await stored.get(sandbox_key("sessao"))
    assert survivor.cpf in {result.cpf for result in results}


async def test_delete_by_session_removes_everything() -> None:
    copy = await sandboxes.create(TEST_CPF, "sessao")
    await decisions.apply_increase(copy.cpf, Decimal(9000))
    assert await sandboxes.delete_by_session("sessao")
    assert not await sandboxes.delete_by_session("sessao")
    assert await clients.get_by_cpf(copy.cpf) is None
    assert await rows(LimitRequestModel) == 0


async def test_expired_copies_are_purged_and_active_ones_survive(monkeypatch) -> None:
    travel_to(monkeypatch, NOW)
    idle = await sandboxes.create(TEST_CPF, "parada")
    active = await sandboxes.create(TEST_CPF, "ativa")

    travel_to(monkeypatch, NOW + timedelta(minutes=50))
    assert await sandboxes.touch("ativa")
    assert not await sandboxes.touch("inexistente")

    travel_to(monkeypatch, NOW + timedelta(minutes=61))
    assert await sandboxes.purge_expired() == 1
    assert await clients.get_by_cpf(idle.cpf) is None
    assert await clients.get_by_cpf(active.cpf) is not None


async def test_live_copies_are_capped(monkeypatch) -> None:
    capped = SandboxService()
    monkeypatch.setattr(capped._settings, "sandbox_max_live", 3)
    copies = []
    for minute in range(5):
        travel_to(monkeypatch, NOW + timedelta(minutes=minute))
        copies.append(await capped.create(TEST_CPF, f"sessao-{minute}"))
    assert await stored.count() == 3
    alive = [await clients.get_by_cpf(copy.cpf) is not None for copy in copies]
    # Saem as que estão há mais tempo sem uso.
    assert alive == [False, False, True, True, True]


def test_live_copies_and_live_sessions_have_the_same_ceiling() -> None:
    """Com menos cópias que sessões, a conta sumia de uma conversa que ainda estava aberta."""
    settings = Settings(_env_file=None)
    assert settings.sandbox_max_live >= settings.max_live_sessions


async def test_purge_never_touches_personas_or_accounts() -> None:
    account = await make_client()
    monkey_free = SandboxService()
    await monkey_free.create(TEST_CPF, "sessao")
    await stored.purge(keep_newest=0)
    assert await stored.count() == 0
    assert await clients.get_by_cpf(account.cpf) is not None
    assert await clients.get_by_cpf(TEST_CPF) is not None


async def test_session_id_is_stored_only_as_a_hash() -> None:
    await sandboxes.create(TEST_CPF, "credencial-secreta")
    async with session_scope() as session:
        keys = (await session.scalars(select(ClientModel.sandbox_key))).all()
    assert "credencial-secreta" not in keys
    assert sandbox_key("credencial-secreta") in keys


async def test_only_personas_can_be_cloned() -> None:
    """Clonar uma conta de visitante daria a um estranho os dados dela."""
    account = await make_client()
    for cpf in (account.cpf, "52998224725"):
        with pytest.raises(PersonaNotFound):
            await sandboxes.create(cpf, "sessao")
    with pytest.raises(SandboxNotFound):
        await sandboxes.reset("sem-copia")


async def test_private_copy_only_for_personas(monkeypatch) -> None:
    account = await make_client()
    assert await sandboxes.private_copy(account, "s1") is account
    persona = await clients.get_by_cpf(TEST_CPF)
    assert (await sandboxes.private_copy(persona, "s2")).persona_cpf == TEST_CPF
    # Fora da demonstração não há molde: numa cópia, o que o cliente mudasse sumiria.
    monkeypatch.setattr(sandboxes._settings, "demo_mode", False)
    assert await sandboxes.private_copy(persona, "s3") is persona


async def test_every_seed_customer_is_a_template(monkeypatch) -> None:
    """A lista inteira do seed é pública, e não só as quatro personas da tela."""
    monkeypatch.setattr(get_settings(), "demo_persona_count", 1)
    await seed_database(reset=True)
    maria = await clients.get_by_cpf(TEST_CPF)
    assert not maria.is_demo_persona
    ana, bia = [await sandboxes.private_copy(maria, visitor) for visitor in ("ana", "bia")]
    assert len({maria.cpf, ana.cpf, bia.cpf}) == 3
    await decisions.apply_decrease(ana.cpf, Decimal(100))
    assert (await clients.get_by_cpf(bia.cpf)).limite_atual == maria.limite_atual
    assert await clients.get_by_cpf(maria.cpf) == maria
    # Recomeçar também vale para ela.
    assert (await sandboxes.reset("ana")).limite_atual == maria.limite_atual


async def test_visitor_account_can_be_deleted_but_seed_cannot() -> None:
    account = await make_client()
    await decisions.apply_increase(account.cpf, Decimal(9000))
    assert await clients.delete_visitor(account.cpf)
    assert await rows(LimitRequestModel) == 0
    assert not await clients.delete_visitor(TEST_CPF)
