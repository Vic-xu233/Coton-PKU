"""Lecture recordings published through Blackboard's PKU streaming-media module.

The path from a course to a downloadable file crosses three systems:

  1. course.pku.edu.cn  videoList.action?course_id=...
        A table of sessions; each row links to playVideo.action?token=...
  2. course.pku.edu.cn  playVideo.action?token=...
        Returns a page whose player iframe points at yjapise.pku.edu.cn's CAS
        endpoint. That CAS link is single-use, so it must be fetched right after
        the page that produced it.
  3. yjapise.pku.edu.cn CAS -> onlineroomse.pku.edu.cn/player?course_id&sub_id
        Following the redirect installs the streaming platform's session, after
        which get-course-subject-info returns the session's metadata, usually
        including a direct range-capable mp4 URL.

Only the last step needs the streaming platform's own numeric ids, which is why
they are discovered rather than configured.
"""

from __future__ import annotations

import base64
from collections import Counter
import json
import logging
import re
import time
from urllib.parse import parse_qs, urlsplit

import httpx

from .auth import (
    CampusSessionExpired,
    EXPIRED_COOKIE_SESSION_MESSAGE,
    is_blackboard_login_response,
)
from .models import Recording

_RESOLVE_RETRY_DELAY = 1.0

STREAM_BASE = "/webapps/bb-streammedia-hqy-BBLEARN"
VIDEO_LIST = f"{STREAM_BASE}/videoList.action"
SUBJECT_INFO = (
    "https://yjapise.pku.edu.cn/vlabpassportapi/person/course-api/get-course-subject-info"
)
PLAYER_ORIGIN = "https://onlineroomse.pku.edu.cn"
BB_ORIGIN = "https://course.pku.edu.cn"

_PLAY_LINK_RE = re.compile(r'href="([^"]*playVideo\.action\?[^"]*token=[^"]+)"', re.I)
_NEXT_PAGE_RE = re.compile(
    r'<a\b[^>]*\b(?:id="listContainer_nextpage_(?:top|bot)"|title="下一页")[^>]*\bhref="([^"]+)"'
    r'|<a\b[^>]*\bhref="([^"]+)"[^>]*\b(?:id="listContainer_nextpage_(?:top|bot)"|title="下一页")',
    re.I,
)
_MAX_VIDEO_LIST_PAGES = 20
_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.I | re.S)
_CELL_RE = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_CAS_IFRAME_RE = re.compile(r'<iframe[^>]+src="([^"]*yjapise[^"]*)"', re.I)
_M3U8_RE = re.compile(r"https?://[^\s\"'\\<>]+?\.m3u8[^\s\"'\\<>]*")

_HEADERS = ("名称", "时间", "教师", "操作")
# Each data cell repeats its own column label on narrow layouts, e.g.
# "时间: 2026-09-09 08:00:00".
_LABEL_RE = re.compile(rf"^({'|'.join(_HEADERS)})\s*[:：]\s*")


def _extract_next_video_list_url(html: str) -> str:
    match = _NEXT_PAGE_RE.search(html)
    if not match:
        return ""
    raw = _unescape(match.group(1) or match.group(2) or "")
    if not raw or raw.startswith("#") or raw.lower().startswith("javascript:"):
        return ""
    return raw


def _jwt_recording_ids(play_url: str) -> tuple[str, str]:
    """Decode non-secret ``(hqySubId, hqyCourseId)`` from a PKU playVideo JWT query token."""
    try:
        token = (parse_qs(urlsplit(play_url).query).get("token") or [""])[0]
        parts = token.split(".")
        if len(parts) != 3:
            return "", ""
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        sub_id = str(payload.get("hqySubId") or "").strip()
        plat_cid = str(payload.get("hqyCourseId") or "").strip()
        return sub_id, plat_cid
    except Exception:
        return "", ""


def _disambiguate_parallel_sessions(recordings: list[Recording], course_id: str) -> list[Recording]:
    """Handle courses with multiple parallel discussion sessions sharing identical ``recorded_at``.

    Ordinary single-section courses (no duplicate timestamps) are returned completely untouched.
    """
    counts = Counter(rec.recorded_at for rec in recordings if rec.recorded_at)
    dup_times = {ts for ts, cnt in counts.items() if cnt > 1}
    if not dup_times:
        return recordings

    from .catalog_schema import fingerprint

    for ts in dup_times:
        group = [rec for rec in recordings if rec.recorded_at == ts]
        extracted: list[tuple[Recording, str, str]] = []
        for rec in group:
            sub_id, plat_cid = _jwt_recording_ids(rec.play_url)
            if sub_id and not rec.subject_id:
                rec.subject_id = sub_id
            if plat_cid and not rec.platform_course_id:
                rec.platform_course_id = plat_cid
            extracted.append((rec, rec.subject_id, rec.platform_course_id))
        sub_ids = [sub_id for _, sub_id, _ in extracted]
        if any(not sid for sid in sub_ids) or len(set(sub_ids)) != len(sub_ids):
            continue
        ordered = sorted(
            extracted,
            key=lambda item: (
                int(item[2]) if item[2].isdigit() else 0,
                int(item[1]) if item[1].isdigit() else 0,
                item[1],
            ),
        )
        for idx, (rec, sub_id, _) in enumerate(ordered, 1):
            rec.source_id = "pku:recording:" + fingerprint(
                {"course": course_id, "start": rec.recorded_at, "subject_id": sub_id}
            )[:32]
            if f"(班{idx})" not in rec.title:
                rec.title = f"{rec.title} (班{idx})"
    return recordings


