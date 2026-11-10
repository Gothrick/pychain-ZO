import threading

import pytest

from pychain.chain import Blockchain
from pychain.crypto import KeyPair
from pychain.node import Node
from pychain.server import make_server
from pychain.transaction import Transaction

DIFFICULTY = 4  # low, so tests mine in milliseconds


@pytest.fixture
def alice():
    return KeyPair.generate()


@pytest.fixture
def bob():
    return KeyPair.generate()


@pytest.fixture
def chain():
    return Blockchain(DIFFICULTY)


def pay(sender: KeyPair, recipient: KeyPair | str, amount: int, nonce: int) -> Transaction:
    address = recipient if isinstance(recipient, str) else recipient.address
    return Transaction(sender.public_key_hex, address, amount, nonce).signed(sender)


@pytest.fixture
def start_node():
    """Start real HTTP nodes on free ports; they are shut down after the test."""
    started = []

    def start(peers=(), difficulty=DIFFICULTY, data_file=None):
        server = make_server(
            lambda url: Node(url, Blockchain(difficulty), list(peers), data_file, timeout=5)
        )
        threading.Thread(target=server.serve_forever, daemon=True).start()
        started.append(server)
        return server.node

    yield start
    for server in started:
        server.shutdown()
        server.server_close()
