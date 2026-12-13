"""Trim only a private, staged CPython tree before signing the macOS app."""
from pathlib import Path
import shutil
import sys


def size(root: Path) -> int:
    return sum(f.stat().st_size for f in root.rglob("*") if not f.is_symlink() and f.is_file())


def prune(root: Path) -> int:
    lib = root / "lib"
    stdlib = lib / "python3.11"
    site = stdlib / "site-packages"
    marker = root / ".bundle-requirements.txt"
    if (not root.is_absolute() or root == root.parent or root.is_symlink()
            or any(p.is_symlink() or not p.is_dir() for p in (lib, stdlib, site))
            or not marker.is_file() or marker.is_symlink()
            or not (site / "pku_sync/__init__.py").is_file()):
        raise ValueError("Refusing to trim a non-staging directory")
    before = size(root)
    targets = [marker, root / "include", root / "share/man",
               *lib.glob("libpython3.11*.a"),
               *(stdlib / name for name in ("test", "idlelib", "turtledemo", "ensurepip"))]
    for config in stdlib.glob("config-3.11*"):
        if config.is_dir() and not config.is_symlink():
            targets.extend(config.glob("*.a"))
    # Keep Tcl/Tk, pip, sysconfig data, extension modules, licenses and project tests.
    # Only known third-party test suites are safe to remove.
    numpy = site / "numpy"
    if numpy.is_dir() and not numpy.is_symlink():
        targets.extend(numpy.rglob("tests"))
    for path in targets:
        if not path.parent.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Unexpected symlink in {path}")
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    for cache in list(stdlib.rglob("__pycache__")):
        if cache.is_symlink() or not cache.is_dir():
            continue
        for pyc in cache.glob("*.pyc"):
            source = cache.parent / (pyc.name.split(".")[0] + ".py")
            if source.is_file():
                pyc.unlink()
        if not any(cache.iterdir()):
            cache.rmdir()
    after = size(root)
    print(f"Python runtime: {before:,} -> {after:,} bytes; saved {before - after:,} bytes")
    return before - after


if __name__ == "__main__":
    root = Path(sys.argv[1])
    if sys.platform != "darwin" or Path(sys.prefix).resolve() != root.resolve():
        raise SystemExit("Run with the staged macOS interpreter")
    prune(root)
