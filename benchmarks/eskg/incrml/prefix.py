"""A partial release is for bounded schema discovery only."""

import io
import lzma
import re
import tarfile

from eskg.incrml.inventory import regular_files
from eskg.incrml.probe import structure

LIMIT = 32 << 20


def preview(prefix: bytes) -> list[str]:
    """Fail if early archive members prevent reaching the first KMI schema."""
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=192 << 20)
    body = decoder.decompress(prefix, max_length=64 << 20)
    with tarfile.open(fileobj=io.BytesIO(body), mode="r|") as archive:
        for member in regular_files(archive):
            if re.fullmatch(
                r"KMI-CHANGE/data/shared/[0-9T:-]{19}", member.name
            ):
                reader = archive.extractfile(member)
                if reader is None:
                    raise ValueError("Unreadable source")
                with reader:
                    return structure(reader.read(65536))
            if member.size > len(body) - member.offset_data:
                break
    raise ValueError("First source is outside the bounded archive prefix")


def layout(prefix: bytes) -> list[str]:
    """Report only early archive member names, including the first large payload."""
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=192 << 20)
    body = decoder.decompress(prefix, max_length=16 << 20)
    names: list[str] = []
    with tarfile.open(fileobj=io.BytesIO(body), mode="r|") as archive:
        for member in regular_files(archive):
            if re.fullmatch(r"[a-zA-Z0-9_./:+ -]{1,200}", member.name):
                names.append(member.name)
            if len(
                names
            ) >= 16 or member.offset_data + member.size + 1024 > len(body):
                break
    if not names:
        raise ValueError("No complete public archive header")
    return names
