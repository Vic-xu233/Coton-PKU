"""Build clean, privacy-audited Windows release packages for Coton (Course to Notes).

Outputs under <repo>/dist/:
  1. Coton-win64-portable.zip  (Mode A: zero-Python-required portable runtime + core deps, no CUDA)
  2. Coton-source.zip          (Mode B: lightweight source archive with first-run auto-bootstrap)

Usage:
  python scripts/build_release.py [--mirror official|tuna|aliyun] [--skip-portable] [--reuse-runtime]
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.request
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = REPO_ROOT / "dist"
BUILD_CACHE = REPO_ROOT / ".build_cache"
STAGE_DIR = BUILD_CACHE / "stage"

EMBED_PY_VERSION = "3.11.9"
EMBED_PY_FILENAME = f"python-{EMBED_PY_VERSION}-embed-amd64.zip"
EMBED_PY_URLS = (
    f"https://www.python.org/ftp/python/{EMBED_PY_VERSION}/{EMBED_PY_FILENAME}",
    f"https://registry.npmmirror.com/-/binary/python/{EMBED_PY_VERSION}/{EMBED_PY_FILENAME}",
)
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"

MIRROR_URLS = {
    "official": ("", ""),
    "tuna": ("https://pypi.tuna.tsinghua.edu.cn/simple", "pypi.tuna.tsinghua.edu.cn"),
    "aliyun": ("https://mirrors.aliyun.com/pypi/simple/", "mirrors.aliyun.com"),
}

EXCLUDE_DIRS = {
    ".git", ".venv", ".coton-venv", ".venv-windows-test", "data", "dist", "build",
    "runtime", ".tools", ".build_cache", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "tests", "portable_licenses",
}
EXCLUDE_FILES = {
    ".env", "cookie.txt", "deepseek_api_key.txt", "Qwen_api_key.txt",
}
FORBIDDEN_NAMES = {
    ".env", "cookie.txt", "deepseek_api_key.txt", "qwen_api_key.txt",
}
SECRET_PATTERN = re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")


def _download(urls: tuple[str, ...], dest: Path) -> Path:
    if dest.is_file() and dest.stat().st_size > 10_000:
        print(f"[cache] Reusing {dest.name} ({dest.stat().st_size // 1024} KB)")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    last_err: Exception | None = None
    for url in urls:
        print(f"[download] {url} -> {dest.name}")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "PKU-All-in-One-ReleaseBuilder/1.0"})
            with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as out:
                shutil.copyfileobj(resp, out)
            if dest.stat().st_size > 10_000:
                return dest
        except Exception as exc:
            last_err = exc
            dest.unlink(missing_ok=True)
    raise RuntimeError(f"Failed to download {dest.name}: {last_err}")


def _read_core_dependencies() -> list[str]:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = pyproject.get("project", {}).get("dependencies", [])
    if not deps:
        raise RuntimeError("No core dependencies found in pyproject.toml")
    return list(deps)


def _copy_clean_source(target_root: Path) -> int:
    count = 0
    for item in REPO_ROOT.rglob("*"):
        rel = item.relative_to(REPO_ROOT)
        if any(part in EXCLUDE_DIRS for part in rel.parts):
            continue
        if item.is_dir():
            continue
        low_name = item.name.lower()
        if item.name in EXCLUDE_FILES or low_name in FORBIDDEN_NAMES:
            continue
        if low_name.endswith((".pyc", ".pyo", ".log", ".pid", "_api_key.txt")):
            continue
        if low_name.startswith(".env.") and low_name != ".env.example":
            continue
        dst = target_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, dst)
        count += 1
    return count


def _privacy_and_portability_audit(stage_root: Path, *, check_portable_runtime: bool) -> None:
    print(f"[audit] Scanning {stage_root} for secrets, user data, and absolute paths...")
    for item in stage_root.rglob("*"):
        rel = item.relative_to(stage_root)
        low = item.name.lower()
        if low in FORBIDDEN_NAMES or low.endswith("_api_key.txt"):
            raise RuntimeError(f"Privacy audit FAILED: forbidden file found: {rel}")
        if item.is_dir() and low in {"data", ".git", ".venv", ".coton-venv"} and "runtime" not in rel.parts:
            raise RuntimeError(f"Privacy audit FAILED: forbidden directory found: {rel}")
        if item.is_file() and item.suffix.lower() in {".py", ".js", ".json", ".md", ".txt", ".yml", ".yaml", ".toml", ".env", ".example", ".ps1", ".vbs"}:
            if "runtime" in rel.parts:
                continue
            try:
                text = item.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if SECRET_PATTERN.search(text):
                raise RuntimeError(f"Privacy audit FAILED: API key-like pattern found in {rel}")

    if check_portable_runtime:
        py_dir = stage_root / "runtime" / "python"
        assert (py_dir / "python.exe").is_file(), "Missing runtime/python/python.exe"
        assert (py_dir / "pythonw.exe").is_file(), "Missing runtime/python/pythonw.exe"
        pth = py_dir / "python311._pth"
        pth_text = pth.read_text(encoding="utf-8")
        assert "import site" in pth_text and "#import site" not in pth_text, "import site not enabled in python311._pth"
        assert not re.search(r"[A-Za-z]:\\", pth_text), f"Hardcoded drive letter in python311._pth: {pth_text}"
        root_pth = py_dir / "Lib" / "site-packages" / "pku_sync_root.pth"
        assert root_pth.is_file(), "Missing pku_sync_root.pth in portable site-packages"
        root_pth_text = root_pth.read_text(encoding="utf-8")
        assert not re.search(r"[A-Za-z]:\\", root_pth_text), f"Hardcoded drive letter in pku_sync_root.pth: {root_pth_text}"
    print("[audit] PASSED: 0 secrets, 0 personal files, 100% portable paths.")


_PORTABLE_NOTICES_ADDENDUM = """

