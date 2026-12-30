"""
Module 25: Safe Backup & Restore Utilities for RAG System Data.

Backs up:
- ChromaDB persisted directory (`data/chroma_db`)
- SQLite observability DB using SQLite's online backup API (WAL-consistent snapshot)
- Evaluation reports (`reports/*.json`, `reports/*.csv`)
- Non-secret configuration files (`config/*`)

Security & Safety Guarantees:
- Timestamped backup directory with SHA-256 checksum `manifest.json`.
- Strictly refuses to back up or restore `.env`, `.env.*`, keys, or secrets.
- Path-traversal protection on restore.
- Explicit `confirm=True` (`--confirm-overwrite`) required before overwriting live data.
- Verifies all checksums before restoring.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Filenames/patterns that must NEVER enter a backup or be overwritten by restore
_FORBIDDEN_NAMES = frozenset({".env", ".env.local", ".env.production", "secrets.json"})
_FORBIDDEN_SUFFIXES = frozenset({".env", ".pem", ".key", ".pfx", ".p12"})


def _is_forbidden_secret_path(rel_path: Path) -> bool:
    name_lower = rel_path.name.lower()
    if name_lower in _FORBIDDEN_NAMES or name_lower.startswith(".env."):
        return True
    if rel_path.suffix.lower() in _FORBIDDEN_SUFFIXES:
        return True
    if "secrets" in [part.lower() for part in rel_path.parts]:
        return True
    return False


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_sqlite_consistent(source_db: Path, dest_db: Path) -> None:
    """Create a WAL-consistent snapshot of a SQLite DB using the online backup API."""
    dest_db.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(str(source_db), timeout=15.0)
    dst_conn = sqlite3.connect(str(dest_db), timeout=15.0)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def _copy_tree_filtered(
    source_dir: Path,
    dest_dir: Path,
    base_root: Path,
    manifest_entries: List[Dict[str, object]],
    *,
    allowed_suffixes: Optional[frozenset[str]] = None,
) -> None:
    if not source_dir.exists():
        return

    for item in sorted(source_dir.rglob("*")):
        if not item.is_file():
            continue
        rel_to_root = item.relative_to(base_root)
        if _is_forbidden_secret_path(rel_to_root):
            continue
        # Skip transient SQLite WAL/SHM files (handled via online backup API)
        if item.name.endswith(("-wal", "-shm")):
            continue
        if allowed_suffixes is not None and item.suffix.lower() not in allowed_suffixes:
            continue

        dest_file = dest_dir / rel_to_root
        dest_file.parent.mkdir(parents=True, exist_ok=True)

        if item.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
            _copy_sqlite_consistent(item, dest_file)
        else:
            shutil.copy2(item, dest_file)

        manifest_entries.append(
            {
                "path": rel_to_root.as_posix(),
                "sha256": _sha256_file(dest_file),
                "size_bytes": dest_file.stat().st_size,
            }
        )


def create_backup(
    *,
    source_root: Path = PROJECT_ROOT,
    backup_root: Optional[Path] = None,
    timestamp_label: Optional[str] = None,
) -> Tuple[Path, Dict[str, object]]:
    """
    Create a timestamped backup with SHA-256 checksums for all included files.

    Never includes `.env`, keys, or secrets.
    """
    base_root = Path(source_root).resolve()
    out_root = Path(backup_root).resolve() if backup_root else (base_root / "backups")
    stamp = timestamp_label or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_dir = out_root / f"rag_backup_{stamp}"
    files_dir = backup_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=False)

    manifest_entries: List[Dict[str, object]] = []

    # 1. Persistent ChromaDB data
    _copy_tree_filtered(
        base_root / "data" / "chroma_db",
        files_dir,
        base_root,
        manifest_entries,
    )

    # 2. SQLite observability DB (both local root path and Docker directory path)
    for rel_db in (
        Path("data/observability.db"),
        Path("data/observability/observability.db"),
    ):
        db_file = base_root / rel_db
        if db_file.exists() and db_file.is_file():
            dest_file = files_dir / rel_db
            _copy_sqlite_consistent(db_file, dest_file)
            manifest_entries.append(
                {
                    "path": rel_db.as_posix(),
                    "sha256": _sha256_file(dest_file),
                    "size_bytes": dest_file.stat().st_size,
                }
            )

    # 3. Evaluation reports (JSON and CSV only — exclude logs and feedback PII)
    _copy_tree_filtered(
        base_root / "reports",
        files_dir,
        base_root,
        manifest_entries,
        allowed_suffixes=frozenset({".json", ".csv"}),
    )

    # 4. Non-secret configuration files
    _copy_tree_filtered(
        base_root / "config",
        files_dir,
        base_root,
        manifest_entries,
        allowed_suffixes=frozenset({".json", ".yaml", ".yml"}),
    )

    manifest: Dict[str, object] = {
        "schema_version": "1.0",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "file_count": len(manifest_entries),
        "total_bytes": sum(int(entry["size_bytes"]) for entry in manifest_entries),
        "excludes_secrets": True,
        "files": manifest_entries,
    }

    manifest_path = backup_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return backup_dir, manifest


def verify_backup(backup_dir: Path) -> Tuple[bool, List[str]]:
    """Validate manifest existence, safety rules, file presence, and SHA-256 checksums."""
    bdir = Path(backup_dir).resolve()
    manifest_path = bdir / "manifest.json"
    files_dir = bdir / "files"
    errors: List[str] = []

    if not manifest_path.exists():
        return False, [f"Missing manifest.json in {bdir}"]

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return False, [f"Malformed manifest.json: {exc}"]

    entries = manifest.get("files")
    if not isinstance(entries, list):
        return False, ["manifest.json missing 'files' list."]

    for entry in entries:
        rel_str = str(entry.get("path", ""))
        expected_hash = str(entry.get("sha256", ""))
        rel_path = Path(rel_str)

        if rel_path.is_absolute() or ".." in rel_path.parts:
            errors.append(f"Unsafe path in manifest: {rel_str}")
            continue
        if _is_forbidden_secret_path(rel_path):
            errors.append(f"Forbidden secret file in manifest: {rel_str}")
            continue

        file_path = files_dir / rel_path
        if not file_path.exists():
            errors.append(f"Missing backup file: {rel_str}")
            continue

        actual_hash = _sha256_file(file_path)
        if actual_hash != expected_hash:
            errors.append(f"Checksum mismatch for {rel_str}")

    return len(errors) == 0, errors


def restore_backup(
    backup_dir: Path,
    target_root: Path = PROJECT_ROOT,
    *,
    confirm: bool = False,
) -> Dict[str, object]:
    """
    Validate and restore a backup into `target_root`.

    Requires explicit `confirm=True` before overwriting any live data.
    """
    if not confirm:
        raise PermissionError(
            "Restore refused: explicit confirmation (confirm=True / --confirm-overwrite) "
            "is required before overwriting live data."
        )

    valid, errors = verify_backup(backup_dir)
    if not valid:
        raise ValueError("Backup verification failed: " + "; ".join(errors))

    bdir = Path(backup_dir).resolve()
    troot = Path(target_root).resolve()
    files_dir = bdir / "files"
    manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))

    restored: List[str] = []
    for entry in manifest["files"]:
        rel_path = Path(entry["path"])
        src_file = files_dir / rel_path
        dst_file = (troot / rel_path).resolve()

        # Final guard ensuring destination remains strictly under target_root
        dst_file.relative_to(troot)

        dst_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst_file)
        restored.append(rel_path.as_posix())

    return {
        "backup_dir": str(bdir),
        "target_root": str(troot),
        "restored_count": len(restored),
        "restored_files": restored,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Safe backup & restore utility for RAG data.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_backup = sub.add_parser("backup", help="Create a timestamped verified backup.")
    p_backup.add_argument("--source-root", type=Path, default=PROJECT_ROOT)
    p_backup.add_argument("--backup-root", type=Path, default=None)

    p_verify = sub.add_parser("verify", help="Verify checksums in an existing backup.")
    p_verify.add_argument("--backup-dir", type=Path, required=True)

    p_restore = sub.add_parser("restore", help="Restore a verified backup.")
    p_restore.add_argument("--backup-dir", type=Path, required=True)
    p_restore.add_argument("--target-root", type=Path, default=PROJECT_ROOT)
    p_restore.add_argument(
        "--confirm-overwrite",
        action="store_true",
        help="Explicit confirmation required to overwrite live files.",
    )

    args = parser.parse_args(argv)
    if args.command == "backup":
        bdir, manifest = create_backup(
            source_root=args.source_root,
            backup_root=args.backup_root,
        )
        print(f"Backup created: {bdir} ({manifest['file_count']} files, {manifest['total_bytes']} bytes)")
        return 0

    if args.command == "verify":
        ok, errors = verify_backup(args.backup_dir)
        if ok:
            print(f"Backup verification PASSED: {args.backup_dir}")
            return 0
        print("Backup verification FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    if args.command == "restore":
        try:
            summary = restore_backup(
                args.backup_dir,
                args.target_root,
                confirm=args.confirm_overwrite,
            )
        except (PermissionError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        print(f"Restored {summary['restored_count']} file(s) to {summary['target_root']}")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
