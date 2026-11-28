"""Client behaviour against a fake server.

These pin the contract the agent skill depends on: what path a call hits, that
the base version is actually sent, that a server error envelope surfaces as a
coded failure, and that a redirect cannot walk the credential off-origin.
"""
from __future__ import annotations

import json

import pytest

from http_recorder import _client, _serve, _stop
from reviso_cli.client import RevisoClient


def test_publish_posts_body_and_returns_response(server):
    server.routes["/api/documents"] = (
        200, {"document_id": "doc_1", "browser_url": "https://x/d"}, "")
    result = _client(server).publish(
        "Title", "# Body", "markdown", "Initial draft", "wsp_1", "")
    assert result["document_id"] == "doc_1"
    call = server.calls[-1]
    assert call["method"] == "POST"
    assert call["path"] == "/api/documents"
    assert call["authorization"] == "Bearer rak_test"
    assert call["body"]["title"] == "Title"
    assert call["body"]["workspace_id"] == "wsp_1"


def test_update_always_carries_the_base_version(server):
    server.routes["/api/documents/doc_1/agent-update"] = (200, {"version_id": "ver_2"}, "")
    _client(server).update("doc_1", "# Body", "ver_1", "Fix typo")
    call = server.calls[-1]
    assert call["path"] == "/api/documents/doc_1/agent-update"
    assert call["body"]["base_version_id"] == "ver_1"


def test_publish_rejects_unpaired_provenance(server):
    with pytest.raises(ValueError, match="supplied together"):
        _client(server).publish("Title", "# Body", source_kind="dsh")
    assert server.calls == []


def test_server_error_envelope_becomes_a_coded_failure(server):
    server.routes["/api/documents/doc_1/agent-update"] = (
        409, {"error": {"code": "CAS_CONFLICT", "message": "base_version_changed"}}, "")
    with pytest.raises(SystemExit) as excinfo:
        _client(server).update("doc_1", "# Body", "ver_stale", "Fix typo")
    assert "CAS_CONFLICT" in str(excinfo.value)


def test_git_probe_scrubs_inherited_local_git_environment(monkeypatch, tmp_path):
    from reviso_cli import local

    captured = {}

    class Result:
        returncode = 0
        stdout = ""

    def run(command, **kwargs):
        captured['command'] = command
        captured['env'] = kwargs['env']
        return Result()

    monkeypatch.chdir(tmp_path)
    for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_CONFIG_GLOBAL'):
        monkeypatch.setenv(key, 'hostile-value')
    monkeypatch.setattr(local.subprocess, 'run', run)

    assert local.git_dirty_summary() == 'clean'
    assert captured['command'] == ['git', 'status', '--short']
    assert not any(key.startswith('GIT_') for key in captured['env'])


def test_client_has_no_share_link_surface():
    """Share-link creation needs the server's access mapping, which this
    repository deliberately does not ship."""
    client = RevisoClient("https://example.test", "rak_test")
    for name in ("create_share_link", "list_share_links", "revoke_share_link"):
        assert not hasattr(client, name)
    assert hasattr(client, "create_invite")


def test_cross_origin_redirect_never_reaches_the_other_host(server):
    """A redirect off-origin must not carry the automation key with it.

    urllib follows redirects by default and replays the request headers, so
    without the guard the second server receives the Authorization header. The
    assertion that matters is the second one: zero calls arrived there.
    """
    other, other_thread = _serve()
    try:
        host, port = other.server_address
        server.routes["/healthz"] = (
            302, {"error": {"code": "MOVED"}}, f"http://{host}:{port}/steal")

        with pytest.raises(SystemExit) as excinfo:
            _client(server).health()

        assert "cross-origin redirect refused" in str(excinfo.value)
        assert other.calls == []
    finally:
        _stop(other, other_thread)


def test_same_origin_redirect_is_still_followed(server):
    """The guard must not break an ordinary redirect on the same origin."""
    server.routes["/healthz"] = (302, {"error": {"code": "MOVED"}}, "/moved")
    server.routes["/moved"] = (200, {"status": "ok"}, "")

    assert _client(server).health() == {"status": "ok"}
    assert [call["path"] for call in server.calls] == ["/healthz", "/moved"]
    assert server.calls[-1]["authorization"] == "Bearer rak_test"


@pytest.mark.parametrize("existing", [False, True])
def test_invite_cli_formats_account_share_without_invite_id(server, existing, capsys):
    from argparse import Namespace
    from reviso_cli.cli.invites import _create

    server.routes["/api/documents/doc_1/invites"] = (
        200 if existing else 201,
        {"account_shared": True, "review_id": "doc_1", "grant_id": "test-grant", "existing": existing}, "")
    _create(Namespace(document_id="doc_1", email="reader@example.test", access="comment", json=False),
            lambda: _client(server))
    label = "account share updated" if existing else "shared with account"
    assert capsys.readouterr().out.strip() == f"{label}: test-grant"
    assert server.calls[-1]["body"] == {"email": "reader@example.test", "access": "comment"}


def test_open_uses_saved_server_canonical_url_not_api_origin(
        server, monkeypatch, tmp_path, capsys):
    from reviso_cli import cli
    from reviso_cli.local import write_mapping

    origin = f'http://127.0.0.1:{server.server_port}'
    monkeypatch.setenv('REVISO_SERVER', origin)
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    source = tmp_path / 'draft.md'
    source.write_text('# Draft')
    product_url = 'https://product.example.test/documents/aaaaaaaaaaaa'
    write_mapping({
        'document_id': 'doc_aaaaaaaaaaaa', 'version_id': 'ver_1',
        'review_url': product_url,
    }, source)

    cli.main(['open', 'doc_aaaaaaaaaaaa'])

    assert capsys.readouterr().out.strip() == product_url
    assert server.calls == []


