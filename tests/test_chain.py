from dataclasses import replace

import pytest

from pychain.block import Block, merkle_root
from pychain.chain import BLOCK_REWARD, MAX_FUTURE_SECONDS, MAX_TRANSACTIONS_PER_BLOCK, Blockchain
from pychain.crypto import KeyPair
from pychain.errors import ChainError
from pychain.transaction import Transaction

from .conftest import DIFFICULTY, pay


def funded(chain, keypair, blocks=1):
    for _ in range(blocks):
        chain.mine(keypair.address)


# --- mining and rewards ---------------------------------------------------------------------


def test_mined_block_pays_the_reward_and_meets_the_difficulty(chain, alice):
    block = chain.mine(alice.address)
    assert block.meets_difficulty()
    assert chain.state.balance(alice.address) == BLOCK_REWARD
    assert chain.height == 1


def test_genesis_is_the_same_everywhere():
    assert Blockchain(DIFFICULTY).genesis == Blockchain(DIFFICULTY).genesis
    assert Blockchain(DIFFICULTY).genesis != Blockchain(DIFFICULTY + 1).genesis


def test_merkle_root_changes_with_any_transaction():
    assert merkle_root(["a", "b", "c"]) != merkle_root(["a", "b", "d"])
    assert merkle_root(["a", "b"]) != merkle_root(["b", "a"])
    assert merkle_root([]) == merkle_root([])


# --- sending coins --------------------------------------------------------------------------


def test_payment_moves_coins(chain, alice, bob):
    funded(chain, alice)
    chain.add_transaction(pay(alice, bob, 20, 0))
    chain.mine(bob.address)
    assert chain.state.balance(alice.address) == 30
    assert chain.state.balance(bob.address) == 20 + BLOCK_REWARD
    assert chain.pending == {}


def test_cannot_spend_more_than_you_have(chain, alice, bob):
    funded(chain, alice)
    with pytest.raises(ChainError, match="spending"):
        chain.add_transaction(pay(alice, bob, BLOCK_REWARD + 1, 0))


def test_double_spend_in_the_pool_is_rejected(chain, alice, bob):
    funded(chain, alice)
    chain.add_transaction(pay(alice, bob, 40, 0))
    with pytest.raises(ChainError):
        chain.add_transaction(pay(alice, bob, 40, 1))  # only 10 left after the first


def test_same_nonce_twice_is_rejected(chain, alice, bob):
    funded(chain, alice)
    chain.add_transaction(pay(alice, bob, 5, 0))
    with pytest.raises(ChainError, match="nonce"):
        chain.add_transaction(pay(alice, bob, 6, 0))


def test_replayed_transaction_is_rejected_after_it_was_mined(chain, alice, bob):
    funded(chain, alice)
    payment = pay(alice, bob, 5, 0)
    chain.add_transaction(payment)
    chain.mine(alice.address)
    with pytest.raises(ChainError, match="nonce"):
        chain.add_transaction(payment)


def test_adding_the_same_pending_transaction_twice_is_harmless(chain, alice, bob):
    funded(chain, alice)
    payment = pay(alice, bob, 5, 0)
    assert chain.add_transaction(payment) is True
    assert chain.add_transaction(payment) is False
    assert len(chain.pending) == 1


def test_forged_signature_is_rejected(chain, alice, bob):
    funded(chain, alice)
    forged = replace(pay(alice, bob, 5, 0), signature=bob.sign(b"anything"))
    with pytest.raises(ChainError, match="signature"):
        chain.add_transaction(forged)


def test_changing_a_signed_amount_breaks_the_signature(chain, alice, bob):
    funded(chain, alice)
    tampered = replace(pay(alice, bob, 5, 0), amount=50)
    with pytest.raises(ChainError, match="signature"):
        chain.add_transaction(tampered)


def test_signing_with_the_wrong_key_is_refused(alice, bob):
    with pytest.raises(ChainError):
        Transaction(alice.public_key_hex, bob.address, 1, 0).signed(bob)


