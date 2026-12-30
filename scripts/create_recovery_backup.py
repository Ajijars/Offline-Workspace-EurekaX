"""
Portable AES-256-GCM + Scrypt authenticated-encrypted recovery backup utility for EurekaX.

Usage:
  python scripts/create_recovery_backup.py backup --dest <path-on-removable-drive>
  python scripts/create_recovery_backup.py verify --archive <file.enc> --restore-dir <temp-dir> [--cleanup]

Security properties:
- Prompts interactively for passphrase via getpass (never passed on CLI or logged).
- Encrypts only key/config recovery material (.env) — never databases/models/uploads.
- Outputs JSON envelope with Scrypt parameters, random salt/nonce, AES-256-GCM ciphertext, and `.enc.sha256` sidecar.
- Verifies sidecar SHA-256, rejects non-regular tar members (symlinks/hardlinks/traversal), and verifies restored file hashes without printing contents.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import io
import json
import os
import shutil
import tarfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TARGETS = [".env"]
FORMAT_VERSION = "eurekax-recovery-v1"
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1


def _derive_key(passphrase: str, salt: bytes, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P) -> bytes:
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(passphrase.encode("utf-8"))


def _safe_rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return path.name


def do_backup(dest_dir: Path, targets: list[Path], passphrase: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, str] = {}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for p in targets:
            if not p.is_file():
                raise FileNotFoundError(f"Missing target: {p}")
            rel = _safe_rel(p)
            raw = p.read_bytes()
            hashes[rel] = hashlib.sha256(raw).hexdigest()
            info = tarfile.TarInfo(name=rel)
            info.size = len(raw)
            info.mode = 0o600
            tf.addfile(info, io.BytesIO(raw))

    manifest = {
        "format": FORMAT_VERSION,
        "project": "EurekaX",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "files_sha256": hashes,
    }
    payload = json.dumps({"manifest": manifest, "tar_b64": base64.b64encode(buf.getvalue()).decode("ascii")}).encode("utf-8")

    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(passphrase, salt)
    ct = AESGCM(key).encrypt(nonce, payload, FORMAT_VERSION.encode("ascii"))

    envelope = {
        "format": FORMAT_VERSION,
        "kdf": f"scrypt(n={SCRYPT_N},r={SCRYPT_R},p={SCRYPT_P},dklen=32)",
        "salt_b64": base64.b64encode(salt).decode("ascii"),
        "nonce_b64": base64.b64encode(nonce).decode("ascii"),
        "ciphertext_b64": base64.b64encode(ct).decode("ascii"),
    }
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    out_file = dest_dir / f"eurekax_recovery_{ts}.enc"
    raw_out = json.dumps(envelope, indent=2).encode("utf-8")
    out_file.write_bytes(raw_out)
    file_hash = hashlib.sha256(raw_out).hexdigest()
    out_file.with_suffix(".enc.sha256").write_text(f"{file_hash}  {out_file.name}\n", encoding="utf-8")
    print(f"BACKUP_OK file={out_file} sha256={file_hash} files={list(hashes.keys())}")
    return out_file


def do_verify(archive: Path, restore_dir: Path, passphrase: str, *, cleanup: bool = False) -> dict[str, bool]:
    raw_archive = archive.read_bytes()
    sidecar = archive.with_suffix(".enc.sha256")
    if sidecar.is_file():
        expected_arc = sidecar.read_text(encoding="utf-8").strip().split()[0]
        actual_arc = hashlib.sha256(raw_archive).hexdigest()
        if actual_arc != expected_arc:
            raise ValueError(f"Archive SHA-256 mismatch vs {sidecar.name}")

    envelope = json.loads(raw_archive.decode("utf-8"))
    if envelope.get("format") != FORMAT_VERSION:
        raise ValueError("Unsupported recovery archive format")
    salt = base64.b64decode(envelope["salt_b64"])
    nonce = base64.b64decode(envelope["nonce_b64"])
    ct = base64.b64decode(envelope["ciphertext_b64"])
    pt = AESGCM(_derive_key(passphrase, salt)).decrypt(nonce, ct, FORMAT_VERSION.encode("ascii"))
    obj = json.loads(pt.decode("utf-8"))
    expected = {k.replace("\\", "/"): v for k, v in obj["manifest"]["files_sha256"].items()}

    restore_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, bool] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(base64.b64decode(obj["tar_b64"])), mode="r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    raise ValueError(f"Rejected non-regular archive member: {member.name}")
                if member.name.startswith("/") or ".." in Path(member.name).parts:
                    raise ValueError(f"Unsafe archive member: {member.name}")
                fh = tf.extractfile(member)
                if fh is None:
                    raise ValueError(f"Unreadable archive member: {member.name}")
                data = fh.read()
                target = (restore_dir / member.name).resolve()
                target.relative_to(restore_dir.resolve())
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                results[member.name] = (hashlib.sha256(data).hexdigest() == expected.get(member.name))
        print(f"VERIFY_OK matches={results}")
    finally:
        if cleanup:
            shutil.rmtree(restore_dir, ignore_errors=True)
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_b = sub.add_parser("backup")
    p_b.add_argument("--dest", required=True)
    p_b.add_argument("--file", action="append", default=[])
    p_v = sub.add_parser("verify")
    p_v.add_argument("--archive", required=True)
    p_v.add_argument("--restore-dir", required=True)
    p_v.add_argument("--cleanup", action="store_true", help="Remove restored plaintext directory after hash check.")
    args = ap.parse_args()

    if args.cmd == "backup":
        pw1 = getpass.getpass("New backup passphrase (min 12 chars): ")
        pw2 = getpass.getpass("Confirm backup passphrase: ")
        if pw1 != pw2 or len(pw1) < 12:
            print("Aborted: passphrases must match and be >= 12 chars.")
            return 2
        targets = [Path(f).resolve() for f in args.file] if args.file else [ROOT / t for t in DEFAULT_TARGETS]
        do_backup(Path(args.dest).resolve(), targets, pw1)
        return 0
    pw = getpass.getpass("Backup passphrase: ")
    res = do_verify(Path(args.archive).resolve(), Path(args.restore_dir).resolve(), pw, cleanup=args.cleanup)
    return 0 if all(res.values()) and res else 1


if __name__ == "__main__":
    raise SystemExit(main())
