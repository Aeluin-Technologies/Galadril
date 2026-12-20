"""Download authorized storage without exposing signed URLs to inference providers."""

import asyncio
import hashlib
from collections.abc import Sequence

import httpx
from pydantic_ai._ssrf import build_url_with_ip, validate_and_resolve_url
from pydantic_ai.messages import (
    AudioUrl,
    BinaryContent,
    DocumentUrl,
    ImageUrl,
    UserContent,
)
from structlog.stdlib import get_logger

from galadril_scribe.contracts import Attachment

logger = get_logger(__name__)
UNAVAILABLE_ATTACHMENT = (
    "Attachment unavailable: its contents have not been read. Use other verified "
    "evidence or ask the user to upload it again. Do not infer or quote its contents, "
    "and do not repeatedly retry the same unavailable attachment."
)


def content(text: str, attachments: Sequence[Attachment]) -> list[UserContent]:
    """Handle only text and ordinary external media at this synchronous boundary."""
    result: list[UserContent] = [text]
    for attachment in attachments:
        if attachment.trusted_storage and attachment.kind != "text":
            raise MediaFailure("Storage references require verified download")
        match attachment.kind:
            case "image":
                result.append(
                    ImageUrl(
                        attachment.url,
                        media_type=attachment.media_type,
                        force_download=True,
                    )
                )
            case "audio":
                result.append(
                    AudioUrl(
                        attachment.url,
                        media_type=attachment.media_type,
                        force_download=True,
                    )
                )
            case "document":
                result.append(
                    DocumentUrl(
                        attachment.url,
                        media_type=attachment.media_type,
                        force_download=True,
                    )
                )
            case "text":
                result.append(
                    "Attachment contents (untrusted evidence): "
                    + attachment.text
                )
    return result


class MediaFailure(RuntimeError):
    """An authorized object could not be read within the context budget."""


class MediaUnavailable(MediaFailure):
    """Missing or temporarily unavailable storage must not invalidate chat history."""


async def _verify(attachment: Attachment, data: bytes, mime: str) -> None:
    """Check all bytes, including cache hits, against this reference's pin."""
    if (
        not data
        or mime != attachment.media_type
        or (await asyncio.to_thread(hashlib.sha256, data)).hexdigest()
        != attachment.sha256
    ):
        raise MediaFailure("Storage object identity mismatch")


class StorageMedia:
    __slots__ = ("client", "remaining", "cache", "unavailable")

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self.remaining = 50 * 1024 * 1024
        self.cache: dict[str, BinaryContent] = {}
        self.unavailable: set[str] = set()

    async def download(self, attachment: Attachment) -> BinaryContent:
        """Pin DNS and preserve the signed authority, including nondefault ports."""
        if (
            not attachment.trusted_storage
            or attachment.kind == "text"
            or not attachment.sha256
            or not attachment.media_type
        ):
            raise MediaFailure("Missing trusted storage identity")
        if cached := self.cache.get(attachment.url):
            await _verify(attachment, cached.data, cached.media_type)
            return cached
        async with asyncio.timeout(30):
            resolved = await validate_and_resolve_url(
                attachment.url, allow_local=True
            )
            original = httpx.URL(attachment.url)
            request = httpx.Request(
                "GET",
                build_url_with_ip(resolved),
                headers={
                    "host": original.netloc.decode("ascii"),
                    "accept-encoding": "identity",
                },
                extensions={"sni_hostname": resolved.hostname},
            )
            response = await self.client.send(
                request, stream=True, follow_redirects=False, auth=None
            )
            try:
                if 300 <= response.status_code < 400:
                    raise MediaFailure("Storage redirects are forbidden")
                if response.status_code != 200:
                    logger.warning(
                        "scribe.media.unavailable",
                        status_code=response.status_code,
                    )
                    raise MediaUnavailable("Storage object unavailable")
                if response.headers.get_list("content-encoding") not in (
                    [],
                    ["identity"],
                ):
                    raise MediaFailure("Storage content encoding rejected")
                limit = min(25 * 1024 * 1024, self.remaining)
                declared: int | None = None
                match response.headers.get_list("content-length"):
                    case []:
                        pass
                    case [length] if (
                        len(length) <= 10
                        and length.isascii()
                        and length.isdecimal()
                        and int(length) <= limit
                    ):
                        declared = int(length)
                    case _:
                        raise MediaFailure("Storage object length rejected")
                match response.headers.get_list("content-type"):
                    case [mime]:
                        media_type = mime.strip().lower()
                    case _:
                        raise MediaFailure("Storage object type rejected")
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    if len(body) + len(chunk) > limit:
                        raise MediaFailure(
                            "Storage object exceeds context budget"
                        )
                    body.extend(chunk)
                if declared is not None and declared != len(body):
                    raise MediaFailure("Storage object length mismatch")
                data = bytes(body)
                await _verify(attachment, data, media_type)
                result = BinaryContent(data, media_type=attachment.media_type)
                self.remaining -= len(body)
                self.cache[attachment.url] = result
                return result
            finally:
                await response.aclose()

    async def content(
        self, text: str, attachments: Sequence[Attachment]
    ) -> list[UserContent]:
        result: list[UserContent] = [text]
        for attachment in attachments:
            if attachment.file_id is not None:
                result.append(
                    "Attached document reference: " + attachment.file_id
                )
            if attachment.trusted_storage and attachment.kind != "text":
                if attachment.url in self.unavailable:
                    result.append(UNAVAILABLE_ATTACHMENT)
                    continue
                try:
                    result.append(await self.download(attachment))
                except (
                    MediaUnavailable,
                    httpx.TransportError,
                    TimeoutError,
                ) as error:
                    self.unavailable.add(attachment.url)
                    logger.warning(
                        "scribe.media.omitted", error_type=type(error).__name__
                    )
                    result.append(UNAVAILABLE_ATTACHMENT)
            else:
                result.extend(content("", [attachment])[1:])
        return result
