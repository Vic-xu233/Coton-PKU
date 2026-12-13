"""Modular, switchable local Faster-Whisper runtime (CUDA GPU / CPU fallback).

Design goals:
- Zero mutation of system-wide CUDA installations: discovers both venv-bundled
  NVIDIA wheels (``site-packages/nvidia/*/bin``) and local CUDA Toolkit bin
  directories, registering them only for the current Python process.
- Safe switching via ``WHISPER_DEVICE`` (``auto`` | ``cuda`` | ``cpu``),
  ``WHISPER_COMPUTE_TYPE`` (``auto`` | ``float16`` | ``int8_float16`` | ``int8`` | ``float32``),
  ``WHISPER_MODEL``, and ``WHISPER_LANGUAGE`` (``auto`` | ``zh`` | ``en``).
- Model instance reuse across sequential chunks (eliminates reloading the model
  12 times per 2-hour streamed lecture) while immediately swapping when the user
  changes device/model settings.
- Automatic graceful fallback from GPU to CPU when ``WHISPER_DEVICE=auto`` if
  cuDNN/cuBLAS is missing or VRAM is exhausted.
"""

from __future__ import annotations

import gc
import logging
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

_DLL_LOCK = threading.Lock()
_DLL_HANDLES: list[Any] = []
_REGISTERED_DLL_DIRS: set[str] = set()

_MODEL_LOCK = threading.Lock()
_CACHED_MODELS: dict[tuple[str, str, str, int], Any] = {}


