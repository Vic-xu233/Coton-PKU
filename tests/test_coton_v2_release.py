"""Regression tests for Coton v2.0.0 Windows release capabilities."""
from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from pku_sync import __version__
from pku_sync.autoupdate import PATCH_ASSET_NAME, RELEASE_REPO
from pku_sync.config import Settings
from pku_sync.note_editor import write_json
from pku_sync.panel.connection import build_fake_connection_service
from pku_sync.panel.webapi import create_app
from pku_sync.storage_paths import resolve_account_data_dir, win_long_path


def test_coton_v2_version_and_release_defaults():
    assert __version__ == "2.0.0"
    assert RELEASE_REPO == "Vic-xu233/Coton-PKU"
    assert PATCH_ASSET_NAME == "Coton-source.zip"
    s = Settings(_env_file=None)
    assert s.notes_model == "deepseek-flash"
    assert s.transcription_backend == "dashscope"
    assert s.asr_model == "qwen-audio-3.1-asr-flash"
    assert s.vision_model == "qwen3-vl-plus"


def test_coton_v2_katex_and_routes(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path)
    app = create_app(settings=s, connection_service=build_fake_connection_service())
    client = TestClient(app)

    html = client.get("/app").text
    assert "Coton (Course to Notes)" in html
    assert "/app/katex/katex.min.css" in html
    assert "/app/katex/katex.min.js" in html

    assert client.get("/app/katex/katex.min.js").status_code == 200
    assert client.get("/app/katex/katex.min.css").status_code == 200
    assert client.get("/app/katex/fonts/KaTeX_Main-Regular.woff2").status_code == 200
    assert client.get("/api/settings/local-asr/status").status_code == 200
    assert client.get("/api/campus/session-check").status_code == 200

    courses_payload = client.get("/api/campus/courses").json()
    assert "newest_term" in courses_payload

    app_js = client.get("/app/app.js").text
    assert "coton2026@126.com" in app_js
    assert "open-local-asr-installer" in app_js
    assert "campus-term-bar" in app_js
    assert "slide-verify-decision" in app_js
    assert "checkCampusSession" in app_js
    assert "导出本课笔记 (.zip)" in app_js

    # Print staging endpoint must reject non-loopback clients
    assert client.get("/api/campus/print-staging/0123456789abcdef0123456789abcdef").status_code == 403


def test_per_account_isolation_and_win_long_path(tmp_path):
    acct_a = resolve_account_data_dir(tmp_path, "2400000001", migrate_legacy=False)
    acct_b = resolve_account_data_dir(tmp_path, "2400000002", migrate_legacy=False)
    assert acct_a != acct_b
    assert acct_a.name == "2400000001"
    assert acct_b.name == "2400000002"

    deep = (
        tmp_path
        / "accounts"
        / "2400000001"
        / "货币的秩序_国际货币体系的演进和未来_25-26学年第2学期本研合上"
        / "recordings"
        / "2026-03-06_2026-03-06第10-12节"
        / ".notes-parts"
        / "source-positioned-knowledge-notes-v2"
        / ("a" * 64 + ".json")
    )
    if os.name == "nt":
        assert str(win_long_path(deep)).startswith("\\\\?\\")
    try:
        write_json(deep, {"ok": True, "v": "2.0.0"})
        loaded = json.loads(win_long_path(deep).read_text("utf-8"))
        assert loaded == {"ok": True, "v": "2.0.0"}
    finally:
        win_long_path(deep).unlink(missing_ok=True)


def test_mp4_in_resource_not_misclassified_as_hls_and_hls_guard():
    import httpx
    from pku_sync.media import _fetch_hls_playlist_text
    from pku_sync.recordings import _pick_m3u8, _pick_mp4

    content = {
        "playback": {"url": "https://resourcese.pku.edu.cn/play/video/source.mp4"},
        "resource": {
            "multi_path": {
                "fhd": "https://resourcese.pku.edu.cn/play/0/abc_1080_low.mp4",
            }
        },
    }
    assert _pick_m3u8(content) == ""
    assert _pick_mp4(content) == "https://resourcese.pku.edu.cn/play/video/source.mp4"

    content_only_resource = {
        "resource": {"multi_path": {"fhd": "https://resourcese.pku.edu.cn/play/0/abc_1080_low.mp4"}}
    }
    assert _pick_m3u8(content_only_resource) == ""
    assert _pick_mp4(content_only_resource).endswith("_1080_low.mp4")

    content_real_hls = {
        "resource": {"multi_path": {"hd": "https://resourcese.pku.edu.cn/play/0/index.m3u8?token=1"}}
    }
    assert _pick_m3u8(content_real_hls) == "https://resourcese.pku.edu.cn/play/0/index.m3u8?token=1"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "video/mp4", "Content-Length": "2405444007"},
            content=b"\x00\x00\x00\x20ftypisom",
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        text, _, err = _fetch_hls_playlist_text(client, "https://resourcese.pku.edu.cn/fake.m3u8")
        assert text is None and err is not None and "non-playlist" in (err.error or "")
