"""Tests for macOS GitHub Releases update prompt, SHA-256 verification, and one-click DMG download."""
from __future__ import annotations

import hashlib
from pathlib import Path
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx

from pku_sync import autoupdate
from pku_sync.panel import webapi


def _sample_release(tag: str = "v0.1.70", repo: str = "Vic-xu233/Coton-PKU") -> dict:
    return {
        "tag_name": tag,
        "html_url": f"https://github.com/{repo}/releases/tag/{tag}",
        "body": "## 更新内容\n- 修复进度条显示\n- 新增登录过期提示",
        "assets": [
            {
                "name": f"Coton-{tag.lstrip('v')}-Apple-Silicon.dmg",
                "browser_download_url": f"https://github.com/{repo}/releases/download/{tag}/Coton-{tag.lstrip('v')}-Apple-Silicon.dmg",
                "size": 1024,
            },
            {
                "name": f"Coton-{tag.lstrip('v')}-Intel.dmg",
                "browser_download_url": f"https://github.com/{repo}/releases/download/{tag}/Coton-{tag.lstrip('v')}-Intel.dmg",
                "size": 2048,
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": f"https://github.com/{repo}/releases/download/{tag}/SHA256SUMS.txt",
                "size": 120,
            },
        ],
    }


def test_desktop_updater_detects_newer_version_and_matches_arch():
    updater_arm = autoupdate.DesktopReleaseUpdater(
        current_version="0.1.69",
        repo="Vic-xu233/Coton-PKU",
        manifest_fetcher=lambda url: _sample_release("v0.1.70"),
        platform_name="darwin",
        machine="arm64",
    )
    info = updater_arm.check(force=True)
    assert info["status"] == "available"
    assert info["available"] is True
    assert info["latest_version"] == "0.1.70"
    assert info["asset_name"] == "Coton-0.1.70-Apple-Silicon.dmg"
    assert info["can_download_dmg"] is True
    assert info["has_sha256"] is True
    assert "修复进度条显示" in info["release_notes"]

    updater_intel = autoupdate.DesktopReleaseUpdater(
        current_version="0.1.69",
        repo="Vic-xu233/Coton-PKU",
        manifest_fetcher=lambda url: _sample_release("v0.1.70"),
        platform_name="darwin",
        machine="x86_64",
    )
    intel_info = updater_intel.check(force=True)
    assert intel_info["asset_name"] == "Coton-0.1.70-Intel.dmg"


def test_desktop_updater_reports_up_to_date_and_offline_silently():
    up_to_date = autoupdate.DesktopReleaseUpdater(
        current_version="0.1.70",
        repo="Vic-xu233/Coton-PKU",
        manifest_fetcher=lambda url: _sample_release("v0.1.70"),
        platform_name="darwin",
        machine="arm64",
    ).check(force=True)
    assert up_to_date["status"] == "up_to_date"
    assert up_to_date["available"] is False

    def fail_net(_url: str) -> dict:
        raise httpx.ConnectError("offline")

    offline = autoupdate.DesktopReleaseUpdater(
        current_version="0.1.69",
        repo="Vic-xu233/Coton-PKU",
        manifest_fetcher=fail_net,
        platform_name="darwin",
        machine="arm64",
    ).check(force=True)
    assert offline["status"] == "unavailable"
    assert offline["available"] is False


def test_desktop_updater_rejects_untrusted_download_host():
    bad = _sample_release("v0.1.70")
    bad["assets"][0]["browser_download_url"] = "https://evil.example/Coton-0.1.70-Apple-Silicon.dmg"
    bad["assets"] = [bad["assets"][0]]
    info = autoupdate.DesktopReleaseUpdater(
        current_version="0.1.69",
        repo="Vic-xu233/Coton-PKU",
        manifest_fetcher=lambda url: bad,
        platform_name="darwin",
        machine="arm64",
    ).check(force=True)
    assert info["available"] is True
    assert info["can_download_dmg"] is False
    assert info["asset_name"] == ""