def _candidate_cuda_bin_dirs() -> list[Path]:
    """Return candidate directories containing CUDA/cuDNN/cuBLAS DLLs on Windows."""
    dirs: list[Path] = []
    seen: set[str] = set()

    def _add(path: Path) -> None:
        try:
            resolved = str(path.resolve())
        except OSError:
            resolved = str(path)
        key = resolved.lower()
        if key not in seen and path.is_dir():
            seen.add(key)
            dirs.append(path)

    # 1. Virtual-env / portable Python / site-packages NVIDIA wheels (preferred, isolated)
    site_candidates: list[Path] = []
    try:
        import site

        for sp in site.getsitepackages():
            site_candidates.append(Path(sp))
    except Exception:
        pass
    for base in {
        Path(sys.prefix),
        Path(sys.executable).resolve().parent,
        Path(sys.executable).resolve().parent.parent,
    }:
        site_candidates.append(base / "Lib" / "site-packages")

    for sp_dir in site_candidates:
        nvidia_root = sp_dir / "nvidia"
        if nvidia_root.is_dir():
            for pkg in sorted(nvidia_root.iterdir()):
                _add(pkg / "bin")
                _add(pkg / "lib")

    # 2. Explicit CUDA_PATH / CUDA_PATH_V* environment variables
    for env_name, env_val in os.environ.items():
        if env_val and (env_name == "CUDA_PATH" or env_name.startswith("CUDA_PATH_V")):
            _add(Path(env_val) / "bin")

    # 3. Standard Windows CUDA Toolkit locations (newest version first)
    if os.name == "nt":
        toolkit_root = Path(r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA")
        if toolkit_root.is_dir():
            for ver_dir in sorted(toolkit_root.iterdir(), reverse=True):
                _add(ver_dir / "bin")

    return dirs


def ensure_cuda_dll_paths() -> list[str]:
    """Register discovered CUDA/cuDNN bin directories for the current process."""
    if os.name != "nt":
        return []
    with _DLL_LOCK:
        path_entries = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
        path_lower = {p.lower() for p in path_entries}
        added: list[str] = []
        for directory in _candidate_cuda_bin_dirs():
            dir_str = str(directory)
            key = dir_str.lower()
            if key not in _REGISTERED_DLL_DIRS:
                if hasattr(os, "add_dll_directory"):
                    try:
                        _DLL_HANDLES.append(os.add_dll_directory(dir_str))
                    except OSError:
                        pass
                _REGISTERED_DLL_DIRS.add(key)
                added.append(dir_str)
            if key not in path_lower:
                path_entries.insert(0, dir_str)
                path_lower.add(key)
        if added:
            os.environ["PATH"] = os.pathsep.join(path_entries)
        return sorted(_REGISTERED_DLL_DIRS)


def _required_cudnn_patterns() -> tuple[str, ...]:
    """Match the cuDNN major version expected by the installed ctranslate2."""
    try:
        import ctranslate2

        parts = tuple(int(p) for p in str(ctranslate2.__version__).split(".")[:2])
        if parts < (4, 5):
            return ("cudnn_ops_infer64_8.dll",)
        return ("cudnn_ops64_9.dll",)
    except Exception:
        return ("cudnn_ops_infer64_8.dll", "cudnn_ops64_9.dll")


def detect_cuda_runtime() -> dict[str, Any]:
    """Probe whether Faster-Whisper can safely run on CUDA in this environment."""
    dll_dirs = ensure_cuda_dll_paths()
    info: dict[str, Any] = {
        "cuda_device_count": 0,
        "ctranslate2_version": "",
        "has_cublas": False,
        "has_cudnn": False,
        "cudnn_dll": "",
        "cuda_ready": False,
        "dll_dirs": dll_dirs,
    }
    try:
        import ctranslate2

        info["ctranslate2_version"] = str(ctranslate2.__version__)
        info["cuda_device_count"] = int(ctranslate2.get_cuda_device_count())
    except Exception:
        return info

    if info["cuda_device_count"] <= 0:
        return info

    if os.name != "nt":
        info["has_cublas"] = True
        info["has_cudnn"] = True
        info["cuda_ready"] = True
        return info

    search_dirs = [Path(d) for d in dll_dirs] + [
        Path(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p
    ]
    cublas_names = ("cublas64_12.dll", "cublas64_11.dll")
    cudnn_names = _required_cudnn_patterns()

    for directory in search_dirs:
        if not directory.is_dir():
            continue
        if not info["has_cublas"]:
            for name in cublas_names:
                if (directory / name).is_file():
                    info["has_cublas"] = True
                    break
        if not info["has_cudnn"]:
            for name in cudnn_names:
                if (directory / name).is_file():
                    info["has_cudnn"] = True
                    info["cudnn_dll"] = name
                    break
        if info["has_cublas"] and info["has_cudnn"]:
            break

    info["cuda_ready"] = bool(
        info["cuda_device_count"] > 0 and info["has_cublas"] and info["has_cudnn"]
    )
    return info


def resolve_whisper_runtime(settings: object | None) -> dict[str, Any]:
    """Resolve effective (model, device, compute_type, cpu_threads, language) from settings."""
    requested_device = str(getattr(settings, "whisper_device", "auto") or "auto").strip().lower()
    if requested_device not in {"auto", "cuda", "cpu"}:
        requested_device = "auto"

    requested_compute = str(getattr(settings, "whisper_compute_type", "auto") or "auto").strip().lower()
    model_name = str(getattr(settings, "whisper_model", "small") or "small").strip()
    raw_lang = str(getattr(settings, "whisper_language", "auto") or "auto").strip().lower()
    language: str | None = None if raw_lang in {"", "auto"} else raw_lang

    cuda_info = detect_cuda_runtime() if requested_device in {"auto", "cuda"} else {
        "cuda_device_count": 0,
        "has_cublas": False,
        "has_cudnn": False,
        "cudnn_dll": "",
        "cuda_ready": False,
    }

    if requested_device == "cuda":
        if not cuda_info["cuda_ready"]:
            missing = []
            if cuda_info["cuda_device_count"] <= 0:
                missing.append("未检测到可用 NVIDIA CUDA GPU")
            if not cuda_info["has_cublas"]:
                missing.append("缺少 cublas64_12.dll")
            if not cuda_info["has_cudnn"]:
                missing.append(f"缺少 {'/'.join(_required_cudnn_patterns())}")
            raise RuntimeError(
                f"已指定 WHISPER_DEVICE=cuda，但本机 CUDA 推理环境未就绪（{'；'.join(missing)}）。"
                "请在「模型配置」将计算设备切换为 cpu 或 auto，或补齐对应 CUDA/cuDNN 运行库。"
            )
        device = "cuda"
    elif requested_device == "auto":
        device = "cuda" if cuda_info["cuda_ready"] else "cpu"
    else:
        device = "cpu"

    if requested_compute in {"", "auto"}:
        compute_type = "float16" if device == "cuda" else "int8"
    else:
        compute_type = requested_compute

    # Avoid hybrid P/E-core oversubscription on high-core-count CPUs
    cpu_threads = min(os.cpu_count() or 4, 8) if device == "cpu" else 0

    return {
        "requested_device": requested_device,
        "device": device,
        "compute_type": compute_type,
        "model": model_name,
        "cpu_threads": cpu_threads,
        "language": language,
        "cuda_info": cuda_info,
    }


def clear_whisper_model_cache() -> None:
    """Unload weights from cached models safely without triggering CTranslate2 CUDA destructor aborts."""
    with _MODEL_LOCK:
        for model in _CACHED_MODELS.values():
            inner = getattr(model, "model", None)
            unload = getattr(inner, "unload_model", None)
            if callable(unload):
                try:
                    unload()
                except Exception:
                    pass
        if not any(dev == "cuda" for _, dev, _, _ in _CACHED_MODELS):
            _CACHED_MODELS.clear()
            gc.collect()


def get_whisper_model(
    model_name: str,
    device: str,
    compute_type: str,
    cpu_threads: int = 0,
):
    """Return a cached Faster-Whisper model, supporting safe hot-switching between CUDA and CPU."""
    from . import mac_whisper

    base = mac_whisper.root()
    if base is not None and not mac_whisper.installed(base):
        raise RuntimeError("请先在模型配置中安装 Coton 的本地 Whisper 组件。")
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(
            "本地语音识别尚未安装：请在「模型配置 → 4 · 课堂回放语音转写 → 本机 Faster-Whisper」中点击一键安装，"
            "或切换为阿里云百炼 / OpenAI 兼容语音转写接口。"
        ) from exc

    if device == "cuda":
        ensure_cuda_dll_paths()

    key = (model_name, device, compute_type, cpu_threads)
    with _MODEL_LOCK:
        cached = _CACHED_MODELS.get(key)
        if cached is not None:
            inner = getattr(cached, "model", None)
            load = getattr(inner, "load_model", None)
            if callable(load) and getattr(inner, "model_is_loaded", True) is False:
                load()
            return cached

        # Offload other cached CUDA models' VRAM weights before loading a new configuration,
        # without destroying the underlying CTranslate2 CUDA handle in-process on Windows.
        for other_key, other_model in list(_CACHED_MODELS.items()):
            if other_key == key:
                continue
            inner = getattr(other_model, "model", None)
            unload = getattr(inner, "unload_model", None)
            if callable(unload):
                try:
                    unload()
                except Exception:
                    pass
            if other_key[1] != "cuda":
                _CACHED_MODELS.pop(other_key, None)

        kwargs: dict[str, Any] = {
            "device": device,
            "compute_type": compute_type,
        }
        if device == "cpu" and cpu_threads > 0:
            kwargs["cpu_threads"] = cpu_threads
        logger.info(
            "loading faster-whisper model=%s device=%s compute_type=%s cpu_threads=%s",
            model_name,
            device,
            compute_type,
            cpu_threads,
        )
        if base is not None:
            kwargs["download_root"] = str(base / "models/hub")
        model = WhisperModel(model_name, **kwargs)
        _CACHED_MODELS[key] = model
        return model


def _run_transcribe_once(
    audio_path: Path,
    *,
    model_name: str,
    device: str,
    compute_type: str,
    cpu_threads: int,
    language: str | None,
    to_simplified_fn,
) -> dict[str, Any]:
    model = get_whisper_model(model_name, device, compute_type, cpu_threads)
    started = time.time()
    transcribe_kwargs: dict[str, Any] = {
        "beam_size": 5,
        "vad_filter": True,
        "vad_parameters": {"min_silence_duration_ms": 500},
        "condition_on_previous_text": False,
    }
    if language:
        transcribe_kwargs["language"] = language

    segments, info = model.transcribe(str(audio_path), **transcribe_kwargs)
    detected_lang = getattr(info, "language", None) or language or "zh"

    entries: list[dict[str, Any]] = []
    for seg in segments:
        raw_text = seg.text.strip()
        if not raw_text:
            continue
        text = to_simplified_fn(raw_text) if str(detected_lang).lower().startswith("zh") else raw_text
        entries.append(
            {
                "start": round(seg.start, 2),
                "end": round(seg.end, 2),
                "text": text,
            }
        )

    return {
        "video": audio_path.name,
        "language": detected_lang,
        "duration": entries[-1]["end"] if entries else 0,
        "elapsed": round(time.time() - started, 1),
        "model": model_name,
        "device": device,
        "compute_type": compute_type,
        "segments": entries,
    }


def transcribe_with_faster_whisper(
    audio_path: Path,
    settings: object | None,
    *,
    to_simplified_fn,
) -> dict[str, Any]:
    """Transcribe an audio/video file using the modular GPU/CPU Faster-Whisper runtime."""
    from . import mac_whisper

    if mac_whisper.root() is not None:
        with mac_whisper.exclusive():
            return _transcribe_file(audio_path, settings, to_simplified_fn)
    return _transcribe_file(audio_path, settings, to_simplified_fn)


def _transcribe_file(audio_path, settings, to_simplified_fn):
    cfg = resolve_whisper_runtime(settings)
    try:
        return _run_transcribe_once(
            audio_path,
            model_name=cfg["model"],
            device=cfg["device"],
            compute_type=cfg["compute_type"],
            cpu_threads=cfg["cpu_threads"],
            language=cfg["language"],
            to_simplified_fn=to_simplified_fn,
        )
    except Exception as exc:
        if cfg["device"] == "cuda" and cfg["requested_device"] == "auto":
            logger.warning(
                "CUDA Whisper transcription failed (%s: %s); falling back to CPU int8",
                type(exc).__name__,
                exc,
            )
            clear_whisper_model_cache()
            fallback_threads = min(os.cpu_count() or 4, 8)
            return _run_transcribe_once(
                audio_path,
                model_name=cfg["model"],
                device="cpu",
                compute_type="int8",
                cpu_threads=fallback_threads,
                language=cfg["language"],
                to_simplified_fn=to_simplified_fn,
            )
        raise
