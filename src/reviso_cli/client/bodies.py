"""Canonical JSON request bodies for document writes and deck preflight."""

def publish_request_body(title: str, content: str,
                         source_format: str = "markdown",
                         description: str = "Initial draft",
                         workspace_id: str = "",
                         parent_id: str = "",
                         operation_id: str | None = None,
                         background: list[dict] | None = None,
                         document_kind: str | None = None,
                         deck_contract_version: str | None = None,
                         source_kind: str | None = None,
                         source_session_id: str | None = None) -> dict:
    # The exact JSON body a publish sends. Callers that need to reason about
    # the request before it is sent (the CLI size preflight) build this same
    # object instead of re-deriving it.
    body = {"title": title, "content": content,
            "source_format": source_format,
            "description": description,
            "workspace_id": workspace_id,
            "parent_id": parent_id}
    if operation_id is not None:
        body["operation_id"] = operation_id
    if background is not None:
        body["background"] = background
    if document_kind is not None:
        body["document_kind"] = document_kind
    if deck_contract_version is not None:
        body["deck_contract_version"] = deck_contract_version
    if source_kind is not None:
        body["source_kind"] = source_kind
    if source_session_id is not None:
        body["source_session_id"] = source_session_id
    return body


def update_request_body(content: str, base_version_id: str, description: str,
                        source_format: str | None = None,
                        agent_name: str = "Agent",
                        operation_id: str | None = None,
                        background: list[dict] | None = None,
                        document_kind: str | None = None,
                        deck_contract_version: str | None = None) -> dict:
    # The exact JSON body an agent-update sends. Callers that need to reason
    # about the request before it is sent (the CLI size preflight) build this
    # same object instead of re-deriving it.
    body = {"content": content, "base_version_id": base_version_id,
            "description": description, "source_format": source_format,
            "agent_name": agent_name}
    if operation_id is not None:
        body["operation_id"] = operation_id
    if background is not None:
        body["background"] = background
    if document_kind is not None:
        body["document_kind"] = document_kind
    if deck_contract_version is not None:
        body["deck_contract_version"] = deck_contract_version
    return body


def deck_validation_body(content: str, *, source_format: str = "html",
                         document_kind: str = "html_deck",
                         deck_contract_version: str = "html-deck/1",
                         image_mode: str = "upload", workspace_id: str | None = None,
                         parent_id: str = "", document_id: str = "",
                         embedded_assets: dict | None = None, original_source_bytes: int | None = None) -> dict:
    body = {"content": content, "source_format": source_format,
            "document_kind": document_kind, "deck_contract_version": deck_contract_version,
            "image_mode": image_mode}
    if embedded_assets is not None:
        body.update(embedded_assets=embedded_assets, original_source_bytes=original_source_bytes)
    if workspace_id is not None:
        body["workspace_id"] = workspace_id
    if parent_id:
        body["parent_id"] = parent_id
    if document_id:
        body["document_id"] = document_id
    return body
