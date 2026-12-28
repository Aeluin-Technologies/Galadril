"""Descriptor-relative access to private benchmark files on POSIX hosts."""

import errno
import os
import stat
import sys
from collections.abc import Generator
from contextlib import contextmanager
from io import BufferedReader, BufferedWriter
from pathlib import Path

_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _component(name: str) -> str:
    component = os.path.basename(name)
    if component != name or component in {"", ".", ".."}:
        raise ValueError("Invalid benchmark file component")
    return component


@contextmanager
def directory(
    path: Path, *, create: bool = False, root: Path | None = None
) -> Generator[int]:
    """Hold the selected directory across renames and optionally create it.

    Parent steps and symlinks are rejected before following them. macOS
    system temporary paths use the fixed physical prefix under /private.
    The caller owns the choice of absolute directory or working directory.
    """
    if root is not None and not path.is_relative_to(root):
        raise ValueError("File outside the reference directory")
    if root is not None and root == Path.cwd():
        # The sandbox can read its working directory but not its ancestors.
        anchor = "."
        parts = path.relative_to(root).parts
    else:
        anchor = "/"
        parts = path.absolute().parts[1:]
        if sys.platform == "darwin" and parts[:1] in (("var",), ("tmp",)):
            parts = ("private", *parts)
    if ".." in parts:
        raise ValueError("Unexpected parent step")
    descriptor = os.open(anchor, _DIRECTORY)
    try:
        for part in parts:
            name = _component(part)
            if create:
                try:
                    os.mkdir(name, mode=0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
            try:
                child = os.open(name, _DIRECTORY, dir_fd=descriptor)
            except OSError as error:
                if error.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise ValueError("Invalid benchmark directory") from error
                raise
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


@contextmanager
def regular_reader(
    path: Path, *, root: Path | None = None
) -> Generator[BufferedReader]:
    """Open one regular binary file, rejecting parent steps and links.

    A sandbox can start inside its read-only checkout when its host
    ancestors are inaccessible. All other walks start at the filesystem root.
    """
    if not path.name:
        raise ValueError("Missing benchmark file name")
    *parents, leaf = path.absolute().parts
    name = _component(leaf)
    with directory(Path(*parents), root=root) as parent:
        if not stat.S_ISREG(
            os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode
        ):
            raise ValueError("Expected a regular benchmark file")
        descriptor = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
        )
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Expected a regular benchmark file")
        yield stream


@contextmanager
def exclusive_writer(path: Path) -> Generator[BufferedWriter]:
    """Create one private output without following links or replacing files."""
    name = _component(path.name)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with directory(path.parent, create=True) as parent:
        descriptor = os.open(name, flags, 0o600, dir_fd=parent)
    with os.fdopen(descriptor, "wb") as stream:
        yield stream
