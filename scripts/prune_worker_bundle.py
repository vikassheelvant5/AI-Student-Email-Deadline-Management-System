"""Prune unused files from Cloudflare pywrangler's vendored python_modules/ directory.

Preserves all application functionality (including Gmail v1 discovery and
SQLAlchemy PostgreSQL/SQLite support) while keeping the Worker bundle within
Cloudflare's 64 MiB uncompressed upload limit.
"""

import os
import shutil
import sys

_KEEP_DISCOVERY_DOCS = {"gmail.v1.json", "__init__.py"}
_UNUSED_SUBDIRS = (
    os.path.join("sqlalchemy", "testing"),
    os.path.join("sqlalchemy", "dialects", "mysql"),
    os.path.join("sqlalchemy", "dialects", "oracle"),
    os.path.join("sqlalchemy", "dialects", "mssql"),
    os.path.join("sqlalchemy", "ext", "mypy"),
)
_PRUNE_SUFFIXES = (".pyc", ".pyo", ".pyi", ".c", ".h", ".pxd", ".pyx", ".typed")


def _dir_size(path: str) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for fn in files:
            fp = os.path.join(root, fn)
            if os.path.isfile(fp):
                total += os.path.getsize(fp)
    return total


def prune_python_modules(modules_dir: str = "python_modules") -> tuple[int, int]:
    """Remove unused discovery schemas, DB dialects, stubs, and caches.

    Returns (bytes_removed, bytes_remaining).
    """
    if not os.path.isdir(modules_dir):
        return 0, 0

    before = _dir_size(modules_dir)

    # 1. Keep only Gmail v1 discovery schema in googleapiclient
    docs_dir = os.path.join(modules_dir, "googleapiclient", "discovery_cache", "documents")
    if os.path.isdir(docs_dir):
        for name in os.listdir(docs_dir):
            if name in _KEEP_DISCOVERY_DOCS:
                continue
            target = os.path.join(docs_dir, name)
            if os.path.isdir(target):
                shutil.rmtree(target, ignore_errors=True)
            else:
                os.remove(target)

    # 2. Remove unused SQLAlchemy test suites, mypy plugins, and non-Postgres/SQLite dialects
    for rel in _UNUSED_SUBDIRS:
        target = os.path.join(modules_dir, rel)
        if os.path.isdir(target):
            shutil.rmtree(target, ignore_errors=True)

    # 3. Remove bytecode caches, type stubs, C headers, and SBOM/RECORD bloat
    for root, dirs, files in os.walk(modules_dir, topdown=True):
        for d in list(dirs):
            if d in ("__pycache__", "sboms"):
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)
                dirs.remove(d)
        for fn in files:
            if fn.endswith(_PRUNE_SUFFIXES) or (
                root.endswith(".dist-info") and fn in ("RECORD", "INSTALLER")
            ):
                try:
                    os.remove(os.path.join(root, fn))
                except OSError:
                    pass

    after = _dir_size(modules_dir)
    return max(0, before - after), after


def main() -> int:
    modules_dir = sys.argv[1] if len(sys.argv) > 1 else "python_modules"
    removed, remaining = prune_python_modules(modules_dir)
    print(
        f"Pruned {removed / (1024 * 1024):.2f} MiB from {modules_dir}; "
        f"remaining size: {remaining / (1024 * 1024):.2f} MiB"
    )
    if os.path.isdir(modules_dir):
        top_entries = []
        for entry in os.listdir(modules_dir):
            ep = os.path.join(modules_dir, entry)
            sz = _dir_size(ep) if os.path.isdir(ep) else os.path.getsize(ep)
            top_entries.append((sz, entry))
        for sz, entry in sorted(top_entries, reverse=True)[:15]:
            print(f"  {sz / (1024 * 1024):6.2f} MiB  {entry}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