def list_recordings(client: httpx.Client, course_id: str) -> list[Recording]:
    all_recordings: list[Recording] = []
    seen_play_urls: set[str] = set()
    visited_urls: set[str] = set()

    next_url: str | None = VIDEO_LIST
    next_params: dict[str, str] | None = {
        "course_id": course_id,
        "mode": "view",
        "sortDir": "ASCENDING",
        "editPaging": "true",
        "numResults": "60",
    }

    for page_idx in range(_MAX_VIDEO_LIST_PAGES):
        resp = client.get(next_url, params=next_params)
        if is_blackboard_login_response(resp):
            raise CampusSessionExpired(EXPIRED_COOKIE_SESSION_MESSAGE)
        resp.raise_for_status()
        html = resp.text
        if page_idx == 0 and (
            sum(label in html for label in _HEADERS) < 2
            and not re.search(
                r"暂无(?:录像|录播|视频)|没有(?:录像|录播|视频)|(?:课堂实录|录播|录像)[^<]{0,12}(?:未开放|暂未开放|未开通)",
                html,
            )
        ):
            raise ValueError("教学网录像目录未返回完整页面，禁止作为空目录同步。")

        for rec in _parse_video_list(html, course_id):
            if rec.play_url not in seen_play_urls:
                seen_play_urls.add(rec.play_url)
                all_recordings.append(rec)

        candidate_next = _extract_next_video_list_url(html)
        if candidate_next and candidate_next not in visited_urls:
            visited_urls.add(candidate_next)
            next_url = candidate_next
            next_params = None
            continue

        if re.search(r"(?:下一页|nextPage|paging_next)", html, re.I):
            raise ValueError("教学网录像目录仍有分页，快照不完整。")
        return _disambiguate_parallel_sessions(all_recordings, course_id)

    raise ValueError("教学网录像目录仍有分页，快照不完整。")


def _parse_video_list(html: str, course_id: str) -> list[Recording]:
    header: list[str] | None = None
    recordings: list[Recording] = []
    seen: set[str] = set()

    for row_html in _ROW_RE.findall(html):
        cells = [_text(cell) for cell in _CELL_RE.findall(row_html)]
        if not cells:
            continue

        link_match = _PLAY_LINK_RE.search(row_html)
        if link_match is None:
            if header is None and sum(cell in _HEADERS for cell in cells) >= 2:
                header = cells
            continue

        play_url = _unescape(link_match.group(1))
        if play_url in seen:
            continue
        seen.add(play_url)

        values = _map_cells(cells, header)
        recordings.append(
            Recording(
                course_id=course_id,
                title=values.get("名称") or cells[0] or "recording",
                recorded_at=values.get("时间", ""),
                teacher=values.get("教师", ""),
                play_url=play_url,
            )
        )
    return recordings


def _map_cells(cells: list[str], header: list[str] | None) -> dict[str, str]:
    values: dict[str, str] = {}
    for index, cell in enumerate(cells):
        label = header[index] if header and index < len(header) else ""
        match = _LABEL_RE.match(cell)
        if match:
            label = match.group(1)
            cell = cell[match.end() :]
        if label in _HEADERS and cell:
            values.setdefault(label, cell)
    return values


def resolve_media(client: httpx.Client, recording: Recording) -> Recording:
    """Walk the player chain and fill in the recording's media fields.

    Returns the same object so callers can use it inline. Fields stay empty when
    the platform has not finished publishing the session.
    """
    # Every retry starts at Blackboard: the CAS URL cannot be reused.
    for attempt in range(3):
        try:
            result = _resolve_media_once(client, recording)
            # Retry exchanges that landed without a usable player session.
            if result.unavailable_reason != "player did not expose course_id/sub_id" or attempt == 2:
                return result
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError):
            if attempt == 2:
                raise
            logging.getLogger(__name__).warning(
                "recording metadata request failed; renewing player chain course_id=%s attempt=%s",
                recording.course_id, attempt + 1)
        time.sleep(_RESOLVE_RETRY_DELAY * (attempt + 1))


