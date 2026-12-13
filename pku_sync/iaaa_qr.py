"""Modular PKU App QR-code login against official IAAA (iaaa.pku.edu.cn).

Protocol observed directly from iaaa.pku.edu.cn/iaaa/resources/javascript/
(OAuthLogin.js & OAuthRefresh.js):
  1. GET  /iaaa/oauth.jsp?appID=blackboard&...  -> sets IAAA JSESSIONID
  2. GET  /iaaa/genQRCode.do?userName=&_rand=...&appId=blackboard
                                                -> returns official QR image (JPEG)
  3. POST /iaaa/oauthlogin4QRCode.do            -> polls scan/confirm status;
       {"success": false, "errors": {"code": "E10", ...}} while pending;
       {"success": true, "token": "..."} when confirmed in PKU App
  4. GET  course.pku.edu.cn/.../campusLogin?token=...
                                                -> exchanges token for Blackboard cookies

All requests travel directly from this local machine to iaaa.pku.edu.cn and
course.pku.edu.cn. Tokens and cookies are never logged or sent elsewhere.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import random
import secrets
import threading
import time
from typing import Any

import httpx

from .auth import (
    IAAA_BASE,
    _BB_HOST,
    _CAMPUS_LOGIN_HTTPS,
    _CAMPUS_LOGIN_REGISTERED,
    _COOKIE_VERIFY_PATH,
    new_client,
)

_logger = logging.getLogger(__name__)

_QR_SESSION_TTL_SECONDS = 180.0
_MAX_QR_SESSIONS = 12
_OAUTH_APP_ID = "blackboard"
_OAUTH_APP_NAME = "北京大学教学网"


@dataclass
class _QRSession:
    qr_id: str
    client: httpx.Client
    referer: str
    image_bytes: bytes
    media_type: str
    created_at: float
    expires_at: float
    lock: threading.Lock = field(default_factory=threading.Lock)
    closed: bool = False


_REGISTRY_LOCK = threading.RLock()
_SESSIONS: dict[str, _QRSession] = {}


def _sniff_image_media_type(raw: bytes) -> str:
    if len(raw) < 12:
        return ""
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return ""


def _close_session(session: _QRSession) -> None:
    if session.closed:
        return
    session.closed = True
    try:
        session.client.close()
    except Exception:
        pass


def _prune_sessions_locked(now: float) -> None:
    expired_ids = [
        qid for qid, sess in _SESSIONS.items() if sess.closed or now >= sess.expires_at
    ]
    for qid in expired_ids:
        sess = _SESSIONS.pop(qid, None)
        if sess is not None:
            _close_session(sess)
    while len(_SESSIONS) >= _MAX_QR_SESSIONS:
        oldest_id = min(_SESSIONS, key=lambda qid: _SESSIONS[qid].created_at)
        sess = _SESSIONS.pop(oldest_id, None)
        if sess is not None:
            _close_session(sess)


def _extract_blackboard_cookie_header(client: httpx.Client) -> str:
    """Extract only Blackboard-scoped cookies, never leaking IAAA's JSESSIONID."""
    bb_exact: dict[str, str] = {}
    pku_shared: dict[str, str] = {}
    for cookie in client.cookies.jar:
        domain = (cookie.domain or "").lstrip(".").lower()
        name = (cookie.name or "").strip()
        if not name:
            continue
        if domain == _BB_HOST:
            bb_exact[name] = cookie.value or ""
        elif domain == "pku.edu.cn":
            pku_shared[name] = cookie.value or ""
    merged = {**pku_shared, **bb_exact}
    return "; ".join(f"{k}={v}" for k, v in merged.items())


def _detect_blackboard_username(client: httpx.Client, fallback: str = "") -> str:
    """Best-effort lookup of the signed-in PKU student ID via Blackboard REST API."""
    try:
        resp = client.get("/learn/api/public/v1/users/me")
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict):
                for key in ("userName", "studentId", "externalId"):
                    val = str(data.get(key) or "").strip()
                    if val:
                        return val
    except Exception:
        pass
    return (fallback or "").strip() or "qr-session"


