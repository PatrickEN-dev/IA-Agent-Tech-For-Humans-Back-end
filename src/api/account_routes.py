"""A conta do cliente: entrar com CPF e data, e abrir uma."""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from slowapi.util import get_remote_address

from src.api.dependencies import require_signup_enabled
from src.api.services import address_service, signup_service, triage_agent
from src.i18n import t
from src.models.schemas import (
    AddressResponse,
    AuthRequest,
    AuthResponse,
    SignupRequest,
    SignupResponse,
    SuggestedCpfResponse,
)
from src.services.rate_limit import limit
from src.services.signup_service import SignupError
from src.utils.cpf import format_cpf

router = APIRouter()


@router.post("/triage/authenticate", response_model=AuthResponse)
@limit("auth")
async def authenticate(request: Request, payload: AuthRequest) -> AuthResponse:
    return await triage_agent.authenticate(payload, visitor=get_remote_address(request))


@router.get(
    "/signup/suggested-cpf",
    response_model=SuggestedCpfResponse,
    dependencies=[Depends(require_signup_enabled)],
)
@limit("signup")
async def suggested_cpf(request: Request) -> SuggestedCpfResponse:
    try:
        cpf = await signup_service.suggest_cpf()
    except SignupError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.message) from exc
    return SuggestedCpfResponse(
        cpf=cpf,
        cpf_formatado=format_cpf(cpf),
        aviso=t("signup.suggested_cpf_notice"),
    )


@router.get("/address/{cep}", response_model=AddressResponse)
async def lookup_address(cep: str) -> AddressResponse:
    """Consulta de CEP via BrasilAPI, usada pelo cadastro para preencher cidade e UF."""
    address = await address_service.lookup(cep)
    if address is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=t("api.cep_not_found")
        )
    return AddressResponse(
        cep=address.cep,
        logradouro=address.logradouro,
        bairro=address.bairro,
        cidade=address.cidade,
        uf=address.uf,
    )


@router.post(
    "/signup",
    response_model=SignupResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_signup_enabled)],
)
@limit("signup")
async def signup(request: Request, payload: SignupRequest) -> SignupResponse:
    try:
        result = await signup_service.register(
            nome=payload.nome,
            cpf=payload.cpf,
            data_nascimento=payload.data_nascimento,
            email=str(payload.email) if payload.email else None,
            cep=payload.cep,
        )
    except SignupError as exc:
        code = (
            status.HTTP_409_CONFLICT
            if exc.code == "cpf_taken"
            else 422
        )
        raise HTTPException(
            status_code=code, detail={"message": exc.message, "code": exc.code}
        ) from exc

    client = result.client
    return SignupResponse(
        cpf=client.cpf,
        cpf_formatado=format_cpf(client.cpf),
        nome=client.nome,
        data_nascimento=client.data_nascimento,
        score=client.score,
        current_limit=client.limite_atual,
        max_limit_for_score=result.max_limit_for_score,
        cidade=client.cidade,
        uf=client.uf,
        endereco=result.address_label,
        cpf_provider=result.cpf_provider,
        cpf_verified_externally=result.cpf_verified_externally,
        message=t("signup.created_api", name=client.first_name, cpf=format_cpf(client.cpf)),
    )
