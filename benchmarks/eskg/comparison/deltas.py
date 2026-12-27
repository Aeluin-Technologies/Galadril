"""Translate the sealed finite input states into typed insert/delete events."""

from collections.abc import Iterator

from eskg.comparison.corpus import Frame


def changes(
    previous: Frame | None, current: Frame
) -> Iterator[tuple[str, int, int, int]]:
    """Emit one initial context and exact signed edge changes per history."""
    if previous is None:
        yield ("insert", 0, 0, 2)
    prior = (previous.edge, previous.opposed) if previous else (0, 0)
    target = (current.edge, current.opposed)
    for action, old, new in (
        ("delete", prior, target),
        ("insert", target, prior),
    ):
        for sign, (left, right) in enumerate(zip(old, new, strict=True)):
            removed = left & ~right
            for pair in range(16):
                if removed & (1 << pair):
                    yield action, pair // 4, pair % 4, sign
