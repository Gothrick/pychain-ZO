"""Transactions: a signed instruction to move coins from one address to another."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace

from .crypto import (
    KeyPair,
    address_from_public_key,
    is_address,
    is_public_key_hex,
    sha256_hex,
    verify,
)
from .errors import ChainError

COINBASE = "coinbase"  # the "sender" of the reward a miner receives for each block
MAX_AMOUNT = 10**12
MAX_NONCE = 10**9
SIGNATURE_HEX = re.compile(r"[0-9a-f]{0,200}")


def canonical_json(data: object) -> bytes:
    """One exact byte string for a piece of data, so everyone hashes the same thing."""
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def _is_whole_number(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class Transaction:
    sender: str  # the sender's public key (hex), or COINBASE
    recipient: str  # an address
    amount: int  # whole coins: there are no fractions, so no rounding errors
    nonce: int  # how many transactions this sender has already made; stops replays
    signature: str = ""

    @property
    def is_coinbase(self) -> bool:
        return self.sender == COINBASE

    def payload(self) -> dict:
        """What the signature covers: everything except the signature itself."""
        return {
            "sender": self.sender,
            "recipient": self.recipient,
            "amount": self.amount,
            "nonce": self.nonce,
        }

    @property
    def id(self) -> str:
        return sha256_hex(canonical_json(self.payload()))

    @property
    def sender_address(self) -> str:
        if self.is_coinbase:
            raise ChainError("a coinbase transaction has no sender address")
        return address_from_public_key(self.sender)

    def signed(self, keypair: KeyPair) -> Transaction:
        """A copy of this transaction, signed with the sender's private key."""
        if keypair.public_key_hex != self.sender:
            raise ChainError("the key does not belong to the sender of this transaction")
        return replace(self, signature=keypair.sign(self.id.encode()))

    def has_valid_signature(self) -> bool:
        return not self.is_coinbase and verify(self.sender, self.signature, self.id.encode())

    def to_dict(self) -> dict:
        return {**self.payload(), "signature": self.signature, "id": self.id}

    @classmethod
    def from_dict(cls, data: object) -> Transaction:
        """Build a transaction from untrusted JSON, checking the shape and the limits."""
        if not isinstance(data, dict):
            raise ChainError("a transaction must be an object")
        sender, recipient = data.get("sender"), data.get("recipient")
        amount, nonce, signature = data.get("amount"), data.get("nonce"), data.get("signature", "")
        if sender != COINBASE and not is_public_key_hex(sender):
            raise ChainError("the sender must be a compressed public key in hex")
        if not is_address(recipient):
            raise ChainError("the recipient must be a 40-digit hex address")
        if not _is_whole_number(amount) or not 1 <= amount <= MAX_AMOUNT:
            raise ChainError(f"the amount must be a whole number from 1 to {MAX_AMOUNT}")
        if not _is_whole_number(nonce) or not 0 <= nonce <= MAX_NONCE:
            raise ChainError(f"the nonce must be a whole number from 0 to {MAX_NONCE}")
        if not isinstance(signature, str) or not SIGNATURE_HEX.fullmatch(signature):
            raise ChainError("the signature must be hex")
        return cls(sender, recipient, amount, nonce, signature)
