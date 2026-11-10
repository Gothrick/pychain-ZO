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
    from dataclasses import replace

    good = a.chain.block_template(alice.address).mine()
    # a nonce that does not meet the difficulty (a plain "+1" would pass one time in sixteen)
    bad = next(
        replace(good, nonce=n) for n in range(1000) if not replace(good, nonce=n).meets_difficulty()
    )
    block = bad.to_dict()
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


def test_negative_content_length_is_refused(start_node):
    import socket

    a = start_node()
    host, port = a.url[len("http://") :].split(":")
    request = b"POST /transactions HTTP/1.1\r\nHost: x\r\nContent-Length: -1\r\n\r\n{}"
    with socket.create_connection((host, int(port)), timeout=5) as connection:
        connection.sendall(request)
        reply = b""
        while chunk := connection.recv(1000):
            reply += chunk
    assert b" 400 " in reply.split(b"\r\n")[0] + b" "
    assert request_json("GET", a.url + "/status")["height"] == 0


def test_server_drops_clients_that_stall():
    from pychain.server import Handler

    assert 0 < Handler.timeout <= 30


@pytest.mark.parametrize(
    "url",
    [
        "http://" + "a" * 70 + ".com",
        "http://host:99999",
        "http://host:0",
        "http://x.y\n",
        "file:///etc/passwd",
        "http://a b",
        "http://",
        "http://host/path",
        "http://user@host",
    ],
)
def test_bad_peer_addresses_are_refused(start_node, url):
    from pychain.errors import ChainError

    a = start_node()
    with pytest.raises(ChainError):
        a.add_peers([url])


def serve_fixed(answer: bytes):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Fixed(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Fixed)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.mark.parametrize("answer", [b'{"blocks": 5}', b'{"blocks": null}', b"{}", b"[]", b"nope"])
def test_hostile_chain_answers_do_not_break_sync(start_node, alice, answer):
    hostile = serve_fixed(answer)
    try:
        a = start_node()
        a.add_peers([f"http://127.0.0.1:{hostile.server_address[1]}"])
        assert a.sync() is False
        status, body = post_raw(a.url + "/sync", b"{}")
        assert status == 200 and body["changed"] is False
    finally:
        hostile.shutdown()
        hostile.server_close()


def test_redirects_from_a_peer_are_not_followed(start_node):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    target = start_node()

    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", target.url + "/status")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(PeerError):
            request_json("GET", f"http://127.0.0.1:{server.server_address[1]}/")
    finally:
        server.shutdown()
        server.server_close()


def test_data_file_that_is_not_a_chain_gives_a_clean_error(start_node, tmp_path):
    from pychain.errors import ChainError

    path = tmp_path / "chain.json"
    path.write_text("[]")
    with pytest.raises(ChainError, match="not a saved chain"):
        start_node(data_file=path)


def test_a_chain_adopted_from_a_peer_is_saved(start_node, alice, tmp_path):
    path = tmp_path / "chain.json"
    a = start_node()
    for _ in range(2):
        a.mine(alice.address)
    b = start_node(data_file=path)
    b.add_peers([a.url])
    assert b.sync() is True
    assert start_node(data_file=path).chain.height == 2


def serve_raw(reply: bytes):
    """A fake peer that answers every connection with exactly these bytes."""
    import socketserver
    import threading

    class Raw(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.recv(65536)
            self.request.sendall(reply)

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Raw)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


BROKEN_REPLIES = [
    b"this is not http\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n10\r\nshort",
    b"HTTP/1.1 200 OK\r\n" + b"X: y\r\n" * 150 + b"\r\n{}",
    b"HTTP/1.1 200 OK\r\nContent-Length: 200000\r\n\r\n" + b"[" * 200000,
]


@pytest.mark.parametrize("reply", BROKEN_REPLIES)
def test_a_peer_that_speaks_garbage_is_a_peer_error(reply):
    fake = serve_raw(reply)
    try:
        with pytest.raises(PeerError):
            request_json("GET", f"http://127.0.0.1:{fake.server_address[1]}/", timeout=2)
    finally:
        fake.shutdown()
        fake.server_close()


def test_one_garbage_peer_does_not_stop_syncing_from_the_others(start_node, alice):
    good = start_node()
    for _ in range(2):
        good.mine(alice.address)
    fake = serve_raw(BROKEN_REPLIES[0])
    try:
        node = start_node()
        node.add_peers([f"http://127.0.0.1:{fake.server_address[1]}", good.url])
        assert node.sync() is True
        assert node.chain.height == 2
    finally:
        fake.shutdown()
        fake.server_close()


def test_a_bad_address_in_a_list_adds_none_of_them(start_node):
    from pychain.errors import ChainError

    a = start_node()
    with pytest.raises(ChainError):
        a.add_peers(["http://good.example:80", "nonsense"])
    assert a.peers == set()