def _resolve_media_once(client: httpx.Client, recording: Recording) -> Recording:
    if not recording.play_url:
        return recording

    play_page = client.get(f"{BB_ORIGIN}{STREAM_BASE}/{recording.play_url.lstrip('/')}")
    if is_blackboard_login_response(play_page):
        raise CampusSessionExpired(EXPIRED_COOKIE_SESSION_MESSAGE)
    play_page.raise_for_status()

    cas_match = _CAS_IFRAME_RE.search(play_page.text)
    if not cas_match:
        # Older sessions embed the playlist directly in the Blackboard page.
        direct = _M3U8_RE.search(play_page.text)
        if direct:
            recording.m3u8_url = _unescape(direct.group(0))
        else:
            recording.unavailable_reason = _page_notice(play_page.text)
        return recording

    landed = client.get(_unescape(cas_match.group(1)), headers={"Referer": f"{BB_ORIGIN}/"})
    if is_blackboard_login_response(landed):
        raise CampusSessionExpired(EXPIRED_COOKIE_SESSION_MESSAGE)
    landed.raise_for_status()

    query = dict(
        part.split("=", 1)
        for part in landed.url.query.decode().split("&")
        if "=" in part
    )
    recording.platform_course_id = query.get("course_id", "")
    recording.subject_id = query.get("sub_id", "")
    if not (recording.platform_course_id and recording.subject_id):
        recording.unavailable_reason = "player did not expose course_id/sub_id"
        return recording

    info = client.get(
        SUBJECT_INFO,
        params={
            "course_id": recording.platform_course_id,
            "sub_id": recording.subject_id,
        },
        headers={"Referer": str(landed.url)},
    )
    info.raise_for_status()
    payload = info.json()
    if payload.get("code") != 0:
        recording.unavailable_reason = str(
            payload.get("message") or payload.get("msg") or f"api code {payload.get('code')}"
        )
        return recording

    _apply_subject_info(recording, payload.get("data") or {})
    recording.unavailable_reason = ""
    if not recording.media_url:
        recording.unavailable_reason = "no playback URL in session metadata"
    return recording


def _apply_subject_info(recording: Recording, data: dict) -> None:
    recording.room = data.get("room_name") or recording.room
    try:
        recording.duration_seconds = int(data.get("duration") or 0)
    except (TypeError, ValueError):
        recording.duration_seconds = 0

    content = data.get("content") or {}
    recording.mp4_url = _pick_mp4(content)
    recording.m3u8_url = _pick_m3u8(content)


def _looks_like_m3u8(url: str) -> bool:
    cleaned = _unescape(str(url or ""))
    if not cleaned.startswith("http"):
        return False
    path = urlsplit(cleaned).path.lower()
    return path.endswith(".m3u8") or ".m3u8" in cleaned.lower()


def _looks_like_mp4(url: str) -> bool:
    cleaned = _unescape(str(url or ""))
    if not cleaned.startswith("http"):
        return False
    path = urlsplit(cleaned).path.lower()
    return path.endswith(".mp4") or ".mp4" in path


def _resource_urls(content: dict) -> list[str]:
    resource = content.get("resource")
    if isinstance(resource, str) and resource.strip():
        try:
            resource = json.loads(resource)
        except json.JSONDecodeError:
            resource = None
    urls: list[str] = []
    if isinstance(resource, dict):
        multi = resource.get("multi_path") or {}
        if isinstance(multi, dict):
            for quality in ("fhd", "hd", "sd"):
                url = multi.get(quality)
                if url and str(url).startswith("http"):
                    urls.append(_unescape(str(url)))
        paths = resource.get("path")
        if isinstance(paths, list):
            for entry in paths:
                url = entry.get("url") if isinstance(entry, dict) else entry
                if url and str(url).startswith("http"):
                    urls.append(_unescape(str(url)))
        elif isinstance(paths, str) and paths.startswith("http"):
            urls.append(_unescape(paths))
    return urls


def _pick_mp4(content: dict) -> str:
    """Prefer the campus-hosted copy; vendor URLs carry expiring tokens."""
    playback = content.get("playback") or {}
    candidates = [playback.get("url"), (content.get("save_playback") or {}).get("contents")]

    for entry in content.get("file_list") or []:
        name = entry.get("file_name") or ""
        if name.lower().endswith(".mp4"):
            candidates.append(name)

    candidates.append((content.get("firm_source") or {}).get("contents"))
    for url in _resource_urls(content):
        if _looks_like_mp4(url):
            candidates.append(url)

    for candidate in candidates:
        if candidate and str(candidate).startswith("http"):
            return _unescape(str(candidate))
    return ""


def _pick_m3u8(content: dict) -> str:
    for url in _resource_urls(content):
        if _looks_like_m3u8(url):
            return url

    blob = json.dumps(content, ensure_ascii=False)
    match = _M3U8_RE.search(blob)
    return _unescape(match.group(0)) if match else ""


def _page_notice(html: str) -> str:
    """Surface Blackboard's own explanation, e.g. a missing-permission notice."""
    notice = _text(html)
    for boilerplate in ("Insert title here",):
        notice = notice.replace(boilerplate, "")
    notice = notice.strip(" .")
    return notice[:200] or "no player on page"


def _text(raw: str) -> str:
    text = _TAG_RE.sub(" ", raw)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&")
    return " ".join(text.split()).strip()


def _unescape(url: str) -> str:
    return url.replace("&amp;", "&").strip()
