"""Privacy, line-ending, and macOS Tauri DMG workflow audit script.

Run before pushing PKU-All-in-One-macOS-Release to GitHub:
    python scripts/audit_macos_release.py
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_NAMES = {
    ".env",
    "cookie.txt",
    "deepseek_api_key.txt",
    "qwen_api_key.txt",
}
FORBIDDEN_DIRS = {"data", ".venv", ".build_cache"}
SECRET_PATTERN = re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")

LF_REQUIRED_FILES = (
    "desktop/scripts/build-macos.sh",
    "desktop/scripts/stage-sidecar.sh",
    "desktop/scripts/macos-tools/codesign",
    "scripts/build_macos_local.sh",
    ".github/workflows/macos-package.yml",
)


def main() -> int:
    errors: list[str] = []

    # 1. Privacy & clean-tree audit
    for item in REPO_ROOT.rglob("*"):
        rel = item.relative_to(REPO_ROOT)
        if ".git" in rel.parts:
            continue
        low = item.name.lower()
        if item.is_dir() and low in FORBIDDEN_DIRS:
            errors.append(f"Forbidden directory present: {rel}")
        if item.is_file():
            if low in FORBIDDEN_NAMES or low.endswith("_api_key.txt"):
                errors.append(f"Forbidden file present: {rel}")
            elif item.suffix.lower() in {".py", ".js", ".json", ".md", ".txt", ".yml", ".yaml", ".toml", ".sh", ".example"}:
                text = item.read_text(encoding="utf-8", errors="ignore")
                if SECRET_PATTERN.search(text):
                    # Allow explicit synthetic test fixtures inside tests/
                    if rel.parts[0] != "tests":
                        errors.append(f"API-key-like secret found in {rel}")

    # 2. Verify Unix LF line endings on macOS shell scripts & workflow
    for rel_path in LF_REQUIRED_FILES:
        fp = REPO_ROOT / rel_path
        if not fp.is_file():
            errors.append(f"Missing required macOS build file: {rel_path}")
            continue
        raw = fp.read_bytes()
        if b"\r\n" in raw or b"\r" in raw:
            errors.append(f"CRLF detected (must be LF for macOS bash): {rel_path}")

    # 3. Verify productName consistency across tauri.conf.json, build-macos.sh, macos-package.yml
    tauri_conf = json.loads((REPO_ROOT / "desktop/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))
    product_name = tauri_conf["productName"]
    workflow = (REPO_ROOT / ".github/workflows/macos-package.yml").read_text(encoding="utf-8")
    build_sh = (REPO_ROOT / "desktop/scripts/build-macos.sh").read_text(encoding="utf-8")
    if f"{product_name}.app" not in workflow:
        errors.append(f"Workflow missing '{product_name}.app'")
    if f"{product_name}_${{VERSION}}_aarch64.dmg" not in workflow:
        errors.append(f"Workflow missing '{product_name}_${{VERSION}}_aarch64.dmg'")
    if f"{product_name}.app" not in build_sh:
        errors.append(f"build-macos.sh missing '{product_name}.app'")

    # 4. Run Python compileall + frontend bundle & JS checks
    checks = [
        [sys.executable, "-m", "compileall", "-q", "pku_sync"],
        [sys.executable, "-m", "pku_sync.panel.bundle_frontend", "--check"],
        [sys.executable, str(REPO_ROOT / "scripts" / "check_frontend_js.py")],
    ]
    for cmd in checks:
        res = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True)
        if res.returncode != 0:
            errors.append(f"Check failed ({' '.join(cmd)}):\n{res.stdout}\n{res.stderr}")

    if errors:
        print("=== macOS RELEASE AUDIT FAILED ===", file=sys.stderr)
        for err in errors:
            print(f"  [FAIL] {err}", file=sys.stderr)
        return 1

    print("=== macOS RELEASE AUDIT PASSED ===")
    print("  - 0 secrets, 0 personal files, 0 forbidden directories")
    print(f"  - {len(LF_REQUIRED_FILES)} macOS scripts/workflows verified LF-only")
    print(f"  - Tauri productName ('{product_name}') consistent across config, script, and CI")
    print("  - Python compileall, frontend bundle, and JS checks all PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
