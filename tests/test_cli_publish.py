import json

import pytest


@pytest.mark.parametrize("kind", [None, "document", "html_deck"])
def test_publish_cli_preserves_explicit_document_kind(server, monkeypatch, tmp_path, kind):
    from reviso_cli import cli

    origin = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv('REVISO_SERVER', origin)
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    server.routes['/api/documents'] = (201, {'document_id': 'doc_0123456789ab', 'version_id': 'ver_1', 'review_url': origin + '/documents/0123456789ab'}, '')
    file = tmp_path / 'presentation.html'
    file.write_text('<div class="hr-deck">Test</div>' if kind == 'html_deck' else '<p>Ordinary HTML</p>')
    args = ['publish', str(file), '--workspace-id', 'wsp_test']
    if kind:
        args += ['--kind', kind]
    if kind == 'html_deck':
        args += ['--deck-contract-version', 'html-deck/1']
    cli.main(args)
    call, = server.calls
    assert call['method'] == 'POST' and call['path'] == '/api/documents'
    assert call['body']['content'] == file.read_text()
    assert call['body']['source_format'] == 'html'
    assert call['body'].get('document_kind') == kind
    assert call['body'].get('deck_contract_version') == ('html-deck/1' if kind == 'html_deck' else None)
    mapping = json.loads((tmp_path / 'state/reviews/doc_0123456789ab.json').read_text())
    assert mapping['base_server_version_id'] == 'ver_1'
    assert mapping['url'] == origin + '/documents/0123456789ab'


def test_publish_json_has_stable_metadata_and_legacy_output_is_url_only(server, monkeypatch, tmp_path, capsys):
    from reviso_cli import cli

    origin = f'http://127.0.0.1:{server.server_port}'
    monkeypatch.setenv('REVISO_SERVER', origin)
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.delenv('DSH_SESSION_ID', raising=False)
    file = tmp_path / 'draft.md'
    file.write_text('# Draft')

    server.routes['/api/documents'] = (
        201, {'document_id': 'doc_legacy123456', 'version_id': 'ver_1',
              'review_url': origin + '/documents/legacy123456'}, '')
    cli.main(['publish', str(file), '--workspace-id', 'wsp_arg'])
    assert capsys.readouterr().out.strip() == origin + '/documents/legacy123456'

    server.routes['/api/documents'] = (
        201, {'document_id': 'doc_0123456789ab', 'version_id': 'ver_1',
              'workspace_id': 'wsp_server',
              'review_url': origin + '/documents/0123456789ab'}, '')
    cli.main(['publish', str(file), '--workspace-id', 'wsp_arg', '--json'])
    result = json.loads(capsys.readouterr().out)
    assert result == {
        'document_id': 'doc_0123456789ab',
        'version_id': 'ver_1',
        'workspace_id': 'wsp_server',
        'review_url': origin + '/documents/0123456789ab',
    }


def test_publish_cli_uploads_data_uri_and_sends_clean_cas_update(
        server, monkeypatch, tmp_path):
    from reviso_cli import cli

    origin = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv('REVISO_SERVER', origin)
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.delenv('DSH_SESSION_ID', raising=False)
    image = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Z0YQAAAAASUVORK5CYII='
    deck = ('<div class="hr-deck" data-aspect-ratio="16:9" data-contract-version="html-deck/1">'
            f'<section class="hr-slide" data-slide-id="s01"><img src="{image}" alt="pixel" '
            'width="1" height="1"></section></div>')
    server.routes["/api/decks/validate"] = (200, {"status": "pass"}, "")
    file = tmp_path / 'large-deck.html'
    file.write_text(deck)
    server.routes['/api/documents'] = (201, {
        'document_id': 'doc_0123456789ab', 'version_id': 'ver_draft',
        'workspace_id': 'wsp_server',
        'review_url': origin + '/documents/0123456789ab',
    }, '')
    server.routes['/api/documents/doc_0123456789ab/assets'] = (201, {
        'asset_id': 'ast_0123456789ab',
        'url': '/api/documents/doc_0123456789ab/assets/ast_0123456789ab',
    }, '')
    server.routes['/api/documents/doc_0123456789ab/agent-update'] = (200, {
        'version_id': 'ver_final',
        'review_url': origin + '/documents/0123456789ab',
    }, '')

    cli.main(['publish', str(file), '--workspace-id', 'wsp_test'])

    valid, create, upload, update = server.calls
    assert valid["body"]["content"] == deck
    assert valid["body"]["workspace_id"] == "wsp_test"
    assert create["path"] == "/api/documents"
    assert upload["path"] == "/api/documents/doc_0123456789ab/assets"
    assert update["path"] == "/api/documents/doc_0123456789ab/agent-update"
    assert 'data:image/' not in create['body']['content']
    assert create['body']['document_kind'] == 'html_deck'
    assert create['body']['deck_contract_version'] == 'html-deck/1'
    assert upload['body']['content_type'] == 'image/png'
    assert upload['body']['operation_id'].startswith('op_')
    assert update['body']['base_version_id'] == 'ver_draft'
    assert update['body']['source_format'] == 'html'
    assert 'document_kind' not in update['body']
    assert 'data:image/' not in update['body']['content']
    assert '/api/documents/doc_0123456789ab/assets/ast_0123456789ab' in update['body']['content']