def test_desktop_updater_downloads_verifies_sha256_and_opens_dmg(tmp_path: Path, monkeypatch):
    payload = b"fake-dmg-binary-content-for-coton-update-test" * 32
    expected_sha = hashlib.sha256(payload).hexdigest()
    opened: list[Path] = []

    updater = autoupdate.DesktopReleaseUpdater(
        current_version="0.1.69",
        repo="Vic-xu233/Coton-PKU",
        downloads_dir=tmp_path,
        manifest_fetcher=lambda url: _sample_release("v0.1.70"),
        text_fetcher=lambda url: f"{expected_sha}  Coton-0.1.70-Apple-Silicon.dmg\n",
        platform_name="darwin",
        machine="arm64",
        file_opener=lambda p: opened.append(p) or True,
    )

    def fake_stream(asset_url: str, part_path: Path, expected_size: int) -> str:
        part_path.write_bytes(payload)
        return expected_sha

    monkeypatch.setattr(updater, "_stream_download_dmg", fake_stream)
    snap = updater.start_download_and_open()
    assert snap["download"]["state"] in ("downloading", "verifying", "ready")

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        cur = updater.status()
        if cur["download"]["state"] in ("ready", "failed"):
            break
        time.sleep(0.01)

    final = updater.status()
    assert final["download"]["state"] == "ready"
    assert final["download"]["verified"] is True
    assert final["download"]["percent"] == 100
    dest = tmp_path / "Coton-0.1.70-Apple-Silicon.dmg"
    assert dest.is_file() and dest.read_bytes() == payload
    assert opened == [dest]


def test_desktop_updater_deletes_corrupt_dmg_on_sha256_mismatch(tmp_path: Path, monkeypatch):
    payload = b"corrupted-dmg-bytes"
    opened: list[Path] = []
    updater = autoupdate.DesktopReleaseUpdater(
        current_version="0.1.69",
        repo="Vic-xu233/Coton-PKU",
        downloads_dir=tmp_path,
        manifest_fetcher=lambda url: _sample_release("v0.1.70"),
        text_fetcher=lambda url: ("0" * 64) + "  Coton-0.1.70-Apple-Silicon.dmg\n",
        platform_name="darwin",
        machine="arm64",
        file_opener=lambda p: opened.append(p) or True,
    )

    def fake_stream(asset_url: str, part_path: Path, expected_size: int) -> str:
        part_path.write_bytes(payload)
        return hashlib.sha256(payload).hexdigest()

    monkeypatch.setattr(updater, "_stream_download_dmg", fake_stream)
    updater.start_download_and_open()

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        cur = updater.status()
        if cur["download"]["state"] in ("ready", "failed"):
            break
        time.sleep(0.01)

    final = updater.status()
    assert final["download"]["state"] == "failed"
    assert "SHA-256" in final["download"]["error"]
    assert not (tmp_path / "Coton-0.1.70-Apple-Silicon.dmg").exists()
    assert not (tmp_path / "Coton-0.1.70-Apple-Silicon.dmg.coton-part").exists()
    assert opened == []


def test_webapi_desktop_update_routes(tmp_path: Path):
    opened_urls: list[str] = []
    settings = SimpleNamespace(
        data_dir=tmp_path,
        cloud_transcribe_url="https://relay.invalid/v1/transcribe",
        platform_token="",
        transcription_backend="local",
    )
    app = webapi.create_app(
        settings=settings,
        notion_opener=lambda url: opened_urls.append(url) or True,
    )
    app.state.desktop_updater._manifest_fetcher = lambda url: _sample_release("v0.1.70")
    app.state.desktop_updater._platform = "darwin"
    app.state.desktop_updater._machine = "arm64"
    app.state.desktop_updater.current_version = "0.1.69"

    client = TestClient(app)
    resp = client.get("/api/update/desktop?refresh=1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is True
    assert body["latest_version"] == "0.1.70"
    assert body["can_download_dmg"] is True

    open_resp = client.post("/api/update/desktop/open-release")
    assert open_resp.status_code == 200
    assert opened_urls == ["https://github.com/Vic-xu233/Coton-PKU/releases/tag/v0.1.70"]
