"""O que o banco guarda de um cliente: a cópia que ele leva e o fim da conta.

A conversa não está aqui: ela vive na sessão, e o cliente já a tem na tela.
"""

from src.db.agent_repository import AgentAccessRepository
from src.db.repositories import ClientRepository, DecisionRepository
from src.models.domain import AccountData
from src.services.closed_accounts import closed_accounts
from src.services.support_service import SupportService
from src.utils.exceptions import AccountNotDeletable, ClientNotFoundError


class AccountService:
    def __init__(
        self,
        client_repository: ClientRepository | None = None,
        decision_repository: DecisionRepository | None = None,
    ) -> None:
        self._clients = client_repository or ClientRepository()
        self._decisions = decision_repository or DecisionRepository()
        self._agent_accesses = AgentAccessRepository()
        self._cases = SupportService()

    async def export(self, cpf: str) -> AccountData:
        """Tudo, sem corte por quantidade: uma cópia que omite o começo não é uma cópia."""
        client = await self._clients.get_by_cpf(cpf)
        if client is None:
            raise ClientNotFoundError()
        return AccountData(
            client=client,
            interviews=await self._clients.list_score_events(cpf, limit=None),
            decisions=await self._decisions.list_by_cpf(cpf, limit=None),
            agent_accesses=await self._agent_accesses.history(cpf),
            support_cases=await self._cases.list_cases(cpf),
        )

    async def delete(self, cpf: str) -> None:
        """Apaga a conta do visitante. As entrevistas e as decisões saem junto, por cascata.

        Uma conta que já não existe conta como apagada: era o que o cliente queria.
        """
        # Antes de apagar: no instante seguinte o CPF já estaria livre para outra pessoa.
        closed_accounts.add(cpf)
        if not await self._clients.delete_visitor(cpf) and await self._clients.exists(cpf):
            raise AccountNotDeletable()
