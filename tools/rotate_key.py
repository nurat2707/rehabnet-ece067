"""Re-encrypt all stored health data with a new data key (docs/OPERATIONS.md "Key rotation").

  1. python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"   -> NEW key
  2. set REHABNET_DATA_KEY="NEW,OLD"  (new first; the server can read both) and restart the server
  3. python -P tools/rotate_key.py      (re-encrypts every record with NEW)
  4. set REHABNET_DATA_KEY="NEW", restart; escrow NEW and destroy OLD only after a fresh backup
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app.server import security as sec  # noqa: E402
from app.server.db import Baseline, CustomRecording, SessionLocal, init_db  # noqa: E402
from app.server.db import Session as ExSession  # noqa: E402


def main():
    init_db()
    s = SessionLocal()
    n = 0
    for model in (ExSession, Baseline, CustomRecording):
        for row in s.query(model).filter(model.data_enc.isnot(None)).yield_per(200):
            row.data_enc = sec.rotate_blob(row.data_enc)
            n += 1
        s.commit()
    print(f"re-encrypted {n} records with the first key in REHABNET_DATA_KEY")


if __name__ == "__main__":
    main()
