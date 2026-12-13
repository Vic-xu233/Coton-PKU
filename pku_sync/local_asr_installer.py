"""Hardware GPU detection and on-demand Local Whisper (CPU / CUDA 12) installer.

Designed for zero-friction distribution:
- Base install stays lightweight (~150 MB) with no heavy ML/CUDA wheels.
- When a user selects "本机 Faster-Whisper" in Model Settings, they can click
  "检测显卡并安装" to probe NVIDIA GPU / VRAM / driver CUDA support via
  ``nvidia-smi`` and install either the CUDA 12 GPU package set (requiring no
  external 3 GB CUDA Toolkit!) or the lightweight CPU package set, choosing
  their preferred network source (official PyPI / Tsinghua / Aliyun mirror).
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
import importlib
import importlib.util
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

from . import mac_whisper
from .envfile import write_env_values
from .notion_login import env_file_path
from .whisper_runtime import detect_cuda_runtime, ensure_cuda_dll_paths

logger = logging.getLogger(__name__)

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

CPU_PACKAGES: tuple[str, ...] = (
    (
        "faster-whisper>=1.1",
        "ctranslate2>=4.4",
        "onnxruntime>=1.18",
    )
    if sys.platform == "darwin"
    else (
        "faster-whisper==1.2.1",
        "ctranslate2==4.4.0",
        "onnxruntime==1.20.1",
    )
)

CUDA12_PACKAGES: tuple[str, ...] = (
    "faster-whisper==1.2.1",
    "ctranslate2==4.4.0",
    "onnxruntime==1.20.1",
    "nvidia-cublas-cu12",
    "nvidia-cudnn-cu12==8.9.7.29",
    "nvidia-cuda-runtime-cu12",
)

UNINSTALL_PACKAGES: tuple[str, ...] = (
    "faster-whisper",
    "ctranslate2",
    "onnxruntime",
    "nvidia-cublas-cu12",
    "nvidia-cudnn-cu12",
    "nvidia-cuda-runtime-cu12",
)

MIRROR_PRESETS: dict[str, dict[str, str]] = {
    "official": {
        "label": "官方默认源（PyPI + HuggingFace，适合有代理或海外网络）",
        "index_url": "",
        "trusted_host": "",
        "hf_endpoint": "",
    },
    "tuna": {
        "label": "国内清华镜像（TUNA PyPI + HF-Mirror，适合校园网直连）",
        "index_url": "https://pypi.tuna.tsinghua.edu.cn/simple",
        "trusted_host": "pypi.tuna.tsinghua.edu.cn",
        "hf_endpoint": "https://hf-mirror.com",
    },
    "aliyun": {
        "label": "国内阿里云镜像（Aliyun PyPI + HF-Mirror）",
        "index_url": "https://mirrors.aliyun.com/pypi/simple/",
        "trusted_host": "mirrors.aliyun.com",
        "hf_endpoint": "https://hf-mirror.com",
    },
}


def _find_nvidia_smi() -> str | None:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    if os.name == "nt":
        for candidate in (
            Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe",
            Path(r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"),
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def probe_nvidia_gpu() -> dict[str, Any]:
    """Inspect local NVIDIA GPU model, VRAM, driver version and max supported CUDA version."""
    result: dict[str, Any] = {
        "has_nvidia_gpu": False,
        "gpu_name": "",
        "vram_mb": 0,
        "vram_gb": 0.0,
        "driver_version": "",
        "driver_cuda_version": "",
        "cuda12_supported": False,
        "driver_too_old": False,
        "recommended_model": "small",
    }
    smi = _find_nvidia_smi()
    if not smi:
        return result

    try:
        q = subprocess.run(
            [
                smi,
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            creationflags=_CREATE_NO_WINDOW,
            timeout=6,
        )
        if q.returncode == 0 and q.stdout:
            first = q.stdout.decode("utf-8", errors="ignore").strip().splitlines()
            if first:
                parts = [p.strip() for p in first[0].split(",")]
                if len(parts) >= 3 and parts[0]:
                    result["has_nvidia_gpu"] = True
                    result["gpu_name"] = parts[0]
                    try:
                        vram_mb = int(float(parts[1]))
                    except ValueError:
                        vram_mb = 0
                    result["vram_mb"] = vram_mb
                    result["vram_gb"] = round(vram_mb / 1024.0, 1) if vram_mb > 0 else 0.0
                    result["driver_version"] = parts[2]
    except Exception:
        return result

    if not result["has_nvidia_gpu"]:
        return result

    try:
        banner = subprocess.run(
            [smi],
            capture_output=True,
            creationflags=_CREATE_NO_WINDOW,
            timeout=6,
        )
        if banner.returncode == 0 and banner.stdout:
            text = banner.stdout.decode("utf-8", errors="ignore")
            m = re.search(r"CUDA\s+Version:\s*([0-9]+(?:\.[0-9]+)?)", text, re.I)
            if m:
                ver_str = m.group(1)
                result["driver_cuda_version"] = ver_str
                try:
                    major = int(ver_str.split(".")[0])
                    if major >= 12:
                        result["cuda12_supported"] = True
                    else:
                        result["driver_too_old"] = True
                except ValueError:
                    pass
    except Exception:
        pass

    vram_gb = result["vram_gb"]
    if vram_gb >= 10.0:
        result["recommended_model"] = "large-v3"
    elif vram_gb >= 5.5:
        result["recommended_model"] = "medium"
    elif vram_gb >= 3.5:
        result["recommended_model"] = "small"
    else:
        result["recommended_model"] = "base"

    return result


def inspect_local_asr() -> dict[str, Any]:
    """Return full hardware + installed Faster-Whisper / CUDA readiness snapshot."""
    importlib.invalidate_caches()
    gpu = probe_nvidia_gpu()
    fw_installed = importlib.util.find_spec("faster_whisper") is not None
    ct2_installed = importlib.util.find_spec("ctranslate2") is not None
    base = mac_whisper.root()
    if base is not None:
        fw_installed = ct2_installed = mac_whisper.installed(base)
    cuda_rt = detect_cuda_runtime() if ct2_installed and base is None else {
        "cuda_device_count": 0,
        "ctranslate2_version": "",
        "has_cublas": False,
        "has_cudnn": False,
        "cudnn_dll": "",
        "cuda_ready": False,
    }

    cuda_ready = bool(fw_installed and cuda_rt.get("cuda_ready"))
    if gpu["has_nvidia_gpu"] and gpu["cuda12_supported"]:
        recommended_variant = "cuda"
        if cuda_ready:
            summary = (
                f"已检测到 {gpu['gpu_name']}（{gpu['vram_gb']} GB 显存，驱动支持 CUDA {gpu['driver_cuda_version']}），"
                f"本机 GPU 加速已就绪，推荐 Whisper 模型：{gpu['recommended_model']}。"
            )
        else:
            summary = (
                f"已检测到 {gpu['gpu_name']}（{gpu['vram_gb']} GB 显存，驱动支持 CUDA {gpu['driver_cuda_version']}）。"
                f"可一键安装 CUDA 12 GPU 加速版（约 500 MB，无需另装系统 CUDA Toolkit），推荐模型：{gpu['recommended_model']}。"
            )
    elif gpu["has_nvidia_gpu"] and gpu["driver_too_old"]:
        recommended_variant = "cpu"
        summary = (
            f"检测到 {gpu['gpu_name']}，但当前显卡驱动仅支持到 CUDA {gpu['driver_cuda_version']}（需 ≥ 12.0）。"
            "建议先更新 NVIDIA 显卡驱动再安装 GPU 版，或先安装轻量 CPU 版。"
        )
    elif sys.platform == "darwin":
        recommended_variant = "cpu"
        summary = (
            "当前为 macOS 环境（无 NVIDIA CUDA 显卡），可安装 CPU 版 Faster-Whisper（约 120 MB），"
            "或直接使用阿里云百炼 3.1 ASR（约 ¥0.08/小时，速度更快）。"
        )
    else:
        recommended_variant = "cpu"
        summary = (
            "未检测到 NVIDIA 独立显卡，可安装轻量 CPU 版 Faster-Whisper（约 120 MB），"
            "或直接使用阿里云百炼 3.1 ASR（约 ¥0.08/小时，速度更快）。"
        )

    return {
        "ok": True,
        "gpu": gpu,
        "faster_whisper_installed": fw_installed,
        "managed_directory": str(base) if base is not None else "",
        "ctranslate2_installed": ct2_installed,
        "cuda_ready": cuda_ready,
        "cuda_runtime": {
            "cuda_device_count": int(cuda_rt.get("cuda_device_count") or 0),
            "ctranslate2_version": str(cuda_rt.get("ctranslate2_version") or ""),
            "has_cublas": bool(cuda_rt.get("has_cublas")),
            "has_cudnn": bool(cuda_rt.get("has_cudnn")),
            "cuda_ready": cuda_ready,
        },
        "recommended_variant": recommended_variant,
        "recommended_model": gpu["recommended_model"] if recommended_variant == "cuda" else "small",
        "summary": summary,
        "mirrors": [
            {"id": mid, "label": m["label"]}
            for mid, m in MIRROR_PRESETS.items()
        ],
        "current_hf_endpoint": os.environ.get("HF_ENDPOINT", ""),
    }


def _find_uv_binary() -> str | None:
    repo_root = Path(__file__).resolve().parent.parent
    local_uv = repo_root / ".tools" / "uv" / ("uv.exe" if os.name == "nt" else "uv")
    if local_uv.is_file():
        return str(local_uv)
    return shutil.which("uv")


def _build_pip_install_cmd(packages: tuple[str, ...], mirror: str) -> list[str]:
    preset = MIRROR_PRESETS.get(mirror, MIRROR_PRESETS["official"])
    index_url = preset["index_url"]
    trusted_host = preset["trusted_host"]

    uv_bin = _find_uv_binary()
    if uv_bin:
        cmd = [uv_bin, "pip", "install", "--python", sys.executable]
        if index_url:
            cmd.extend(["--index-url", index_url])
        cmd.extend(packages)
        return cmd

    cmd = [sys.executable, "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check"]
    if index_url:
        cmd.extend(["-i", index_url])
        if trusted_host:
            cmd.extend(["--trusted-host", trusted_host])
    cmd.extend(packages)
    return cmd


def _build_pip_uninstall_cmd(packages: tuple[str, ...]) -> list[str]:
    uv_bin = _find_uv_binary()
    if uv_bin:
        return [uv_bin, "pip", "uninstall", "--python", sys.executable, *packages]
    return [sys.executable, "-m", "pip", "uninstall", "-y", *packages]


@dataclass
class _InstallJob:
    status: str = "idle"  # idle | running | done | error
    action: str = ""  # install | uninstall
    variant: str = ""  # cuda | cpu
    mirror: str = "official"
    percent: int = 0
    stage: str = ""
    message: str = ""
    logs: list[str] = field(default_factory=list)
    needs_restart: bool = False
    started_at: float = 0.0
    finished_at: float = 0.0


_JOB_LOCK = threading.RLock()
_JOB = _InstallJob()


def _append_log(line: str, *, stage: str | None = None, percent: int | None = None) -> None:
    clean = line.strip()
    with _JOB_LOCK:
        if clean:
            _JOB.logs.append(clean[:240])
            if len(_JOB.logs) > 40:
                _JOB.logs = _JOB.logs[-40:]
        if stage is not None:
            _JOB.stage = stage
        if percent is not None:
            _JOB.percent = max(_JOB.percent, min(100, percent))


def is_install_running() -> bool:
    """Zero-cost O(1) check for whether a local Whisper install/uninstall job is active."""
    with _JOB_LOCK:
        return _JOB.status == "running"


def get_install_status() -> dict[str, Any]:
    with _JOB_LOCK:
        job_data = {
            "status": _JOB.status,
            "action": _JOB.action,
            "variant": _JOB.variant,
            "mirror": _JOB.mirror,
            "percent": _JOB.percent,
            "stage": _JOB.stage,
            "message": _JOB.message,
            "logs": list(_JOB.logs),
            "needs_restart": _JOB.needs_restart,
        }
    return {
        "ok": True,
        "job": job_data,
        "inspection": inspect_local_asr(),
    }


def start_local_asr_install(
    variant: str = "cuda",
    mirror: str = "official",
    *,
    settings: object | None = None,
) -> dict[str, Any]:
    clean_variant = "cuda" if str(variant or "").strip().lower() == "cuda" else "cpu"
    base = mac_whisper.root()
    if base is not None:
        clean_variant = "cpu"
    clean_mirror = str(mirror or "official").strip().lower()
    if clean_mirror not in MIRROR_PRESETS:
        clean_mirror = "official"

    with _JOB_LOCK:
        if _JOB.status == "running":
            raise RuntimeError("当前已有本地 Whisper 安装/卸载任务正在执行，请稍候完成。")
        _JOB.status = "running"
        _JOB.action = "install"
        _JOB.variant = clean_variant
        _JOB.mirror = clean_mirror
        _JOB.percent = 5
        _JOB.stage = "准备安装环境…"
        _JOB.message = (
            "正在下载并安装 CUDA 12 GPU 加速版 Faster-Whisper（约 500 MB）…"
            if clean_variant == "cuda"
            else "正在下载并安装 CPU 版 Faster-Whisper（约 120 MB）…"
        )
        _JOB.logs = []
        _JOB.needs_restart = False
        _JOB.started_at = time.time()
        _JOB.finished_at = 0.0

    def _worker() -> None:
        packages = CUDA12_PACKAGES if clean_variant == "cuda" else CPU_PACKAGES
        preset = MIRROR_PRESETS[clean_mirror]
        had_ct2_before = "ctranslate2" in sys.modules
        _append_log(f"使用网络源：{preset['label']}", stage="正在解析并下载依赖包…", percent=12)

        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PIP_PROGRESS_BAR"] = "off"

        try:
            with (mac_whisper.installation(base) if base is not None else nullcontext()) as stage:
                if stage is not None:
                    cmd = mac_whisper.install_command(stage, preset["index_url"], packages)
                else:
                    cmd = _build_pip_install_cmd(packages, clean_mirror)
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    creationflags=_CREATE_NO_WINDOW,
                    env=env,
                )
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    text = raw_line.decode("utf-8", errors="ignore").strip()
                    if not text:
                        continue
                    low = text.lower()
                    next_stage = None
                    next_pct = None
                    if "collecting" in low or "resolved" in low or "downloading" in low:
                        next_stage = "正在下载 Faster-Whisper 与运行库…"
                        next_pct = min(72, _JOB.percent + 4)
                    elif "installing" in low or "installed" in low or "unpacked" in low:
                        next_stage = "正在解压并安装到本地环境…"
                        next_pct = min(88, max(75, _JOB.percent + 4))
                    _append_log(text, stage=next_stage, percent=next_pct)

                rc = proc.wait()
                if rc != 0:
                    raise RuntimeError(f"依赖安装命令退出码 {rc}，请检查网络或切换镜像源后重试。")

            # Save HF_ENDPOINT preference for subsequent model weight download
            hf_ep = preset["hf_endpoint"]
            if hf_ep:
                os.environ["HF_ENDPOINT"] = hf_ep
            else:
                os.environ.pop("HF_ENDPOINT", None)
            if settings is not None:
                try:
                    write_env_values(env_file_path(settings), {"HF_ENDPOINT": hf_ep})
                except OSError:
                    pass

            _append_log("正在校验本地语音识别组件…", stage="正在校验安装结果…", percent=92)
            importlib.invalidate_caches()
            ensure_cuda_dll_paths()
            insp = inspect_local_asr()
            needs_restart = bool(had_ct2_before and clean_variant == "cuda" and not insp["cuda_ready"])

            if base is not None:
                needs_restart = had_ct2_before or "faster_whisper" in sys.modules
                if not insp["faster_whisper_installed"]:
                    raise RuntimeError("Whisper 安装校验失败，请重新安装。")

            with _JOB_LOCK:
                _JOB.status = "done"
                _JOB.percent = 100
                _JOB.stage = "安装完成"
                _JOB.needs_restart = needs_restart
                _JOB.finished_at = time.time()
                if clean_variant == "cuda":
                    if insp["cuda_ready"]:
                        _JOB.message = (
                            f"安装成功！已启用 {insp['gpu']['gpu_name'] or 'NVIDIA GPU'} CUDA 加速"
                            f"（推荐模型：{insp['recommended_model']}）。"
                        )
                    elif needs_restart:
                        _JOB.message = "CUDA 12 运行库已安装完成，请重新打开工作台以加载新 GPU 运行库。"
                    else:
                        _JOB.message = "包已安装完成，但暂未检测到可用 CUDA 设备，已自动保留 CPU 回退模式。"
                else:
                    _JOB.message = ("本地 Whisper 已更新，请重新启动 Coton 后使用。" if needs_restart
                                    else "CPU 版 Faster-Whisper 安装完成，可直接使用本机离线转写。")
        except Exception as exc:
            logger.warning("local_asr install failed: %s", exc)
            with _JOB_LOCK:
                _JOB.status = "error"
                _JOB.stage = "安装未完成"
                _JOB.message = str(exc) or "安装失败，请检查网络连接或切换其他镜像源后重试。"
                _JOB.finished_at = time.time()

    threading.Thread(target=_worker, name="local-asr-installer", daemon=True).start()
    return get_install_status()


def start_local_asr_uninstall(*, remove_models: bool = False) -> dict[str, Any]:
    with _JOB_LOCK:
        if _JOB.status == "running":
            raise RuntimeError("当前已有本地 Whisper 安装/卸载任务正在执行，请稍候完成。")
        _JOB.status = "running"
        _JOB.action = "uninstall"
        _JOB.variant = ""
        _JOB.percent = 15
        _JOB.stage = "正在卸载本地 Whisper 与 CUDA 运行库…"
        _JOB.message = "正在卸载选装包以释放磁盘空间…"
        _JOB.logs = []
        _JOB.needs_restart = False
        _JOB.started_at = time.time()
        _JOB.finished_at = 0.0

    def _worker() -> None:
        try:
            base = mac_whisper.root()
            if base is not None:
                mac_whisper.uninstall(base, remove_models=remove_models)
                with _JOB_LOCK:
                    _JOB.status = "done"
                    _JOB.percent = 100
                    _JOB.stage = "卸载完成"
                    _JOB.message = ("已卸载 Coton 专用的 Whisper 组件和下载的模型。" if remove_models
                                    else "已卸载 Whisper 组件，已保留下载的模型。")
                    _JOB.needs_restart = "faster_whisper" in sys.modules
                    _JOB.finished_at = time.time()
                return
            cmd = _build_pip_uninstall_cmd(UNINSTALL_PACKAGES)
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=_CREATE_NO_WINDOW,
            )
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                text = raw_line.decode("utf-8", errors="ignore").strip()
                if text:
                    _append_log(text, percent=min(85, _JOB.percent + 8))
            rc = proc.wait()
            importlib.invalidate_caches()
            with _JOB_LOCK:
                _JOB.status = "done" if rc == 0 else "error"
                _JOB.percent = 100 if rc == 0 else _JOB.percent
                _JOB.stage = "卸载完成" if rc == 0 else "卸载失败"
                _JOB.message = "已卸载本地 Whisper 及 CUDA 运行库。" if rc == 0 else f"卸载返回退出码 {rc}。"
                _JOB.finished_at = time.time()
        except Exception as exc:
            with _JOB_LOCK:
                _JOB.status = "error"
                _JOB.stage = "卸载失败"
                _JOB.message = str(exc) or "卸载失败。"
                _JOB.finished_at = time.time()

    threading.Thread(target=_worker, name="local-asr-uninstaller", daemon=True).start()
    return get_install_status()


__all__ = [
    "CPU_PACKAGES",
    "CUDA12_PACKAGES",
    "MIRROR_PRESETS",
    "get_install_status",
    "inspect_local_asr",
    "is_install_running",
    "probe_nvidia_gpu",
    "start_local_asr_install",
    "start_local_asr_uninstall",
]
