"""Print a new base64 Ed25519 seed for RECEIPT_SIGNING_KEY.

Keep it secret and stable: receipts signed with a key only verify while that
key is configured.
"""

import base64

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)


def main() -> None:
    seed = Ed25519PrivateKey.generate().private_bytes(
        Encoding.Raw, PrivateFormat.Raw, NoEncryption()
    )
    print(base64.b64encode(seed).decode("ascii"))


if __name__ == "__main__":
    main()
