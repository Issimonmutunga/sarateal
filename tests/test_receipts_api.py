import json
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi.testclient import TestClient

from app.core.security import b64url_decode
from app.main import app
from app.services.auth import issue_session


client = TestClient(app)


@pytest.fixture
def auth():
    session = issue_session("m_TESTMEMBER01")
    return {"Authorization": f"Bearer {session.token}"}


def canonical(record):
    return json.dumps(record, separators=(",", ":"), sort_keys=True)


def price_record(**overrides):
    today = datetime.now(UTC).date().isoformat()
    record = {
        "v": 1,
        "kind": "price",
        "productId": 1,
        "productName": "Maize",
        "price": 52.5,
        "unit": "kg",
        "currency": "KES",
        "county": "Nakuru",
        "marketName": "Nakuru Market",
        "date": today,
        "createdAt": f"{today}T08:00:00.000Z",
    }
    record.update(overrides)
    return canonical(record)


def test_receipts_require_sign_in():
    response = client.post("/receipts", json={"payloads": [price_record()]})

    assert response.status_code == 401


def test_issued_receipt_verifies_with_published_key(auth):
    payload = price_record()
    result = client.post("/receipts", json={"payloads": [payload]}, headers=auth).json()

    issued = result["results"][0]
    assert issued["ok"] is True

    envelope = json.loads(issued["receipt"])
    assert envelope["member"] == "m_TESTMEMBER01"
    assert envelope["kind"] == "price"

    key = client.get("/receipts/keys").json()["keys"][0]
    assert key["kid"] == envelope["kid"]

    public = Ed25519PublicKey.from_public_bytes(b64url_decode(key["public_key"]))
    public.verify(b64url_decode(issued["signature"]), issued["receipt"].encode())

    check = client.post(
        "/receipts/verify",
        json={"payload": payload, "receipt": issued["receipt"], "signature": issued["signature"]},
    ).json()
    assert check == {"valid": True, "reason": "ok"}


def test_edited_record_no_longer_verifies(auth):
    issued = client.post(
        "/receipts", json={"payloads": [price_record()]}, headers=auth
    ).json()["results"][0]

    check = client.post(
        "/receipts/verify",
        json={
            "payload": price_record(price=5.0),
            "receipt": issued["receipt"],
            "signature": issued["signature"],
        },
    ).json()

    assert check == {"valid": False, "reason": "record-changed"}


def test_forged_receipt_is_rejected(auth):
    issued = client.post(
        "/receipts", json={"payloads": [price_record()]}, headers=auth
    ).json()["results"][0]
    forged = issued["receipt"].replace("m_TESTMEMBER01", "m_SOMEONEELSE")

    check = client.post(
        "/receipts/verify",
        json={"payload": price_record(), "receipt": forged, "signature": issued["signature"]},
    ).json()

    assert check["valid"] is False
    assert check["reason"] == "bad-signature"


@pytest.mark.parametrize(
    "overrides",
    [
        {"productId": 9999},
        {"productName": "Gold"},
        {"county": "Atlantis"},
        {"price": 0},
        {"price": 50_000_000},
        {"price": True},
        {"currency": "USD"},
        {"date": (datetime.now(UTC).date() + timedelta(days=5)).isoformat()},
        {"date": "yesterday"},
        {"kind": "loan"},
        {"v": 2},
    ],
)
def test_implausible_records_are_not_receipted(auth, overrides):
    result = client.post(
        "/receipts", json={"payloads": [price_record(**overrides)]}, headers=auth
    ).json()["results"][0]

    assert result["ok"] is False
    assert result["details"]


def test_batch_mixes_valid_and_invalid(auth):
    results = client.post(
        "/receipts",
        json={"payloads": [price_record(), price_record(county="Atlantis"), "not json"]},
        headers=auth,
    ).json()["results"]

    assert [r["ok"] for r in results] == [True, False, False]


def test_supply_quantity_bounds(auth):
    supply = {
        "v": 1,
        "kind": "supply",
        "productId": 1,
        "productName": "Maize",
        "quantity": 2000,
        "unit": "kg",
        "county": "Bungoma",
        "marketName": None,
        "date": "2026-11-01",
        "createdAt": "2026-11-01T08:00:00.000Z",
    }

    ok = client.post("/receipts", json={"payloads": [canonical(supply)]}, headers=auth)
    too_much = client.post(
        "/receipts",
        json={"payloads": [canonical({**supply, "quantity": 5_000_000})]},
        headers=auth,
    )

    assert ok.json()["results"][0]["ok"] is True
    assert too_much.json()["results"][0]["ok"] is False
