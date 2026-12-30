"""Cotação de moedas."""

from fastapi import APIRouter, Query

from src.api.dependencies import TokenCpf
from src.api.services import exchange_agent
from src.models.schemas import ExchangeRateResponse

router = APIRouter()


@router.get("/exchange", response_model=ExchangeRateResponse)
async def get_exchange_rate(
    _cpf: TokenCpf,
    from_currency: str = Query(..., alias="from", min_length=3, max_length=3),
    to_currency: str = Query(..., alias="to", min_length=3, max_length=3),
) -> ExchangeRateResponse:
    return await exchange_agent.get_rate(from_currency.upper(), to_currency.upper())
