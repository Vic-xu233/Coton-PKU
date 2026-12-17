"""Silent background launcher & stopper for PKU All in One Release (Windows).

Supports both distribution modes automatically:
  - Mode A (Portable ZIP): <root>/runtime/python/pythonw.exe
  - Mode B (Source ZIP):   <root>/.venv/Scripts/pythonw.exe

Default behavior on `start`:
  - Starts the local panel silently with zero console window (`PKU_PANEL_AUTO_EXIT=1`)
  - Opens http://127.0.0.1:8791/app in the default browser
  - Automatically exits the background process 5 seconds after the last /app tab closes
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import webbrowser

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DATA_DIR = REPO_ROOT / "data"
LOG_DIR = DATA_DIR / "logs"
LOG_FILE = LOG_DIR / "panel-bg.log"
PID_FILE = DATA_DIR / "panel-bg.pid"

PORT = 8791
BASE_URL = f"http://127.0.0.1:{PORT}"
APP_URL = f"{BASE_URL}/app"
HEALTH_URL = f"{BASE_URL}/healthz"

_CREATE_NO_WINDOW = 0x08000000
_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200


def _resolve_pythonw() -> Path:
    for candidate in (
        REPO_ROOT / "runtime" / "python" / "pythonw.exe",
        REPO_ROOT / ".coton-venv" / "Scripts" / "pythonw.exe",
        REPO_ROOT / ".venv" / "Scripts" / "pythonw.exe",
        Path(sys.executable).with_name("pythonw.exe"),
        Path(sys.executable),
    ):
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def _msgbox(text: str, title: str = "Coton (Course to Notes)", icon: int = 0x40) -> None:
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(0, text, title, icon)
        except Exception:
            pass


def _is_healthy(timeout: float = 0.8) -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _read_pid() -> int | None:
    if not PID_FILE.is_file():
        return None
    try:
        raw = PID_FILE.read_text(encoding="utf-8").strip()
        pid = int(raw)
        return pid if pid > 0 else None
    except Exception:
        return None


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return code.value == STILL_ACTIVE
        return False
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def _terminate_pid(pid: int) -> bool:
    if pid <= 0 or not _is_pid_running(pid):
        return False
    if os.name == "nt":
        try:
            res = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_CREATE_NO_WINDOW,
                timeout=10,
            )
            return res.returncode == 0
        except Exception:
            PROCESS_TERMINATE = 0x0001
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
            if handle:
                try:
                    return bool(ctypes.windll.kernel32.TerminateProcess(handle, 0))
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
            return False
    try:
        os.kill(pid, 15)
        return True
    except OSError:
        return False


def _find_listening_pids_on_port(port: int) -> list[int]:
    if os.name != "nt":
        return []
    try:
        proc = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True,
            creationflags=_CREATE_NO_WINDOW,
            timeout=10,
        )
    except Exception:
        return []
    pids: list[int] = []
    target = f"127.0.0.1:{port}"
    raw_out = (proc.stdout or b"").decode("ascii", errors="ignore")
    for line in raw_out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1] == target and parts[3].upper() == "LISTENING":
            try:
                pid = int(parts[4])
                if pid > 0 and pid not in pids:
                    pids.append(pid)
            except ValueError:
                pass
    return pids


def cmd_serve() -> int:
    os.chdir(REPO_ROOT)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_fp = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
    sys.stdout = log_fp
    sys.stderr = log_fp
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("NO_COLOR", "1")
    os.environ.setdefault("PKU_PANEL_AUTO_EXIT", "1")
    os.environ.setdefault("PKU_PANEL_PID_FILE", str(PID_FILE))
    print(
        f"\n=== [{time.strftime('%Y-%m-%d %H:%M:%S')}] Starting Coton (Course to Notes) panel "
        f"(pid={os.getpid()}, py={sys.executable}, auto_exit={os.environ.get('PKU_PANEL_AUTO_EXIT')}) ==="
    )
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    try:
        from pku_sync.storage_paths import configure_portable_storage
        from pku_sync.cli import panel_cmd

        paths = configure_portable_storage(DATA_DIR, cleanup_temp=True)
        print(f"Portable storage active: hf_home={paths['hf_home']} temp_dir={paths['temp_dir']}")
        panel_cmd(port=PORT, no_browser=True, fake=False, fake_variant="normal")
    except SystemExit as exc:
        print(f"panel_cmd exited with code={exc.code}")
        return int(exc.code or 0)
    except Exception as exc:
        import traceback

        traceback.print_exc()
        print(f"panel_cmd failed: {exc}")
        return 1
    finally:
        try:
            if _read_pid() == os.getpid():
                PID_FILE.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            log_fp.flush()
            log_fp.close()
        except Exception:
            pass
    return 0


def cmd_start(*, open_browser: bool = True) -> int:
    if _is_healthy():
        if open_browser:
            webbrowser.open(APP_URL)
        return 0

    python_exe = str(_resolve_pythonw())
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(
        [python_exe, str(Path(__file__).resolve()), "serve"],
        cwd=str(REPO_ROOT),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=(_DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP | _CREATE_NO_WINDOW) if os.name == "nt" else 0,
    )

    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        if _is_healthy(timeout=0.6):
            if open_browser:
                webbrowser.open(APP_URL)
            return 0
        time.sleep(0.35)

    _msgbox(
        f"Coton 后台服务未能及时启动，请查看日志：\n{LOG_FILE}",
        title="Coton 启动失败",
        icon=0x10,
    )
    return 1


def cmd_stop(*, quiet: bool = False) -> int:
    stopped_any = False
    pid = _read_pid()
    if pid and _terminate_pid(pid):
        stopped_any = True
    try:
        PID_FILE.unlink(missing_ok=True)
    except OSError:
        pass

    for listen_pid in _find_listening_pids_on_port(PORT):
        if _terminate_pid(listen_pid):
            stopped_any = True

    if not quiet:
        if stopped_any:
            _msgbox("Coton 后台服务已停止。", title="Coton (Course to Notes)")
        else:
            _msgbox("未检测到正在运行的 Coton 后台服务。", title="Coton (Course to Notes)")
    return 0


def main(argv: list[str]) -> int:
    action = argv[1].strip().lower() if len(argv) > 1 else "start"
    flags = set(argv[2:])
    if action == "serve":
        return cmd_serve()
    if action == "stop":
        return cmd_stop(quiet="--quiet" in flags)
    return cmd_start(open_browser="--no-open" not in flags)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