def test_pending_transactions_that_became_invalid_are_dropped(chain, alice, bob):
    funded(chain, alice)
    chain.add_transaction(pay(alice, bob, 30, 0))
    other = Blockchain(DIFFICULTY)
    other.replace_chain(list(chain.blocks))
    other.add_transaction(pay(alice, bob, 30, 0))
    block = other.mine(bob.address)
    chain.add_block(block)  # includes the same payment
    assert chain.pending == {}


# --- tampering with blocks ------------------------------------------------------------------


def valid_next_block(chain, miner):
    return chain.block_template(miner.address).mine()


def test_block_with_wrong_proof_of_work_is_rejected(chain, alice):
    block = valid_next_block(chain, alice)
    bad = next(
        replace(block, nonce=n)
        for n in range(10_000)
        if not replace(block, nonce=n).meets_difficulty()
    )
    with pytest.raises(ChainError, match="proof of work"):
        chain.add_block(bad)


def test_changing_a_transaction_in_a_mined_block_is_caught(chain, alice, bob):
    funded(chain, alice)
    chain.add_transaction(pay(alice, bob, 5, 0))
    block = valid_next_block(chain, alice)
    reward, payment = block.transactions
    tampered = replace(block, transactions=(reward, replace(payment, amount=45)))
    assert tampered.hash != block.hash
    with pytest.raises(ChainError):
        chain.add_block(tampered)


def test_block_that_does_not_follow_the_tip_is_rejected(chain, alice):
    block = valid_next_block(chain, alice)
    with pytest.raises(ChainError, match="does not follow"):
        chain.add_block(replace(block, previous_hash="1" * 64))


def test_block_with_inflated_reward_is_rejected(chain, alice):
    block = valid_next_block(chain, alice)
    greedy = replace(
        block, transactions=(replace(block.transactions[0], amount=BLOCK_REWARD + 1),)
    ).mine()
    with pytest.raises(ChainError, match="reward"):
        chain.add_block(greedy)


def test_block_without_reward_or_with_two_is_rejected(chain, alice):
    block = valid_next_block(chain, alice)
    reward = block.transactions[0]
    with pytest.raises(ChainError):
        chain.add_block(replace(block, transactions=()).mine())
    second = replace(reward, recipient=alice.address, nonce=reward.nonce)
    with pytest.raises(ChainError):
        chain.add_block(
            replace(block, transactions=(reward, replace(second, amount=BLOCK_REWARD))).mine()
        )


def test_block_with_the_wrong_difficulty_is_rejected(chain, alice):
    block = valid_next_block(chain, alice)
    with pytest.raises(ChainError, match="difficulty"):
        chain.add_block(replace(block, difficulty=0))


def test_block_too_far_in_the_future_is_rejected(chain, alice):
    now = 1_800_000_000
    block = chain.block_template(alice.address, now + MAX_FUTURE_SECONDS + 10).mine()
    with pytest.raises(ChainError, match="future"):
        chain.add_block(block, now)


def test_block_older_than_its_parent_is_rejected(chain, alice):
    chain.mine(alice.address, 1_800_000_000)
    block = replace(
        chain.block_template(alice.address, 1_800_000_000), timestamp=1_700_000_001
    ).mine()
    with pytest.raises(ChainError, match="older"):
        chain.add_block(block, 1_800_000_000)


def test_too_many_transactions_in_a_block_is_rejected(chain, alice):
    block = valid_next_block(chain, alice)
    extra = tuple(
        Transaction("coinbase", alice.address, 1, 1000 + i)
        for i in range(MAX_TRANSACTIONS_PER_BLOCK)
    )
    with pytest.raises(ChainError):
        chain.add_block(replace(block, transactions=block.transactions + extra).mine())


def test_failed_block_leaves_the_chain_untouched(chain, alice):
    funded(chain, alice)
    before = (chain.height, dict(chain.state.balances))
    with pytest.raises(ChainError):
        chain.add_block(replace(valid_next_block(chain, alice), previous_hash="2" * 64))
    assert (chain.height, chain.state.balances) == before


