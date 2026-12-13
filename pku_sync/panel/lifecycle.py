"""Browser tab-lifecycle tracking for optional auto-exit of the local workbench.

When ``PKU_PANEL_AUTO_EXIT=1`` is set (e.g. by ``scripts/panel_bg.py``), the
local workbench stays alive as long as at least one ``/app`` browser tab holds
an active SSE connection (``/api/lifecycle/stream``).

Once the last open tab closes (detected immediately via ``pagehide`` ->
``sendBeacon("/api/lifecycle/close")`` or TCP disconnect of the SSE stream),
the server waits a short grace period (default 5 seconds, configurable via
``PKU_PANEL_AUTO_EXIT_GRACE_SECONDS``) so F5 page reloads never kill the
server, and then shuts itself down cleanly.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse


def _auto_exit_enabled() -> bool:
    return os.environ.get("PKU_PANEL_AUTO_EXIT", "").strip().lower() in {"1", "true", "yes", "on"}


def _grace_seconds() -> float:
    raw = os.environ.get("PKU_PANEL_AUTO_EXIT_GRACE_SECONDS", "").strip()
    if raw:
        try:
            return max(1.0, min(60.0, float(raw)))
        except ValueError:
            pass
    return 5.0


def _startup_idle_timeout_seconds() -> float:
    raw = os.environ.get("PKU_PANEL_STARTUP_IDLE_SECONDS", "").strip()
    if raw:
        try:
            return max(15.0, min(600.0, float(raw)))
        except ValueError:
            pass
    return 60.0


class _TabLifecycleManager:
    def __init__(
        self,
        pid_file: Path | None = None,
        is_busy: Callable[[], bool] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._active: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Event]] = {}
        self._ever_connected = False
        self._shutdown_timer: threading.Timer | None = None
        self._startup_timer: threading.Timer | None = None
        self._pid_file = pid_file
        self._is_busy = is_busy
        self._logged_busy_defer = False
        if _auto_exit_enabled():
            t = threading.Timer(_startup_idle_timeout_seconds(), self._maybe_startup_timeout)
            t.daemon = True
            self._startup_timer = t
            t.start()

    def _check_busy(self) -> bool:
        fn = self._is_busy
        if not callable(fn):
            return False
        try:
            return bool(fn())
        except Exception:
            return False

    def _cancel_timer_locked(self) -> None:
        if self._shutdown_timer is not None:
            self._shutdown_timer.cancel()
            self._shutdown_timer = None
        if self._startup_timer is not None:
            self._startup_timer.cancel()
            self._startup_timer = None
        self._logged_busy_defer = False

    def _maybe_startup_timeout(self) -> None:
        with self._lock:
            self._startup_timer = None
            if not _auto_exit_enabled() or self._ever_connected or self._active:
                return
        if self._check_busy():
            with self._lock:
                if not self._ever_connected and not self._active and self._startup_timer is None:
                    t = threading.Timer(_grace_seconds(), self._maybe_startup_timeout)
                    t.daemon = True
                    self._startup_timer = t
                    t.start()
            return
        self._perform_shutdown("启动后 60 秒内无网页接入，自动结束本地后台进程。")

    def _schedule_shutdown_locked(self) -> None:
        if not _auto_exit_enabled():
            return
        if not self._ever_connected or self._active:
            return
        if self._shutdown_timer is not None:
            return
        grace = _grace_seconds()
        timer = threading.Timer(grace, self._maybe_shutdown)
        timer.daemon = True
        self._shutdown_timer = timer
        timer.start()

    def _maybe_shutdown(self) -> None:
        with self._lock:
            self._shutdown_timer = None
            if not _auto_exit_enabled() or not self._ever_connected or self._active:
                return
        if self._check_busy():
            with self._lock:
                if not self._logged_busy_defer:
                    self._logged_busy_defer = True
                    print(
                        f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 网页已关闭，但检测到后台仍有课程整理或组件安装任务运行中，延后自动退出。",
                        flush=True,
                    )
                if not self._active and self._shutdown_timer is None:
                    self._schedule_shutdown_locked()
            return
        self._perform_shutdown("所有工作台网页已关闭且后台任务均已结束，自动结束本地后台进程。")

    def _perform_shutdown(self, reason: str) -> None:
        print(
            f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {reason}",
            flush=True,
        )
        if self._pid_file is not None:
            try:
                if self._pid_file.is_file() and self._pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                    self._pid_file.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(0)

    def register(self, tab_id: str, loop: asyncio.AbstractEventLoop, close_evt: asyncio.Event) -> None:
        with self._lock:
            prev = self._active.get(tab_id)
            if prev is not None:
                prev_loop, prev_evt = prev
                try:
                    prev_loop.call_soon_threadsafe(prev_evt.set)
                except Exception:
                    pass
            self._active[tab_id] = (loop, close_evt)
            self._ever_connected = True
            self._cancel_timer_locked()

    def unregister(self, tab_id: str, close_evt: asyncio.Event | None = None) -> None:
        with self._lock:
            current = self._active.get(tab_id)
            if current is None:
                return
            cur_loop, cur_evt = current
            if close_evt is not None and cur_evt is not close_evt:
                return
            self._active.pop(tab_id, None)
            try:
                cur_loop.call_soon_threadsafe(cur_evt.set)
            except Exception:
                pass
            if not self._active:
                self._schedule_shutdown_locked()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "auto_exit": _auto_exit_enabled(),
                "ever_connected": self._ever_connected,
                "active_tabs": len(self._active),
                "grace_seconds": _grace_seconds(),
                "shutdown_pending": self._shutdown_timer is not None,
                "busy": self._check_busy(),
            }


def add_lifecycle_routes(
    app: FastAPI,
    *,
    is_busy: Callable[[], bool] | None = None,
) -> _TabLifecycleManager:
    raw_pid = os.environ.get("PKU_PANEL_PID_FILE", "").strip()
    pid_file = Path(raw_pid) if raw_pid else None
    tracker = _TabLifecycleManager(pid_file=pid_file, is_busy=is_busy)
    app.state.lifecycle_tracker = tracker

    @app.get("/api/lifecycle/status")
    def lifecycle_status() -> dict[str, Any]:
        return {"ok": True, **tracker.snapshot()}

    @app.get("/api/lifecycle/stream")
    async def lifecycle_stream(request: Request, tab_id: str = ""):
        clean_id = (tab_id or "").strip()[:120] or f"anon_{id(request)}"
        loop = asyncio.get_running_loop()
        close_evt = asyncio.Event()
        tracker.register(clean_id, loop, close_evt)

        async def _events():
            try:
                yield "data: ok\n\n"
                while not close_evt.is_set():
                    try:
                        await asyncio.wait_for(close_evt.wait(), timeout=2.0)
                        break
                    except asyncio.TimeoutError:
                        if await request.is_disconnected():
                            break
                        yield ": ping\n\n"
            except asyncio.CancelledError:
                pass
            finally:
                tracker.unregister(clean_id, close_evt)

        return StreamingResponse(
            _events(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-store",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/lifecycle/close")
    def lifecycle_close(tab_id: str = ""):
        clean_id = (tab_id or "").strip()[:120]
        if clean_id:
            tracker.unregister(clean_id)
        return JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})

    return tracker


__all__ = ["add_lifecycle_routes"]
