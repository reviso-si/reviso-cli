"""Deterministic data-URI extraction and rewrite for HTML decks.

The server intentionally keeps a bounded inline-data budget. This module makes
the recoverable path explicit: upload each embedded image, then replace only the
exact URI in the deck. It has no HTTP or CLI dependencies so DSH and MCP can
share the same rules.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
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
# Consume comments and quoted strings as tokens so their example URLs stay literal.
_CSS_TOKEN = re.compile(
    r"""/\*[\s\S]*?(?:\*/|$)|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|"""
    r"""(?<![\w-])url\(\s*(?:"(?P<double>[^"]*)"|'(?P<single>[^']*)'|(?P<bare>[^()\s"']+))\s*\)""",
    re.IGNORECASE,
)
_MAX_DECODED = 5 * 1024 * 1024


@dataclass(frozen=True)
class EmbeddedImage:
    mime: str
    encoded: str
    decoded: bytes
    start: int
    end: int
    raw_uri: str
    css: bool = False

    @property
    def data_uri(self) -> str:
        return self.raw_uri


def _decode_image(match: re.Match[str], position: int, raw_uri: str, *, css=False) -> EmbeddedImage:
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
        start=position, end=position + len(raw_uri), raw_uri=raw_uri, css=css,
    )


class _ImageSources(HTMLParser):
    CDATA_CONTENT_ELEMENTS = ("script", "style", "textarea", "title")

    def __init__(self, content: str, *, legacy=False):
        super().__init__()
        self.images: list[EmbeddedImage] = []
        self.in_style = False
        self.legacy = legacy
        self.examples = []
        self.line_offsets = [0, *(m.end() for m in re.finditer("\n", content))]

    def handle_starttag(self, tag, attrs):
        if not self.legacy and tag in {"code", "pre", "template"}:
            self.examples.append(tag)
        if self.examples:
            return
        if tag == "style":
            self.in_style = True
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

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False
        if tag in self.examples:
            while self.examples.pop() != tag:
                pass

    def handle_data(self, css):
        if not self.in_style or self.legacy:
            return
        line, col = self.getpos()
        offset = self.line_offsets[line - 1] + col
        for token in _CSS_TOKEN.finditer(css):
            if token.lastgroup and (match := _DATA_URI.fullmatch(token[token.lastgroup])):
                self.images.append(_decode_image(match, offset + token.start(token.lastgroup),
                                                 token[token.lastgroup], css=True))


def find_images(content: str, *, legacy=False) -> list[EmbeddedImage]:
    """Find uploadable img sources without reserializing the authored HTML."""
    parser = _ImageSources(content, legacy=legacy)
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


def rewrite(content: str, uploads: list[tuple[EmbeddedImage, str]], *, images=None) -> str:
    """Replace each extracted URI with its server-returned asset URL.

    Rewriting from the original spans avoids replacing identical image bytes
    globally and is strict about stale/mismatched preprocessing input.
    """
    if len(uploads) != len(find_images(content) if images is None else images):
        raise ValueError("upload count does not match embedded image count")
    for _, url in uploads:
        if not isinstance(url, str) or not _ASSET_URL.fullmatch(url):
            raise ValueError("upload returned an invalid asset URL")
    return _replace(content, uploads)


def _replace(content, replacements):
    pieces = []
    cursor = 0
    for image, url in replacements:
        if image.start < cursor or image.raw_uri != content[image.start:image.end]:
            raise ValueError("embedded image positions changed during upload")
        pieces.extend((content[cursor:image.start], url))
        cursor = image.end
    pieces.append(content[cursor:])
    return "".join(pieces)


def compact_validation(content, images):
    assets = {}
    replacements = []
    for image in images:
        digest = hashlib.sha256(image.decoded).hexdigest()
        if digest in assets and assets[digest]["content_type"] != image.mime:
            raise ValidationError("The same embedded image declares different MIME types")
        assets.setdefault(digest, {"content_type": image.mime, "data_base64": image.encoded})
        replacements.append((image, "reviso-asset:" + digest))
    return _replace(content, replacements), assets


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
