"""Server-signed receipts for records that stay in the browser.

The client keeps its supply / demand / price records in IndexedDB. When a
signed-in member asks, the server checks the record against reference data
and plausibility bounds, then signs a small receipt binding:

* the SHA-256 of the record's canonical JSON (exactly as the client sent it),
* the member pseudonym that submitted it, and
* the server time it was issued.

Nothing is stored. Anyone holding the public key can later prove a record was
not edited after it was receipted, and who (pseudonymously) attested it.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.core.config import get_settings
from app.core.exceptions import ErrorDetail, ValidationError
from app.core.security import NotConfiguredError, b64url_decode, b64url_encode
from app.dataset import COUNTIES, PRODUCTS


logger = logging.getLogger(__name__)

RECEIPT_VERSION = 1
MAX_PAYLOAD_BYTES = 4096
MAX_AMOUNT = 10_000_000
MAX_QUANTITY = 1_000_000
KINDS = {"supply", "demand", "price"}

_PRODUCTS_BY_ID = {product.id: product for product in PRODUCTS}
_COUNTY_NAMES = {county.name.casefold(): county.name for county in COUNTIES}


@lru_cache
def _signing_key() -> Ed25519PrivateKey:
    settings = get_settings()

    if settings.receipt_signing_key:
        seed = base64.b64decode(settings.receipt_signing_key)

        if len(seed) != 32:
            raise NotConfiguredError(
                message="Receipt signing key is invalid.",
                context={"expected": "32-byte base64 Ed25519 seed"},
            )

        return Ed25519PrivateKey.from_private_bytes(seed)

    if settings.is_development:
        logger.warning(
            "RECEIPT_SIGNING_KEY is not set; using a random development key. "
            "Receipts issued now will not verify after a restart."
        )
        return Ed25519PrivateKey.generate()

    raise NotConfiguredError(
        message="Receipts are not configured on this server.",
        context={"missing": "RECEIPT_SIGNING_KEY"},
    )


def _public_key_bytes() -> bytes:
    return _signing_key().public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def key_id() -> str:
    return b64url_encode(hashlib.sha256(_public_key_bytes()).digest()[:8])


def public_keys() -> list[dict[str, str]]:
    return [
        {
            "kid": key_id(),
            "alg": "Ed25519",
            "public_key": b64url_encode(_public_key_bytes()),
        }
    ]


def _error(field: str, message: str, value: Any = None) -> ErrorDetail:
    return ErrorDetail(field=field, message=message, value=value)


def _parse_iso_date(value: Any) -> date | None:
    if not isinstance(value, str) or len(value) < 10:
        return None

    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def validate_record(payload: str) -> dict[str, Any]:
    """Parse and check a canonical record payload. Returns the parsed record."""

    if len(payload.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ValidationError(message="Record is too large to receipt.")

    try:
        record = json.loads(payload)
    except ValueError:
        raise ValidationError(message="Record payload is not valid JSON.") from None

    if not isinstance(record, dict):
        raise ValidationError(message="Record payload must be a JSON object.")

    details: list[ErrorDetail] = []
    kind = record.get("kind")

    if record.get("v") != RECEIPT_VERSION:
        details.append(_error("v", "Unsupported record version.", record.get("v")))

    if kind not in KINDS:
        details.append(_error("kind", "Must be supply, demand or price.", kind))

    product = _PRODUCTS_BY_ID.get(record.get("productId"))

    if product is None:
        details.append(
            _error("productId", "Unknown product.", record.get("productId"))
        )
    elif record.get("productName") != product.name:
        details.append(
            _error("productName", "Does not match the product.", record.get("productName"))
        )

    county = record.get("county")

    if not isinstance(county, str) or county.strip().casefold() not in _COUNTY_NAMES:
        details.append(_error("county", "Unknown Kenyan county.", county))

    market = record.get("marketName")

    if market is not None and (not isinstance(market, str) or len(market) > 120):
        details.append(_error("marketName", "Invalid market name.", market))

    unit = record.get("unit")

    if not isinstance(unit, str) or not 0 < len(unit.strip()) <= 24:
        details.append(_error("unit", "Unit is required.", unit))

    amount_field = "price" if kind == "price" else "quantity"
    ceiling = MAX_AMOUNT if kind == "price" else MAX_QUANTITY
    amount = record.get(amount_field)

    if (
        isinstance(amount, bool)
        or not isinstance(amount, int | float)
        or not math.isfinite(amount)
        or amount <= 0
        or amount > ceiling
    ):
        details.append(
            _error(amount_field, "Outside a plausible range.", amount)
        )

    if kind == "price" and record.get("currency") != "KES":
        details.append(_error("currency", "Only KES prices are supported.", record.get("currency")))

    when = _parse_iso_date(record.get("date"))
    today = datetime.now(timezone.utc).date()

    if when is None:
        details.append(_error("date", "Missing or unparseable date.", record.get("date")))
    elif kind == "price" and when > today + timedelta(days=1):
        details.append(_error("date", "A price cannot be observed in the future.", record.get("date")))
    elif when < today - timedelta(days=3 * 365):
        details.append(_error("date", "Too far in the past.", record.get("date")))

    if _parse_iso_date(record.get("createdAt")) is None:
        details.append(_error("createdAt", "Missing or unparseable timestamp.", record.get("createdAt")))

    if details:
        raise ValidationError(message="This record can't be receipted.", details=details)

    return record


def issue_receipt(payload: str, member_id: str) -> dict[str, str]:
    record = validate_record(payload)
    envelope = json.dumps(
        {
            "v": RECEIPT_VERSION,
            "kid": key_id(),
            "kind": record["kind"],
            "sha256": b64url_encode(hashlib.sha256(payload.encode("utf-8")).digest()),
            "member": member_id,
            "issuedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    signature = _signing_key().sign(envelope.encode("utf-8"))

    return {"receipt": envelope, "signature": b64url_encode(signature)}


def verify_receipt(payload: str, receipt: str, signature: str) -> tuple[bool, str]:
    try:
        envelope = json.loads(receipt)
    except ValueError:
        return False, "malformed-receipt"

    if not isinstance(envelope, dict) or envelope.get("kid") != key_id():
        return False, "unknown-key"

    try:
        Ed25519PublicKey.from_public_bytes(_public_key_bytes()).verify(
            b64url_decode(signature), receipt.encode("utf-8")
        )
    except (InvalidSignature, ValueError):
        return False, "bad-signature"

    digest = b64url_encode(hashlib.sha256(payload.encode("utf-8")).digest())

    if envelope.get("sha256") != digest:
        return False, "record-changed"

    return True, "ok"
