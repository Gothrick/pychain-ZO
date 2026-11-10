"""The blockchain: the rules that decide which blocks and transactions are valid.

Every node runs these same rules on everything it receives, so no node has to trust another.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .block import MAX_DIFFICULTY, Block
from .crypto import is_address
from .errors import ChainError
from .transaction import COINBASE, Transaction

BLOCK_REWARD = 50  # coins created by each block, paid to its miner
MAX_TRANSACTIONS_PER_BLOCK = 100  # including the reward
MAX_FUTURE_SECONDS = 2 * 60 * 60  # a block may not claim to be from further ahead than this
GENESIS_TIMESTAMP = 1_700_000_000
GENESIS_PREVIOUS_HASH = "0" * 64
MAX_PENDING = 1000


@dataclass
class State:
    """Who owns what: balances and transaction counts, per address."""

    balances: dict[str, int] = field(default_factory=dict)
    nonces: dict[str, int] = field(default_factory=dict)

    def copy(self) -> State:
        return State(dict(self.balances), dict(self.nonces))

    def balance(self, address: str) -> int:
        return self.balances.get(address, 0)

    def next_nonce(self, address: str) -> int:
        return self.nonces.get(address, 0)


def apply_transaction(state: State, transaction: Transaction, check_signature: bool = True) -> None:
    """Check a spending transaction against the state and, if it is valid, apply it.

    The state is only changed when every check passes. Signature checking is the slow part,
    so the pool skips it for transactions it already verified when they were first accepted.
    """
    if transaction.is_coinbase:
        raise ChainError("a coinbase transaction is only allowed as the first in a block")
    if check_signature and not transaction.has_valid_signature():
        raise ChainError(f"transaction {transaction.id[:12]}: the signature is not valid")
    sender = transaction.sender_address
    if transaction.nonce != state.next_nonce(sender):
        raise ChainError(
            f"transaction {transaction.id[:12]}: the nonce is {transaction.nonce}, "
            f"expected {state.next_nonce(sender)}"
        )
    if state.balance(sender) < transaction.amount:
        raise ChainError(
            f"transaction {transaction.id[:12]}: the sender has {state.balance(sender)} coins "
            f"but is spending {transaction.amount}"
        )
    state.balances[sender] = state.balance(sender) - transaction.amount
    state.balances[transaction.recipient] = (
        state.balance(transaction.recipient) + transaction.amount
    )
    state.nonces[sender] = transaction.nonce + 1


class Blockchain:
    def __init__(self, difficulty: int = 16) -> None:
        if not 0 <= difficulty <= MAX_DIFFICULTY:
            raise ValueError(f"difficulty must be from 0 to {MAX_DIFFICULTY}")
        self.difficulty = difficulty
        self.genesis = Block(0, GENESIS_TIMESTAMP, GENESIS_PREVIOUS_HASH, (), difficulty, 0)
        self.blocks: list[Block] = [self.genesis]
        self.state = State()
        self.pending: dict[str, Transaction] = {}  # waiting to be mined, by transaction id
        self._after_pending = State()  # the state after every pending transaction, kept up to date

    # --- reading -------------------------------------------------------------------------

    @property
    def tip(self) -> Block:
        return self.blocks[-1]

    @property
    def height(self) -> int:
        return len(self.blocks) - 1  # the genesis block is height 0

    def total_work(self) -> int:
        """How much mining went into the chain. Each block counts 2**difficulty attempts."""
        return sum(2**block.difficulty for block in self.blocks[1:])

    def pending_state(self) -> State:
        """The state after every pending transaction: what a new transaction is checked against."""
        return self._after_pending.copy()

    # --- the rules for a block -----------------------------------------------------------

    def check_block(self, block: Block, previous: Block, state: State, now: int) -> State:
        """Return the state after a block, or raise ChainError naming the broken rule."""
        if block.index != previous.index + 1:
            raise ChainError(f"block {block.index}: expected index {previous.index + 1}")
        if block.previous_hash != previous.hash:
            raise ChainError(f"block {block.index}: it does not follow the block before it")
        if block.difficulty != self.difficulty:
            raise ChainError(f"block {block.index}: the difficulty must be {self.difficulty}")
        if not block.meets_difficulty():
            raise ChainError(f"block {block.index}: the proof of work is not valid")
        if block.timestamp < previous.timestamp:
            raise ChainError(f"block {block.index}: it is older than the block before it")
        if block.timestamp > now + MAX_FUTURE_SECONDS:
            raise ChainError(f"block {block.index}: its timestamp is too far in the future")

        transactions = block.transactions
        if not 1 <= len(transactions) <= MAX_TRANSACTIONS_PER_BLOCK:
            raise ChainError(
                f"block {block.index}: it must have 1 to {MAX_TRANSACTIONS_PER_BLOCK} transactions"
            )
        if len({transaction.id for transaction in transactions}) != len(transactions):
            raise ChainError(f"block {block.index}: it contains the same transaction twice")

        reward = transactions[0]
        if not reward.is_coinbase or reward.amount != BLOCK_REWARD or reward.nonce != block.index:
            raise ChainError(
                f"block {block.index}: the first transaction must be the reward of "
                f"{BLOCK_REWARD} coins, with the block index as nonce"
            )
        new_state = state.copy()
        for transaction in transactions[1:]:
            apply_transaction(new_state, transaction)  # also rejects any further coinbase
        new_state.balances[reward.recipient] = new_state.balance(reward.recipient) + reward.amount
        return new_state

    def add_block(self, block: Block, now: int | None = None) -> None:
        """Append a block to the tip if it is valid. Transactions it contains stop being pending."""
        now = int(time.time()) if now is None else now
        self.state = self.check_block(block, self.tip, self.state, now)
        self.blocks.append(block)
        for transaction in block.transactions:
            self.pending.pop(transaction.id, None)
        self._drop_invalid_pending()

    # --- pending transactions and mining -------------------------------------------------

    def add_transaction(self, transaction: Transaction) -> bool:
        """Accept a transaction into the pool. Returns False if it was already there."""
        if transaction.id in self.pending:
            return False
        if len(self.pending) >= MAX_PENDING:
            raise ChainError("too many pending transactions")
        # Checked against the state after the pending ones, so a second spend of the same coins
        # is caught here. This changes the state only if the transaction is valid.
        apply_transaction(self._after_pending, transaction)
        self.pending[transaction.id] = transaction
        return True

    def _rebuild_pending(self, candidates: list[Transaction]) -> None:
        """Start the pool again from the current state, keeping the candidates still valid.

        Every candidate was verified when it was first accepted or mined, so signatures are not
        checked again: only nonces and balances, which are cheap.
        """
        self.pending = {}
        self._after_pending = self.state.copy()
        for transaction in candidates:
            if transaction.id in self.pending or len(self.pending) >= MAX_PENDING:
                continue
            try:
                apply_transaction(self._after_pending, transaction, check_signature=False)
            except ChainError:
                continue
            self.pending[transaction.id] = transaction

    def _drop_invalid_pending(self) -> None:
        """After the chain changes, keep only the pending transactions that are still valid."""
        self._rebuild_pending(list(self.pending.values()))

    def block_template(self, miner_address: str, now: int | None = None) -> Block:
        """A block ready to mine: the reward for the miner, then the pending transactions."""
        if not is_address(miner_address):
            raise ChainError("the miner must be a 40-digit hex address")
        now = int(time.time()) if now is None else now
        index = self.tip.index + 1
        reward = Transaction(COINBASE, miner_address, BLOCK_REWARD, index)
        chosen = list(self.pending.values())[: MAX_TRANSACTIONS_PER_BLOCK - 1]
        return Block(
            index=index,
            timestamp=max(now, self.tip.timestamp),
            previous_hash=self.tip.hash,
            transactions=(reward, *chosen),
            difficulty=self.difficulty,
        )

    def mine(self, miner_address: str, now: int | None = None) -> Block:
        """Build the next block, do the proof of work, and add it to the chain."""
        block = self.block_template(miner_address, now).mine()
        self.add_block(block, now)
        return block

    # --- choosing between chains ---------------------------------------------------------

    def validate_chain(self, blocks: list[Block], now: int | None = None) -> State:
        """Check a whole chain from the genesis block. Returns the final state."""
        now = int(time.time()) if now is None else now
        if not blocks or blocks[0] != self.genesis:
            raise ChainError("the chain does not start from the same genesis block")
        state = State()
        for previous, block in zip(blocks, blocks[1:], strict=False):
            state = self.check_block(block, previous, state, now)
        return state

    def replace_chain(self, blocks: list[Block], now: int | None = None) -> bool:
        """Switch to another chain if it is valid and has more work than ours.

        Transactions from blocks we drop go back to the pending pool if they are still valid.
        Returns whether the chain was replaced.
        """
        state = self.validate_chain(blocks, now)
        if sum(2**block.difficulty for block in blocks[1:]) <= self.total_work():
            return False
        kept = {block.hash for block in blocks}
        orphaned = [
            transaction
            for block in self.blocks
            if block.hash not in kept
            for transaction in block.transactions
            if not transaction.is_coinbase
        ]
        previous_pending = list(self.pending.values())
        self.blocks = list(blocks)
        self.state = state
        self._rebuild_pending([*orphaned, *previous_pending])
        return True

    # --- saving --------------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {"difficulty": self.difficulty, "blocks": [block.to_dict() for block in self.blocks]}
