"""The student-facing panel UI: copy source + same-origin asset routes."""

from __future__ import annotations

import gzip
import json
import re
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from .connection import (
    CONNECTED_COPY,
    CONNECT_BUSY_MESSAGE,
    CONNECT_FAILED_COPY,
    CONNECTING_COPY,
    DISCONNECT_TOAST,
    DISCONNECTED_COPY,
    RECONNECT_LABEL,
    RECONNECT_TOAST,
    REVOKE_LABEL,
)

STUDENT_UI_PATH = "/app"
STATIC_DIR = Path(__file__).resolve().parent / "static"
_KATEX_DIR = STATIC_DIR / "katex"
_KATEX_FONT_RE = re.compile(r"^[A-Za-z0-9_-]+\.woff2$")

CONNECTION_COPY = {
    "workspace_wait_hint": "首次创建会按课程建立 Notion 页面结构；页面保持打开即可，完成后会自动刷新。",
    "connected": CONNECTED_COPY,
    "disconnected": DISCONNECTED_COPY,
    "connecting": CONNECTING_COPY,
    "revoke": REVOKE_LABEL,
    "reconnect": RECONNECT_LABEL,
    "disconnect_toast": DISCONNECT_TOAST,
    "reconnect_toast": RECONNECT_TOAST,
    "busy": CONNECT_BUSY_MESSAGE,
    "failed": CONNECT_FAILED_COPY,
    "timeout": "仍在等待 Notion 授权；完成浏览器中的授权后，请重新打开面板查看状态。",
    "manage_label": "Notion 连接",
}

TIME_COPY = {
    "just_now": "刚刚",
    "minutes": "分钟前",
    "hours": "小时前",
    "days": "天前",
    "never": "尚未同步",
    "today": "今天",
    "yesterday": "昨天",
    "date": "{month}月{day}日",
    "full_date": "{year} 年 {month} 月 {day} 日",
}

ONBOARDING_COPY = {
    "notion": {
        "badge": "N",
        "title": "Notion 学习空间",
        "check_label": "已连接",
        "revoke": REVOKE_LABEL,
        "reconnect": RECONNECT_LABEL,
    }
}

COURSE_COPY = {
    "recordings": {
        "save": "验证并连接",
        "saving": "正在验证…",
        "verified": "教学网验证成功，登录凭据已明文保存到本机 .env。",
        "credentials_hint": "请填写 10 位北大学号（勿带邮箱后缀）与统一身份认证（IAAA）密码。",
        "username": "教学网账号（北大学号）",
        "password": "北大门户（IAAA）密码",
    },
}

LAUNCH_COPY = {
    "failed": "打开失败，请稍后重试。",
    "opened_external": "已在浏览器打开 Notion；可返回本窗口继续使用。",
}

MODELS_COPY = {
    "title": "模型配置（BYOK）",
    "subtitle": "保存后，API Key 会以明文写入本机 .env，方便下次使用。请勿分享该文件。",
    "security_note": "测试前请核对接口地址。云端服务会收到所需的音频、图片或文字，并可能按用量计费。",
    "save_success": "模型配置已保存到本机 .env 并立即生效。",
    "save_failed": "保存模型配置失败，请检查输入参数。",
    "test_success": "连接测试通过",
    "test_failed": "连接测试失败",
}

PANEL_COPY = {
    "onboarding": ONBOARDING_COPY,
    "course": COURSE_COPY,
    "launch": LAUNCH_COPY,
    "models": MODELS_COPY,
    "brand": {
        "mark": "CTN",
        "name": "Coton",
        "note": "Course to Notes",
        "title": "Coton (Course to Notes)",
    },
    "nav": {
        "label": "主导航",
        "kicker": "本地学习空间",
        "dashboard": "我的课程",
        "models": "模型配置",
        "mcp_hub": "AI 接入 (MCP)",
        "campus_account": "教学网连接",
    },
    "update": {
        "version": "版本 v{version}",
        "desktop_managed": "开源本地工作台（MIT 协议）",
        "up_to_date": "已是最新版本",
        "available": "发现新版本 {version}",
        "action": "下次启动时更新",
        "retry": "下次启动时重试",
        "requested": "将在下次启动时更新",
        "deferred": "更新已推迟，重试后请重新启动。",
        "request_failed": "更新请求失败，请重试。",
    },
    "connection": CONNECTION_COPY,
    "notion": {"workspace_wait_hint": CONNECTION_COPY["workspace_wait_hint"]},
    "time": TIME_COPY,
}

