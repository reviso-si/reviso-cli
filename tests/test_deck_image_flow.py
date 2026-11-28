import base64
import hashlib
import json
import random
import struct
import zlib

import pytest

from reviso_cli import cli

DOC = "doc_0123456789ab"
BASE = "ver_first"
VALIDATE = "/api/decks/validate"
UPLOAD = f"/api/documents/{DOC}/assets"
WRITE = f"/api/documents/{DOC}/agent-update"
LATEST = f"/api/documents/{DOC}/latest-content"
URL = UPLOAD + "/ast_0123456789ab"


def png(width, height):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    rnd = random.Random(17)
    pixels = b"".join(b"\0" + rnd.randbytes(width * 3) for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


def deck(images, pages=1):
    markup = ['<div class="hr-deck" data-aspect-ratio="16:9" data-contract-version="html-deck/1">']
    for i in range(pages):
        markup.append(f'<section class="hr-slide" data-slide-id="s{i}"><h2>第 {i + 1} 页</h2>')
        for data in images[i::pages]:
            markup.append(f'<img width="80" height="50" alt="chart" src="data:image/png;base64,{base64.b64encode(data).decode()}">')
        markup.append("</section>")
    return "".join(markup) + "</div>"


def ok(result):
    return (200, result, "")


@pytest.fixture
def source(server, monkeypatch, tmp_path):
    origin = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("REVISO_SERVER", origin)
    monkeypatch.setenv("REVISO_AUTOMATION_KEY", "test-local")
    monkeypatch.setenv("REVISO_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("DSH_SESSION_ID", raising=False)
    monkeypatch.delenv("REVISO_WORKSPACE_ID", raising=False)
    server.routes.update({
        VALIDATE: ok({"status": "pass"}), UPLOAD: ok({"url": URL}),
        "/api/documents": ok({"document_id": DOC, "version_id": BASE,
                              "workspace_id": "wsp_test", "review_url": f"{origin}/documents/{DOC}"}),
        WRITE: ok({"version_id": "ver_committed"}), LATEST: ok({"version_id": BASE})})
    return tmp_path / "presentation.html"


def publish(path):
    cli.main(["publish", str(path), "--workspace-id", "wsp_test", "--json"])


def update(path, *flags):
    cli.main(["update", DOC, str(path), "--description", "Revision", *flags])


def test_large_original_png_validates_publishes_and_updates_on_one_document(source, server, capsys):
    data = png(120, 120)
    content = deck([data] * 51, pages=109)
    source.write_text(content)
    cli.main(["deck", "validate", str(source), "--workspace-id", "wsp_test", "--json"])
    standalone = server.calls[-1]["body"]
    assert len(json.dumps(standalone).encode()) > 2_000_000
    assert standalone["content"] == content
    capsys.readouterr()
    publish(source)
    assert json.loads(capsys.readouterr().out)["document_id"] == DOC
    valid, draft, upload, first = server.calls[1:]
    assert valid["body"] == standalone
    assert draft["body"]["workspace_id"] == "wsp_test"
    assert base64.b64decode(upload["body"]["data_base64"]) == data
    assert first["body"]["content"].count(URL) == 51
    assert first["body"]["content"].count('width="80" height="50"') == 51
    assert first["body"]["content"].count('class="hr-slide"') == 109
    reusable = {hashlib.sha256(data).hexdigest(): URL}
    server.routes[VALIDATE] = ok({"status": "pass", "usage": {"reusable_assets": reusable}})
    revised = content.replace("第 109 页", "revised")
    source.write_text(revised)
    update(source, "--base-version-id", "ver_committed")
    scoped, final = server.calls[5:]
    assert scoped["body"]["document_id"] == DOC and scoped["body"]["content"] == revised
    assert final["path"] == WRITE and final["body"]["base_version_id"] == "ver_committed"
    assert final["body"]["content"] == first["body"]["content"].replace("第 109 页", "revised")
    assert {call["authorization"] for call in server.calls} == {"Bearer test-local"}


def test_rejected_pixels_do_not_create_a_draft(source, server, capsys):
    content = deck([b"not a PNG"])
    source.write_text(content)
    server.routes[VALIDATE] = ok({"status": "fail", "diagnostics": [
        {"code": "invalid_image", "message": "Image cannot be decoded", "slide_id": "s0"}]})
    with pytest.raises(SystemExit) as exc:
        publish(source)
    assert exc.value.code == 1
    assert [call["path"] for call in server.calls] == [VALIDATE]
    assert server.calls[0]["body"]["content"] == content
    assert json.loads(capsys.readouterr().out)["diagnostics"][0]["slide_id"] == "s0"


def test_update_retries_only_the_unconfirmed_upload_and_keeps_cas_base(source, server):
    first, second = png(1, 1), png(2, 2)
    source.write_text(deck([first, second]))
    server.routes[UPLOAD] = lambda call: ((403, {"error": {"code": "FORBIDDEN", "message": "upload_asset"}}, "")
        if call["body"]["data_base64"] == base64.b64encode(second).decode() else ok({"url": URL}))
    with pytest.raises(SystemExit, match="upload_asset"):
        update(source, "--force-latest")
    assert [call["path"] for call in server.calls] == [LATEST, VALIDATE, UPLOAD, UPLOAD]
    server.routes[LATEST] = ok({"version_id": "ver_human_edit"})
    server.routes[UPLOAD] = ok({"url": UPLOAD + "/ast_aaaaaaaaaaaa"})
    server.routes[WRITE] = (409, {"error": {"code": "CAS_CONFLICT", "message": "base changed"}}, "")
    with pytest.raises(SystemExit, match="CAS_CONFLICT"):
        update(source, "--force-latest")
    assert [call["path"] for call in server.calls[4:]] == [UPLOAD, WRITE]
    assert server.calls[3]["body"] == server.calls[4]["body"]
    assert server.calls[-1]["body"]["base_version_id"] == BASE
    assert URL in server.calls[-1]["body"]["content"]
    server.routes[WRITE] = ok({"version_id": "ver_committed"})
    update(source, "--force-latest")
    assert server.calls[-1] == server.calls[-2]


@pytest.mark.parametrize("url", ["https://example.test/asset", "/api/documents/doc_aaaaaaaaaaaa/assets/ast_aaaaaaaaaaaa"])
def test_reusable_urls_belong_to_the_document(source, server, url):
    data = png(2, 3)
    source.write_text(deck([data, data]))
    reusable = {hashlib.sha256(data).hexdigest(): url}
    server.routes[VALIDATE] = ok({"status": "pass", "usage": {"reusable_assets": reusable}})
    update(source, "--base-version-id", BASE)
    assert [call["path"] for call in server.calls] == [VALIDATE, UPLOAD, WRITE]
    assert server.calls[-1]["body"]["content"].count(URL) == 2


def test_inline_mode_and_an_ordinary_article_keep_the_original_source(source, server):
    content = deck([png(3, 5)])
    source.write_text(content)
    cli.main(["deck", "validate", str(source), "--document-id", DOC, "--no-upload-images", "--json"])
    assert server.calls[-1]["body"]["image_mode"] == "inline"
    update(source, "--base-version-id", BASE, "--no-upload-images")
    assert server.calls[-1]["body"]["content"] == content
    article = f"<article><pre>{content}</pre></article>"
    source.write_text(article)
    update(source, "--base-version-id", BASE)
    assert [call["path"] for call in server.calls] == [VALIDATE, WRITE, WRITE]
    assert server.calls[-1]["body"]["content"] == article


def test_folder_preflight_uses_the_same_create_scope_including_the_default_workspace(source, server):
    source.write_text(deck([png(3, 5)]))
    cli.main(["deck", "validate", str(source), "--json"])
    assert "workspace_id" not in server.calls[-1]["body"]
    cli.main(["deck", "validate", str(source), "--workspace-id", "wsp_test", "--parent-id", "fld_test", "--json"])
    assert server.calls[-1]["body"]["workspace_id"] == "wsp_test"
    assert server.calls[-1]["body"]["parent_id"] == "fld_test"
    cli.main(["publish", str(source), "--parent-id", "fld_test"])
    preflight, create = server.calls[2:4]
    assert preflight["body"]["workspace_id"] == create["body"]["workspace_id"] == ""
    assert preflight["body"]["parent_id"] == create["body"]["parent_id"] == "fld_test"


def test_compact_uploads_keep_original_css_and_omit_repeated_bytes(source, server, monkeypatch):
    data = png(23, 24)
    encoded = base64.b64encode(data).decode()
    uri = "data:image/png;base64," + encoded
    css = f"""<style>/* url({uri}) */ .a::before{{content:"url({uri})"}} .a{{background:URL( '{uri}' )}}</style>"""
    content = css + deck([data] * 2)
    source.write_text(content)
    publish(source)
    checked, _, upload, final = server.calls
    assert checked["manifest"] == "1"
    body = checked["body"]
    replacement = "reviso-asset:" + hashlib.sha256(data).hexdigest()
    assert body["content"].count(replacement) == 3
    assert body["content"].count(uri) == 2
    assert list(body["embedded_assets"].values()) == [{"content_type": "image/png", "data_base64": encoded}]
    assert body["original_source_bytes"] == len(content.encode())
    assert upload["path"] == UPLOAD
    assert final["body"]["content"] == body["content"].replace(replacement, URL)
    monkeypatch.setenv("REVISO_MAX_PUBLISH_JSON_BYTES", "4000")
    content = deck([data] * 4)
    source.write_text(content)
    cli.main(["deck", "validate", str(source), "--json"])
    body = server.calls[-1]["body"]
    assert len(json.dumps(body)) < 4000 < body["original_source_bytes"]
    assert body["content"].count(replacement) == 4


def test_overlapping_image_publish_shares_id_until_both_finish(source, server, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from reviso_cli.client import RevisoClient
    slow, release = Event(), Event()
    validate = RevisoClient.validate_deck

    def delayed(client, *args, **kwargs):
        if not slow.is_set():
            slow.set()
            assert release.wait(5)
        return validate(client, *args, **kwargs)

    monkeypatch.setattr(RevisoClient, "validate_deck", delayed)
    source.write_text(deck([png(3, 5)]))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(publish, source)
        assert slow.wait(5)
        try:
            publish(source)
        finally:
            release.set()
        first.result(timeout=5)
    publish(source)
    first, replay, independent = [c["body"]["operation_id"] for c in server.calls if c["path"] == "/api/documents"]
    assert first == replay != independent


def test_inline_publish_resumes_legacy_journal(source, server):
    from reviso_cli import command_journal

    content = deck([png(1, 1)])
    source.write_text(content)
    old_parts = [source.name, content, "html", "Initial draft", "wsp_test", ""]
    original = command_journal.operation_id_for("publish", old_parts)
    cli.main(["publish", str(source), "--workspace-id", "wsp_test", "--no-upload-images"])
    assert [(item["path"], item["body"]["operation_id"]) for item in server.calls] == [("/api/documents", original)]


def test_previous_upload_plan_replays_exact_final_body_after_upgrade(source, server):
    from reviso_cli import command_journal

    pixel = png(1, 1)
    uri = "data:image/png;base64," + base64.b64encode(pixel).decode()
    css = f"<style>.chart{{background:url({uri})}}</style>"
    content = css + deck([pixel, pixel])
    source.write_text(content)
    parts = [source.name, content, "html", "Initial draft", "wsp_test", "",
             "server", f"http://127.0.0.1:{server.server_port}"]
    previous = command_journal.reserve("publish", parts, resolve=lambda: {
        "asset_stem": source.stem, "reusable_assets": {hashlib.sha256(pixel).hexdigest(): URL}})
    publish(source)
    draft, final = server.calls
    assert draft["body"]["operation_id"] == previous["operation_id"]
    assert final["body"]["content"] == css + deck([pixel, pixel]).replace(uri, URL)
