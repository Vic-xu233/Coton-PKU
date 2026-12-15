"""Local version reporting and opt-in GitHub Releases 4 MB patch updates.

How to enable one-click online patch updates after creating your GitHub repo:
  1. Set ``RELEASE_REPO = "your-github-username/your-repo-name"`` below
     (or set environment variable ``PKU_UPDATE_REPO``).
  2. Upload ``PKU-All-in-One-source.zip`` (produced by ``scripts/build_release.py``)
     as a Release asset tagged ``vX.Y.Z`` on your GitHub repository.
  3. Users will automatically see update notices in the sidebar and can apply
     the lightweight ~4 MB code patch without losing ``.env``, ``data/``, or
     their installed ``runtime/`` / CUDA libraries.

While ``RELEASE_REPO`` is empty, remote update checks against upstream are
disabled cleanly so portable users never receive incompatible upgrade prompts.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from importlib.metadata import PackageNotFoundError, version as distribution_version
import io
import json
import logging
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from typing import Callable
from urllib.parse import urlsplit
import webbrowser
import zipfile

import httpx

# 建好你的 GitHub 仓库后，把下面改成 "你的用户名/仓库名" 即可开启一键 4MB 在线补丁更新
RELEASE_REPO = ""
DESKTOP_RELEASE_REPO = "Vic-xu233/Coton-PKU"
PATCH_ASSET_NAME = "Coton-source.zip"
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_DESKTOP_CHECK_TTL_SECONDS = 1800.0
_DESKTOP_CHECK_TIMEOUT_SECONDS = 6.0
_DESKTOP_DOWNLOAD_TIMEOUT_SECONDS = 300.0

GITHUB_RELEASE_URL = (
    f"https://api.github.com/repos/{RELEASE_REPO}/releases/latest" if RELEASE_REPO else ""
)
UPDATE_TIMEOUT_SECONDS = 5.0
UPGRADE_TIMEOUT_SECONDS = 300.0
TOOL_NAME = "pku-course-sync"
LOG = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PROTECTED_TOP_LEVEL = frozenset({".env", "data", "runtime", ".coton-venv", ".venv", ".tools", ".git", "dist"})


@dataclass(frozen=True)
class UpdateCheck:
    current_version: str
    available_version: str | None
    status: str


@dataclass(frozen=True)
class ApplyOutcome:
    status: str
    version: str | None


def _active_release_repo() -> str:
    return (os.environ.get("PKU_UPDATE_REPO", "").strip() or RELEASE_REPO).strip().strip("/")


def _release_api_url() -> str:
    repo = _active_release_repo()
    return f"https://api.github.com/repos/{repo}/releases/latest" if repo else ""


def installed_version() -> str:
    """Read version from local pyproject.toml first (works in portable & source modes)."""
    pyproject = _REPO_ROOT / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            raw = data.get("project", {}).get("version")
            clean = _normalized_version(raw)
            if clean:
                return clean
        except Exception:
            pass
    try:
        return distribution_version(TOOL_NAME)
    except PackageNotFoundError:
        return "0.0.0"


def _normalized_version(raw: object) -> str | None:
    value = str(raw or "").strip().lstrip("v")
    parts = value.split(".")
    if not parts or any(not part.isdigit() for part in parts):
        return None
    return ".".join(str(int(part)) for part in parts)


def _is_newer(candidate: str, current: str) -> bool:
    left = tuple(int(part) for part in candidate.split("."))
    right = tuple(int(part) for part in current.split("."))
    width = max(len(left), len(right))
    return left + (0,) * (width - len(left)) > right + (0,) * (width - len(right))


def fetch_release_version() -> str:
    """Read the configured GitHub Releases manifest with a bounded request."""
    api_url = _release_api_url()
    if not api_url:
        raise ValueError("no update repository configured")
    response = httpx.get(
        api_url,
        headers={"Accept": "application/vnd.github+json"},
        timeout=UPDATE_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    release = _normalized_version(response.json().get("tag_name"))
    if release is None:
        raise ValueError("release manifest has no valid tag_name")
    return release


def _apply_portable_source_patch(expected_version: str) -> None:
    """Download and overlay only code files from Coton-source.zip, preserving user data."""
    api_url = _release_api_url()
    if not api_url:
        raise RuntimeError("未配置更新仓库地址。")
    meta_resp = httpx.get(
        api_url,
        headers={"Accept": "application/vnd.github+json"},
        timeout=15.0,
    )
    meta_resp.raise_for_status()
    meta = meta_resp.json()
    assets = meta.get("assets") if isinstance(meta, dict) else None
    download_url = ""
    if isinstance(assets, list):
        for asset in assets:
            if isinstance(asset, dict) and asset.get("name") == PATCH_ASSET_NAME:
                download_url = str(asset.get("browser_download_url") or "")
                break
    if not download_url:
        raise RuntimeError(f"Release v{expected_version} 未找到补丁包 {PATCH_ASSET_NAME}。")

    zip_resp = httpx.get(download_url, follow_redirects=True, timeout=UPGRADE_TIMEOUT_SECONDS)
    zip_resp.raise_for_status()

    with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            parts = Path(member.filename).parts
            if len(parts) < 2:
                continue
            # Strip top-level archive folder (e.g. "PKU-All-in-One/...")
            rel = Path(*parts[1:])
            if not rel.parts or rel.is_absolute() or ".." in rel.parts:
                continue
            if rel.parts[0].lower() in _PROTECTED_TOP_LEVEL:
                continue
            dest = (_REPO_ROOT / rel).resolve()
            if not dest.is_relative_to(_REPO_ROOT.resolve()):
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(dest.suffix + ".upd")
            with zf.open(member, "r") as src_f, open(tmp, "wb") as dst_f:
                shutil.copyfileobj(src_f, dst_f)
            tmp.replace(dest)


class UpdateService:
    """State is local metadata only, never an in-process or silent update."""

    def __init__(
        self,
        *,
        current_version: str | None = None,
        state_path: Path,
        fetcher: Callable[[], str] = fetch_release_version,
        upgrade_runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
        desktop_managed: bool = False,
    ):
        self.current_version = _normalized_version(current_version or installed_version()) or "0.0.0"
        self.state_path = state_path
        self._fetcher = fetcher
        self._upgrade_runner = upgrade_runner
        self.desktop_managed = desktop_managed or (not bool(_active_release_repo()))
        self._last_check: UpdateCheck | None = None

    @classmethod
    def from_settings(cls, settings, **kwargs) -> UpdateService:
        kwargs.setdefault(
            "desktop_managed",
            os.environ.get("PKU_DESKTOP_APP") == "1" or (not bool(_active_release_repo())),
        )
        return cls(
            state_path=Path(settings.data_dir) / "update-pending.json",
            **kwargs,
        )

    def check(self) -> UpdateCheck:
        """Return availability, while an unreachable manifest remains invisible."""
        if self.desktop_managed:
            return UpdateCheck(self.current_version, None, "desktop_managed")
        try:
            available = _normalized_version(self._fetcher())
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            result = UpdateCheck(self.current_version, None, "unavailable")
        else:
            newer = bool(available) and _is_newer(available, self.current_version)
            result = UpdateCheck(
                self.current_version,
                available if newer else None,
                "available" if newer else "up_to_date",
            )
        self._last_check = result
        return result

    def request_apply(self, available_version: str) -> None:
        """Queue an explicit user-requested update for a future process start."""
        if self.desktop_managed:
            raise ValueError("updates are managed manually until RELEASE_REPO is configured")
        clean = _normalized_version(available_version)
        if clean is None:
            raise ValueError("invalid update version")
        pending = self._read_state()
        offered = (
            self._last_check.available_version
            if self._last_check is not None
            else _normalized_version(pending.get("version"))
        )
        if clean != offered:
            raise ValueError("update version was not offered")
        self._write_state({"status": "requested", "version": clean})
        LOG.info("Update %s requested; it will apply on the next start.", clean)

    def apply_pending(self) -> ApplyOutcome:
        """Apply a queued 4 MB source patch during startup without touching user data."""
        if self.desktop_managed:
            return ApplyOutcome("none", None)
        pending = self._read_state()
        if pending.get("status") != "requested":
            return ApplyOutcome(pending.get("status", "none"), pending.get("version"))
        requested = _normalized_version(pending.get("version"))
        if requested is None:
            self.state_path.unlink(missing_ok=True)
            return ApplyOutcome("none", None)
        try:
            _apply_portable_source_patch(requested)
        except Exception:
            self._write_state({"status": "deferred", "version": requested})
            LOG.warning(
                "Update %s deferred after patch failure; the current version remains runnable.",
                requested,
            )
            return ApplyOutcome("deferred", requested)
        self.state_path.unlink(missing_ok=True)
        self.current_version = installed_version()
        LOG.info("Update %s applied; the restarted panel will report the installed version.", requested)
        return ApplyOutcome("applied", requested)

    def panel_state(self, *, check: bool = False) -> dict:
        """Safe browser payload, deliberately omitting error details and commands."""
        if self.desktop_managed:
            return {"version": self.current_version, "status": "desktop_managed"}
        pending = self._read_state()
        if pending.get("status") in {"deferred", "requested"}:
            available = _normalized_version(pending.get("version"))
            if available is None:
                self.state_path.unlink(missing_ok=True)
            else:
                return {
                    "version": self.current_version,
                    "status": pending["status"],
                    "available_version": available,
                }
        result = self.check() if check or self._last_check is None else self._last_check
        payload = {"version": self.current_version, "status": result.status}
        if result.available_version:
            payload["available_version"] = result.available_version
        return payload

    def _read_state(self) -> dict:
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def _write_state(self, payload: dict) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        temporary.replace(self.state_path)


def _active_desktop_release_repo() -> str:
    candidate = (
        os.environ.get("PKU_DESKTOP_UPDATE_REPO", "").strip()
        or os.environ.get("PKU_UPDATE_REPO", "").strip()
        or DESKTOP_RELEASE_REPO
    ).strip().strip("/")
    if candidate.casefold() in {"off", "none", "disabled"}:
        return ""
    return candidate if _REPO_SLUG_RE.match(candidate) else ""


def _is_trusted_release_url(url: str, repo: str, *, download_only: bool = False) -> bool:
    if not isinstance(url, str) or not url or not repo:
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme != "https" or (parsed.hostname or "").lower() != "github.com":
        return False
    if parsed.username or parsed.password or parsed.port is not None:
        return False
    prefix = f"/{repo}/releases/download/" if download_only else f"/{repo}/releases"
    return parsed.path.startswith(prefix)


def _fetch_json_with_fallback(url: str, *, timeout: float = _DESKTOP_CHECK_TIMEOUT_SECONDS) -> dict:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "Coton-Updater"}
    last_exc: Exception | None = None
    for trust_env in (True, False):
        try:
            with httpx.Client(trust_env=trust_env, follow_redirects=True, timeout=timeout) as client:
                resp = client.get(url, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                return data if isinstance(data, dict) else {}
        except httpx.TransportError as exc:
            last_exc = exc
            continue
    if last_exc is not None:
        raise last_exc
    return {}


def _fetch_text_with_fallback(url: str, *, timeout: float = 15.0) -> str:
    headers = {"User-Agent": "Coton-Updater"}
    last_exc: Exception | None = None
    for trust_env in (True, False):
        try:
            with httpx.Client(trust_env=trust_env, follow_redirects=True, timeout=timeout) as client:
                resp = client.get(url, headers=headers)
                resp.raise_for_status()
                return resp.text
        except httpx.TransportError as exc:
            last_exc = exc
            continue
    if last_exc is not None:
        raise last_exc
    return ""


def _pick_macos_dmg_asset(assets: list, repo: str, machine: str | None = None) -> tuple[dict | None, str]:
    """Select the architecture-matched macOS DMG asset and optional SHA256SUMS URL."""
    arch = (machine or platform.machine() or "").lower()
    is_arm = arch in {"arm64", "aarch64"}
    is_intel = arch in {"x86_64", "amd64"}
    dmgs: list[dict] = []
    sha_url = ""
    for raw in assets or []:
        if not isinstance(raw, dict):
            continue
        name = Path(str(raw.get("name") or "")).name
        url = str(raw.get("browser_download_url") or "").strip()
        if not name or not _is_trusted_release_url(url, repo, download_only=True):
            continue
        low = name.lower()
        if low == "sha256sums.txt":
            sha_url = url
        elif low.endswith(".dmg"):
            dmgs.append(
                {
                    "name": name,
                    "url": url,
                    "size": int(raw.get("size") or 0),
                }
            )
    if not dmgs:
        return None, sha_url
    if is_arm:
        for item in dmgs:
            low = item["name"].lower()
            if any(tok in low for tok in ("apple-silicon", "arm64", "aarch64")):
                return item, sha_url
        non_intel = [
            item for item in dmgs if not any(tok in item["name"].lower() for tok in ("intel", "x86_64", "x64"))
        ]
        if len(non_intel) == 1:
            return non_intel[0], sha_url
        return None, sha_url
    if is_intel:
        for item in dmgs:
            low = item["name"].lower()
            if any(tok in low for tok in ("intel", "x86_64", "x64")):
                return item, sha_url
        return None, sha_url
    return dmgs[0], sha_url


def _parse_sha256_for_asset(sums_text: str, asset_name: str) -> str:
    target = Path(asset_name).name
    for line in (sums_text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split()
        if len(parts) < 2:
            continue
        digest = parts[0].lower()
        fname = Path(parts[-1].lstrip("*")).name
        if fname == target and len(digest) == 64 and all(ch in "0123456789abcdef" for ch in digest):
            return digest
    return ""


def _summarize_release_notes(body: object) -> str:
    raw = str(body or "").strip()
    if not raw:
        return ""
    lines = []
    for line in raw.splitlines():
        cleaned = re.sub(r"^[#>*\-\s`]+", "", line).strip()
        cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
        if not cleaned or cleaned.startswith("http"):
            continue
        lines.append(cleaned)
        if len("；".join(lines)) >= 140:
            break
    summary = "；".join(lines)
    return summary[:160] + ("…" if len(summary) > 160 else "")


class DesktopReleaseUpdater:
    """GitHub Releases checker and verified one-click DMG downloader for macOS desktop builds."""

    def __init__(
        self,
        *,
        current_version: str | None = None,
        repo: str | None = None,
        downloads_dir: Path | None = None,
        manifest_fetcher: Callable[[str], dict] | None = None,
        text_fetcher: Callable[[str], str] | None = None,
        platform_name: str | None = None,
        machine: str | None = None,
        file_opener: Callable[[Path], bool] | None = None,
    ) -> None:
        self.current_version = _normalized_version(current_version or installed_version()) or "0.0.0"
        self._explicit_repo = repo
        self._downloads_dir = downloads_dir
        self._manifest_fetcher = manifest_fetcher or _fetch_json_with_fallback
        self._text_fetcher = text_fetcher or _fetch_text_with_fallback
        self._platform = platform_name or sys.platform
        self._machine = machine or platform.machine()
        self._file_opener = file_opener
        self._lock = threading.RLock()
        self._checked_at: float = 0.0
        self._release: dict | None = None
        self._download: dict = {
            "state": "idle",
            "version": "",
            "asset_name": "",
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "percent": 0,
            "file_path": "",
            "verified": False,
            "error": "",
        }
        self._downloading = False

    def _repo(self) -> str:
        if self._explicit_repo is not None:
            cand = self._explicit_repo.strip().strip("/")
            return cand if _REPO_SLUG_RE.match(cand) else ""
        return _active_desktop_release_repo()

    def _target_downloads_dir(self) -> Path:
        if self._downloads_dir is not None:
            return Path(self._downloads_dir)
        return Path.home() / "Downloads"

    def _open_local_file(self, path: Path) -> bool:
        if self._file_opener is not None:
            return bool(self._file_opener(path))
        if self._platform == "darwin":
            subprocess.Popen(["/usr/bin/open", str(path)])
            return True
        if self._platform == "win32" and hasattr(os, "startfile"):
            os.startfile(str(path))  # type: ignore[attr-defined]
            return True
        return False

    def check(self, *, force: bool = False) -> dict:
        repo = self._repo()
        if not repo:
            return self._snapshot(status="disabled", repo="")
        now = time.monotonic()
        with self._lock:
            if (
                not force
                and self._release is not None
                and (now - self._checked_at) < _DESKTOP_CHECK_TTL_SECONDS
            ):
                return self._snapshot(status=self._release["status"], repo=repo)
        api_url = f"https://api.github.com/repos/{repo}/releases/latest"
        try:
            meta = self._manifest_fetcher(api_url)
        except Exception:
            LOG.debug("desktop release check skipped (unreachable)", exc_info=True)
            with self._lock:
                self._checked_at = now
                self._release = {"status": "unavailable"}
                return self._snapshot(status="unavailable", repo=repo)
        latest = _normalized_version((meta or {}).get("tag_name"))
        if not latest:
            with self._lock:
                self._checked_at = now
                self._release = {"status": "unavailable"}
                return self._snapshot(status="unavailable", repo=repo)
        html_url = str((meta or {}).get("html_url") or "").strip()
        if not _is_trusted_release_url(html_url, repo, download_only=False):
            html_url = f"https://github.com/{repo}/releases/latest"
        dmg_asset, sha_url = _pick_macos_dmg_asset(
            (meta or {}).get("assets") or [],
            repo,
            machine=self._machine,
        )
        available = _is_newer(latest, self.current_version)
        status = "available" if available else "up_to_date"
        parsed = {
            "status": status,
            "latest_version": latest,
            "available": available,
            "release_url": html_url,
            "asset_name": dmg_asset["name"] if dmg_asset else "",
            "asset_url": dmg_asset["url"] if dmg_asset else "",
            "asset_size": dmg_asset["size"] if dmg_asset else 0,
            "sha256_url": sha_url,
            "release_notes": _summarize_release_notes((meta or {}).get("body")),
        }
        with self._lock:
            self._checked_at = now
            self._release = parsed
            return self._snapshot(status=status, repo=repo)

    def _snapshot(self, *, status: str, repo: str) -> dict:
        rel = self._release or {}
        available = bool(rel.get("available")) and status == "available"
        can_download = bool(
            available
            and self._platform == "darwin"
            and rel.get("asset_url")
            and rel.get("asset_name")
        )
        return {
            "current_version": self.current_version,
            "latest_version": rel.get("latest_version") or None,
            "available": available,
            "status": status,
            "repo": repo,
            "release_url": rel.get("release_url") or (f"https://github.com/{repo}/releases/latest" if repo else ""),
            "asset_name": rel.get("asset_name") or "",
            "asset_size": int(rel.get("asset_size") or 0),
            "can_download_dmg": can_download,
            "has_sha256": bool(rel.get("sha256_url")),
            "release_notes": rel.get("release_notes") or "",
            "download": dict(self._download),
        }

    def status(self, *, refresh: bool = False) -> dict:
        with self._lock:
            if not refresh and self._release is not None and not self._downloading:
                if (time.monotonic() - self._checked_at) < _DESKTOP_CHECK_TTL_SECONDS:
                    return self._snapshot(status=self._release["status"], repo=self._repo())
            if self._downloading and self._release is not None:
                return self._snapshot(status=self._release["status"], repo=self._repo())
        return self.check(force=refresh)

    def open_release_page(self, opener: Callable[[str], bool] | None = None) -> bool:
        repo = self._repo()
        if not repo:
            return False
        with self._lock:
            url = (self._release or {}).get("release_url") or f"https://github.com/{repo}/releases/latest"
        if not _is_trusted_release_url(url, repo, download_only=False):
            url = f"https://github.com/{repo}/releases/latest"
        fn = opener or (lambda target: webbrowser.open(target, new=2))
        return bool(fn(url))

    def open_downloaded_dmg(self) -> bool:
        with self._lock:
            raw_path = str(self._download.get("file_path") or "")
            state = self._download.get("state")
        if state != "ready" or not raw_path:
            return False
        path = Path(raw_path)
        if not path.is_file() or path.suffix.lower() != ".dmg":
            return False
        return self._open_local_file(path)

    def start_download_and_open(self) -> dict:
        repo = self._repo()
        if not repo:
            raise ValueError("未配置更新仓库地址。")
        info = self.check(force=False)
        if not info.get("available"):
            raise ValueError("当前已是最新版本，无需下载更新。")
        if self._platform != "darwin":
            raise ValueError("当前系统不支持自动下载 macOS DMG，请前往发布页下载。")
        with self._lock:
            rel = dict(self._release or {})
            asset_url = str(rel.get("asset_url") or "")
            asset_name = Path(str(rel.get("asset_name") or "")).name
            asset_size = int(rel.get("asset_size") or 0)
            sha_url = str(rel.get("sha256_url") or "")
            latest_ver = str(rel.get("latest_version") or "")
            if not asset_url or not asset_name.lower().endswith(".dmg"):
                raise ValueError("最新 Release 暂未附带适配当前芯片的 macOS DMG，请前往发布页查看。")
            if not _is_trusted_release_url(asset_url, repo, download_only=True):
                raise ValueError("更新下载地址未通过仓库来源校验。")
            if self._downloading:
                return self._snapshot(status=rel.get("status", "available"), repo=repo)
            self._downloading = True
            self._download = {
                "state": "downloading",
                "version": latest_ver,
                "asset_name": asset_name,
                "downloaded_bytes": 0,
                "total_bytes": asset_size,
                "percent": 0,
                "file_path": "",
                "verified": False,
                "error": "",
            }
            snap = self._snapshot(status=rel.get("status", "available"), repo=repo)

        thread = threading.Thread(
            target=self._run_download_worker,
            args=(latest_ver, asset_name, asset_url, asset_size, sha_url),
            name="coton-dmg-updater",
            daemon=True,
        )
        thread.start()
        return snap

    def _run_download_worker(
        self,
        version: str,
        asset_name: str,
        asset_url: str,
        asset_size: int,
        sha_url: str,
    ) -> None:
        downloads_dir = self._target_downloads_dir()
        dest = downloads_dir / asset_name
        part = downloads_dir / f"{asset_name}.coton-part"
        try:
            downloads_dir.mkdir(parents=True, exist_ok=True)
            digest = self._stream_download_dmg(asset_url, part, asset_size)
            verified = False
            if sha_url:
                with self._lock:
                    self._download["state"] = "verifying"
                    self._download["percent"] = 99
                try:
                    sums_text = self._text_fetcher(sha_url)
                    expected = _parse_sha256_for_asset(sums_text, asset_name)
                except Exception:
                    expected = ""
                if expected:
                    if digest.lower() != expected.lower():
                        part.unlink(missing_ok=True)
                        raise RuntimeError(
                            "下载文件 SHA-256 校验不一致，已自动清理，请重试或前往发布页手动下载。"
                        )
                    verified = True
            part.replace(dest)
            with self._lock:
                self._download.update(
                    state="ready",
                    version=version,
                    asset_name=asset_name,
                    percent=100,
                    file_path=str(dest),
                    verified=verified,
                    error="",
                )
            try:
                self._open_local_file(dest)
            except Exception:
                LOG.warning("Downloaded DMG ready at %s but failed to auto-open", dest, exc_info=True)
        except Exception as exc:
            part.unlink(missing_ok=True)
            msg = str(exc).strip() or "下载安装包失败，请稍后重试或前往发布页手动下载。"
            if "http" in msg.lower() and "sha-256" not in msg.lower():
                msg = "下载新版安装包时网络中断，请稍后重试或点击「前往发布页」通过浏览器下载。"
            with self._lock:
                self._download.update(state="failed", error=msg)
        finally:
            with self._lock:
                self._downloading = False

    def _stream_download_dmg(self, asset_url: str, part_path: Path, expected_size: int) -> str:
        headers = {"User-Agent": "Coton-Updater"}
        last_exc: Exception | None = None
        for trust_env in (True, False):
            hasher = hashlib.sha256()
            written = 0
            try:
                with httpx.Client(
                    trust_env=trust_env,
                    follow_redirects=True,
                    timeout=httpx.Timeout(_DESKTOP_DOWNLOAD_TIMEOUT_SECONDS, connect=12.0),
                ) as client:
                    with client.stream("GET", asset_url, headers=headers) as resp:
                        resp.raise_for_status()
                        total = int(resp.headers.get("content-length") or 0) or expected_size
                        with open(part_path, "wb") as out:
                            for chunk in resp.iter_bytes(chunk_size=131072):
                                if not chunk:
                                    continue
                                out.write(chunk)
                                hasher.update(chunk)
                                written += len(chunk)
                                pct = min(98, int(written * 100 / total)) if total > 0 else 0
                                with self._lock:
                                    self._download["downloaded_bytes"] = written
                                    if total > 0:
                                        self._download["total_bytes"] = total
                                    self._download["percent"] = pct
                if written <= 0:
                    raise RuntimeError("下载到的安装包为空，请重试。")
                return hasher.hexdigest()
            except httpx.TransportError as exc:
                last_exc = exc
                part_path.unlink(missing_ok=True)
                continue
        raise RuntimeError(f"下载失败：{last_exc}") if last_exc else RuntimeError("下载失败，请重试。")


__all__ = [
    "ApplyOutcome",
    "DESKTOP_RELEASE_REPO",
    "DesktopReleaseUpdater",
    "GITHUB_RELEASE_URL",
    "PATCH_ASSET_NAME",
    "RELEASE_REPO",
    "TOOL_NAME",
    "UPDATE_TIMEOUT_SECONDS",
    "UPGRADE_TIMEOUT_SECONDS",
    "UpdateCheck",
    "UpdateService",
    "fetch_release_version",
    "installed_version",
]
