"""A conta do cliente: entrar com CPF e data, e abrir uma."""

from fastapi import APIRouter, Depends, HTTPException, Request, status

from src.api.dependencies import refuse_ssn, require_signup_enabled
from src.api.services import address_service, signup_service, triage_agent
from src.country.document import format_document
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
from src.services.visitor import visitor_key
from src.utils.exceptions import CepNotFound

router = APIRouter()


def _refusal(error: SignupError, status_code: int) -> HTTPException:
    return HTTPException(status_code, detail={"code": error.code, "message": error.message})


@router.post("/triage/authenticate", response_model=AuthResponse)
@limit("auth")
async def authenticate(request: Request, payload: AuthRequest) -> AuthResponse:
    # Antes de conferir a credencial: um número destes não gasta uma tentativa.
    refuse_ssn(payload.cpf, payload.user_message)
    return await triage_agent.authenticate(payload, visitor=visitor_key(request))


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
        raise _refusal(exc, status.HTTP_409_CONFLICT) from exc
    return SuggestedCpfResponse(
        cpf=cpf,
        cpf_formatado=format_document(cpf),
        aviso=t("signup.suggested_cpf_notice"),
    )


@router.get("/address/{cep}", response_model=AddressResponse)
@limit("address")
async def lookup_address(request: Request, cep: str) -> AddressResponse:
    """Consulta de CEP via BrasilAPI, usada pelo cadastro para preencher cidade e UF."""
    address = await address_service.lookup(cep)
    if address is None:
        raise CepNotFound()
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
    refuse_ssn(payload.nome, payload.cpf, payload.email)
    try:
        result = await signup_service.register(
            nome=payload.nome,
            cpf=payload.cpf,
            data_nascimento=payload.data_nascimento,
            email=str(payload.email) if payload.email else None,
            cep=payload.cep,
        )
    except SignupError as exc:
        taken = exc.code == "cpf_taken"
        raise _refusal(exc, status.HTTP_409_CONFLICT if taken else 422) from exc

    client = result.client
    return SignupResponse(
        cpf=client.cpf,
        cpf_formatado=format_document(client.cpf),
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
        message=t("signup.created_api", name=client.first_name, cpf=format_document(client.cpf)),
    )