_PAGE_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<link rel="icon" type="image/png" href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAHxElEQVR42s2Xa4xdVRXHf2ufc+/MvXNn+u50htJiQSxToMUHkBqRlAQTiIUvBQKRaAo+Eg3GqCGg3LkmRAKi4YMgsTGhPIyUkIiS1JIqNQ0QaiJJ6WAqlL5SptPSx8zc1zl7r+WHc2Z6Zyikxi/uZN9zzzn77PXc//Vfwn835BzX2f+8YbVada9ei1t8bJU9v2GDOucMO8d9RVBVuWXLFje2aI9c+ypaq9X0nJWqVqvuY945IALij5lRvuasBp3NYDnLvQFc/ejGK89f2P+Vbhdf5sQNRJGrxC7qKsZFV4hjiZ3DSQRA0EAaPGlILfVevYZ2CGHSjA9aabL70LEjf3nj3s1vzpYxUwFDDGPxLat6rlx3/ZPLFi65vVTqBjMs8yqROFwUEzmHEyEShwFmSlAlaCCoYmbYVLjE0Wg0ODg2+tyukbe+NfbrV+uCgGRKxNMuGq6K1ETXPXzXpsH+/lvHjh4LE0nDFEScIA7BCeIyDzsRROSMKWaYGmqKKaCYBUXErLdYlsGB/tuHmp+OROS2arXqatSMPGZUq1VXq9V01Q9uWjt/0YJfnjh5wp9oTkSGRSLiRMSZIMhHhxMRAzEjv5qomWDqggaXeO8mWpNSn5gMxe6uy7tXDryy5aEnD1arVbdjxw5zACOrVglApdJzY4vU6kmT2DkRydxrlkXNzNDcvaaGqaJqEAz0zHNRMAXNw+DEST1pk1iwSl/vjZ0yY4ChDXssD9elwQcxNVFRMIc5xcwTa5SfAUVFcHkmCYKR5YlqrogaagFTy0JjhqqK96kIemmnTAdQYzjby+jXoNkGIbPOgmGmeAvZvTfw+ftghKDZf2/gFQ0hT8aAWraH5t5Rr2D0A5LLJM6MEAOKBpVcuOSuAwQNEEVgFvBAHEUIAmbTh8rIBJKfCs09wVT4goqpYlABCogkgMQdGBCLUTCvqCqROOpJE6+BrriANyWOInq7y5xqjBNMiaIMB3wIRJGjOy7SaDfpKhSJJUJVabZbaFC6CgU0KGIUcsOTGccQEDEiVQU1JtMmQ4OfYuM1N7Ni0XkcmzjJ5tde5s19e3hg/d0sXdDPycnTCMK83jnsPbKfbbtf584v3cSmHS/yzuj7qCp3XnUDi3rn8vDWzfREMZhFnfjTCZuZw81otFqsmD/Apm88wMp5g/zpb1sppcITd97PVcuHOLB/P4f27eeKwYtYM3AhB997nyOHDjMvLnHtys/zo+vvoOBiGs0mVyy9iC+uuJykneTIJzMAMJ5RwhQRExrNJl+7+gbEK3f86l72TRzlqZ0vs/m7D3LNitX8+PnH0MTzQv+jYPC95x7BdRe4ec2XaTYmWL18JRvXfpWfvvg47TRlstVAQ8BUcToT/mcogCoaoCiOzyxZxtsH9zKWTrDsvKUk7TZff/wnxMUig0sGqdfrFOMCBixcvBCfY2LqPc++9HvuWn8rL+36KxPNBoUFcaZAUNCZRXGmB3wgREZIPaaKOCGo4pOUYIYvRVgsuHZC2mpnICWQtNoEMXzwVMplntn5Z5YNDPLz2+7hyPGjePUQDA0hO66zyuv08N6DGs12iz0H3uOyCy6hvzKP/aOH8c02T33zZ3x/3W2MT4yDWVaAvBLSQPAB9ZmVXT0l7n/mMRb3zGXdmrWcmpwAgxCU4P0nKJB680lCd7GL3219gXbS4g8//AX3rd/Is/c8xOcuuITtu3aCGsEHerrLVEplgveExONwRF0lysVu9p0a5cHnniCOi1RKZdQH1Ht8CDNc0Hkkios+e+G3VZgfmdjo6Q/l77teZ+mcRay9eDWjR0e5b9Mj7Hx/N72VCmk7YaA8jwMfHObNfW+DQCUq0keBV3a/QYiMkQPv0hXgyIdjvLb3LSsUYtEknBz7x79/k+OASAdBKA/dff0/rRhfnLYTjQuxq9cbtOsNii4mtUCh3E1fby9Bs1RunJ7AgJ45vYhA0kqoj0/SO6+PKIoxjNMnT+NE6Onr0bhYdLT93nd+u+0KoDEbCUOa+lRih5qSJp5yqUS5XEZV6XEOAXziQXKN+/pAsroAEMUxcxfOR4PiQ0CAOXPnYBjeByQo5kMKhM5TYJgJIqn6UBdVLJiZKGmi07wpTEFIB6kKhFkEC7z5GUQv+GyNmZmqoj7UgTSXaZkHhocF0JD4sbhUxEzBJKs1coZny4ybjxLLKRpmZyGaakZkhqZhDFCGhx2QEZINIyMCEJJkJC/mhhqoYpqVZ9SmgcQsQNBsTq3Jkc40B5vpOVUVzUzVQisZ6ZTpALYMDRlA4/jkNt9KxQw0mGnObCyv6RqyaYHpOj/1bHptyKcaml9N1TBHaKXSOD6+rVNmVk937DCqVdd8+oVDpaULVsd9pUtUVS3nWHltz4bOnpipmhmGmmlu7tTHmJkh5gpx3Do+/tKx7bsfoVqFvFGRGaEyKC9fuGTuqvOfiOf03CTFaIrw5j95IhogZxJhOg+nCEreHSHZek08yenGH8f3HPxO48Dx0XyNfVxjAtA99wsXXdc1v3JdFMcrcbJYkB5ECoK5jnQ8I13ATIzM6tTE6qY6pmn4V+vE5PZTu97dDrRm945y1n6xilBjqmwVgVJ+jfNv5BOaUgN8jnTNKeZDFUdt+v05dLuGMFzN3g/XrNNt59T0Gsz63vh/HP8B87AHEWxnPjQAAAAASUVORK5CYII=">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#f6f8f5">
<title>__TITLE__ · 本地北大教学网学习工作台</title>
<meta name="description" content="Coton (Course to Notes)：开源本地运行的北京大学教学网学习工作台，支持北大 App 扫码登录、课件同步、零落盘语音转写（DeepSeek / 阿里云百炼 / 本机 Faster-Whisper GPU 加速）与黑板板书视觉对齐笔记。">
<link rel="stylesheet" href="__BASE__/katex/katex.min.css">
<link rel="stylesheet" href="__BASE__/app.css">
</head>
<body>
<div id="app" aria-live="polite"></div>
<div id="toast" class="toast" role="status" aria-live="polite"></div>
<noscript>
  <main style="max-width:760px;margin:32px auto;padding:24px;font-family:system-ui,sans-serif;line-height:1.7">
    <h1>Coton (Course to Notes) · 本地学习工作台</h1>
    <p>本工具为开源（MIT 协议）、纯本地运行的北京大学教学网学习工作台，请启用 JavaScript 后使用。</p>
    <ul>
      <li>本地直连北大教学网，同步课程、课件 PDF、作业要求与通知公告，不经任何第三方平台账号。</li>
      <li>支持自带 API Key（BYOK）接入 DeepSeek / OpenAI / 百炼 Qwen / Ollama 及云端或本地 Faster-Whisper 语音转写。</li>
      <li>支持将课堂回放转为「黑板板书 + 课件同屏对齐」Markdown 与 PDF 讲义，并通过 MCP 接入 AI 客户端。</li>
    </ul>
  </main>
