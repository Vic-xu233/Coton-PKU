"""Cross-platform silent vector-formula PDF export via local Chromium-family browser.

Supports Windows (Edge / Chrome / Brave / Chromium), macOS (Chrome / Edge / Brave /
Arc / Chromium — works even when the user browses the panel in Safari), and Linux.
Zero external Python packages required; falls back cleanly when no binary exists.
"""

from __future__ import annotations

import html as _html
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

_STAGING_LOCK = threading.Lock()
_PRINT_STAGING: dict[str, tuple[str, float]] = {}
_STAGING_TTL_SECONDS = 45.0

_SCRIPT_TAG_RE = re.compile(r"<script\b[^>]*>[\s\S]*?</script\s*>", re.IGNORECASE)
_INLINE_EVENT_RE = re.compile(r"""\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.IGNORECASE)


def find_headless_browser() -> Path | None:
    """Locate an installed Chromium-family browser supporting --headless --print-to-pdf."""
    custom = str(os.environ.get("PKU_PDF_BROWSER") or "").strip()
    if custom:
        p = Path(custom).expanduser()
        if p.is_file():
            return p

    candidates: list[Path] = []
    if sys.platform == "win32":
        roots = [
            os.environ.get("ProgramFiles(x86)", ""),
            os.environ.get("ProgramFiles", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rel_paths = [
            Path("Microsoft") / "Edge" / "Application" / "msedge.exe",
            Path("Google") / "Chrome" / "Application" / "chrome.exe",
            Path("BraveSoftware") / "Brave-Browser" / "Application" / "brave.exe",
            Path("Chromium") / "Application" / "chrome.exe",
        ]
        for root in roots:
            if not root:
                continue
            for rel in rel_paths:
                candidates.append(Path(root) / rel)
        for exe in ("msedge.exe", "chrome.exe", "msedge", "chrome", "brave.exe", "chromium"):
            found = shutil.which(exe)
            if found:
                candidates.append(Path(found))
    elif sys.platform == "darwin":
        app_bases = [Path("/Applications"), Path.home() / "Applications"]
        mac_rels = [
            Path("Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            Path("Brave Browser.app/Contents/MacOS/Brave Browser"),
            Path("Arc.app/Contents/MacOS/Arc"),
            Path("Chromium.app/Contents/MacOS/Chromium"),
        ]
        for base in app_bases:
            for rel in mac_rels:
                candidates.append(base / rel)
        for exe in ("google-chrome", "microsoft-edge", "chromium"):
            found = shutil.which(exe)
            if found:
                candidates.append(Path(found))
    else:
        for exe in (
            "google-chrome",
            "google-chrome-stable",
            "microsoft-edge",
            "microsoft-edge-stable",
            "chromium",
            "chromium-browser",
            "brave-browser",
        ):
            found = shutil.which(exe)
            if found:
                candidates.append(Path(found))

    seen: set[str] = set()
    for path in candidates:
        key = str(path).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def _sanitize_rendered_html(raw_html: str) -> str:
    cleaned = _SCRIPT_TAG_RE.sub("", str(raw_html or ""))
    cleaned = _INLINE_EVENT_RE.sub("", cleaned)
    return cleaned


def _build_print_document(title: str, study_markdown_html: str, *, is_refined: bool) -> str:
    safe_title = _html.escape(title or "课堂笔记", quote=True)
    safe_body = _sanitize_rendered_html(study_markdown_html)
    reader_cls = "lecture-note-reader is-refined-reader" if is_refined else "lecture-note-reader"
    md_cls = "study-markdown is-refined" if is_refined else "study-markdown"
    return (
        "<!doctype html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f"<title>{safe_title}</title>\n"
        '<link rel="stylesheet" href="/app/katex/katex.min.css">\n'
        '<link rel="stylesheet" href="/app/app.css">\n'
        "</head>\n"
        '<body class="is-printing-note">\n'
        '<main class="main"><div class="main-inner">'
        '<article class="recording-row" data-print-ancestor="true">'
        f'<section class="{reader_cls}" data-print-target="true">'
        f'<div class="{md_cls}">{safe_body}</div>'
        "</section></article></div></main>\n"
        "</body>\n"
        "</html>\n"
    )


def _prune_expired_staging(now: float) -> None:
    expired = [tok for tok, (_, exp) in _PRINT_STAGING.items() if exp <= now]
    for tok in expired:
        _PRINT_STAGING.pop(tok, None)


def stage_print_html(title: str, study_markdown_html: str, *, is_refined: bool = True) -> str:
    """Store a one-time printable HTML document in memory and return its token."""
    doc = _build_print_document(title, study_markdown_html, is_refined=is_refined)
    token = secrets.token_urlsafe(24)
    now = time.monotonic()
    with _STAGING_LOCK:
        _prune_expired_staging(now)
        _PRINT_STAGING[token] = (doc, now + _STAGING_TTL_SECONDS)
    return token


def pop_print_html(token: str) -> str | None:
    """Retrieve and remove a staged print HTML document by token."""
    now = time.monotonic()
    with _STAGING_LOCK:
        _prune_expired_staging(now)
        entry = _PRINT_STAGING.pop(token, None)
    if entry is None:
        return None
    doc, exp = entry
    return doc if exp > now else None


def discard_print_html(token: str) -> None:
    with _STAGING_LOCK:
        _PRINT_STAGING.pop(token, None)


def render_vector_pdf_via_browser(
    base_url: str,
    title: str,
    study_markdown_html: str,
    *,
    is_refined: bool = True,
    timeout_seconds: float = 25.0,
) -> tuple[bytes | None, str]:
    """Render pre-rendered KaTeX/Mermaid HTML into a vector PDF silently via local browser.

    Returns ``(pdf_bytes, status)`` where ``status`` is the browser executable name on
    success, ``"no_browser"`` if no Chromium-family browser is installed, or an error code.
    """
    browser = find_headless_browser()
    if browser is None:
        return None, "no_browser"

    token = stage_print_html(title, study_markdown_html, is_refined=is_refined)
    stage_url = f"{base_url.rstrip('/')}/api/campus/print-staging/{token}"

    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        with tempfile.TemporaryDirectory(prefix="pku_pdf_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            out_pdf = tmp_root / "note.pdf"
            profile_dir = tmp_root / "profile"
            profile_dir.mkdir(exist_ok=True)

            for headless_flag in ("--headless=new", "--headless"):
                if out_pdf.exists():
                    out_pdf.unlink(missing_ok=True)
                # Re-stage token on retry since first attempt may have consumed it
                if headless_flag == "--headless":
                    discard_print_html(token)
                    token = stage_print_html(title, study_markdown_html, is_refined=is_refined)
                    stage_url = f"{base_url.rstrip('/')}/api/campus/print-staging/{token}"

                cmd = [
                    str(browser),
                    headless_flag,
                    "--disable-gpu",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-extensions",
                    "--disable-sync",
                    "--disable-background-networking",
                    "--no-pdf-header-footer",
                    "--virtual-time-budget=4000",
                    f"--user-data-dir={profile_dir}",
                    f"--print-to-pdf={out_pdf}",
                    stage_url,
                ]
                try:
                    subprocess.run(
                        cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                        timeout=timeout_seconds,
                        check=False,
                        creationflags=creationflags,
                    )
                except subprocess.TimeoutExpired:
                    logger.warning("Headless PDF export timed out (%s)", browser.name)
                    continue
                except OSError as exc:
                    logger.warning("Headless PDF browser launch failed (%s): %s", browser.name, exc)
                    return None, "launch_error"

                if out_pdf.is_file():
                    data = out_pdf.read_bytes()
                    if data.startswith(b"%PDF") and len(data) > 512:
                        return data, browser.name

            return None, "render_failed"
    finally:
        discard_print_html(token)
