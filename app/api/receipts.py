from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import require_session
from app.core.exceptions import ErrorDetail, ValidationError
from app.core.security import RateLimitedError, SlidingWindowLimiter
from app.services.auth import Session
from app.services.receipts import (
    MAX_PAYLOAD_BYTES,
    issue_receipt,
    public_keys,
    verify_receipt,
)


router = APIRouter(prefix="/receipts", tags=["receipts"])

MAX_BATCH = 50
_member_limiter = SlidingWindowLimiter(limit=500, window_seconds=3600)


class ReceiptBatch(BaseModel):
    payloads: list[str] = Field(min_length=1, max_length=MAX_BATCH)


class ReceiptCheck(BaseModel):
    payload: str = Field(max_length=MAX_PAYLOAD_BYTES)
    receipt: str = Field(max_length=1024)
    signature: str = Field(max_length=256)


@router.get("/keys")
def read_keys():
    return {"keys": public_keys()}


@router.post("")
def create_receipts(body: ReceiptBatch, session: Session = Depends(require_session)):
    results = []

    for payload in body.payloads:
        if not _member_limiter.hit(session.member_id):
            raise RateLimitedError(message="Too many receipts requested. Try again later.")

        try:
            results.append({"ok": True, **issue_receipt(payload, session.member_id)})
        except ValidationError as error:
            results.append(
                {
                    "ok": False,
                    "message": error.message,
                    "details": [_detail(detail) for detail in error.details],
                }
            )

    return {"results": results}


@router.post("/verify")
def check_receipt(body: ReceiptCheck):
    valid, reason = verify_receipt(body.payload, body.receipt, body.signature)

    return {"valid": valid, "reason": reason}


def _detail(detail: ErrorDetail) -> dict:
    return {"field": detail.field, "message": detail.message}
