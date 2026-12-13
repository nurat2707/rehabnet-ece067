"""Encrypted backup of everything needed to restore RehabNet (docs/OPERATIONS.md).

  python -P tools/backup.py --new-key                 # once: print a new backup key -> store it in your password
                                                       # manager / secrets manager as REHABNET_BACKUP_KEY
  python -P tools/backup.py [--dest DIR] [--keep 14]  # make a backup (run daily, e.g. Task Scheduler / cron)

What is saved: a consistent snapshot of the SQLite database (safe while the server runs) and the models of the
doctor-created exercises, packed and encrypted with REHABNET_BACKUP_KEY (a key separate from the data key, so a
stolen backup is useless on its own). The backup is opened again and checked before it counts. Old backups beyond
--keep are deleted. Copy the backup folder off this machine (cloud storage, another disk).
The DATA KEY (REHABNET_DATA_KEY) is NOT in the backup: without it the health data in a backup cannot be read, so keep
it escrowed separately (see docs/OPERATIONS.md "Keys").
For PostgreSQL use the provider's automatic backups / pg_dump instead.
"""
import argparse
import datetime as dt
import io
import os
import sqlite3
import sys
import tarfile
import tempfile

from cryptography.fernet import Fernet

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app.server.config import CUSTOM_DIR, DATA_DIR, DB_URL  # noqa: E402

PREFIX, SUFFIX = "rehabnet-", ".rnbak"


def backup_key() -> Fernet:
    k = os.environ.get("REHABNET_BACKUP_KEY")
    if not k:
        sys.exit("Set REHABNET_BACKUP_KEY (create one with: python -P tools/backup.py --new-key)")
    return Fernet(k.encode())


def sqlite_path() -> str:
    if not DB_URL.startswith("sqlite:///"):
        sys.exit("Not a SQLite database - use your database provider's backups (pg_dump).")
    return DB_URL[len("sqlite:///"):]


def make_archive() -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        snap = os.path.join(tmp, "rehabnet.db")
        src, dst = sqlite3.connect(sqlite_path()), sqlite3.connect(snap)
        with dst:
            src.backup(dst)                       # consistent copy even while the server writes
        src.close(); dst.close()
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            tar.add(snap, arcname="rehabnet.db")
            if os.path.isdir(CUSTOM_DIR):
                tar.add(CUSTOM_DIR, arcname="custom")
        return buf.getvalue()


def verify(blob: bytes, f: Fernet):
    data = f.decrypt(blob)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar, tempfile.TemporaryDirectory() as tmp:
        tar.extract("rehabnet.db", tmp, filter="data")
        con = sqlite3.connect(os.path.join(tmp, "rehabnet.db"))
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        users = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        con.close()
    if ok != "ok":
        raise RuntimeError("backup failed the integrity check")
    return users


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default=os.environ.get("REHABNET_BACKUP_DIR", os.path.join(DATA_DIR, "backups")))
    ap.add_argument("--keep", type=int, default=14)
    ap.add_argument("--new-key", action="store_true")
    a = ap.parse_args()
    if a.new_key:
        print(Fernet.generate_key().decode())
        return
    f = backup_key()
    os.makedirs(a.dest, exist_ok=True)
    blob = f.encrypt(make_archive())
    users = verify(blob, f)
    name = os.path.join(a.dest, f"{PREFIX}{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}{SUFFIX}")
    with open(name + ".part", "wb") as fh:
        fh.write(blob)
    os.replace(name + ".part", name)
    olds = sorted(x for x in os.listdir(a.dest) if x.startswith(PREFIX) and x.endswith(SUFFIX))
    for x in olds[:-a.keep] if a.keep > 0 else []:
        os.remove(os.path.join(a.dest, x))
    print(f"backup written and verified: {name} ({len(blob) / 1e6:.1f} MB, {users} accounts)")


if __name__ == "__main__":
    main()
