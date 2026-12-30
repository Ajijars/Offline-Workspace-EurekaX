"""
Secure interactive local MySQL datasource updater for EurekaX.
- Prompts interactively via `getpass` (no passwords on CLI, logs, or reports).
- Validates read-only connection (`SELECT 1` + table discovery + timeout).
- Stores `mysql+aiomysql://...` to match SQLAlchemy `create_async_engine()` in `app/services/sql_service.py`.
- Creates a SHA-256 verified backup of `data/eurekax.db` before updating.
- Stores `connection_config` encrypted via `encrypt_connection_config()` and round-trip verifies decryption.
"""
from __future__ import annotations

import getpass
import hashlib
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote_plus

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(str(ROOT))


def _redact(text: str, raw_pw: str) -> str:
    out = text
    for secret in {raw_pw, quote_plus(raw_pw)} if raw_pw else set():
        if secret and len(secret) >= 3:
            out = out.replace(secret, "<REDACTED>")
    return out


def main() -> int:
    import pymysql
    from app.services.catalog_service import decrypt_connection_config, encrypt_connection_config

    host = input("MySQL host [127.0.0.1]: ").strip() or "127.0.0.1"
    raw_port = input("MySQL port [3306]: ").strip() or "3306"
    try:
        port = int(raw_port)
        if not (1 <= port <= 65535):
            raise ValueError("out of range")
    except ValueError:
        print("Aborted: port must be an integer between 1 and 65535.")
        return 2

    user = input("MySQL read-only username: ").strip()
    if not user:
        print("Aborted: username is required.")
        return 2
    database = input("MySQL database name: ").strip()
    if not database:
        print("Aborted: database name is required.")
        return 2
    password = getpass.getpass("MySQL password (hidden): ")
    if not password:
        print("Aborted: empty password refused.")
        return 2

    try:
        conn = pymysql.connect(
            host=host, port=port, user=user, password=password, database=database,
            connect_timeout=5, read_timeout=10,
        )
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                assert cur.fetchone()[0] == 1
                cur.execute("SHOW TABLES")
                tables = [r[0] for r in cur.fetchall()]
                print(f"Connection OK. SELECT 1 passed. Accessible tables: {len(tables)}")
                if tables:
                    print("Sample tables:", ", ".join(tables[:10]))
                try:
                    cur.execute("SHOW GRANTS FOR CURRENT_USER()")
                    grants = " ".join(str(r[0]) for r in cur.fetchall()).upper()
                    if any(w in grants for w in ("ALL PRIVILEGES", "INSERT", "UPDATE", "DELETE", "DROP", "ALTER")):
                        print("WARNING: Account appears to have write/admin grants; prefer a SELECT-only read-only account.")
                except Exception:
                    pass
        finally:
            conn.close()
    except Exception as exc:
        print(f"Connection failed ({type(exc).__name__}): {_redact(str(exc), password)}")
        return 1

    # Must use async driver (`aiomysql`) because `sql_service.py` calls `create_async_engine()`.
    conn_str = f"mysql+aiomysql://{quote_plus(user)}:{quote_plus(password)}@{host}:{port}/{quote_plus(database)}"
    encrypted = encrypt_connection_config({"connection_string": conn_str})
    if not encrypted or not encrypted.startswith("enc::v1::"):
        print("Aborted: encryption failed or returned plaintext.")
        return 1
    roundtrip = decrypt_connection_config(encrypted)
    if roundtrip.get("connection_string") != conn_str:
        print("Aborted: round-trip decrypt check failed.")
        return 1

    db_path = ROOT / "data" / "eurekax.db"
    bak_dir = ROOT / "backups"
    bak_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    bak_path = bak_dir / f"eurekax.pre_mysql_update.{ts}.db"
    shutil.copy2(db_path, bak_path)
    sha = hashlib.sha256(bak_path.read_bytes()).hexdigest()
    print(f"Backup created: {bak_path.name} (sha256={sha})")

    con = sqlite3.connect(str(db_path))
    try:
        ic = con.execute("PRAGMA integrity_check").fetchone()[0]
        if ic != "ok":
            print(f"Aborted: database integrity check returned {ic!r}")
            return 1
        cur = con.execute(
            "UPDATE data_sources SET connection_config = ?, updated_at = ? WHERE name = ?",
            (encrypted, datetime.now(timezone.utc).isoformat(), "My Local MySQL Database"),
        )
        con.commit()
        print(f"Updated rows: {cur.rowcount} (encrypted=enc::v1::, driver=mysql+aiomysql)")
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