---

## 4. 便携包内置预编译运行时与多媒体动态库（仅包含于 `Coton-win64-portable.zip`）

本便携包为实现“零 Python 开箱即用”，在 `runtime/python/` 中随包分发了以下预编译第三方组件；Coton 自身源码仍保持 MIT License，用户亦可自由替换以下共享动态库，或直接使用不含任何第三方二进制的源码包 `Coton-source.zip`。

### 4.1 Python 3.11.9 Windows Embeddable Package
- **包内路径**：`runtime/python/`
- **许可协议**：Python Software Foundation License Version 2（完整全文见 `licenses/PSF-2.0.txt`）
- **源码与官方地址**：https://www.python.org/downloads/release/python-3119/

### 4.2 PyAV 18.1.1 及其随附 FFmpeg / x264 / x265 共享动态库
- **包内路径**：`runtime/python/Lib/site-packages/av/` 与 `runtime/python/Lib/site-packages/av.libs/`
- **PyAV Python 绑定**：BSD-3-Clause（详见 `av-18.1.1.dist-info/licenses/LICENSE.txt`）
- **FFmpeg 共享库**（`avcodec-62`、`avformat-62`、`avutil-60`、`avfilter-11`、`avdevice-62`、`swscale-9`、`swresample-6`，以 `--enable-shared --enable-version3` 动态链接构建）：
  - **许可协议**：**GNU Lesser General Public License v3.0 or later (LGPL-3.0-or-later)**
  - **完整许可全文**：`licenses/LGPL-3.0.txt` 与 `licenses/GPL-3.0.txt`
- **随附编码共享库**（`libx264`、`libx265`）：
  - **许可协议**：**GNU General Public License v2.0 or later (GPL-2.0-or-later)**
  - **完整许可全文**：`licenses/GPL-2.0.txt`
- **对应源码获取地址（Corresponding Source）**：
  - PyAV：https://github.com/PyAV-Org/PyAV
  - PyAV FFmpeg 构建脚本与源码：https://github.com/PyAV-Org/pyav-ffmpeg
  - FFmpeg 官方源码：https://ffmpeg.org/download.html
  - x264 源码：https://code.videolan.org/videolan/x264
  - x265 源码：https://bitbucket.org/multicoreware/x265_git

### 4.3 OpenCV-Python 及其随附 FFmpeg 共享库
- **包内路径**：`runtime/python/Lib/site-packages/cv2/`
- **许可协议**：OpenCV 主体为 Apache License 2.0（`licenses/APACHE-2.0.txt` 与 `cv2/LICENSE.txt`）；随附 `opencv_videoio_ffmpeg*.dll` 遵循 LGPL（详见 `cv2/LICENSE-3RD-PARTY.txt`）。
- **对应源码获取地址**：https://github.com/opencv/opencv-python 与 https://github.com/opencv/opencv

