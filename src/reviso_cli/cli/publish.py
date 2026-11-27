"""Publish documents and upload embedded slide images."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from html import escape
from pathlib import Path

from .. import command_journal
from ..client import RevisoClient, publish_request_body
from ..deck_assets import asset_request, find_images, payload_summary, rewrite
from ..errors import ValidationError
from ..local import write_mapping
from .deck import declared_deck_version
from .preflight import check_publish_size
from .versions import format_file_arg


def add_publish(sub, handler):
    pub = sub.add_parser(
        "publish",
        help="Create a NEW document. Use `document update` to change an existing one.",
        description="Create a new document. This always creates; it never "
                    "updates a document with the same title. To modify an "
                    "existing document use `reviso document update`.")
    pub.add_argument("file")
    pub.add_argument("--title")
    pub.add_argument("--format", choices=["markdown", "md", "html"])
    pub.add_argument("--description", default="Initial draft")
    pub.add_argument("--workspace-id", default="")
    pub.add_argument("--parent-id", default="")
    pub.add_argument("--kind", choices=["document", "html_deck"])
    pub.add_argument("--deck-contract-version")
    pub.add_argument("--source-kind", help="Provenance channel tag, e.g. 'dsh' for a DeepSeek Harness session.")
    pub.add_argument("--no-source-binding", action="store_true", help="Skip the default session binding when the environment carries an agent session id.")
    pub.add_argument("--source-session-id", help="Session id within the source channel; enables session-scoped reads on the server.")
    pub.add_argument("--json", action="store_true", help="Print document_id, version_id, workspace_id, and review_url as JSON.")
    pub.add_argument("--no-upload-images", action="store_true",
                     help="Publish embedded data:image URIs unchanged.")
    pub.add_argument("--dry-run", action="store_true",
                     help="Report embedded image counts and bytes without publishing.")
    pub.set_defaults(func=handler)


def _upload_embedded_images(client: RevisoClient, *, document_id: str,
                            content: str, path: Path, op: str, images) -> str:
    uploads = []
    for index, image in enumerate(images):
        digest = hashlib.sha256(image.decoded).hexdigest()[:24]
        extension = image.mime.split("/", 1)[1].replace("jpeg", "jpg")
        uploaded = client.upload_image(
            document_id,
            **asset_request(
                image,
                file_name=f"{path.stem}-{index + 1}.{extension}",
                operation_id=f"{op}-asset-{index}-{digest}"[:199],
            ),
        )
        url = str(uploaded.get("url") or "")
        if not url:
            raise RuntimeError("image upload returned no asset URL")
        uploads.append((image, url))
    return rewrite(content, uploads)


def _publish_deck(client, path, content, title, description, scope, options, images, op):
    draft = ('<div class="hr-deck" data-aspect-ratio="16:9" '
             'data-contract-version="html-deck/1">'
             '<section class="hr-slide" data-slide-id="s01">'
             f'<h1>{escape(title, quote=False)}</h1><p>Uploading images...</p>'
             '</section></div>')
    created = client.publish(
        title, draft, "html", description, scope.workspace_id, scope.parent_id,
        operation_id=op, **options)
    document_id = created.get("document_id")
    base = created.get("version_id")
    if not document_id or not base:
        raise RuntimeError("draft create returned no document/version id")
    final = _upload_embedded_images(client, document_id=document_id, content=content,
                                    path=path, op=op, images=images)
    result = client.update(document_id, final, base, description, source_format="html",
                           operation_id=f"{op}-final"[:199],
                           deck_contract_version=options["deck_contract_version"])
    return {**result, "document_id": document_id,
            "workspace_id": result.get("workspace_id", created.get("workspace_id", scope.workspace_id)),
            "review_url": result.get("review_url") or created.get("review_url", "")}


def publish_document(args, client_factory, resolve_scope):
    path = Path(args.file)
    scope = resolve_scope(args.workspace_id or "", args.parent_id or "")
    content = path.read_text()
    fmt = format_file_arg(args, path)
    title = args.title or path.name
    source_kind, session = _source_binding(args)
    options = {key: value for key, value in (
        ("document_kind", args.kind), ("deck_contract_version", args.deck_contract_version),
        ("source_kind", source_kind), ("source_session_id", session)) if value is not None}
    parts = [title, content, fmt, args.description or "", scope.workspace_id, scope.parent_id]
    if options:
        parts.extend([args.kind or "", args.deck_contract_version or "", source_kind or "", session or ""])
    op = command_journal.operation_id_for("publish", parts)
    if args.dry_run:
        print(json.dumps(payload_summary(content), indent=2, sort_keys=True))
        return

    version = declared_deck_version(content) if fmt == "html" and args.kind != "document" else None
    if version is not None or args.kind == "html_deck":
        options["document_kind"] = "html_deck"
        options.setdefault("deck_contract_version", version or "html-deck/1")
    is_deck = fmt == "html" and options.get("document_kind") == "html_deck"
    images = find_images(content) if is_deck and not args.no_upload_images else []
    client = client_factory()
    if images:
        result = _publish_deck(client, path, content, title, args.description, scope, options, images, op)
    else:
        check_publish_size(publish_request_body(
            title, content, fmt, args.description, scope.workspace_id,
            scope.parent_id, operation_id=op, **options))
        result = client.publish(title, content, fmt, args.description, scope.workspace_id,
                                scope.parent_id, operation_id=op, **options)
    _print_result(args, path, result, scope)
    command_journal.forget("publish", parts)


def _print_result(args, path, result, scope):
    mapping = write_mapping(result, path)
    # The server already told us this title collides with another document in
    # the same session; dropping the hint is how an agent ends up creating
    # eleven near-identical documents without ever noticing.
    duplicate = result.get("duplicate_title_hint") or None
    if getattr(args, "json", False):
        payload = {
            "document_id": mapping["document_id"],
            "version_id": mapping["base_server_version_id"],
            "workspace_id": result.get("workspace_id", scope.workspace_id),
            "review_url": mapping["url"],
        }
        if duplicate:
            payload["duplicate_title_hint"] = duplicate
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(mapping["url"])
        if duplicate:
            print(_duplicate_title_warning(duplicate), file=sys.stderr)


def _duplicate_title_warning(hint: dict) -> str:
    """Turn the server hint into the sentence an author needs to read.

    The hint names the document this title collides with; when the server
    suffixed the title it also carries the final title, which is the part that
    explains why the new review is not called what was asked for.
    """
    final = hint.get("title") or hint.get("final_title") or ""
    existing = hint.get("document_id") or ""
    parts = ["warning: another document in this session already has this title"]
    if existing:
        parts.append(f"({existing})")
    if final:
        parts.append(f"— this one was created as {final!r}")
    return " ".join(parts) + "."


def _source_binding(args: argparse.Namespace) -> tuple[str | None, str | None]:
    source_kind = getattr(args, "source_kind", None)
    source_session_id = getattr(args, "source_session_id", None)
    no_source = getattr(args, "no_source_binding", False)
    if no_source:
        if source_kind is not None or source_session_id is not None:
            raise ValidationError(
                "--no-source-binding cannot be combined with --source-kind or "
                "--source-session-id")
        return None, None
    if (source_kind is None) != (source_session_id is None):
        raise ValidationError(
            "--source-kind and --source-session-id must be supplied together")
    if source_kind is not None:
        source_kind = source_kind.strip()
        source_session_id = source_session_id.strip()
        if not source_kind or not source_session_id:
            raise ValidationError(
                "--source-kind and --source-session-id cannot be empty")
        return source_kind, source_session_id
    # Default-on provenance: agent runtimes inject their session identity into
    # the environment (DSH provides DSH_SESSION_ID).
    session_id = os.environ.get("DSH_SESSION_ID", "").strip()
    return ("dsh", session_id) if session_id else (None, None)
