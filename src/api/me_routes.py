"""Os dados do visitante: levar uma cópia e apagar tudo."""

from fastapi import APIRouter, Depends, status

from src.api.conversation_routes import CurrentCustomer, CurrentSession
from src.api.dependencies import never_cache
from src.api.services import account_service, engine
from src.models.account_schemas import AccountDataView

router = APIRouter(prefix="/me", dependencies=[Depends(never_cache)])


@router.get("/data", response_model=AccountDataView)
async def export_my_data(cpf: CurrentCustomer) -> AccountDataView:
    return AccountDataView.of(await account_service.export(cpf))


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_account(cpf: CurrentCustomer, session: CurrentSession) -> None:
    """Apaga a conta, as entrevistas e as decisões, e encerra a conversa."""
    answers = session.answers
    await account_service.delete(cpf)
    await engine.end(session)
    # As respostas ficam guardadas para um reenvio, e o id de antes do login ainda abre a do login,
    # com o nome do cliente e o token.
    answers.clear()
