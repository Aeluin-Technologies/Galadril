"""Descriptor-relative access to private benchmark files on POSIX hosts."""

import errno
import os
import stat
import sys
from collections.abc import Generator
from contextlib import contextmanager
from io import BufferedReader, BufferedWriter
from pathlib import Path
from secrets import token_hex
from shutil import rmtree
from uuid import UUID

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


def _scratch_root() -> Path:
    """Bind the runner's 32-hex action identifier to this Bazel execroot."""
    candidate = os.environ.get("TEST_TMPDIR", "")
    runfiles = Path.cwd().parent
    if runfiles.suffix == ".runfiles" and len(candidate) >= 32:
        identifier = UUID(hex=candidate[-32:]).hex
        for ancestor in runfiles.parents:
            if (
                ancestor.name == "bin"
                and ancestor.parent.parent.name == "bazel-out"
            ):
                root = ancestor.parent.parent.parent / "_tmp" / identifier
                if candidate == str(root):
                    return root
                break
    raise ValueError("Scratch directory outside this Bazel action layout")


@contextmanager
def worker_scratch() -> Generator[str]:
    """Allocate and remove private scratch relative to the runner directory.

    Only the qualified BuildBuddy layout is supported. The test runner
    controls the action ID and its execroot. Never fall back to TMPDIR.
    Reject links during descent and remove only the fresh random child.
    """
    root = _scratch_root()
    with directory(root) as parent:
        name = "worker-" + token_hex(16)
        os.mkdir(name, 0o700, dir_fd=parent)
        try:
            yield str(root / name)
        finally:
            rmtree(name, dir_fd=parent)


def _require_private(descriptor: int) -> None:
    if descriptor < 3 or descriptor > 2**31 - 1:
        raise ValueError("Reserved or invalid worker descriptor")
    info = os.fstat(descriptor)
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise ValueError("Expected a private worker directory")


def worker_descriptor() -> int:
    """Borrow the single private directory passed by the trusted launcher.

    An environment value alone grants no filesystem access. The parent
    supplies the open descriptor via pass_fds. Stop further inheritance.
    """
    raw = os.environ.get("GALADRIL_WORKER_FD", "")
    if not 1 <= len(raw) <= 10 or not raw.isascii() or not raw.isdecimal():
        raise ValueError("Expected decimal worker descriptor")
    descriptor = int(raw)
    if raw != str(descriptor):
        raise ValueError("Noncanonical worker descriptor")
    _require_private(descriptor)
    os.set_inheritable(descriptor, False)
    return descriptor


@contextmanager
def worker_writer(descriptor: int, name: str) -> Generator[BufferedWriter]:
    """Create one new leaf relative to the original private directory."""
    _require_private(descriptor)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    child = os.open(_component(name), flags, 0o600, dir_fd=descriptor)
    with os.fdopen(child, "wb") as stream:
        yield stream
