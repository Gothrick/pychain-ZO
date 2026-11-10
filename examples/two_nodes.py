"""Run two nodes in one process and watch them agree.

    python examples/two_nodes.py

Alice mines on node A and sends coins to Bob. Node B is offline for part of it, then comes back
and catches up. Everything happens on 127.0.0.1 with a low difficulty so it takes a second.
"""

from __future__ import annotations

import threading

from pychain.chain import Blockchain
from pychain.crypto import KeyPair
from pychain.node import Node, request_json
from pychain.server import make_server
from pychain.transaction import Transaction

DIFFICULTY = 12


def start(peers: list[str] = ()) -> tuple[Node, object]:
    server = make_server(lambda url: Node(url, Blockchain(DIFFICULTY), list(peers)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.node, server


def show(title: str, *nodes: Node) -> None:
    print(f"\n{title}")
    for name, node in zip("AB", nodes, strict=False):
        status = request_json("GET", node.url + "/status")
        print(
            f"  node {name}: height {status['height']}, tip {status['tip'][:12]}, "
            f"{status['pending']} pending"
        )


def main() -> None:
    alice, bob = KeyPair.generate(), KeyPair.generate()
    print(f"alice {alice.address}\nbob   {bob.address}")

    node_a, server_a = start()
    node_b, server_b = start([node_a.url])
    node_a.add_peers([node_b.url])
    show("two fresh nodes, only the genesis block", node_a, node_b)

    print(f"\nalice mines a block on node A (proof of work, difficulty {DIFFICULTY})")
    request_json("POST", node_a.url + "/mine", {"miner": alice.address}, timeout=120)
    node_a.wait_for_broadcasts()
    show("node B received the block from node A", node_a, node_b)

    transaction = Transaction(alice.public_key_hex, bob.address, 20, 0).signed(alice)
    request_json("POST", node_a.url + "/transactions", transaction.to_dict())
    node_a.wait_for_broadcasts()
    show("alice signed a payment of 20 to bob; both nodes hold it as pending", node_a, node_b)

    request_json("POST", node_b.url + "/mine", {"miner": bob.address}, timeout=120)
    node_b.wait_for_broadcasts()
    show("bob mines the next block on node B, which includes the payment", node_a, node_b)
    for name, who in (("alice", alice), ("bob", bob)):
        for label, node in (("A", node_a), ("B", node_b)):
            balance = request_json("GET", f"{node.url}/balance/{who.address}")["balance"]
            print(f"  {name} on node {label}: {balance} coins")

    print("\nnode B goes offline while node A mines two more blocks")
    server_b.shutdown()
    server_b.server_close()
    for _ in range(2):
        request_json("POST", node_a.url + "/mine", {"miner": alice.address}, timeout=120)
    node_a.wait_for_broadcasts()

    node_b2, server_b2 = start([node_a.url])
    node_b2.chain.replace_chain(node_b.chain.blocks)  # node B restarts with what it had saved
    show("node B is back, but behind", node_a, node_b2)
    node_b2.sync()
    show("after syncing, node B follows the chain with the most work", node_a, node_b2)

    server_a.shutdown()
    server_b2.shutdown()


if __name__ == "__main__":
    main()
