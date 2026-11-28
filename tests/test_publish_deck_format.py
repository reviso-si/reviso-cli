from unittest.mock import Mock

import pytest

from reviso_cli import cli
from reviso_cli.cli.deck import declared_deck_version

ROOT = '<DIV data-aspect-ratio="16:9" CLASS = "custom hr-deck" data-contract-version="html-deck/1">'
IMAGE = '<img alt="pixel" src="data:image/png;base64,AAAA">'
SLIDE = '<section class="hr-slide" data-slide-id="s01">'
DECK = '<!doctype html><html><head><title>Review</title></head><body>' + ROOT + SLIDE + IMAGE + '</section></DIV></body></html>'


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('DSH_HOME', str(tmp_path / 'dsh'))
    monkeypatch.setenv('REVISO_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    fake = Mock()
    fake.validate_deck.return_value = {"status": "pass"}
    fake.publish.return_value = {'document_id': 'doc_0123456789ab', 'version_id': 'v1',
                                 'review_url': 'https://reviso.work/documents/1'}
    fake.upload_image.return_value = {'url': '/api/documents/doc_0123456789ab/assets/ast_0123456789ab'}
    fake.update.return_value = {'version_id': 'v2'}
    monkeypatch.setattr(cli, '_client', lambda: fake)
    return fake


@pytest.mark.parametrize('extra,source,upload', [([], DECK, True), (['--no-upload-images'], DECK, False),
                                                ([], DECK.replace(IMAGE, ''), False)])
def test_publish_infers_deck_for_both_create_paths(client, tmp_path, extra, source, upload):
    path = tmp_path / 'deck.html'
    path.write_text(source)
    cli.main(['publish', str(path), '--workspace-id', 'ws', *extra])
    args, options = client.publish.call_args
    assert args[2] == 'html'
    assert options['document_kind'] == 'html_deck'
    assert options['deck_contract_version'] == declared_deck_version(args[1]) == 'html-deck/1'
    if upload:
        client.upload_image.assert_called_once()
        final = client.update.call_args.args
        assert final[1] == source.replace('data:image/png;base64,AAAA', '/api/documents/doc_0123456789ab/assets/ast_0123456789ab')
        assert final[2] == 'v1'
    else:
        assert args[1] == source
        client.upload_image.assert_not_called()
        client.update.assert_not_called()


@pytest.mark.parametrize('ext,source', [
    ('md', '# Example\n\n```html\n' + DECK + '\n```'),
    ('html', '<article><code>' + ROOT + '</DIV></code></article>'),
    ('html', '<!-- ' + ROOT + ' --><p>Example</p>'),
    ('html', '<div class="hr-deck-example">Example</div>'),
])
def test_examples_publish_as_documents(client, tmp_path, ext, source):
    path = tmp_path / ('article.' + ext)
    path.write_text(source)
    cli.main(['publish', str(path), '--workspace-id', 'ws'])
    args, options = client.publish.call_args
    assert args[1] == source
    assert 'document_kind' not in options
    client.upload_image.assert_not_called()


def test_deck_entities_and_omitted_head_ending(client, tmp_path):
    path = tmp_path / "deck.html"
    path.write_text("<head><title>Report</title><body>" + DECK.replace("hr-deck", "hr&#45;deck"))
    cli.main(["publish", str(path), "--workspace-id", "ws"])
    assert client.publish.call_args.kwargs["document_kind"] == "html_deck"
