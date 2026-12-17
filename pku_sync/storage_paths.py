"""Portable storage path isolation for Coton (Course to Notes).

Keeps all generated caches, Whisper/HuggingFace model weights, and temporary
audio/video processing files inside the project's own data directory (following
wherever the user placed the app, e.g. D:\\...\\data\\...) so the Windows
system C: drive is never bloated by GBs of model weights or orphaned temp files.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_CONFIGURED = False
_MIGRATE_LOCK = threading.Lock()

_SHARED_ROOT_ENTRIES = frozenset({
    "accounts",
    "models",
    "tmp",
    "logs",
    ".pku_sync_queue.db",
    ".pku_sync_queue.db-wal",
    ".pku_sync_queue.db-shm",
    "update-pending.json",
})

_LEGACY_ACCOUNT_ITEMS = (
    ".account-catalog",
    ".projection-permits",
    ".notion-projection-intents",
    ".mcp-staged",
    ".mcp-submissions",
    "recordings-downloads",
    "submission-drafts",
    "panel",
    "portal-read-status.json",
    "portal-catalog-diff.json",
    "auto-track.json",
    "auto-track-state.json",
    "background-sync.json",
)


def sanitize_account_key(username: str) -> str:
    raw = str(username or "").strip()
    if not raw:
        return ""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw).strip("._-")
    return cleaned[:64]


def unwrap_base_data_root(path: str | Path) -> Path:
    """If ``path`` is already an account dir (``.../accounts/<user>``), return the shared root."""
    p = Path(path).expanduser()
    try:
        resolved = p.resolve() if p.is_absolute() else (_REPO_ROOT / p).resolve()
    except OSError:
        resolved = p
    if resolved.parent.name == "accounts" and resolved.parent.parent != resolved.parent:
        return resolved.parent.parent
    return resolved


def resolve_data_root(data_dir: str | Path | None = None) -> Path:
    if data_dir is not None and str(data_dir).strip():
        return unwrap_base_data_root(data_dir)
    env_dir = os.environ.get("DATA_DIR", "").strip()
    if env_dir:
        return unwrap_base_data_root(env_dir)
    return (_REPO_ROOT / "data").resolve()


def migrate_legacy_root_to_account(base_root: Path, account_dir: Path, account_key: str) -> int:
    """One-time zero-loss move of legacy root-level courses/state into ``data/accounts/<key>/``."""
    base_root = Path(base_root).resolve()
    account_dir = Path(account_dir).resolve()
    accounts_root = base_root / "accounts"
    marker = accounts_root / ".legacy_migrated"

    with _MIGRATE_LOCK:
        if marker.is_file() or not base_root.is_dir():
            return 0
        # Collect legacy course directories (direct children with course.json) + account state items.
        to_move: list[Path] = []
        for child in sorted(base_root.iterdir(), key=lambda p: p.name):
            if child.name in _SHARED_ROOT_ENTRIES:
                continue
            if child.is_dir() and (child / "course.json").is_file():
                to_move.append(child)
        for item_name in _LEGACY_ACCOUNT_ITEMS:
            candidate = base_root / item_name
            if candidate.exists():
                to_move.append(candidate)

        if not to_move:
            return 0

        # Do not overwrite an account directory that already holds its own courses.
        if any(account_dir.glob("*/course.json")):
            return 0

        account_dir.mkdir(parents=True, exist_ok=True)
        moved = 0
        for src in to_move:
            dst = account_dir / src.name
            if dst.exists():
                continue
            try:
                shutil.move(str(src), str(dst))
                moved += 1
            except OSError as exc:
                logger.warning("Could not migrate legacy item %s -> %s: %s", src.name, dst, exc)

        if moved > 0:
            try:
                marker.write_text(f"{account_key}\n", encoding="utf-8")
            except OSError:
                pass
            logger.info("Migrated %d legacy item(s) into account workspace %s", moved, account_dir)
        return moved


def resolve_account_data_dir(
    base_data_dir: str | Path | None,
    username: str,
    *,
    migrate_legacy: bool = True,
) -> Path:
    """Return the isolated per-account data directory ``<base>/accounts/<username>``."""
    base = resolve_data_root(base_data_dir)
    key = sanitize_account_key(username)
    if not key:
        return base
    account_dir = base / "accounts" / key
    account_dir.mkdir(parents=True, exist_ok=True)
    if migrate_legacy:
        migrate_legacy_root_to_account(base, account_dir, key)
    return account_dir


def switch_settings_account_dir(settings_obj: object, username: str) -> Path:
    """Switch ``settings_obj.data_dir`` to the target account's isolated workspace."""
    base = getattr(settings_obj, "_base_data_dir", None)
    if base is None:
        base = resolve_data_root(getattr(settings_obj, "data_dir", None))
    else:
        base = unwrap_base_data_root(base)
    target = resolve_account_data_dir(base, username, migrate_legacy=True)
    setattr(settings_obj, "data_dir", target)
    return target


