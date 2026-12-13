"""Restore a backup made by tools/backup.py (docs/OPERATIONS.md).

  python -P tools/restore.py path/to/rehabnet-YYYYMMDD-HHMMSS.rnbak

Stop the server first. Needs REHABNET_BACKUP_KEY; the restored data is readable only with the same REHABNET_DATA_KEY
as when it was backed up. The current database (and custom-exercise models) are kept next to it as *.before-restore.
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.backup import backup_key, sqlite_path, verify  # noqa: E402
from app.server.config import CUSTOM_DIR  # noqa: E402


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    blob = open(sys.argv[1], "rb").read()
    f = backup_key()
    users = verify(blob, f)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    db = sqlite_path()
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(fileobj=io.BytesIO(f.decrypt(blob)), mode="r:gz") as tar:
            tar.extractall(tmp, filter="data")
        if os.path.exists(db):
            shutil.move(db, f"{db}.before-restore-{stamp}")
        os.makedirs(os.path.dirname(db) or ".", exist_ok=True)
        shutil.copy2(os.path.join(tmp, "rehabnet.db"), db)
        if os.path.isdir(os.path.join(tmp, "custom")):
            if os.path.isdir(CUSTOM_DIR):
                shutil.move(CUSTOM_DIR, f"{CUSTOM_DIR}.before-restore-{stamp}")
            shutil.copytree(os.path.join(tmp, "custom"), CUSTOM_DIR)
    print(f"restored {users} accounts into {db}; the previous files were kept with suffix .before-restore-{stamp}")


if __name__ == "__main__":
    main()