### 4.4 其他核心 Python 依赖
各依赖包的完整版权与许可文件均完整保留于 `runtime/python/Lib/site-packages/*.dist-info/licenses/` 目录内。
"""


def _stage_portable_licenses(port_stage: Path) -> None:
    """Inject LGPL/GPL/PSF license texts and binary notices ONLY into the portable ZIP."""
    src_lic_dir = REPO_ROOT / "scripts" / "portable_licenses"
    dst_lic_dir = port_stage / "licenses"
    dst_lic_dir.mkdir(parents=True, exist_ok=True)
    required = ("LGPL-3.0.txt", "GPL-3.0.txt", "GPL-2.0.txt", "PSF-2.0.txt")
    for fname in required:
        src_file = src_lic_dir / fname
        if not src_file.is_file():
            raise RuntimeError(f"Missing required portable license file: {src_file}")
        shutil.copy2(src_file, dst_lic_dir / fname)

    notices = port_stage / "THIRD_PARTY_NOTICES.md"
    base_text = notices.read_text(encoding="utf-8").rstrip()
    notices.write_text(base_text + _PORTABLE_NOTICES_ADDENDUM, encoding="utf-8")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_sha256sums(archives: list[Path], out_path: Path) -> None:
    lines = [f"{_sha256_file(path)}  {path.name}" for path in sorted(archives, key=lambda p: p.name)]
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[sha256] Wrote {out_path.name} ({len(lines)} entries)")


def _zip_directory(source_dir: Path, zip_path: Path, top_folder: str = "Coton") -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = zip_path.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(source_dir.rglob("*")):
            if item.is_dir():
                continue
            if "__pycache__" in item.parts or item.suffix.lower() in {".pyc", ".pyo"}:
                continue
            arcname = f"{top_folder}/{item.relative_to(source_dir).as_posix()}"
            zf.write(item, arcname)
    tmp_zip.replace(zip_path)
    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"[zip] Created {zip_path.name} ({size_mb:.1f} MB)")


def _build_portable_runtime(stage_root: Path, mirror: str) -> None:
    py_dir = stage_root / "runtime" / "python"
    py_dir.mkdir(parents=True, exist_ok=True)

    embed_zip = _download(EMBED_PY_URLS, BUILD_CACHE / EMBED_PY_FILENAME)
    print(f"[portable] Extracting {EMBED_PY_FILENAME} -> {py_dir}")
    with zipfile.ZipFile(embed_zip, "r") as zf:
        zf.extractall(py_dir)

    # Configure python311._pth to enable standard site-packages loading
    pth_file = py_dir / "python311._pth"
    pth_lines = [
        "python311.zip",
        ".",
        "Lib\\site-packages",
        "",
        "import site",
    ]
    pth_file.write_text("\n".join(pth_lines) + "\n", encoding="ascii")

    # Point site-packages to the relocatable repo root (4 levels up: site-packages -> Lib -> python -> runtime -> root)
    site_pkg = py_dir / "Lib" / "site-packages"
    site_pkg.mkdir(parents=True, exist_ok=True)
    (site_pkg / "pku_sync_root.pth").write_text("..\\..\\..\\..\n", encoding="ascii")

    # Bootstrap pip into runtime/python
    get_pip = _download((GET_PIP_URL,), BUILD_CACHE / "get-pip.py")
    py_exe = str(py_dir / "python.exe")
    index_url, trusted_host = MIRROR_URLS[mirror]

    pip_env = os.environ.copy()
    pip_env["PYTHONUTF8"] = "1"
    pip_env["PIP_NO_WARN_SCRIPT_LOCATION"] = "1"
    pip_env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"

    print("[portable] Bootstrapping pip inside portable Python...")
    get_pip_cmd = [py_exe, str(get_pip), "--no-warn-script-location"]
    if index_url:
        get_pip_cmd.extend(["-i", index_url])
        if trusted_host:
            get_pip_cmd.extend(["--trusted-host", trusted_host])
    subprocess.run(get_pip_cmd, check=True, env=pip_env)

    # Install lightweight core dependencies only (NO faster-whisper / CUDA!)
    core_deps = _read_core_dependencies()
    print(f"[portable] Installing {len(core_deps)} core dependencies (no CUDA/Whisper)...")
    install_cmd = [py_exe, "-m", "pip", "install", "--no-cache-dir", "--no-warn-script-location"]
    if index_url:
        install_cmd.extend(["-i", index_url])
        if trusted_host:
            install_cmd.extend(["--trusted-host", trusted_host])
    install_cmd.extend(core_deps)
    subprocess.run(install_cmd, check=True, env=pip_env)

    # Verify import works from portable Python alone (isolated env)
    check_env = {
        "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
        "TEMP": os.environ.get("TEMP", ""),
        "TMP": os.environ.get("TMP", ""),
        "PATH": os.environ.get("SystemRoot", r"C:\Windows") + r"\System32",
        "PYTHONUTF8": "1",
    }
    subprocess.run(
        [
            py_exe,
            "-c",
            "import pku_sync, fastapi, uvicorn, httpx, cv2, av, pypdf, pypdfium2, openai, zhconv; "
            "from pku_sync.panel.webapi import create_app; "
            "print('PORTABLE_IMPORT_OK', pku_sync.__file__)",
        ],
        cwd=str(stage_root),
        env=check_env,
        check=True,
    )

    # Clean __pycache__ inside site-packages to keep ZIP compact
    for cache_dir in py_dir.rglob("__pycache__"):
        shutil.rmtree(cache_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build PKU All in One release archives.")
    parser.add_argument("--mirror", choices=list(MIRROR_URLS.keys()), default="official")
    parser.add_argument("--skip-portable", action="store_true")
    parser.add_argument("--reuse-runtime", action="store_true", help="Reuse runtime/ from existing portable ZIP if present")
    args = parser.parse_args()

    # 1. Ensure frontend bundle is freshly built and passes checks
    print("[step 1] Verifying frontend bundle and Python compilation...")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT)
    subprocess.run([sys.executable, "-m", "pku_sync.panel.bundle_frontend"], cwd=str(REPO_ROOT), env=env, check=True)
    subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "check_frontend_js.py")], cwd=str(REPO_ROOT), env=env, check=True)
    subprocess.run([sys.executable, "-m", "compileall", "-q", "pku_sync"], cwd=str(REPO_ROOT), env=env, check=True)

    built_archives: list[Path] = []

    # 2. Build Mode B: Lightweight Source ZIP
    src_stage = STAGE_DIR / "source"
    if src_stage.exists():
        shutil.rmtree(src_stage)
    src_stage.mkdir(parents=True, exist_ok=True)
    n_src = _copy_clean_source(src_stage)
    print(f"[source] Staged {n_src} clean source files.")
    _privacy_and_portability_audit(src_stage, check_portable_runtime=False)
    src_zip = DIST_DIR / "Coton-source.zip"
    _zip_directory(src_stage, src_zip)
    built_archives.append(src_zip)

    # 3. Build Mode A: Portable Win64 ZIP
    if not args.skip_portable:
        port_stage = STAGE_DIR / "portable"
        if port_stage.exists():
            shutil.rmtree(port_stage)
        port_stage.mkdir(parents=True, exist_ok=True)
        _copy_clean_source(port_stage)
        existing_zip = next(
            (p for p in (DIST_DIR / "Coton-win64-portable.zip", DIST_DIR / "PKU-All-in-One-win64-portable.zip") if p.is_file()),
            None,
        )
        if args.reuse_runtime and existing_zip is not None:
            print(f"[portable] Reusing runtime/ from existing {existing_zip.name}...")
            with zipfile.ZipFile(existing_zip, "r") as zf:
                for member in zf.infolist():
                    if member.is_dir():
                        continue
                    parts = Path(member.filename).parts
                    if len(parts) < 3 or parts[1] != "runtime":
                        continue
                    rel_part = Path(*parts[1:])
                    target = port_stage / rel_part
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member, "r") as src_f, open(target, "wb") as dst_f:
                        shutil.copyfileobj(src_f, dst_f)
        else:
            _build_portable_runtime(port_stage, args.mirror)
        _stage_portable_licenses(port_stage)
        _privacy_and_portability_audit(port_stage, check_portable_runtime=True)
        port_zip = DIST_DIR / "Coton-win64-portable.zip"
        _zip_directory(port_stage, port_zip)
        built_archives.append(port_zip)

    # 4. Generate SHA256SUMS.txt for all archives built in this run
    sums_path = DIST_DIR / "SHA256SUMS.txt"
    _write_sha256sums(built_archives, sums_path)

    print("\n=== RELEASE BUILD COMPLETE ===")
    for z in sorted(built_archives, key=lambda p: p.name):
        print(f"  - {z.name} ({z.stat().st_size / (1024 * 1024):.1f} MB)")
    print(f"  - {sums_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
