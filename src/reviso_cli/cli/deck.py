"""``reviso deck validate`` -- check a deck before publishing it.

The server owns the contract gate, so the CLI asks it rather than re-implementing
rules in Python. That keeps one source of truth: whatever diagnostics a failing
``publish`` would return, ``validate`` prints first, before anything is created.
"""
from __future__ import annotations

import json
from html.parser import HTMLParser
from pathlib import Path

from ..errors import ValidationError

DEFAULT_CONTRACT_VERSION = "html-deck/1"

class _DeckRoot(HTMLParser):
    def __init__(self, require_div):
        super().__init__()
        self.require_div = require_div
        self.version = None
        self.ignored = []

    def handle_starttag(self, tag, attrs):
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
    if "hr-deck" not in content:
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
    content, version = read_deck(args.file)
    result = args.client_factory().validate_deck(
        content, deck_contract_version=version)
    _print_result(result, json_output=args.json, path=args.file)
    # A failed validation is a real answer, not a crash: exit non-zero so a
    # script or CI step can gate on it, without an exception traceback.
    if result.get("status") != "pass":
        raise SystemExit(1)


def _print_result(result: dict, *, json_output: bool, path: str) -> None:
    if json_output:
        print(json.dumps(result, indent=2, sort_keys=True))
        return
    status = result.get("status", "unknown")
    elapsed = result.get("elapsed_ms")
    suffix = f" in {elapsed} ms" if elapsed is not None else ""
    print(f"{path}: {status}{suffix}")
    for diagnostic in result.get("diagnostics") or []:
        code = diagnostic.get("code", "")
        message = diagnostic.get("message", "")
        hint = diagnostic.get("fix_hint", "")
        where = _where(diagnostic)
        print(f"  [{code}] {where}{message}")
        if hint:
            print(f"    fix: {hint}")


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
    validate.add_argument("--json", action="store_true",
                          help="Print the full server result as JSON.")
    validate.set_defaults(func=cmd_deck_validate, client_factory=client_factory)