def test_publish_cli_no_upload_images_keeps_original_payload(
        server, monkeypatch, tmp_path):
    from reviso_cli import cli

    origin = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv('REVISO_SERVER', origin)
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.delenv('DSH_SESSION_ID', raising=False)
    file = tmp_path / 'small.html'
    file.write_text('<img src="data:image/png;base64,AAAA" alt="x">')
    server.routes['/api/documents'] = (201, {
        'document_id': 'doc_0123456789ab', 'version_id': 'ver_1',
        'review_url': origin + '/documents/0123456789ab',
    }, '')

    cli.main(['publish', str(file), '--workspace-id', 'wsp_test',
              '--no-upload-images'])

    call, = server.calls
    assert call['path'] == '/api/documents'
    assert call['body']['content'] == file.read_text()


def test_publish_cli_dry_run_reports_images_without_network(
        server, monkeypatch, tmp_path, capsys):
    from reviso_cli import cli

    monkeypatch.setenv('REVISO_SERVER', f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.delenv('DSH_SESSION_ID', raising=False)
    file = tmp_path / 'dry.html'
    file.write_text('<img src="data:image/png;base64,AAAA" alt="x">')

    cli.main(['publish', str(file), '--workspace-id', 'wsp_test', '--dry-run'])

    report = json.loads(capsys.readouterr().out)
    assert report['image_count'] == 1
    assert report['encoded_bytes'] == 4
    assert server.calls == []


@pytest.mark.parametrize(
    'flags, expected',
    [
        (['--source-kind', 'dsh'], 'together'),
        (['--source-session-id', 'sess_1'], 'together'),
        (['--no-source-binding', '--source-kind', 'dsh', '--source-session-id', 'sess_1'], 'cannot be combined'),
    ],
)
def test_publish_cli_rejects_invalid_provenance_before_send(server, monkeypatch, tmp_path, flags, expected):
    from reviso_cli import cli

    monkeypatch.setenv('REVISO_SERVER', f'http://127.0.0.1:{server.server_port}')
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.delenv('DSH_SESSION_ID', raising=False)
    file = tmp_path / 'draft.md'
    file.write_text('# Draft')
    with pytest.raises(SystemExit, match=expected):
        cli.main(['publish', str(file), '--workspace-id', 'wsp_test', *flags])
    assert server.calls == []


def test_publish_cli_pairs_explicit_provenance(server, monkeypatch, tmp_path):
    from reviso_cli import cli

    origin = f'http://127.0.0.1:{server.server_port}'
    monkeypatch.setenv('REVISO_SERVER', origin)
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    server.routes['/api/documents'] = (201, {'document_id': 'doc_0123456789ab', 'version_id': 'ver_1', 'review_url': origin + '/documents/0123456789ab'}, '')
    file = tmp_path / 'draft.md'
    file.write_text('# Draft')
    cli.main(['publish', str(file), '--workspace-id', 'wsp_test',
              '--source-kind', 'dsh', '--source-session-id', 'sess_1'])
    assert server.calls[-1]['body']['source_kind'] == 'dsh'
    assert server.calls[-1]['body']['source_session_id'] == 'sess_1'


def test_publish_cli_sends_empty_content_unchanged(server, monkeypatch, tmp_path, capsys):
    """Pins current behavior: an empty draft is published as-is, not rejected."""
    from reviso_cli import cli

    origin = f'http://127.0.0.1:{server.server_port}'
    monkeypatch.setenv('REVISO_SERVER', origin)
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.delenv('DSH_SESSION_ID', raising=False)
    server.routes['/api/documents'] = (
        201, {'document_id': 'doc_000000000000', 'version_id': 'ver_1',
              'review_url': origin + '/documents/000000000000'}, '')
    file = tmp_path / 'empty.md'
    file.write_text('')
    cli.main(['publish', str(file), '--workspace-id', 'wsp_test'])
    assert server.calls[-1]['body']['content'] == ''
    assert capsys.readouterr().out.strip() == origin + '/documents/000000000000'


def test_publish_retries_bind_the_explicit_deck_kind(server, monkeypatch, tmp_path):
    from reviso_cli import cli

    monkeypatch.setenv('REVISO_SERVER', f'http://127.0.0.1:{server.server_port}')
    monkeypatch.setenv('REVISO_AUTOMATION_KEY', 'test-automation')
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    server.routes['/api/documents'] = (400, {'error': {'code': 'VALIDATION_ERROR', 'message': 'rejected'}}, '')
    file = tmp_path / 'deck.html'
    file.write_text('<div class="hr-deck">Test</div>')
    args = ['publish', str(file), '--workspace-id', 'wsp_test']
    for flags in ([], ['--kind', 'html_deck'], ['--kind', 'html_deck']):
        with pytest.raises(SystemExit, match='VALIDATION_ERROR'):
            cli.main(args + flags)
    plain, deck, retry = [call['body']['operation_id'] for call in server.calls]
    assert plain != deck
    assert deck == retry