def _verify_blackboard_client(client: httpx.Client) -> bool:
    """Confirm the exchanged session can access Blackboard without redirecting to login."""
    try:
        resp = client.get(_COOKIE_VERIFY_PATH)
        final_host = (resp.url.host or "").lower()
        final_path = (resp.url.path or "").lower()
        body_head = resp.text[:4000].lower()
        if (
            resp.status_code in (401, 403)
            or final_host != _BB_HOST
            or "/webapps/login" in final_path
            or "bb-sso-bblearn" in final_path
            or "iaaa.pku.edu.cn" in final_host
            or ('name="user_id"' in body_head and 'name="password"' in body_head)
        ):
            return False
        return True
    except Exception:
        return False


def start_qr_session() -> dict[str, Any]:
    """Start an official IAAA QR login session and fetch the QR code image."""
    client = new_client()
    try:
        oauth_resp = client.get(
            f"{IAAA_BASE}/iaaa/oauth.jsp",
            params={
                "appID": _OAUTH_APP_ID,
                "appName": _OAUTH_APP_NAME,
                "redirectUrl": _CAMPUS_LOGIN_REGISTERED,
            },
        )
        oauth_resp.raise_for_status()
        referer = str(oauth_resp.url)

        qr_resp = client.get(
            f"{IAAA_BASE}/iaaa/genQRCode.do",
            params={
                "userName": "",
                "_rand": str(random.random()),
                "appId": _OAUTH_APP_ID,
            },
            headers={"Referer": referer},
        )
        qr_resp.raise_for_status()
        raw_bytes = qr_resp.content
        media_type = _sniff_image_media_type(raw_bytes)
        if not media_type:
            raise RuntimeError("北大统一身份认证未返回有效的二维码图片，请稍后重试。")
    except Exception:
        try:
            client.close()
        except Exception:
            pass
        raise

    now = time.monotonic()
    qr_id = secrets.token_urlsafe(18)
    session = _QRSession(
        qr_id=qr_id,
        client=client,
        referer=referer,
        image_bytes=raw_bytes,
        media_type=media_type,
        created_at=now,
        expires_at=now + _QR_SESSION_TTL_SECONDS,
    )
    with _REGISTRY_LOCK:
        _prune_sessions_locked(now)
        _SESSIONS[qr_id] = session
    return {
        "qr_id": qr_id,
        "expires_in": int(_QR_SESSION_TTL_SECONDS),
        "media_type": media_type,
    }


def get_qr_image(qr_id: str) -> tuple[bytes, str] | None:
    """Return cached QR code image bytes for an active session."""
    now = time.monotonic()
    with _REGISTRY_LOCK:
        session = _SESSIONS.get(qr_id)
        if session is None or session.closed or now >= session.expires_at:
            if session is not None:
                _SESSIONS.pop(qr_id, None)
                _close_session(session)
            return None
        return session.image_bytes, session.media_type


def cancel_qr_session(qr_id: str) -> None:
    """Dispose of an active QR login session and close its HTTP client."""
    with _REGISTRY_LOCK:
        session = _SESSIONS.pop(qr_id, None)
    if session is not None:
        with session.lock:
            _close_session(session)


