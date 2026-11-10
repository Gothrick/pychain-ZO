"""The `pychain` command line: wallets, running a node, and talking to one."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .chain import Blockchain
from .crypto import is_address
from .errors import ChainError, PeerError
from .node import Node, request_json
from .server import Handler, make_server
from .transaction import Transaction
from .wallet import create_wallet, load_wallet

DEFAULT_NODE = "http://127.0.0.1:5000"


def _print(data: object) -> None:
    print(json.dumps(data, indent=2))


def cmd_wallet_new(args: argparse.Namespace) -> None:
    keypair = create_wallet(Path(args.file))
    print(f"wallet saved to {args.file} (keep this file private: it holds the key)")
    print(f"address: {keypair.address}")


def cmd_wallet_address(args: argparse.Namespace) -> None:
    print(load_wallet(Path(args.file)).address)


def cmd_node(args: argparse.Namespace) -> None:
    data_file = Path(args.data) if args.data else None

    def build(url: str) -> Node:
        return Node(url, Blockchain(args.difficulty), args.peer or [], data_file)

    server = make_server(build, args.host, args.port)
    Handler.verbose = args.verbose
    node: Node = server.node  # type: ignore[attr-defined]
    for peer in sorted(node.peers):
        try:
            node.connect(peer)
        except (PeerError, ChainError) as error:
            print(f"could not reach {peer}: {error}", file=sys.stderr)
    print(f"node running at {node.url} (difficulty {args.difficulty}, height {node.chain.height})")
    print("press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()


def cmd_send(args: argparse.Namespace) -> None:
    keypair = load_wallet(Path(args.wallet))
    if not is_address(args.to):
        raise ChainError("the recipient must be a 40-digit hex address")
    nonce = request_json("GET", f"{args.node}/balance/{keypair.address}")["next_nonce"]
    transaction = Transaction(keypair.public_key_hex, args.to, args.amount, nonce).signed(keypair)
    answer = request_json("POST", f"{args.node}/transactions", transaction.to_dict())
    print(f"sent {args.amount} coins to {args.to}")
    print(f"transaction {answer['id']} is pending until a block is mined")


def cmd_mine(args: argparse.Namespace) -> None:
    address = args.to or load_wallet(Path(args.wallet)).address
    print("mining...")
    block = request_json("POST", f"{args.node}/mine", {"miner": address}, timeout=3600)["block"]
    count = len(block["transactions"])
    print(f"mined block {block['index']} ({count} transactions, nonce {block['nonce']})")
    print(f"hash {block['hash']}")


def cmd_balance(args: argparse.Namespace) -> None:
    address = args.address
    if not is_address(address):
        address = load_wallet(Path(address)).address
    account = request_json("GET", f"{args.node}/balance/{address}")
    print(f"address {account['address']}")
    print(
        f"balance {account['balance']} (after pending transactions: {account['pending_balance']})"
    )


def cmd_chain(args: argparse.Namespace) -> None:
    for block in request_json("GET", f"{args.node}/chain")["blocks"]:
        print(f"#{block['index']:<4} {block['hash'][:16]}  {len(block['transactions'])} tx")


def cmd_status(args: argparse.Namespace) -> None:
    _print(request_json("GET", f"{args.node}/status"))


def cmd_peers(args: argparse.Namespace) -> None:
    if args.add:
        _print(request_json("POST", f"{args.node}/peers", {"urls": args.add}))
        print("syncing with peers...")
        _print(request_json("POST", f"{args.node}/sync", {}, timeout=60))
    else:
        _print(request_json("GET", f"{args.node}/peers"))


def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pychain", description="A small blockchain in Python.")
    commands = parser.add_subparsers(dest="command", required=True)

    def with_node(sub: argparse.ArgumentParser) -> argparse.ArgumentParser:
        sub.add_argument(
            "--node", default=DEFAULT_NODE, help=f"node to talk to (default {DEFAULT_NODE})"
        )
        return sub

    wallet = commands.add_parser("wallet", help="create a wallet or show its address")
    wallet_commands = wallet.add_subparsers(dest="wallet_command", required=True)
    new = wallet_commands.add_parser("new", help="create a wallet file")
    new.add_argument("file")
    new.set_defaults(run=cmd_wallet_new)
    address = wallet_commands.add_parser("address", help="print a wallet's address")
    address.add_argument("file")
    address.set_defaults(run=cmd_wallet_address)

    node = commands.add_parser("node", help="run a node")
    node.add_argument(
        "--host", default="127.0.0.1", help="interface to listen on (default 127.0.0.1)"
    )
    node.add_argument("--port", type=int, default=5000)
    node.add_argument(
        "--difficulty", type=int, default=16, help="leading zero bits required (default 16)"
    )
    node.add_argument("--peer", action="append", help="another node, like http://127.0.0.1:5001")
    node.add_argument("--data", help="file to save the chain in, so it survives a restart")
    node.add_argument("--verbose", action="store_true", help="log every request")
    node.set_defaults(run=cmd_node)

    send = with_node(commands.add_parser("send", help="send coins"))
    send.add_argument("--wallet", required=True, help="your wallet file")
    send.add_argument("--to", required=True, help="recipient address")
    send.add_argument("--amount", type=positive_int, required=True)
    send.set_defaults(run=cmd_send)

    mine = with_node(commands.add_parser("mine", help="mine a block on a node"))
    mine.add_argument("--wallet", help="wallet that receives the reward")
    mine.add_argument("--to", help="or an address that receives the reward")
    mine.set_defaults(run=cmd_mine)

    balance = with_node(commands.add_parser("balance", help="show a balance"))
    balance.add_argument("address", help="an address, or a wallet file")
    balance.set_defaults(run=cmd_balance)

    chain = with_node(commands.add_parser("chain", help="list the blocks"))
    chain.set_defaults(run=cmd_chain)

    status = with_node(commands.add_parser("status", help="show a node's status"))
    status.set_defaults(run=cmd_status)

    peers = with_node(commands.add_parser("peers", help="list peers, or add some"))
    peers.add_argument("--add", action="append", help="a peer to add")
    peers.set_defaults(run=cmd_peers)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "mine" and not (args.wallet or args.to):
        parser.error("give --wallet or --to")
    try:
        args.run(args)
    except (ChainError, PeerError, ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
