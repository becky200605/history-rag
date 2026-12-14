"""Shared evidence and arithmetic models."""
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException
from pydantic import BaseModel, Field


class Source(BaseModel):
    document_id: str
    page: int = Field(ge=1)
    bbox: list[float] | None = Field(default=None, min_length=4, max_length=4)
    quote: str | None = None


class LegacyRequest(BaseModel):
    payload: dict


class Term(BaseModel):
    name: str
    value: str
    source: Source


class ReconcileRequest(BaseModel):
    terms: list[Term] = Field(min_length=1)
    reported_total: Term
    unit: str
    included_terms_confirmed: bool = False
    rounding_rule: str | None = None


def amount(value: str) -> Decimal:
    try:
        number = Decimal(value.replace(",", "").strip())
        if not number.is_finite():
            raise InvalidOperation
        return number
    except (InvalidOperation, AttributeError) as exc:
        raise HTTPException(422, f"无法解析的金额：{value}") from exc
