"""Blocks: a batch of transactions, linked to the block before it and sealed by proof of work."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from .crypto import sha256_hex
from .errors import ChainError
from .transaction import Transaction, canonical_json

MAX_DIFFICULTY = 40  # leading zero bits: 40 would take a normal computer days


def merkle_root(transaction_ids: list[str]) -> str:
    """One hash that stands for a whole list of transactions.

    Hash the ids in pairs, then hash the results in pairs, and so on until one is left. An odd
    one out is paired with itself. Change any transaction and the root changes.
    """
    if not transaction_ids:
        return sha256_hex(b"")
    level = list(transaction_ids)
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [sha256_hex((level[i] + level[i + 1]).encode()) for i in range(0, len(level), 2)]
    return level[0]


@dataclass(frozen=True)
class Block:
    index: int
    timestamp: int
    previous_hash: str
    transactions: tuple[Transaction, ...] = field(default_factory=tuple)
    difficulty: int = 0
    nonce: int = 0

    @property
    def merkle_root(self) -> str:
        return merkle_root([tx.id for tx in self.transactions])

    def header(self) -> dict:
        """What gets hashed: the block's metadata, and the Merkle root standing for its contents."""
        return {
            "index": self.index,
            "timestamp": self.timestamp,
            "previous_hash": self.previous_hash,
            "merkle_root": self.merkle_root,
            "difficulty": self.difficulty,
            "nonce": self.nonce,
        }

    @property
    def hash(self) -> str:
        return sha256_hex(canonical_json(self.header()))

    def meets_difficulty(self) -> bool:
        """Proof of work: the hash, read as a number, must start with `difficulty` zero bits."""
        return int(self.hash, 16) >> (256 - self.difficulty) == 0

    def mine(self) -> Block:
        """Try nonces until the hash meets the difficulty. This is the "work" in proof of work."""
        header = self.header()  # the Merkle root is worked out once, not for every attempt
        nonce = self.nonce
        while True:
            header["nonce"] = nonce
            if int(sha256_hex(canonical_json(header)), 16) >> (256 - self.difficulty) == 0:
                return replace(self, nonce=nonce)
            nonce += 1

    def to_dict(self) -> dict:
        return {
            **self.header(),
            "hash": self.hash,
            "transactions": [tx.to_dict() for tx in self.transactions],
        }

    @classmethod
    def from_dict(cls, data: object) -> Block:
        """Build a block from untrusted JSON, checking the shape."""
        if not isinstance(data, dict):
            raise ChainError("a block must be an object")
        numbers = {key: data.get(key) for key in ("index", "timestamp", "difficulty", "nonce")}
        for key, value in numbers.items():
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ChainError(f"block {key} must be a whole number, zero or more")
        if numbers["difficulty"] > MAX_DIFFICULTY:
            raise ChainError(f"block difficulty must not be more than {MAX_DIFFICULTY}")
        previous_hash = data.get("previous_hash")
        if not isinstance(previous_hash, str) or len(previous_hash) != 64:
            raise ChainError("block previous_hash must be a 64-digit hex hash")
        transactions = data.get("transactions")
        if not isinstance(transactions, list):
            raise ChainError("block transactions must be a list")
        return cls(
            index=numbers["index"],
            timestamp=numbers["timestamp"],
            previous_hash=previous_hash,
            transactions=tuple(Transaction.from_dict(item) for item in transactions),
            difficulty=numbers["difficulty"],
            nonce=numbers["nonce"],
        )
