import pytest
from fastapi.testclient import TestClient

from app.core.security import member_id_for_phone, normalize_phone
from app.main import app
from app.services.auth import reset_auth_state


client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset():
    reset_auth_state()
    yield
    reset_auth_state()


def sign_in(phone="0712 345 678"):
    started = client.post("/auth/otp/request", json={"phone": phone}).json()
    verified = client.post(
        "/auth/otp/verify",
        json={"challenge": started["challenge"], "code": started["dev_code"]},
    )
    assert verified.status_code == 200
    return verified.json()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0712345678", "+254712345678"),
        ("0112 345 678", "+254112345678"),
        ("+254 712-345-678", "+254712345678"),
        ("254712345678", "+254712345678"),
        ("+14155552671", "+14155552671"),
        ("12345", None),
        ("0812345678", None),
    ],
)
def test_normalize_phone(raw, expected):
    assert normalize_phone(raw) == expected


def test_member_id_is_stable_and_hides_the_number():
    member = member_id_for_phone("+254712345678")

    assert member == member_id_for_phone("+254712345678")
    assert member != member_id_for_phone("+254712345679")
    assert "712345678" not in member


def test_request_never_echoes_the_full_number():
    response = client.post("/auth/otp/request", json={"phone": "0712345678"})

    assert response.status_code == 200
    body = response.json()
    assert "712345678" not in str(body)
    assert body["sent_to"].endswith("678")
    assert body["delivery"] == "console"
    assert len(body["dev_code"]) == 6


def test_invalid_phone_is_rejected():
    response = client.post("/auth/otp/request", json={"phone": "not-a-phone"})

    assert response.status_code == 422


def test_full_sign_in_and_me():
    session = sign_in()
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {session['token']}"})

    assert me.status_code == 200
    assert me.json()["member_id"] == session["member_id"]
    assert session["member_id"] == member_id_for_phone("+254712345678")


def test_wrong_code_then_lockout():
    started = client.post("/auth/otp/request", json={"phone": "0712345678"}).json()
    wrong = "000000" if started["dev_code"] != "000000" else "111111"

    for _ in range(5):
        response = client.post(
            "/auth/otp/verify", json={"challenge": started["challenge"], "code": wrong}
        )
        assert response.status_code == 401

    # Even the right code is refused once the attempt budget is spent.
    response = client.post(
        "/auth/otp/verify",
        json={"challenge": started["challenge"], "code": started["dev_code"]},
    )
    assert response.status_code == 401


def test_code_cannot_be_replayed():
    started = client.post("/auth/otp/request", json={"phone": "0712345678"}).json()
    body = {"challenge": started["challenge"], "code": started["dev_code"]}

    assert client.post("/auth/otp/verify", json=body).status_code == 200
    assert client.post("/auth/otp/verify", json=body).status_code == 401


def test_tampered_challenge_is_rejected():
    started = client.post("/auth/otp/request", json={"phone": "0712345678"}).json()
    body, signature = started["challenge"].split(".")
    forged = f"{body[:-2]}AA.{signature}"

    response = client.post(
        "/auth/otp/verify", json={"challenge": forged, "code": started["dev_code"]}
    )

    assert response.status_code == 401


def test_session_token_cannot_be_used_as_challenge():
    session = sign_in()

    response = client.post(
        "/auth/otp/verify", json={"challenge": session["token"], "code": "123456"}
    )

    assert response.status_code == 401


def test_requests_are_rate_limited_per_phone():
    for _ in range(3):
        assert client.post("/auth/otp/request", json={"phone": "0712345678"}).status_code == 200

    assert client.post("/auth/otp/request", json={"phone": "0712345678"}).status_code == 429


def test_me_requires_a_token():
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Bearer nope.nope"}).status_code == 401