def whisper_cache_dir(data_dir: str | Path | None = None) -> Path:
    """Return the local directory used to store HuggingFace / Faster-Whisper model weights."""
    explicit_hub = os.environ.get("HUGGINGFACE_HUB_CACHE", "").strip()
    if explicit_hub:
        path = Path(explicit_hub).expanduser()
    else:
        explicit_hf = os.environ.get("HF_HOME", "").strip()
        if explicit_hf:
            path = Path(explicit_hf).expanduser() / "hub"
        else:
            path = resolve_data_root(data_dir) / "models" / "huggingface" / "hub"
    path.mkdir(parents=True, exist_ok=True)
    return path


def app_temp_dir(data_dir: str | Path | None = None) -> Path:
    """Return the dedicated temporary workspace directory inside data/tmp."""
    path = resolve_data_root(data_dir) / "tmp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def cleanup_stale_temp_files(
    data_dir: str | Path | None = None,
    *,
    min_age_seconds: float = 0.0,
) -> int:
    """Remove leftover temporary files/directories inside data/tmp safely."""
    tmp_root = resolve_data_root(data_dir) / "tmp"
    if not tmp_root.is_dir():
        return 0
    now = time.time()
    removed = 0
    for entry in list(tmp_root.iterdir()):
        try:
            if min_age_seconds > 0:
                mtime = entry.stat().st_mtime
                if (now - mtime) < min_age_seconds:
                    continue
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=False)
            else:
                entry.unlink(missing_ok=True)
            removed += 1
        except OSError:
            # Skip any file currently locked by another active process
            continue
    return removed


def configure_portable_storage(
    data_dir: str | Path | None = None,
    *,
    cleanup_temp: bool = False,
) -> dict[str, str]:
    """Redirect HF/Whisper cache and Python/subprocess TEMP dirs into data folder."""
    global _CONFIGURED
    root = resolve_data_root(data_dir)
    hf_home = root / "models" / "huggingface"
    hf_hub = hf_home / "hub"
    tmp_dir = root / "tmp"

    hf_hub.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # Only override HF_HOME / HUGGINGFACE_HUB_CACHE when the user has not explicitly customized them
    if not os.environ.get("HF_HOME", "").strip():
        os.environ["HF_HOME"] = str(hf_home)
    if not os.environ.get("HUGGINGFACE_HUB_CACHE", "").strip():
        os.environ["HUGGINGFACE_HUB_CACHE"] = str(Path(os.environ["HF_HOME"]) / "hub")

    # Always isolate this process's temp files (audio chunks, ffmpeg/PyAV staging) inside data/tmp
    tmp_str = str(tmp_dir)
    os.environ["TMP"] = tmp_str
    os.environ["TEMP"] = tmp_str
    os.environ["TMPDIR"] = tmp_str
    tempfile.tempdir = tmp_str

    if cleanup_temp:
        removed = cleanup_stale_temp_files(root, min_age_seconds=0.0)
        if removed:
            logger.info("Cleaned %d stale temporary item(s) from %s", removed, tmp_dir)

    _CONFIGURED = True
    return {
        "data_root": str(root),
        "hf_home": os.environ["HF_HOME"],
        "hf_hub": os.environ["HUGGINGFACE_HUB_CACHE"],
        "temp_dir": tmp_str,
    }


def win_long_path(path: str | Path) -> Path:
    """Return a Windows extended-length path (``\\\\?\\...``) when >= 240 chars.

    Avoids Windows MAX_PATH (260-char) ``[Errno 2]`` failures on deep per-account
    course directories and ``.notes-parts`` cache files without changing filenames.
    """
    p = Path(path)
    if os.name != "nt":
        return p
    raw = str(p)
    if raw.startswith("\\\\?\\"):
        return p
    try:
        resolved = os.path.normpath(os.path.abspath(raw))
    except OSError:
        resolved = raw
    if len(resolved) < 240:
        return p
    if resolved.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + resolved.lstrip("\\"))
    return Path("\\\\?\\" + resolved)


__all__ = [
    "app_temp_dir",
    "cleanup_stale_temp_files",
    "configure_portable_storage",
    "migrate_legacy_root_to_account",
    "resolve_account_data_dir",
    "resolve_data_root",
    "sanitize_account_key",
    "switch_settings_account_dir",
    "unwrap_base_data_root",
    "whisper_cache_dir",
    "win_long_path",
]
