# How pychain ZO works

A guided tour of the code, in the order a transaction travels: key, transaction, block, chain, network.

## 1. Keys and addresses (`crypto.py`)

A wallet is a private key on the secp256k1 curve. The public key, written as 33 bytes (66 hex digits), lets anyone check a signature. The address is the first 40 hex digits of the SHA-256 of the public key.

Why hash the key? The address is shorter, and a public key only appears on the chain when its owner first spends.

The `cryptography` library does the maths. This module wraps it in `sign` and `verify`, and `verify` returns `False` instead of raising on bad input.

## 2. Transactions (`transaction.py`)

A transaction has a sender (a public key), a recipient (an address), an amount, a nonce, and a signature. The **id** is the SHA-256 of the canonical JSON of the first four fields: sorted keys, no spaces, so every machine produces the same bytes. The sender signs the id. The signature is not part of the id, so a signature must have exactly one valid form: every ECDSA signature `(r, s)` has a twin `(r, n - s)` that also verifies, and anyone could swap one for the other without the key. Signing always produces the low `s`, and `verify` rejects the twin and any non-standard encoding.

- **Nonce.** The number of transactions the sender has already made. A transaction is only valid when its nonce is exactly the sender's next one. That is what stops someone replaying an old payment, and it also orders a sender's payments.
- **Whole numbers only.** Amounts are integers from 1 to 10^12. There is no floating point, so no rounding errors.
- **`from_dict` is strict.** Anything that arrives over the network is checked: types, ranges, hex shapes. `True` is not accepted as the number 1, which Python would otherwise allow.

The reward a miner receives is a transaction too, with the sender `"coinbase"`. It has no signature and is only allowed as the first transaction of a block.

## 3. Blocks and proof of work (`block.py`)

A block has an index, a timestamp, the hash of the previous block, a list of transactions, a difficulty, and a nonce.

The block's hash covers its header, and the header holds a **Merkle root** in place of the transactions. The root is built by hashing transaction ids in pairs, then hashing the results in pairs, until one hash is left. Changing any transaction changes the root, so it changes the block hash.

**Proof of work** is the rule that the block's hash, read as a 256-bit number, must start with `difficulty` zero bits. There is no way to aim for that, so a miner tries nonce after nonce until one fits. Each extra bit of difficulty doubles the expected number of tries. Checking the proof of work takes one hash (checking the signatures inside the block takes more).

The Merkle root is worked out once before the search starts, so each attempt costs a single hash.

## 4. The chain and its rules (`chain.py`)

`Blockchain.check_block` is the heart of the project. A block is valid only if all of these hold:

1. Its index is the previous index plus one.
2. It names the previous block's hash.
3. Its difficulty is the chain's difficulty, and its hash meets it.
4. Its timestamp is not older than the previous block's and not more than 2 hours in the future.
5. It has 1 to 100 transactions, with no repeats.
6. The first is the reward: 50 coins, with the block index as its nonce. (The nonce makes each reward unique, so two rewards to the same miner do not share an id.)
7. Every other transaction is valid against the state so far: a good signature, the right nonce, enough coins.

The **state** is just two dictionaries, balances and nonces. A block is checked against a copy, and the copy only replaces the real state if everything passes, so a rejected block changes nothing.

**The pending pool.** A new transaction is checked against the state *after* the pending ones, not the confirmed state. That is how a double spend is caught before it reaches a block: the second payment of the same coins fails because the first has already used them. That state is kept up to date as transactions arrive, and each signature is verified once, when the transaction is accepted. (An earlier version replayed the whole pool for every new transaction, which got slow quickly. The pool is also capped at 1000.) After a block or a chain switch the pool is rebuilt, checking only nonces and balances.

**The genesis block** is the same on every node. It is exempt from proof of work. Its difficulty is part of the chain, so nodes with different difficulties have different genesis blocks and refuse each other's chains.

## 5. Choosing between chains (`chain.py`)

Two miners can find a block at about the same time, which gives two chains that both look fine. The rule is: **switch to a valid chain only if it has strictly more total work.** Work is the sum of 2^difficulty over its blocks. With a fixed difficulty that means the longer chain, and a tie keeps the current one.

`replace_chain` checks the whole new chain from the genesis block before it touches anything. If it switches, payments that were in the dropped blocks go back to the pending pool, as long as they are still valid on the new chain. A payment that cannot be valid there (its sender never earned the coins on the winning chain) is dropped.

This is why a payment is only "final" after a few more blocks are built on top of it: a longer chain could still replace it.

## 6. Nodes and the network (`node.py`, `server.py`)

A `Node` is a `Blockchain`, a set of peers, and a lock. One lock guards the chain, because the HTTP server handles each request in its own thread.

- **Mining does not hold the lock.** The node takes a block template under the lock, releases it for the proof of work, then takes it again to add the block. A long mining job does not freeze the node. If another block arrived in the meantime, the add fails with a clear message.
- **Passing things on.** A new transaction or block is sent to every peer in a background thread. A peer that is down is skipped. A transaction is only passed on if it was new, and a block only if it was added, so messages do not bounce between nodes forever.
- **A block that does not fit.** If a peer announces a block that is ahead of ours but does not connect, we missed something. The node downloads the sender's whole chain and applies the work rule.
- **Peer addresses** must be `http://host` or `http://host:port` with a valid host name and a port from 1 to 65535. Anything else (`file://`, paths, user names, spaces, a trailing newline) is refused. Redirects from a peer are not followed. Loopback and private addresses are allowed, which the README lists as a limit.
- **Saving.** With `--data`, the chain is written to a file after every change, through a temporary file and a rename, so a crash never leaves half a file. On start the saved chain is validated like any other chain. Peers and pending transactions are not saved.

`server.py` is a small `http.server` handler. Bodies are limited to 2 MB and a negative length is refused, a client that stalls is dropped after 10 seconds, malformed input gets a 400 with a message, and a bug gets a plain 500 that does not reveal details.

## 7. What I chose not to build

- Difficulty adjustment, so the difficulty is set by hand.
- Peer discovery, so peers are added by hand.
- Fees, and choosing transactions by fee.
- Authentication on the HTTP API.
- Pruning and efficient chain download. A sync downloads the whole chain.

Each of these is a good next step, and none changes the core ideas above.
