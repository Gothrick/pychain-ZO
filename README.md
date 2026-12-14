# pychain ZO

A small blockchain written in Python. It has signed transactions, proof of work, and several nodes that talk over HTTP and agree on one chain. It is a learning project: the point is to show how the pieces fit together, not to be a real currency.

The idea comes from the "Build your own Blockchain / Cryptocurrency" section of [build-your-own-x](https://github.com/codecrafters-io/build-your-own-x). The code is my own.

![Two nodes mining, sending coins, and catching up](docs/screenshots/demo.jpg)

## What it does

- **Wallets.** A key pair on the secp256k1 curve (the one Bitcoin uses). An address is the first 40 hex digits of the SHA-256 of the public key.
- **Signed transactions.** Each one is signed with ECDSA. Amounts are whole numbers, and a per-sender counter (a nonce) stops the same payment from being replayed.
- **Blocks and proof of work.** A block is sealed by finding a nonce so its hash starts with a set number of zero bits. A Merkle root stands for the block's transactions in the hash.
- **A reward.** Each block pays 50 coins to its miner. This is the only way coins are created.
- **Validation.** Every node re-checks every block and transaction it receives. Nothing is trusted because of who sent it.
- **Consensus.** When two chains compete, a node switches to the valid one with the most total work. Payments from a dropped block go back to the pending pool.
- **Several nodes over HTTP.** Nodes pass on transactions and new blocks, and a node that was offline catches up by downloading a peer's chain.
- **A command line** for wallets, running a node, sending, mining, and looking at the chain.

## Run it

You need Python 3.10 or newer. Install it in a virtual environment:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
```

Then run the demo:

```bash
python examples/two_nodes.py
```

It starts two nodes in one process, mines, sends a payment, takes one node offline, and shows it catching up. It takes a few seconds and prints what you see in the screenshot above (the addresses and hashes change every run).

To run real nodes in two terminals (with the environment activated in each):

```bash
pychain node --port 5000 --difficulty 16 --data chain-a.json
pychain node --port 5001 --difficulty 16 --peer http://127.0.0.1:5000
```

Then, in a third:

```bash
pychain wallet new alice.pem
pychain wallet new bob.pem
pychain mine --node http://127.0.0.1:5000 --wallet alice.pem
pychain send --node http://127.0.0.1:5000 --wallet alice.pem --to $(pychain wallet address bob.pem) --amount 20
pychain mine --node http://127.0.0.1:5001 --wallet bob.pem
pychain balance --node http://127.0.0.1:5000 bob.pem
pychain chain --node http://127.0.0.1:5001
```

Every node in a network must use the same `--difficulty`; the difficulty is part of the chain's identity. Difficulty 16 takes about a second per block on a laptop. Each extra bit doubles the time.

## HTTP API

Every node serves the same 10 routes. Bodies are JSON.

| Method and path | What it does |
| --- | --- |
| `GET /status` | height, tip hash, difficulty, total work, pending count, peers |
| `GET /chain` | every block |
| `GET /pending` | transactions waiting to be mined |
| `GET /balance/<address>` | balance, balance after pending payments, next nonce |
| `GET /peers` | known peers |
| `POST /transactions` | submit a signed transaction |
| `POST /mine` | `{"miner": "<address>"}`: mine a block |
| `POST /blocks` | receive a block from a peer |
| `POST /peers` | `{"urls": [...]}`: add peers |
| `POST /sync` | download peers' chains and switch if one has more work |

## Where things are

```
pychain/
  crypto.py          hashing, key pairs, signatures
  transaction.py     a signed payment, and strict checking of untrusted input
  block.py           blocks, Merkle root, proof of work
  chain.py           the rules, the pending pool, and choosing between chains
  node.py            peers, passing things on, syncing, saving to disk
  server.py          the HTTP interface (the 10 routes above)
  wallet.py          key files
  cli.py             the `pychain` command (also `python -m pychain`)
  errors.py          the two error types: a broken rule, a misbehaving peer
examples/
  two_nodes.py       the demo above
tests/               91 automated tests (chain rules, consensus, network, CLI)
docs/screenshots/    the demo screenshot
HOW_IT_WORKS.md      a guided tour of the design
```

[HOW_IT_WORKS.md](HOW_IT_WORKS.md) walks through the design and the decisions in it.

## Tests

```bash
pip install -e ".[dev]"
pytest          # 91 tests, about 30 seconds
ruff check .    # lint
```

The tests cover tampered blocks and transactions, forged signatures, double spends, replays, forks and reorganisations, bad input and hostile peers over HTTP, nodes catching up, saving and loading, and the command line. The network tests start real servers on free local ports.

## What this is not

It is not safe to put on the internet or to hold anything of value.

- A node listens on `127.0.0.1` by default and has no authentication. Anyone who can reach it can ask it to mine, add peers (which it will then contact, so it could be pointed at other addresses on its network), or trigger a sync.
- The difficulty is fixed and chosen by hand. It does not adjust to keep block times steady.
- Peers are added by hand. There is no discovery. Peers and pending transactions are not saved: after a restart, only the chain is restored.
- There are no transaction fees.
- Chain files saved by an earlier version may not load, because the signature rules became stricter.
- A node downloads a peer's whole chain to sync and checks it while holding its lock, so a large or hostile chain can stall it for a while.
- Messages to peers are sent from background threads with no cap on how many.

## License

MIT
