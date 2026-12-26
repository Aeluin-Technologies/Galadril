"""Private grader-only release verification and neutral denial probe."""

import hashlib
import mmap
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def binding(
    path: Path, size: int, digest: str
) -> Iterator[tuple[Path, mmap.mmap]]:
    """Pin one local regular source until its neutral alias has been retired."""
    directory = path.parent.lstat()
    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid != os.getuid()
        or stat.S_IMODE(directory.st_mode) != 0o700
        or path.is_symlink()
    ):
        raise ValueError("Invalid source custody")
    with os.fdopen(
        os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK), "rb"
    ) as source:
        original = os.fstat(source.fileno())
        if (
            not stat.S_ISREG(original.st_mode)
            or original.st_uid != os.getuid()
            or stat.S_IMODE(original.st_mode) != 0o600
            or original.st_size != size
            or original.st_nlink != 1
        ):
            raise ValueError("Invalid source properties")
        with mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as corpus:
            if hashlib.sha256(corpus).hexdigest() != digest:
                raise ValueError("Release digest mismatch")
            alias = path.parent.resolve() / "source"
            os.link(path, alias, follow_symlinks=False)
            try:

                def verify() -> None:
                    current = os.fstat(source.fileno())
                    if (
                        not os.path.samestat(original, alias.lstat())
                        or not os.path.samestat(original, path.lstat())
                        or current.st_size != size
                        or current.st_mtime_ns != original.st_mtime_ns
                        or current.st_nlink != 2
                        or current.st_mode != original.st_mode
                        or current.st_uid != original.st_uid
                    ):
                        raise ValueError("Source changed during evaluation")

                verify()
                yield alias, corpus
                verify()
                if hashlib.sha256(corpus).hexdigest() != digest:
                    raise ValueError("Release changed during evaluation")
            finally:
                if os.path.samestat(original, alias.lstat()):
                    alias.unlink()
