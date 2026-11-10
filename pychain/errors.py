class ChainError(ValueError):
    """A transaction, block, or chain that breaks the rules. The message says which rule."""


class PeerError(RuntimeError):
    """Another node could not be reached, or answered with something unusable."""
