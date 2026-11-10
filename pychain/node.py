"""A node: a blockchain plus a list of peers, kept in step by sending and receiving blocks.

Nodes talk to each other over HTTP and JSON. There is no central server: each node checks
everything it receives, and when two chains compete, the one with more work wins.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

from .block import Block
from .chain import Blockchain
from .errors import ChainError, PeerError
from .transaction import Transaction

HOST_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
PEER_URL = re.compile(rf"https?://({HOST_LABEL}(?:\.{HOST_LABEL})*)(?::([0-9]{{1,5}}))?")
MAX_PEERS = 32
MAX_RESPONSE_BYTES = 32 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a peer must not be able to send us to some other address


OPENER = urllib.request.build_opener(_NoRedirect)


def is_peer_url(url: str) -> bool:
    match = PEER_URL.fullmatch(url)
    if not match or len(match.group(1)) > 253:
        return False
    return match.group(2) is None or 1 <= int(match.group(2)) <= 65535


def request_json(method: str, url: str, payload: object = None, timeout: float = 3.0) -> dict:
    """Call another node (or any JSON service) and return its answer as a dict."""
    body = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        url, data=body, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with OPENER.open(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        try:
            message = json.loads(error.read(10_000)).get("error", error.reason)
        except (ValueError, AttributeError):
            message = error.reason
        raise PeerError(f"{url} answered {error.code}: {message}") from None
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as error:
        # ValueError also covers addresses the URL library cannot encode
        raise PeerError(f"cannot reach {url}: {getattr(error, 'reason', error)}") from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise PeerError(f"{url} sent a response that is too large")
    try:
        answer = json.loads(raw)
    except (ValueError, RecursionError):
        raise PeerError(f"{url} did not answer with JSON") from None
    if not isinstance(answer, dict):
        raise PeerError(f"{url} did not answer with a JSON object")
    return answer


class Node:
    def __init__(
        self,
        url: str,
        chain: Blockchain,
        peers: tuple[str, ...] | list[str] = (),
        data_file: Path | None = None,
        timeout: float = 3.0,
    ) -> None:
        self.url = url.rstrip("/")
        self.chain = chain
        self.peers: set[str] = set()
        self.data_file = data_file
        self.timeout = timeout
        self.lock = threading.RLock()  # guards the chain and the peer list
        self._workers: list[threading.Thread] = []
        self.add_peers(list(peers))
        if data_file and data_file.is_file():
            self._load()

    # --- saving and loading ----------------------------------------------------------------

    def _load(self) -> None:
        assert self.data_file is not None
        data = json.loads(self.data_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("blocks", []), list):
            raise ChainError(f"{self.data_file} is not a saved chain")
        if data.get("difficulty") != self.chain.difficulty:
            raise ChainError(
                f"{self.data_file} was saved with difficulty {data.get('difficulty')}, "
                f"but this node uses {self.chain.difficulty}"
            )
        blocks = [Block.from_dict(item) for item in data.get("blocks", [])]
        self.chain.replace_chain(blocks)

    def _save(self) -> None:
        if self.data_file is None:
            return
        temporary = self.data_file.with_name(self.data_file.name + ".tmp")
        temporary.write_text(json.dumps(self.chain.to_dict()), encoding="utf-8")
        os.replace(temporary, self.data_file)  # never leaves a half-written file

    # --- what this node reports ------------------------------------------------------------

    def status(self) -> dict:
        with self.lock:
            return {
                "url": self.url,
                "height": self.chain.height,
                "tip": self.chain.tip.hash,
                "difficulty": self.chain.difficulty,
                "total_work": self.chain.total_work(),
                "pending": len(self.chain.pending),
                "peers": sorted(self.peers),
            }

    def account(self, address: str) -> dict:
        with self.lock:
            pending = self.chain.pending_state()
            return {
                "address": address,
                "balance": self.chain.state.balance(address),
                "pending_balance": pending.balance(address),
                "next_nonce": pending.next_nonce(address),
            }

    # --- peers -------------------------------------------------------------------------

    def add_peers(self, urls: list[str]) -> list[str]:
        """Remember other nodes. Only plain http(s)://host[:port] addresses are accepted."""
        urls = [str(url).rstrip("/") for url in urls]
        for url in urls:  # check them all first, so a bad one adds none
            if not is_peer_url(url):
                raise ChainError(f"'{url}' is not a node address like http://host:port")
        added = []
        with self.lock:
            for url in urls:
                if url == self.url or url in self.peers:
                    continue
                if len(self.peers) >= MAX_PEERS:
                    raise ChainError("too many peers")
                self.peers.add(url)
                added.append(url)
        return added

    def connect(self, peer_url: str) -> bool:
        """Introduce this node to a peer, then catch up with its chain."""
        self.add_peers([peer_url])
        request_json("POST", f"{peer_url.rstrip('/')}/peers", {"urls": [self.url]}, self.timeout)
        return self.sync_from(peer_url.rstrip("/"))

    # --- sending to peers ------------------------------------------------------------------

    def _broadcast(self, path: str, payload: dict, exclude: str | None = None) -> None:
        """Send something to every peer in the background. A peer that is down is skipped."""
        with self.lock:
            targets = [peer for peer in self.peers if peer != exclude]

        def send_all() -> None:
            for peer in targets:
                try:
                    request_json("POST", peer + path, payload, self.timeout)
                except PeerError:
                    pass

        worker = threading.Thread(target=send_all, daemon=True)
        self._workers = [w for w in self._workers if w.is_alive()] + [worker]
        worker.start()

    def wait_for_broadcasts(self, timeout: float = 5.0) -> None:
        """Wait until messages to peers have been sent (used by tests and the demo)."""
        for worker in list(self._workers):
            worker.join(timeout)

    # --- transactions and blocks ---------------------------------------------------------

    def submit_transaction(self, transaction: Transaction) -> bool:
        """Accept a transaction and pass it on. Returns False if this node already had it."""
        with self.lock:
            added = self.chain.add_transaction(transaction)
        if added:
            self._broadcast("/transactions", transaction.to_dict())
        return added

    def mine(self, miner_address: str) -> Block:
        """Mine the next block. The lock is not held while mining, so the node stays responsive."""
        with self.lock:
            template = self.chain.block_template(miner_address)
        block = template.mine()
        with self.lock:
            try:
                self.chain.add_block(block)
            except ChainError as error:
                raise ChainError(
                    f"the block was not added ({error}): another block was probably found "
                    "first, so try again"
                ) from None
            self._save()
        self._broadcast("/blocks", {"block": block.to_dict(), "from": self.url})
        return block

    def receive_block(self, block: Block, sender: str | None = None) -> str:
        """Handle a block announced by a peer. Returns "added", "known", "synced", or "ignored"."""
        with self.lock:
            if block.index <= self.chain.height:
                known = self.chain.blocks[block.index].hash == block.hash
                return "known" if known else "ignored"
            if block.index == self.chain.height + 1 and block.previous_hash == self.chain.tip.hash:
                self.chain.add_block(block)  # raises ChainError if it breaks a rule
                self._save()
                added = True
            else:
                added = False
        if added:
            self._broadcast("/blocks", {"block": block.to_dict(), "from": self.url}, exclude=sender)
            return "added"
        # The block is ahead of ours but does not fit: we missed some, so ask the sender for all.
        with self.lock:
            known_peer = sender is not None and sender in self.peers
        if known_peer and self.sync_from(sender):  # type: ignore[arg-type]
            return "synced"
        return "ignored"

    def sync_from(self, peer_url: str) -> bool:
        """Download a peer's chain and switch to it if it is valid and has more work."""
        answer = request_json("GET", peer_url + "/chain", timeout=self.timeout)
        items = answer.get("blocks")
        if not isinstance(items, list):
            raise PeerError(f"{peer_url} did not send a list of blocks")
        blocks = [Block.from_dict(item) for item in items]
        with self.lock:
            replaced = self.chain.replace_chain(blocks)
            if replaced:
                self._save()
        return replaced

    def sync(self) -> bool:
        """Ask every peer for its chain. Returns whether ours changed."""
        with self.lock:
            peers = sorted(self.peers)
        changed = False
        for peer in peers:
            try:
                changed = self.sync_from(peer) or changed
            except (PeerError, ChainError):
                continue  # an unreachable or misbehaving peer does not stop the others
        return changed
