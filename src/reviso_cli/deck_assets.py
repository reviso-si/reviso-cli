"""Deterministic data-URI extraction and rewrite for HTML decks.

The server intentionally keeps a bounded inline-data budget. This module makes
the recoverable path explicit: upload each embedded image, then replace only the
exact URI in the deck. It has no HTTP or CLI dependencies so DSH and MCP can
share the same rules.
"""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser

from .errors import ValidationError

_ATTRIBUTE = re.compile(
    r"""(?P<name>[^\s/=<>"']+)(?:\s*=\s*(?:"(?P<double>[^"]*)"|'(?P<single>[^']*)'|(?P<bare>[^\s>]+)))?""")
_DATA_URI = re.compile(
    r"data:(image/(?:png|jpeg|gif|webp));base64,(.*)",
    re.IGNORECASE | re.DOTALL,
)
_ASSET_URL = re.compile(r"/api/documents/[^/\s]+/assets/[^/\s]+\Z")
_MAX_DECODED = 5 * 1024 * 1024


@dataclass(frozen=True)
class EmbeddedImage:
    mime: str
    encoded: str
    decoded: bytes
    start: int
    end: int
    raw_uri: str

    @property
    def data_uri(self) -> str:
        return self.raw_uri


def _decode_image(match: re.Match[str], position: int, raw_uri: str) -> EmbeddedImage:
    mime = match.group(1).lower()
    encoded = match.group(2)
    try:
        decoded = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValidationError(
            f"embedded {mime} at character {position} is not valid base64") from exc
    if not decoded:
        raise ValidationError(f"embedded {mime} at character {position} is empty")
    if len(decoded) > _MAX_DECODED:
        raise ValidationError(
            f"embedded {mime} at character {position} is {len(decoded)} bytes; "
            f"maximum upload image size is {_MAX_DECODED} bytes")
    return EmbeddedImage(
        mime=mime, encoded=encoded, decoded=decoded,
        start=position, end=position + len(raw_uri), raw_uri=raw_uri,
    )


class _ImageSources(HTMLParser):
    CDATA_CONTENT_ELEMENTS = ("script", "style", "textarea", "title")

    def __init__(self, content: str):
        super().__init__()
        self.images: list[EmbeddedImage] = []
        self.line_offsets = [0, *(m.end() for m in re.finditer("\n", content))]

    def handle_starttag(self, tag, attrs):
        if tag != "img":
            return
        text = self.get_starttag_text()
        for attr in _ATTRIBUTE.finditer(text, 4):
            if attr["name"].lower() != "src":
                continue
            group = next((name for name in ("double", "single", "bare") if attr[name] is not None), None)
            if group:
                raw = attr[group]
                match = _DATA_URI.fullmatch(unescape(raw).strip())
                if match:
                    line, col = self.getpos()
                    start = self.line_offsets[line - 1] + col + attr.start(group)
                    self.images.append(_decode_image(match, start, raw))
            break


def find_images(content: str) -> list[EmbeddedImage]:
    """Find uploadable img sources without reserializing the authored HTML."""
    parser = _ImageSources(content)
    parser.feed(content)
    parser.close()
    return parser.images


def payload_summary(content: str) -> dict:
    images = find_images(content)
    return {
        "image_count": len(images),
        "encoded_bytes": sum(len(image.encoded) for image in images),
        "decoded_bytes": sum(len(image.decoded) for image in images),
        "largest_image_bytes": max((len(image.decoded) for image in images), default=0),
        "remaining_bytes": len(content.encode("utf-8")) - sum(
            len(image.data_uri.encode("utf-8")) for image in images),
    }


def rewrite(content: str, uploads: list[tuple[EmbeddedImage, str]]) -> str:
    """Replace each extracted URI with its server-returned asset URL.

    Rewriting from the original spans avoids replacing identical image bytes
    globally and is strict about stale/mismatched preprocessing input.
    """
    if len(uploads) != len(find_images(content)):
        raise ValueError("upload count does not match embedded image count")
    pieces: list[str] = []
    cursor = 0
    previous_end = -1
    for image, url in uploads:
        if image.start < previous_end or image.start < 0 or image.end < image.start:
            raise ValueError("embedded image positions overlap")
        if image.raw_uri != content[image.start:image.end]:
            raise ValueError("embedded image positions changed during upload")
        if not isinstance(url, str) or not _ASSET_URL.fullmatch(url):
            raise ValueError("upload returned an invalid asset URL")
        pieces.append(content[cursor:image.start])
        pieces.append(url)
        cursor = image.end
        previous_end = image.end
    pieces.append(content[cursor:])
    return "".join(pieces)


def asset_request(image: EmbeddedImage, *, file_name: str,
                  operation_id: str) -> dict:
    if not operation_id:
        raise ValueError("upload operation_id is required")
    return {
        "content_type": image.mime,
        "data_base64": image.encoded,
        "file_name": file_name,
        "operation_id": operation_id,
    }
