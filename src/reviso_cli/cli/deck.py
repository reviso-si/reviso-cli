"""``reviso deck validate`` -- check a deck before publishing it.

The server owns the contract gate, so the CLI asks it rather than re-implementing
rules in Python. That keeps one source of truth: whatever diagnostics a failing
``publish`` would return, ``validate`` prints first, before anything is created.
"""
from __future__ import annotations

import json
from html.parser import HTMLParser
from pathlib import Path

from ..client.bodies import deck_validation_body
from ..deck_assets import compact_validation, find_images
from ..errors import ValidationError
from .preflight import check_publish_size, max_publish_json_bytes

DEFAULT_CONTRACT_VERSION = "html-deck/1"

class _DeckRoot(HTMLParser):
    CDATA_CONTENT_ELEMENTS = ("script", "style", "textarea", "title")

    def __init__(self, require_div):
        super().__init__()
        self.require_div = require_div
        self.version = None
        self.ignored = []

    def handle_starttag(self, tag, attrs):
        if self.ignored == ["head"] and tag not in {"base", "link", "meta", "title", "style", "script", "template", "noscript"}:
            self.ignored.clear()
        if tag in {"head", "title", "style", "script", "template", "pre", "code", "textarea"}:
            self.ignored.append(tag)
        elif not self.ignored and self.version is None and (tag == "div" or not self.require_div):
            attributes = dict(reversed(attrs))
            if "hr-deck" in (attributes.get("class") or "").split():
                self.version = attributes.get("data-contract-version") or DEFAULT_CONTRACT_VERSION

    def handle_endtag(self, tag):
        if tag in self.ignored:
            while self.ignored.pop() != tag:
                pass


def declared_deck_version(content: str, *, require_div: bool = True) -> str | None:
    if "hr-deck" not in content and "&" not in content:
        return None
    root = _DeckRoot(require_div)
    root.feed(content)
    root.close()
    return root.version


def read_deck(path: str) -> tuple[str, str]:
    """Read a deck file and return (content, contract_version).

    The version comes from the root attribute so a deck written against a
    future contract is not silently validated as this one. A file without a
    deck root is rejected locally -- there is nothing for the server to check.
    """
    file = Path(path)
    if not file.is_file():
        raise ValidationError(f"no such file: {path}")
    try:
        content = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValidationError(f"cannot read {path}: {exc}") from exc
    if not content.strip():
        raise ValidationError(f"{path} is empty")
    version = declared_deck_version(content, require_div=False)
    if version is None:
        raise ValidationError(
            f"{path} is not a deck: no element carries class=\"hr-deck\"")
    return content, version


def cmd_deck_validate(args) -> None:
    if args.document_id and args.parent_id:
        raise ValidationError("--parent-id applies to a new document and cannot be combined with --document-id")
    content, version = read_deck(args.file)
    workspace_id = args.workspace_id if not args.parent_id else args.workspace_id or ""
    result = _validate(args.client_factory(), content, version,
                       workspace_id=workspace_id, parent_id=args.parent_id, document_id=args.document_id,
                       image_mode="inline" if args.no_upload_images else "upload")
    _print_result(result, json_output=args.json, path=args.file)
    # A failed validation is a real answer, not a crash: exit non-zero so a
    # script or CI step can gate on it, without an exception traceback.
    if result.get("status") != "pass":
        raise SystemExit(1)


def _validate(client, content, version, *, images=None, **options) -> dict:
    options["deck_contract_version"] = version
    if options.get("image_mode", "upload") == "upload":
        if images is None:
            try:
                images = find_images(content)
            except ValidationError:
                # The server reports invalid input with the slide and contract diagnostic.
                images = []
        if images and (any(image.css for image in images)
                       or len(json.dumps(deck_validation_body(content, **options))) > max_publish_json_bytes()):
            options["original_source_bytes"] = len(content.encode("utf-8"))
            content, options["embedded_assets"] = compact_validation(content, images)
    check_publish_size(deck_validation_body(content, **options), action="deck validation",
                       manifest="embedded_assets" in options)
    return client.validate_deck(content, **options)


def validate_before_upload(client, path, content, version, *, json_output=False, **scope) -> dict:
    result = _validate(client, content, version, **scope)
    if result.get("status") != "pass":
        _print_result(result, json_output=json_output, path=str(path))
        raise SystemExit(1)
    return {"asset_sources": "html-css", "asset_stem": path.stem,
            "reusable_assets": (result.get("usage") or {}).get("reusable_assets", {})}


def _print_result(result: dict, *, json_output: bool, path: str) -> None:
    if json_output:
        print(json.dumps(result, indent=2, sort_keys=True))
        return
    status = result.get("status", "unknown")
    elapsed = result.get("elapsed_ms")
    suffix = f" in {elapsed} ms" if elapsed is not None else ""
    print(f"{path}: {status}{suffix}")
    if usage := result.get("usage"):
        _print_usage(usage)
    for diagnostic in result.get("diagnostics") or []:
        code = diagnostic.get("code", "")
        message = diagnostic.get("message", "")
        hint = diagnostic.get("fix_hint", "")
        where = _where(diagnostic)
        print(f"  [{code}] {where}{message}")
        if hint:
            print(f"    fix: {hint}")


def _print_usage(usage: dict) -> None:
    def show(key, values):
        value = values.get(key)
        return "unknown" if value is None else str(value)

    limits = usage.get("limits", {})
    if usage.get("image_mode") == "inline":
        inline = usage.get("inline_limits", {})
        print(f"  {show('embedded_image_references', usage)} embedded image references "
              f"(inline resource limit {show('max_data_uri_count', inline)})")
    references = show("image_references", usage)
    if references == "unknown" and usage.get("image_references_at_least") is not None:
        references = f"at least {usage['image_references_at_least']}"
    print(f"  {references} image references "
          f"(limit {show('image_references', limits)}); "
          f"{show('unique_uploads', usage)} unique uploads ({show('upload_bytes', usage)} bytes)")
    enforced = {True: "enforced", False: "disabled", None: "target not selected"}
    print(f"  Hosted image bytes: {show('hosted_image_bytes', usage)} "
          f"(limit {show('hosted_image_bytes', limits)}); quotas {enforced[usage.get('quota_enforced')]}")


def _where(diagnostic: dict) -> str:
    slide = diagnostic.get("slide_id") or ""
    line = diagnostic.get("line")
    parts = []
    if slide:
        parts.append(f"slide {slide}")
    if line:
        parts.append(f"line {line}")
    return f"{', '.join(parts)}: " if parts else ""


def add_deck(sub, client_factory) -> None:
    deck = sub.add_parser("deck", help="Deck authoring helpers.")
    deck_sub = deck.add_subparsers(dest="deck_cmd", required=True)
    validate = deck_sub.add_parser(
        "validate", help="Check a deck against the server contract without publishing.")
    validate.add_argument("file")
    target = validate.add_mutually_exclusive_group()
    target.add_argument("--workspace-id", help="Check quotas for a new deck in this workspace.")
    target.add_argument("--document-id", default="", help="Check quotas and existing images for a revision.")
    validate.add_argument("--parent-id", default="", help="Check a new deck inside this folder.")
    validate.add_argument("--no-upload-images", action="store_true",
                          help="Validate with images kept inline.")
    validate.add_argument("--json", action="store_true",
                          help="Print the full server result as JSON.")
    validate.set_defaults(func=cmd_deck_validate, client_factory=client_factory)
