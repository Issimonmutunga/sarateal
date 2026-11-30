from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.api.deps import client_ip, require_session
from app.services.auth import Session, request_otp, verify_otp


router = APIRouter(prefix="/auth", tags=["auth"])


class OtpRequest(BaseModel):
    phone: str = Field(min_length=6, max_length=32)


class OtpVerify(BaseModel):
    challenge: str = Field(min_length=10, max_length=2048)
    code: str = Field(min_length=4, max_length=12)


def _session_body(session: Session) -> dict:
    return {
        "token": session.token,
        "member_id": session.member_id,
        "expires_at": session.expires_at,
    }


@router.post("/otp/request")
def create_otp(body: OtpRequest, request: Request):
    challenge = request_otp(body.phone, client_ip=client_ip(request))
    response = {
        "challenge": challenge.challenge,
        "expires_in": challenge.expires_in,
        "sent_to": challenge.sent_to,
        "delivery": challenge.delivery,
    }

    if challenge.dev_code is not None:
        response["dev_code"] = challenge.dev_code

    return response


@router.post("/otp/verify")
def confirm_otp(body: OtpVerify, request: Request):
    return _session_body(verify_otp(body.challenge, body.code, client_ip=client_ip(request)))


@router.get("/me")
def read_me(session: Session = Depends(require_session)):
    return {"member_id": session.member_id, "expires_at": session.expires_at}