# --- untrusted input ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        {"amount": 0},
        {"amount": -5},
        {"amount": True},
        {"amount": 1.5},
        {"amount": 10**13},
        {"nonce": -1},
        {"nonce": "0"},
        {"recipient": "xyz"},
        {"sender": "04" + "0" * 64},
        {"signature": "not hex"},
    ],
)
def test_transaction_from_dict_rejects_bad_fields(alice, bob, change):
    data = {**pay(alice, bob, 5, 0).to_dict(), **change}
    with pytest.raises(ChainError):
        Transaction.from_dict(data)


def test_block_from_dict_rejects_bad_shapes(chain, alice):
    good = valid_next_block(chain, alice).to_dict()
    assert Block.from_dict(good).hash == good["hash"]
    for bad in (
        "text",
        None,
        {**good, "index": -1},
        {**good, "difficulty": 999},
        {**good, "transactions": "x"},
        {**good, "previous_hash": "short"},
    ):
        with pytest.raises(ChainError):
            Block.from_dict(bad)


def test_difficulty_must_be_in_range():
    with pytest.raises(ValueError):
        Blockchain(41)


def test_keys_roundtrip_through_pem(alice):
    assert KeyPair.from_pem(alice.to_pem()).address == alice.address


# --- rollback, signature twins, and a fast pool -----------------------------------------------


def test_block_that_fails_halfway_changes_nothing(chain, alice, bob):
    funded(chain, alice)
    block = valid_next_block(chain, alice)
    good, too_much = pay(alice, bob, 10, 0), pay(alice, bob, 999, 1)
    bad = replace(block, transactions=(block.transactions[0], good, too_much)).mine()
    before = (dict(chain.state.balances), dict(chain.state.nonces), chain.height)
    with pytest.raises(ChainError):
        chain.add_block(bad)
    assert (chain.state.balances, chain.state.nonces, chain.height) == before


def test_pending_payment_conflicting_with_a_new_block_is_dropped(chain, alice, bob):
    funded(chain, alice)
    other = Blockchain(DIFFICULTY)
    other.replace_chain(list(chain.blocks))
    other.add_transaction(pay(alice, bob, 30, 0))
    competing = other.mine(bob.address)
    chain.add_transaction(pay(alice, bob, 40, 0))  # same nonce, different payment
    chain.add_block(competing)
    assert chain.pending == {}
    assert chain.pending_state().next_nonce(alice.address) == 1


def test_the_other_form_of_a_signature_is_not_accepted(alice, bob):
    from cryptography.hazmat.primitives.asymmetric.utils import (
        decode_dss_signature,
        encode_dss_signature,
    )

    from pychain.crypto import CURVE_ORDER

    payment = pay(alice, bob, 5, 0)
    r, s = decode_dss_signature(bytes.fromhex(payment.signature))
    assert s <= CURVE_ORDER // 2  # signing always produces the low form
    twin = replace(payment, signature=encode_dss_signature(r, CURVE_ORDER - s).hex())
    assert twin.id == payment.id  # the twin would be the "same" transaction...
    assert not twin.has_valid_signature()  # ...so it is refused


def test_pending_pool_stays_fast_as_it_grows(chain, alice, bob):
    import time

    funded(chain, alice)
    started = time.perf_counter()
    for nonce in range(50):  # alice has exactly 50 coins
        chain.add_transaction(pay(alice, bob, 1, nonce))
    chain.add_block(valid_next_block(chain, bob))  # a block triggers a rebuild of the pool
    # Checking all signatures again for every addition would take seconds. Once each is enough.
    assert time.perf_counter() - started < 3


def test_whitespace_around_hex_is_not_accepted(alice, bob):
    payment = pay(alice, bob, 5, 0)
    for field, value in (
        ("signature", payment.signature + "\n"),
        ("signature", payment.signature[:10] + " " + payment.signature[10:]),
        ("recipient", payment.recipient + "\n"),
        ("sender", payment.sender + "\n"),
    ):
        with pytest.raises(ChainError):
            Transaction.from_dict({**payment.to_dict(), field: value})
    from pychain.crypto import verify

    spaced = payment.signature[:10] + " " + payment.signature[10:]
    assert not verify(payment.sender, spaced, payment.id.encode())
    assert not verify(None, payment.signature, b"x")
