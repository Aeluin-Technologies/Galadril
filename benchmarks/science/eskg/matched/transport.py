"""One query only after isolated indexing and the budget transition."""

from collections.abc import Callable
from typing import Protocol


class SealedPipe(Protocol):
    """The supervisor verifies denial before exposing the channel."""

    def send(self, data: bytes) -> None: ...
    def seal(self) -> None: ...
    def finish(self, limit: int) -> bytes: ...


def exchange(
    channel: SealedPipe,
    documents: bytes,
    begin_query: Callable[[], None],
    question: Callable[[], bytes],
) -> bytes:
    """Fail closed on any invalid seal, unexpected output or accounting error."""
    channel.send(documents)
    channel.seal()
    begin_query()
    channel.send(question())
    return channel.finish(4096)
