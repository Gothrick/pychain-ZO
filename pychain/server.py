"""The HTTP interface of a node: the endpoints other nodes and wallets talk to."""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .block import Block
from .crypto import is_address
from .errors import ChainError, PeerError
from .node import Node
from .transaction import Transaction

MAX_BODY_BYTES = 2 * 1024 * 1024


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class Handler(BaseHTTPRequestHandler):
    server_version = "pychain"
    timeout = 10  # seconds a client may stall before the connection is dropped
    verbose = False

    @property
    def node(self) -> Node:
        return self.server.node  # type: ignore[attr-defined]

    # --- plumbing --------------------------------------------------------------------------

    def log_message(self, format: str, *args: object) -> None:
        if self.verbose:
            sys.stderr.write(f"[{self.node.url}] {format % args}\n")

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ApiError(400, "invalid Content-Length") from None
        if length < 0:
            raise ApiError(400, "invalid Content-Length")
        if length > MAX_BODY_BYTES:
            raise ApiError(413, "the request body is too large")
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            raise ApiError(400, "the request body is not valid JSON") from None
        if not isinstance(data, dict):
            raise ApiError(400, "the request body must be a JSON object")
        return data

    def _handle(self, method: str) -> None:
        try:
            self._send(*self._route(method, self.path.split("?", 1)[0]))
        except ApiError as error:
            self._send(error.status, {"error": str(error)})
        except ChainError as error:
            self._send(400, {"error": str(error)})
        except PeerError as error:
            self._send(502, {"error": str(error)})
        except Exception:  # a bug must not kill the server or leak details to the client
            self.log_error("unexpected error while handling %s %s", method, self.path)
            self._send(500, {"error": "internal error"})

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    # --- the endpoints ---------------------------------------------------------------------

    def _route(self, method: str, path: str) -> tuple[int, dict]:
        node = self.node
        if method == "GET":
            if path == "/status":
                return 200, node.status()
            if path == "/chain":
                with node.lock:
                    return 200, {**node.chain.to_dict(), "length": len(node.chain.blocks)}
            if path == "/pending":
                with node.lock:
                    return 200, {"transactions": [t.to_dict() for t in node.chain.pending.values()]}
            if path == "/peers":
                return 200, {"peers": node.status()["peers"]}
            if path.startswith("/balance/"):
                address = path[len("/balance/") :]
                if not is_address(address):
                    raise ApiError(400, "the address must be 40 hex digits")
                return 200, node.account(address)
        elif method == "POST":
            if path == "/transactions":
                transaction = Transaction.from_dict(self._read_json())
                added = node.submit_transaction(transaction)
                return (201 if added else 200), {"id": transaction.id, "new": added}
            if path == "/mine":
                miner = self._read_json().get("miner")
                if not is_address(miner):
                    raise ApiError(400, 'send {"miner": "<your address>"}')
                return 201, {"block": node.mine(miner).to_dict()}
            if path == "/blocks":
                data = self._read_json()
                sender = data.get("from")
                result = node.receive_block(
                    Block.from_dict(data.get("block")), sender if isinstance(sender, str) else None
                )
                return 200, {"result": result}
            if path == "/peers":
                urls = self._read_json().get("urls")
                if not isinstance(urls, list):
                    raise ApiError(400, 'send {"urls": ["http://host:port", ...]}')
                return 200, {"added": node.add_peers(urls)}
            if path == "/sync":
                return 200, {"changed": node.sync(), "height": node.chain.height}
        raise ApiError(404, "not found")


def make_server(node_factory, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    """Create a server. node_factory(url) builds the Node once the real port is known."""
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.node = node_factory(f"http://{host}:{server.server_address[1]}")  # type: ignore[attr-defined]
    return server