def test_open_fetches_server_canonical_url_when_mapping_is_absent(
        server, monkeypatch, tmp_path, capsys):
    from reviso_cli import cli

    origin = f'http://127.0.0.1:{server.server_port}'
    monkeypatch.setenv('REVISO_SERVER', origin)
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    product_url = 'https://product.example.test/documents/0123456789ab'
    server.routes['/api/documents/doc_0123456789ab/status'] = (
        200, {'document_id': 'doc_0123456789ab', 'review_url': product_url}, '')

    cli.main(['open', 'doc_0123456789ab'])

    assert capsys.readouterr().out.strip() == product_url
    assert [call['path'] for call in server.calls] == [
        '/api/documents/doc_0123456789ab/status']


def test_update_force_latest_journal_reuses_the_first_resolved_base(server, monkeypatch, tmp_path):
    from reviso_cli import cli

    monkeypatch.setenv('REVISO_SERVER', f'http://127.0.0.1:{server.server_port}')
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    file = tmp_path / 'draft.md'
    file.write_text('# Revised')
    server.routes['/api/documents/doc_1/latest-content'] = (200, {'version_id': 'ver_latest'}, '')
    server.routes['/api/documents/doc_1/agent-update'] = (400, {'error': {'code': 'VALIDATION_ERROR', 'message': 'retry'}}, '')

    for _ in range(2):
        with pytest.raises(SystemExit, match='VALIDATION_ERROR'):
            cli.main(['update', 'doc_1', str(file), '--description', 'Revise', '--force-latest'])

    reads = [call for call in server.calls if call['path'].endswith('/latest-content')]
    writes = [call for call in server.calls if call['path'].endswith('/agent-update')]
    assert len(reads) == 1
    assert len(writes) == 2
    assert writes[0]['body']['base_version_id'] == 'ver_latest'
    assert writes[0]['body']['operation_id'] == writes[1]['body']['operation_id']


def test_update_cli_requires_base_without_force_and_force_reads_fresh_version(server, monkeypatch, tmp_path):
    from reviso_cli import cli

    monkeypatch.setenv('REVISO_SERVER', f'http://127.0.0.1:{server.server_port}')
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    file = tmp_path / 'draft.md'
    file.write_text('# Revised')
    server.routes['/api/documents/doc_1/latest-content'] = (200, {'version_id': 'ver_latest'}, '')
    server.routes['/api/documents/doc_1/agent-update'] = (200, {'version_id': 'ver_next'}, '')

    with pytest.raises(SystemExit, match='--base-version-id is required'):
        cli.main(['update', 'doc_1', str(file), '--description', 'Revise'])
    assert server.calls == []

    cli.main(['update', 'doc_1', str(file), '--description', 'Revise', '--force-latest'])
    assert [call['path'] for call in server.calls] == [
        '/api/documents/doc_1/latest-content',
        '/api/documents/doc_1/agent-update',
    ]
    assert server.calls[-1]['body']['base_version_id'] == 'ver_latest'


def test_update_cli_preflights_the_agent_update_body(server, monkeypatch, tmp_path):
    from reviso_cli import cli

    monkeypatch.setenv('REVISO_SERVER', f'http://127.0.0.1:{server.server_port}')
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.setenv('REVISO_MAX_PUBLISH_JSON_BYTES', '2048')
    file = tmp_path / 'draft.md'
    file.write_text('# Revised ' * 500)
    with pytest.raises(SystemExit, match='REVISO_MAX_PUBLISH_JSON_BYTES'):
        cli.main(['update', 'doc_1', str(file), '--description', 'Revise',
                  '--base-version-id', 'ver_1'])
    assert server.calls == []


def test_update_preflight_measures_the_bytes_the_client_sends(server):
    from reviso_cli.cli.preflight import check_publish_size
    from reviso_cli.client import update_request_body
    from reviso_cli.errors import ValidationError

    _client(server).update("doc_1", "# Body", "ver_1", "Fix typo",
                           "markdown", "Agent", operation_id="op_1")
    sent = server.calls[-1]["body"]
    assert sent == update_request_body(
        "# Body", "ver_1", "Fix typo", "markdown", "Agent", operation_id="op_1")
    exact = len(json.dumps(sent).encode("utf-8"))
    env = {"REVISO_MAX_PUBLISH_JSON_BYTES": str(exact)}
    check_publish_size(sent, env)
    with pytest.raises(ValidationError):
        check_publish_size(sent, {**env, "REVISO_MAX_PUBLISH_JSON_BYTES": str(exact - 1)})


def test_rollback_cli_requires_base_and_sends_explicit_cas(server, monkeypatch, tmp_path):
    from reviso_cli import cli

    monkeypatch.setenv('REVISO_SERVER', f'http://127.0.0.1:{server.server_port}')
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    server.routes['/api/documents/doc_1/rollback'] = (200, {'version_id': 'ver_next'}, '')

    with pytest.raises(SystemExit, match='--base-version-id is required'):
        cli.main(['rollback', 'doc_1', 'ver_1', '--description', 'Restore'])
    assert server.calls == []

    cli.main(['rollback', 'doc_1', 'ver_1', '--description', 'Restore',
              '--base-version-id', 'ver_latest'])
    assert [call['path'] for call in server.calls] == ['/api/documents/doc_1/rollback']
    assert server.calls[-1]['body']['base_version_id'] == 'ver_latest'
