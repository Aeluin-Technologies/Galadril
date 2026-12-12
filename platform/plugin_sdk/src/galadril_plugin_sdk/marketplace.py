"""Operator-owned marketplace metadata for one approved capability release."""

from __future__ import annotations

import base64
import binascii
import hashlib
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, StrictBool, model_validator

from galadril_plugin_sdk.frontend import (
    Description,
    FrontendIcon,
    Label,
    PresentationContract,
    validate_plain_text,
)
from galadril_plugin_sdk.installation import MarketplaceInstallation

_MAX_PNG_BYTES = 32 * 1024
_MAX_PNG_WIDTH = 768
_MAX_PNG_HEIGHT = 768
_MAX_MARKETPLACE_BYTES = 64 * 1024
_MIN_PNG_BYTES = 33
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _has_static_png_structure(image: bytes) -> bool:
    start = len(_PNG_SIGNATURE)
    image_data = False
    while start + 12 <= len(image):
        length = int.from_bytes(image[start : start + 4], "big")
        kind = image[start + 4 : start + 8]
        following = start + length + 12
        if (
            following > len(image)
            or kind in {b"acTL", b"fdAT", b"fcTL"}
            or kind == b"IHDR"
            and start != len(_PNG_SIGNATURE)
        ):
            return False
        if kind == b"IEND":
            return length == 0 and image_data and following == len(image)
        image_data |= kind == b"IDAT" and length > 0
        start = following
    return False


def _readme(value: str) -> str:
    return validate_plain_text(value, 16 * 1024, multiline=True)


type Readme = Annotated[str, AfterValidator(_readme)]


class MarketplaceIllustration(PresentationContract):
    """An inline operator-reviewed PNG pinned to its complete bytes."""

    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    alt: Label
    png: str = Field(min_length=1, max_length=4 * ((_MAX_PNG_BYTES + 2) // 3))

    @model_validator(mode="after")
    def verify_raster(self) -> MarketplaceIllustration:
        """Validate encoding, identity and dimensions before publishing."""
        try:
            image = base64.b64decode(self.png, validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("Invalid inline marketplace image") from None
        if (
            not _MIN_PNG_BYTES <= len(image) <= _MAX_PNG_BYTES
            or base64.b64encode(image).decode("ascii") != self.png
            or hashlib.sha256(image).hexdigest() != self.sha256
        ):
            raise ValueError("Invalid marketplace image encoding or digest")
        # A PNG signature is followed by the IHDR length, tag and dimensions.
        signature = image[:8]
        length = int.from_bytes(image[8:12], "big")
        kind = image[12:16]
        width = int.from_bytes(image[16:20], "big")
        height = int.from_bytes(image[20:24], "big")
        if (
            signature != _PNG_SIGNATURE
            or length != 13
            or kind != b"IHDR"
            or not 1 <= width <= _MAX_PNG_WIDTH
            or not 1 <= height <= _MAX_PNG_HEIGHT
        ):
            raise ValueError("Invalid marketplace PNG signature or dimensions")
        if not _has_static_png_structure(image):
            raise ValueError("Invalid static marketplace PNG structure")
        return self


class MarketplaceDescriptor(PresentationContract):
    """Plain-text public metadata set by the reviewing operator."""

    name: Label
    description: Description
    publisher: Label
    origin: Literal["official", "third_party", "community"]
    icon: FrontendIcon | None = None
    category: Label | None = None
    compatibility: Label | None = None
    license: Label | None = None
    features: tuple[Description, ...] = Field(default=(), max_length=32)
    requirements: tuple[Description, ...] = Field(default=(), max_length=32)
    permissions: tuple[Description, ...] = Field(default=(), max_length=32)
    data_categories: tuple[Description, ...] = Field(
        default=(), alias="dataCategories", max_length=32
    )
    destinations: tuple[Description, ...] = Field(default=(), max_length=32)
    readme: Readme | None = None
    changelog: tuple[Description, ...] = Field(default=(), max_length=32)
    configuration_required: StrictBool = Field(
        default=False, alias="configurationRequired"
    )
    illustrations: tuple[MarketplaceIllustration, ...] = Field(
        default=(), max_length=8
    )
    installation: MarketplaceInstallation | None = None

    @model_validator(mode="after")
    def verify_metadata(self) -> MarketplaceDescriptor:
        """Constrain the full encoded approval and reject ambiguous images."""
        if len({image.sha256 for image in self.illustrations}) != len(
            self.illustrations
        ):
            raise ValueError("Repeated marketplace illustration")
        if (
            len(
                self.model_dump_json(
                    exclude_none=True, exclude_defaults=True
                ).encode("utf-8")
            )
            > _MAX_MARKETPLACE_BYTES
        ):
            raise ValueError("Marketplace descriptor exceeds size limit")
        return self