def poll_qr_session(
    qr_id: str,
    *,
    fallback_username: str = "",
    discover_portal_ids: bool = False,
    settings_obj: Any = None,
) -> dict[str, Any]:
    """Poll IAAA for QR scan confirmation and exchange the token if confirmed."""
    now = time.monotonic()
    with _REGISTRY_LOCK:
        session = _SESSIONS.get(qr_id)
        if session is None or session.closed or now >= session.expires_at:
            if session is not None:
                _SESSIONS.pop(qr_id, None)
                _close_session(session)
            return {
                "status": "expired",
                "message": "二维码已过期，请点击刷新重新生成。",
            }

    with session.lock:
        if session.closed or time.monotonic() >= session.expires_at:
            with _REGISTRY_LOCK:
                _SESSIONS.pop(qr_id, None)
            _close_session(session)
            return {
                "status": "expired",
                "message": "二维码已过期，请点击刷新重新生成。",
            }

        try:
            resp = session.client.post(
                f"{IAAA_BASE}/iaaa/oauthlogin4QRCode.do",
                data={
                    "appId": "PKUApp",
                    "issuerAppId": "iaaa",
                    "targetAppId": _OAUTH_APP_ID,
                    "redirectUrl": _CAMPUS_LOGIN_REGISTERED,
                },
                headers={
                    "Referer": session.referer,
                    "Origin": IAAA_BASE,
                    "X-Requested-With": "XMLHttpRequest",
                },
            )
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            _logger.warning("iaaa_qr poll transport error type=%s", type(exc).__name__)
            return {
                "status": "pending",
                "message": "正在等待北大统一身份认证响应…",
            }

        if not isinstance(payload, dict):
            return {"status": "pending", "message": "等待使用「北京大学」App 扫码并确认…"}

        if payload.get("success") is True:
            token = str(payload.get("token") or "").strip()
            if not token:
                with _REGISTRY_LOCK:
                    _SESSIONS.pop(qr_id, None)
                _close_session(session)
                return {
                    "status": "error",
                    "message": "扫码已确认，但未收到有效登录令牌，请刷新二维码重试。",
                }

            try:
                bb_resp = session.client.get(
                    _CAMPUS_LOGIN_HTTPS,
                    params={"_rand": str(random.random()), "token": token},
                )
                bb_resp.raise_for_status()
                if not _verify_blackboard_client(session.client):
                    raise RuntimeError("教学网会话验证未通过，请刷新二维码重试。")
                bb_cookie = _extract_blackboard_cookie_header(session.client)
                if not bb_cookie:
                    raise RuntimeError("未能获取教学网会话 Cookie，请刷新二维码重试。")
                username = _detect_blackboard_username(session.client, fallback=fallback_username)
                portal_ids: set[str] = set()
                if discover_portal_ids and settings_obj is not None:
                    try:
                        from .discover import discover_courses, select_courses

                        portal_ids = {
                            c.course_id
                            for c in select_courses(discover_courses(session.client), settings_obj)
                            if getattr(c, "course_id", "")
                        }
                    except Exception:
                        portal_ids = set()
            except Exception as exc:
                _logger.warning("iaaa_qr token exchange failed type=%s", type(exc).__name__)
                with _REGISTRY_LOCK:
                    _SESSIONS.pop(qr_id, None)
                _close_session(session)
                return {
                    "status": "error",
                    "message": str(exc) or "扫码换取教学网会话失败，请刷新二维码重试。",
                }

            with _REGISTRY_LOCK:
                _SESSIONS.pop(qr_id, None)
            _close_session(session)
            return {
                "status": "confirmed",
                "username": username,
                "cookie_header": bb_cookie,
                "portal_ids": portal_ids,
                "message": "扫码登录成功！",
            }

        errors = payload.get("errors") if isinstance(payload.get("errors"), dict) else {}
        code = str(errors.get("code") or "").strip()
        msg = str(errors.get("msg") or "").strip()
        is_stop = str(payload.get("isStop") or "").strip() == "是"

        if is_stop or code in {"E99", "E02"}:
            with _REGISTRY_LOCK:
                _SESSIONS.pop(qr_id, None)
            _close_session(session)
            return {
                "status": "expired",
                "message": msg or "二维码已失效或认证中止，请刷新二维码重试。",
            }

        if code == "E10":
            return {
                "status": "pending",
                "message": "请打开「北京大学」App 扫一扫并确认登录…",
            }

        return {
            "status": "pending",
            "message": msg or "请在「北京大学」App 中确认登录…",
        }


__all__ = [
    "start_qr_session",
    "get_qr_image",
    "poll_qr_session",
    "cancel_qr_session",
]
