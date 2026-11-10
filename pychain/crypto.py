"""Hashing, key pairs, and signatures.

The cryptography itself comes from the `cryptography` library (ECDSA on the secp256k1 curve,
the same curve Bitcoin uses). This module only wraps it in the few functions the chain needs.
"""

from __future__ import annotations

import hashlib
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import (
    decode_dss_signature,
    encode_dss_signature,
)

CURVE = ec.SECP256K1()
CURVE_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141

PUBLIC_KEY_HEX = re.compile(r"0[23][0-9a-f]{64}")  # a compressed curve point: 33 bytes
ADDRESS_HEX = re.compile(r"[0-9a-f]{40}")
LOWER_HEX = re.compile(r"[0-9a-f]*")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_public_key_hex(text: object) -> bool:
    return isinstance(text, str) and PUBLIC_KEY_HEX.fullmatch(text) is not None


def is_address(text: object) -> bool:
    return isinstance(text, str) and ADDRESS_HEX.fullmatch(text) is not None


def address_from_public_key(public_key_hex: str) -> str:
    """An address is the first 40 hex digits of the SHA-256 of the public key.

    It is shorter than a key, and a key is only revealed once its owner spends coins.
    """
    return sha256_hex(bytes.fromhex(public_key_hex))[:40]


class KeyPair:
    """A private key and its public key."""

    def __init__(self, private_key: ec.EllipticCurvePrivateKey) -> None:
        self._private_key = private_key

    @classmethod
    def generate(cls) -> KeyPair:
        return cls(ec.generate_private_key(CURVE))

    @classmethod
    def from_pem(cls, pem: bytes) -> KeyPair:
        key = serialization.load_pem_private_key(pem, password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != CURVE.name:
            raise ValueError("not a secp256k1 private key")
        return cls(key)

    def to_pem(self) -> bytes:
        return self._private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )

    @property
    def public_key_hex(self) -> str:
        point = self._private_key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint
        )
        return point.hex()

    @property
    def address(self) -> str:
        return address_from_public_key(self.public_key_hex)

    def sign(self, message: bytes) -> str:
        """An ECDSA signature (DER encoded, as hex) over a message.

        Every signature (r, s) has a twin (r, n - s) that also verifies. Anyone could swap one
        for the other without the key, so only the "low" form is accepted by `verify`, and
        signing always produces it.
        """
        der = self._private_key.sign(message, ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        if s > CURVE_ORDER // 2:
            s = CURVE_ORDER - s
        return encode_dss_signature(r, s).hex()


def verify(public_key_hex: str, signature_hex: str, message: bytes) -> bool:
    """Whether a signature was made over this message by the owner of the public key."""
    if not (is_public_key_hex(public_key_hex) and isinstance(signature_hex, str)):
        return False
    if not LOWER_HEX.fullmatch(signature_hex):
        return False  # bytes.fromhex would quietly skip spaces and newlines
    try:
        public_key = ec.EllipticCurvePublicKey.from_encoded_point(
            CURVE, bytes.fromhex(public_key_hex)
        )
        signature = bytes.fromhex(signature_hex)
        r, s = decode_dss_signature(signature)
        if s > CURVE_ORDER // 2 or encode_dss_signature(r, s) != signature:
            return False  # the twin form, or a non-standard encoding of the same numbers
        public_key.verify(signature, message, ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError):
        return False
    return True
