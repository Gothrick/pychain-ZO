import json
import urllib.error
import urllib.request

import pytest

from pychain.errors import PeerError
from pychain.node import request_json

from .conftest import pay


def post_raw(url, body: bytes, headers=None):
    request = urllib.request.Request(url, data=body, method="POST", headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_mined_block_reaches_the_peer(start_node, alice):
    a = start_node()
    b = start_node([a.url])
    a.add_peers([b.url])
    request_json("POST", a.url + "/mine", {"miner": alice.address})
    a.wait_for_broadcasts()
    assert request_json("GET", b.url + "/status")["height"] == 1
    assert b.chain.tip.hash == a.chain.tip.hash


def test_transaction_is_passed_on_and_not_looped_forever(start_node, alice, bob):
    a = start_node()
    b = start_node([a.url])
    a.add_peers([b.url])
    request_json("POST", a.url + "/mine", {"miner": alice.address})
    a.wait_for_broadcasts()
    payment = pay(alice, bob, 5, 0)
    request_json("POST", a.url + "/transactions", payment.to_dict())
    a.wait_for_broadcasts()
    b.wait_for_broadcasts()
    assert payment.id in b.chain.pending
    answer = request_json("POST", a.url + "/transactions", payment.to_dict())
    assert answer["new"] is False


def test_node_that_missed_blocks_catches_up(start_node, alice):
    a = start_node()
    for _ in range(3):
        request_json("POST", a.url + "/mine", {"miner": alice.address})
    b = start_node()
    request_json("POST", b.url + "/peers", {"urls": [a.url]})
    assert request_json("POST", b.url + "/sync", {})["changed"] is True
    assert b.chain.height == 3


def test_a_block_ahead_of_us_triggers_a_sync(start_node, alice):
    a = start_node()
    b = start_node([a.url])
    for _ in range(3):
        a.mine(alice.address)  # b is not in a's peer list, so it hears nothing
    result = b.receive_block(a.chain.tip, a.url)
    assert result == "synced"
    assert b.chain.height == 3


def test_invalid_block_is_rejected_with_400(start_node, alice):
    a = start_node()
    block = a.chain.block_template(alice.address).mine().to_dict()
    block["nonce"] += 1
    status, body = post_raw(a.url + "/blocks", json.dumps({"block": block}).encode())
    assert status == 400 and "error" in body
    assert a.chain.height == 0


def test_bad_requests_get_clean_errors(start_node):
    a = start_node()
    assert post_raw(a.url + "/transactions", b"not json")[0] == 400
    assert post_raw(a.url + "/transactions", b"[1, 2]")[0] == 400
    assert post_raw(a.url + "/mine", b"{}")[0] == 400
    assert (
        post_raw(a.url + "/peers", json.dumps({"urls": ["file:///etc/passwd"]}).encode())[0] == 400
    )
    assert post_raw(a.url + "/peers", json.dumps({"urls": ["http://a b"]}).encode())[0] == 400
    with pytest.raises(PeerError, match="404"):
        request_json("GET", a.url + "/nothing")
    with pytest.raises(PeerError, match="400"):
        request_json("GET", a.url + "/balance/short")


def test_oversized_body_is_refused(start_node):
    a = start_node()
    try:
        status, _ = post_raw(a.url + "/transactions", b"{" + b" " * (3 * 1024 * 1024) + b"}")
        assert status == 413
    except OSError:
        pass  # the server may close the connection before the client finishes sending
    assert request_json("GET", a.url + "/status")["height"] == 0  # and the node is still fine


def test_peer_that_is_down_does_not_break_mining(start_node, alice):
    a = start_node(["http://127.0.0.1:9"])  # nothing listens on port 9
    request_json("POST", a.url + "/mine", {"miner": alice.address})
    a.wait_for_broadcasts()
    assert a.chain.height == 1


def test_chain_is_saved_and_loaded(start_node, alice, tmp_path):
    path = tmp_path / "chain.json"
    a = start_node(data_file=path)
    request_json("POST", a.url + "/mine", {"miner": alice.address})
    b = start_node(data_file=path)
    assert b.chain.height == 1
    assert b.chain.state.balance(alice.address) == 50


def test_saved_chain_with_another_difficulty_is_refused(start_node, alice, tmp_path):
    from pychain.errors import ChainError

    path = tmp_path / "chain.json"
    a = start_node(data_file=path)
    a.mine(alice.address)
    with pytest.raises(ChainError, match="difficulty"):
        start_node(difficulty=5, data_file=path)
