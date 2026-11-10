from dataclasses import replace

import pytest

from pychain.chain import Blockchain
from pychain.errors import ChainError

from .conftest import DIFFICULTY, pay


def copy_of(chain):
    other = Blockchain(chain.difficulty)
    other.replace_chain(list(chain.blocks))
    return other


def test_longer_valid_chain_replaces_a_shorter_one(alice):
    short, long = Blockchain(DIFFICULTY), Blockchain(DIFFICULTY)
    short.mine(alice.address)
    for _ in range(3):
        long.mine(alice.address)
    assert short.replace_chain(long.blocks) is True
    assert short.height == 3
    assert short.state.balance(alice.address) == 150


def test_equal_or_shorter_chain_is_not_adopted(alice, bob):
    ours, theirs = Blockchain(DIFFICULTY), Blockchain(DIFFICULTY)
    ours.mine(alice.address)
    theirs.mine(bob.address)  # a different block at the same height: a fork of equal work
    tip = ours.tip.hash
    assert ours.replace_chain(theirs.blocks) is False
    assert ours.tip.hash == tip


def test_fork_resolves_to_the_chain_with_more_work(alice, bob):
    a, b = Blockchain(DIFFICULTY), Blockchain(DIFFICULTY)
    a.mine(alice.address)
    b.mine(bob.address)
    b.mine(bob.address)
    assert a.replace_chain(b.blocks)
    assert a.state.balance(alice.address) == 0
    assert a.state.balance(bob.address) == 100


def test_invalid_longer_chain_is_refused(alice):
    ours, theirs = Blockchain(DIFFICULTY), Blockchain(DIFFICULTY)
    for _ in range(3):
        theirs.mine(alice.address)
    blocks = list(theirs.blocks)
    blocks[1] = replace(blocks[1], timestamp=blocks[1].timestamp + 1)  # breaks every link after it
    with pytest.raises(ChainError):
        ours.replace_chain(blocks)
    assert ours.height == 0


def test_chain_with_a_different_genesis_is_refused(alice):
    other = Blockchain(DIFFICULTY + 1)
    other.mine(alice.address)
    with pytest.raises(ChainError, match="genesis"):
        Blockchain(DIFFICULTY).replace_chain(other.blocks)


def test_transactions_from_a_dropped_block_return_to_the_pool(alice, bob):
    a = Blockchain(DIFFICULTY)
    a.mine(alice.address)
    b = copy_of(a)
    a.add_transaction(pay(alice, bob, 10, 0))
    a.mine(alice.address)  # a's block 2 contains the payment
    payment_id = next(iter(a.blocks[2].transactions[1:])).id
    b.mine(bob.address)
    b.mine(bob.address)
    b.mine(bob.address)  # b has more work and no payment
    assert a.replace_chain(b.blocks)
    assert payment_id in a.pending
    assert a.state.balance(bob.address) == 150


def test_a_payment_that_cannot_survive_the_switch_is_dropped(alice, bob):
    a = Blockchain(DIFFICULTY)
    a.mine(alice.address)
    a.add_transaction(pay(alice, bob, 10, 0))
    a.mine(alice.address)
    b = Blockchain(DIFFICULTY)  # a different history in which alice never earned anything
    for _ in range(3):
        b.mine(bob.address)
    assert a.replace_chain(b.blocks)
    assert a.pending == {}


def test_validate_chain_returns_the_final_balances(alice):
    chain = Blockchain(DIFFICULTY)
    for _ in range(2):
        chain.mine(alice.address)
    assert chain.validate_chain(chain.blocks).balance(alice.address) == 100
