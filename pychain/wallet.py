"""Wallet files: a private key saved on disk, used to sign transactions."""

from __future__ import annotations

import os
from pathlib import Path

from .crypto import KeyPair
from .errors import ChainError


def create_wallet(path: Path) -> KeyPair:
    """Make a new key and save it. Refuses to overwrite an existing file: that would lose coins."""
    keypair = KeyPair.generate()
    try:
        # O_EXCL fails if the file exists, so an existing wallet can never be replaced by accident.
        descriptor = os.open(
            path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600
        )
    except FileExistsError:
        raise ChainError(f"{path} already exists; it was not overwritten") from None
    with os.fdopen(descriptor, "wb") as file:
        file.write(keypair.to_pem())
    return keypair


def load_wallet(path: Path) -> KeyPair:
    try:
        return KeyPair.from_pem(path.read_bytes())
    except FileNotFoundError:
        raise ChainError(f"no wallet at {path}; make one with: pychain wallet new {path}") from None
    except (ValueError, TypeError):
        raise ChainError(f"{path} is not a valid wallet file") from None
