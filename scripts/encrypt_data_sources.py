"""
Dry-run-by-default migration helper to encrypt legacy plaintext `data_sources.connection_config`
rows using Fernet / MultiFernet (`enc::v1::`) via `DATA_SOURCE_ENCRYPTION_KEY`.

Safety guarantees:
- Dry-run by default (read-only).
- `--apply` requires BOTH `DATA_SOURCE_ENCRYPTION_KEY` AND `--backup-out <path>` so a
  SHA-256-verified backup copy is always created before modifying the database.
- After commit, verifies every encrypted row decrypts back to valid JSON using MultiFernet.
- Supports `DATA_SOURCE_ENCRYPTION_KEY_PREVIOUS` (comma-separated) for rotation verification.
- NEVER prints credential values!

Usage:
    # Preview counts (read-only)
    .\\venv\\Scripts\\python.exe scripts/encrypt_data_sources.py --db data/eurekax.db

    # Apply with mandatory verified backup
    .\\venv\\Scripts\\python.exe scripts/encrypt_data_sources.py --db data/eurekax.db --backup-out backups/eurekax.pre_encrypt.db --apply
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

ENC_PREFIX = "enc::v1::"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _create_verified_backup(src: Path, backup_out: Path) -> str:
    if backup_out.resolve() == src.resolve():
        raise ValueError("--backup-out must point to a different path than --db.")
    backup_out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, backup_out)
    src_hash = _sha256_file(src)
    bak_hash = _sha256_file(backup_out)
    if src_hash != bak_hash:
        raise RuntimeError("Backup verification failed (SHA-256 mismatch); aborting migration.")
    return bak_hash


def migrate_data_sources(
    db_path: str,
    *,
    apply: bool = False,
    key: str = "",
    previous_keys: str = "",
    backup_out: str = "",
) -> dict[str, int | str]:
    """Inspect or encrypt plaintext JSON `data_sources.connection_config` rows without logging secrets."""
    resolved = Path(db_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Database file not found: {resolved}")

    effective_key = (key or os.environ.get("DATA_SOURCE_ENCRYPTION_KEY", "")).strip()
    prev_raw = (previous_keys or os.environ.get("DATA_SOURCE_ENCRYPTION_KEY_PREVIOUS", "")).strip()
    prev_list = [k.strip() for k in prev_raw.split(",") if k.strip()]

    if apply and not effective_key:
        raise ValueError("DATA_SOURCE_ENCRYPTION_KEY is required when --apply is set.")
    if apply and not backup_out.strip():
        raise ValueError("--backup-out is required when --apply is set (refusing in-place migration without backup).")

    fernet = None
    if apply:
        from cryptography.fernet import Fernet, MultiFernet
        fernets = [Fernet(effective_key.encode("utf-8"))]
        fernets.extend(Fernet(k.encode("utf-8")) for k in prev_list)
        fernet = MultiFernet(fernets)

    backup_sha256 = ""
    if apply:
        backup_sha256 = _create_verified_backup(resolved, Path(backup_out).resolve())

    conn = sqlite3.connect(str(resolved))
    try:
        rows = conn.execute("SELECT id, connection_config FROM data_sources").fetchall()
        stats: dict[str, int | str] = {
            "total": len(rows),
            "already_encrypted": 0,
            "empty": 0,
            "plaintext": 0,
            "migrated": 0,
            "verified_decrypted": 0,
            "backup_sha256": backup_sha256,
        }
        updates: list[tuple[str, str]] = []
        for row_id, raw_cfg in rows:
            if not raw_cfg:
                stats["empty"] = int(stats["empty"]) + 1
                continue
            if str(raw_cfg).startswith(ENC_PREFIX):
                stats["already_encrypted"] = int(stats["already_encrypted"]) + 1
                continue
            # Validate JSON before encrypting so corrupt strings aren't silently wrapped
            json.loads(str(raw_cfg))
            stats["plaintext"] = int(stats["plaintext"]) + 1
            if apply and fernet is not None:
                token = fernet.encrypt(str(raw_cfg).encode("utf-8")).decode("utf-8")
                updates.append((f"{ENC_PREFIX}{token}", row_id))

        if apply and updates:
            conn.executemany("UPDATE data_sources SET connection_config = ? WHERE id = ?", updates)
            conn.commit()
            stats["migrated"] = len(updates)

        if apply and fernet is not None:
            post_rows = conn.execute("SELECT id, connection_config FROM data_sources").fetchall()
            verified = 0
            for _row_id, post_cfg in post_rows:
                if not post_cfg:
                    continue
                if not str(post_cfg).startswith(ENC_PREFIX):
                    raise RuntimeError("Post-migration check failed: unencrypted row remains.")
                dec = fernet.decrypt(str(post_cfg)[len(ENC_PREFIX):].encode("utf-8")).decode("utf-8")
                json.loads(dec)
                verified += 1
            stats["verified_decrypted"] = verified
        return stats
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Encrypt legacy plaintext data_sources.connection_config rows.")
    parser.add_argument("--db", default="data/eurekax.db", help="Path to SQLite database (default: data/eurekax.db).")
    parser.add_argument("--backup-out", default="", help="Verified backup output path (REQUIRED with --apply).")
    parser.add_argument("--apply", action="store_true", help="Write encrypted values in place (default is dry-run).")
    args = parser.parse_args(argv)

    try:
        stats = migrate_data_sources(args.db, apply=args.apply, backup_out=args.backup_out)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    mode = "APPLY" if args.apply else "DRY-RUN"
    extra = f" verified_decrypted={stats['verified_decrypted']} backup_sha256={stats['backup_sha256']}" if args.apply else ""
    print(
        f"[{mode}] total={stats['total']} already_encrypted={stats['already_encrypted']} "
        f"empty={stats['empty']} plaintext={stats['plaintext']} migrated={stats['migrated']}{extra}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
