"""Storage for the optional macOS desktop CPU recognizer. No writes to the app bundle."""
from __future__ import annotations

from contextlib import contextmanager
import importlib
import importlib.metadata
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading

_LOCK = threading.Lock()
_MARKER = ".coton-whisper-v1"


def root() -> Path | None:
    if sys.platform != "darwin" or os.environ.get("PKU_DESKTOP_APP") != "1":
        return None
    override = os.environ.get("PKU_DESKTOP_DATA_DIR")
    profile = Path(override) if override else Path.home() / "Library/Application Support/Coton"
    if not profile.is_absolute() or profile == profile.parent:
        raise ValueError("Invalid Coton desktop profile")
    return profile / "Whisper"


def packages(base: Path) -> Path:
    return base / f"packages-{sys.implementation.cache_tag}-{platform.machine()}"


def _owned(base: Path) -> bool:
    flag = base / _MARKER
    return not base.is_symlink() and not flag.is_symlink() and flag.is_file()


def installed(base: Path) -> bool:
    dest = packages(base)
    return (_owned(base) and not dest.is_symlink()
            and not (base / "models").is_symlink() and not (base / "models/hub").is_symlink()
            and (dest / "faster_whisper" / "__init__.py").is_file()
            and (dest / "ctranslate2" / "__init__.py").is_file())


def activate() -> None:
    base = root()
    if base is None:
        return
    if _owned(base):
        dest = packages(base)
        backup = dest.with_suffix(".previous")
        if not dest.exists() and backup.is_dir() and not backup.is_symlink():
            try:
                backup.rename(dest)
            except OSError:
                pass  # An optional component must never block panel startup.
    if installed(base) and str(packages(base)) not in sys.path:
        sys.path.append(str(packages(base)))  # bundled dependencies have priority
        importlib.invalidate_caches()
    os.environ["HF_HOME"] = str(base / "models")
    os.environ["HF_HUB_CACHE"] = str(base / "models/hub")
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(base / "models/hub")
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    cache = (base / "cache" if os.environ.get("PKU_DESKTOP_DATA_DIR")
             else Path.home() / "Library/Caches/Coton")
    os.environ["HF_XET_CACHE"] = str(cache / "xet")
    os.environ["HF_ASSETS_CACHE"] = str(cache / "assets")


def _prepare(base: Path) -> None:
    if base.is_symlink():
        raise RuntimeError("Whisper 安装目录不能是符号链接。")
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not _owned(base):
        if any(base.iterdir()):
            raise RuntimeError("Whisper 目录存在未知文件，请先检查该目录。")
        (base / _MARKER).touch(exist_ok=False)
    if any(p.is_symlink() for p in (packages(base), base / "models", base / "models/hub")):
        raise RuntimeError("Whisper 组件目录异常，已停止操作。")


@contextmanager
def exclusive():
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError("本地 Whisper 正在使用，请在转写或安装完成后重试。")
    try:
        yield
    finally:
        _LOCK.release()


def install_command(target: Path, index: str, requirements: tuple[str, ...]) -> list[str]:
    cmd = [sys.executable, "-I", "-B", "-m", "pip", "--isolated", "install",
           "--no-cache-dir", "--disable-pip-version-check", "--only-binary=:all:",
           "--no-compile", "--target", str(target)]
    if index:
        cmd.extend(["--index-url", index])
    return [*cmd, *requirements]


def _reuse_bundled_dependencies(stage: Path) -> None:
    # pip --target collects a fresh dependency tree. Do not ship a second
    # NumPy, PyAV or HTTP stack alongside the already loaded versions.
    shared = {"numpy", "av", "click", "typing-extensions", "httpx", "httpcore", "certifi",
              "anyio", "idna", "h11", "colorama", "tqdm", "packaging"}
    for dist in list(importlib.metadata.distributions(path=[str(stage)])):
        name = re.sub(r"[-_.]+", "-", dist.metadata["Name"]).lower()
        if name not in shared:
            continue
        try:
            existing = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        if not Path(existing.locate_file("")).resolve().is_relative_to(Path(sys.prefix).resolve()):
            continue
        for entry in dist.files or ():
            path = Path(dist.locate_file(entry))
            if path.resolve().is_relative_to(stage.resolve()) and path.is_file():
                path.unlink()
    for path in sorted(stage.rglob("*"), reverse=True):
        if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
            path.rmdir()


@contextmanager
def installation(base: Path):
    """Publish only a verified tree, keeping the previous one on failures."""
    with exclusive():
        _prepare(base)
        dest = packages(base)
        backup = dest.with_suffix(".previous")
        if backup.is_symlink():
            raise RuntimeError("Whisper 备份目录异常。")
        if backup.exists() and not dest.exists():
            backup.rename(dest)
        with tempfile.TemporaryDirectory(prefix=".install-", dir=base) as temp:
            stage = Path(temp) / "packages"
            yield stage
            _reuse_bundled_dependencies(stage)
            check = (
                "import sys,pathlib; sys.path.append(sys.argv[1]); "
                "import faster_whisper,ctranslate2,onnxruntime,tokenizers,huggingface_hub; "
                "assert pathlib.Path(faster_whisper.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())"
            )
            subprocess.run([sys.executable, "-I", "-B", "-c", check, str(stage)], check=True, timeout=90)
            if backup.exists():
                shutil.rmtree(backup)
            if dest.exists():
                dest.rename(backup)
            try:
                stage.rename(dest)
            except OSError:
                if backup.exists():
                    backup.rename(dest)
                raise
            activate()
            importlib.invalidate_caches()
            if backup.exists():
                shutil.rmtree(backup)


def uninstall(base: Path, *, remove_models: bool = False) -> None:
    """Remove only managed packages and downloaded weights confirmed in the UI."""
    with exclusive():
        if not _owned(base):
            raise RuntimeError("未发现由 Coton 管理的 Whisper 安装目录。")
        from .whisper_runtime import clear_whisper_model_cache

        clear_whisper_model_cache()
        path = str(packages(base))
        if path in sys.path:
            sys.path.remove(path)
        for item in base.iterdir():
            if (item == packages(base) or (remove_models and item.name in {"models", "cache"}) or re.fullmatch(
                    r"packages-cpython-\d+-(?:x86_64|arm64)(?:\.previous)?", item.name)):
                if item.is_dir() and not item.is_symlink():
                    shutil.rmtree(item)
        importlib.invalidate_caches()