</noscript>
<script>window.PANEL_COPY = __COPY__;</script>
<script src="__BASE__/katex/katex.min.js" defer></script>
<script src="__BASE__/app.js" defer></script>
</body>
</html>
"""


def _ensure_js_bundle() -> None:
    modules_dir = STATIC_DIR / "modules"
    app_js = STATIC_DIR / "app.js"
    if not modules_dir.is_dir():
        return
    try:
        mod_files = sorted(modules_dir.glob("*.js"))
        if not mod_files:
            return
        app_mtime = app_js.stat().st_mtime if app_js.is_file() else 0.0
        if any(m.stat().st_mtime > app_mtime for m in mod_files):
            from .bundle_frontend import build_bundle_from_modules

            build_bundle_from_modules()
    except OSError:
        pass


def student_page(*, cloud_web_mode: bool = False, has_session: bool = False) -> str:
    """The local open-source student SPA shell with embedded copy."""
    _ = (cloud_web_mode, has_session)
    _ensure_js_bundle()
    page = (
        _PAGE_TEMPLATE.replace("__TITLE__", PANEL_COPY["brand"]["title"])
        .replace("__COPY__", json.dumps(PANEL_COPY, ensure_ascii=False))
        .replace("__BASE__", STUDENT_UI_PATH)
    )
    return page


def _asset(name: str, media_type: str) -> Response:
    if name == "app.js":
        _ensure_js_bundle()
    text = (STATIC_DIR / name).read_text(encoding="utf-8")
    return Response(
        content=text,
        media_type=f"{media_type}; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "CDN-Cache-Control": "no-store",
        },
    )


@lru_cache(maxsize=1)
def _mermaid_gz_bytes() -> bytes:
    return (STATIC_DIR / "mermaid.min.js.gz").read_bytes()


@lru_cache(maxsize=2)
def _katex_asset_bytes(name: str) -> bytes:
    return (_KATEX_DIR / name).read_bytes()


@lru_cache(maxsize=32)
def _katex_font_bytes(filename: str) -> bytes | None:
    if not _KATEX_FONT_RE.match(filename):
        return None
    path = _KATEX_DIR / "fonts" / filename
    if not path.is_file():
        return None
    return path.read_bytes()


def add_student_ui_routes(app) -> None:
    """Mount the student UI shell and its same-origin assets."""

    @app.get(STUDENT_UI_PATH, response_class=HTMLResponse)
    def student_ui(request: Request):
        _ = request
        return HTMLResponse(
            student_page(),
            headers={"Cache-Control": "no-store"},
        )

    @app.get(f"{STUDENT_UI_PATH}/", include_in_schema=False)
    def student_ui_trailing_slash():
        return RedirectResponse(STUDENT_UI_PATH, status_code=307)

    @app.get(f"{STUDENT_UI_PATH}/app.css")
    def student_ui_css() -> Response:
        return _asset("app.css", "text/css")

    @app.get(f"{STUDENT_UI_PATH}/app.js")
    def student_ui_js() -> Response:
        return _asset("app.js", "application/javascript")

    @app.get(f"{STUDENT_UI_PATH}/mermaid.min.js")
    def student_ui_mermaid_js(request: Request) -> Response:
        gz_data = _mermaid_gz_bytes()
        headers = {
            "Vary": "Accept-Encoding",
            "Cache-Control": "public, max-age=2592000, immutable",
        }
        accept_enc = (request.headers.get("accept-encoding") or "").lower()
        if "gzip" in accept_enc:
            return Response(
                content=gz_data,
                media_type="application/javascript; charset=utf-8",
                headers={**headers, "Content-Encoding": "gzip"},
            )
        return Response(
            content=gzip.decompress(gz_data),
            media_type="application/javascript; charset=utf-8",
            headers=headers,
        )

    @app.get(f"{STUDENT_UI_PATH}/katex/katex.min.css")
    def student_ui_katex_css() -> Response:
        return Response(
            content=_katex_asset_bytes("katex.min.css"),
            media_type="text/css; charset=utf-8",
            headers={"Cache-Control": "public, max-age=2592000, immutable"},
        )

    @app.get(f"{STUDENT_UI_PATH}/katex/katex.min.js")
    def student_ui_katex_js() -> Response:
        return Response(
            content=_katex_asset_bytes("katex.min.js"),
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "public, max-age=2592000, immutable"},
        )

    @app.get(f"{STUDENT_UI_PATH}/katex/fonts/{{filename}}")
    def student_ui_katex_font(filename: str) -> Response:
        data = _katex_font_bytes(filename)
        if data is None:
            raise HTTPException(status_code=404, detail="Font not found")
        return Response(
            content=data,
            media_type="font/woff2",
            headers={"Cache-Control": "public, max-age=2592000, immutable"},
        )


__all__ = [
    "STUDENT_UI_PATH",
    "STATIC_DIR",
    "ONBOARDING_COPY",
    "CONNECTION_COPY",
    "TIME_COPY",
    "COURSE_COPY",
    "LAUNCH_COPY",
    "MODELS_COPY",
    "PANEL_COPY",
    "student_page",
    "add_student_ui_routes",
]
