"""Local version reporting and opt-in GitHub Releases 4 MB patch updates.

How to enable one-click online patch updates after creating your GitHub repo:
  1. Set ``RELEASE_REPO = "your-github-username/your-repo-name"`` below
     (or set environment variable ``PKU_UPDATE_REPO``).
  2. Upload ``Coton-source.zip`` (produced by ``scripts/build_release.py``)
     as a Release asset tagged ``vX.Y.Z`` on your GitHub repository.
  3. Users will automatically see update notices in the sidebar and can apply
     the lightweight ~4 MB code patch without losing ``.env``, ``data/``, or
     their installed ``runtime/`` / CUDA libraries.

While ``RELEASE_REPO`` is empty, remote update checks against upstream are
disabled cleanly so portable users never receive incompatible upgrade prompts.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version as distribution_version
import io
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tomllib
from typing import Callable
import zipfile

import httpx

# GitHub Releases 仓库地址（开启网页内确认式 4.6 MB 在线补丁更新）
RELEASE_REPO = "Vic-xu233/Coton-PKU"
PATCH_ASSET_NAME = "Coton-source.zip"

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
            if (_REPO_ROOT / "runtime").is_dir() and rel.as_posix() == "THIRD_PARTY_NOTICES.md":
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


__all__ = [
    "ApplyOutcome",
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
