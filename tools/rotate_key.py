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
from sqlalchemy import text  # noqa: E402
from app.server.db import Baseline, CustomRecording, SessionLocal, encrypted_columns, engine, init_db  # noqa: E402
from app.server.db import Session as ExSession  # noqa: E402


def main():
    init_db()
    s = SessionLocal()
    n = 0
    for model in (ExSession, Baseline, CustomRecording):
        # deleted sessions too: they are kept (hidden) until their retention period ends
        for row in s.query(model).filter(model.data_enc.isnot(None)).execution_options(include_deleted=True).yield_per(200):
            row.data_enc = sec.rotate_blob(row.data_enc)
            n += 1
        s.commit()
    s.close()
    with engine.begin() as con:                 # names, conditions, scores, notes, secrets, requests
        for table, col in encrypted_columns():
            rows = con.execute(text(f"SELECT id, {col} FROM {table} WHERE {col} IS NOT NULL")).all()
            if rows:
                con.execute(text(f"UPDATE {table} SET {col} = :v WHERE id = :i"),
                            [dict(v=sec.rotate_blob(v.encode()).decode(), i=i) for i, v in rows])
                n += len(rows)
    print(f"re-encrypted {n} values with the first key in REHABNET_DATA_KEY")


if __name__ == "__main__":
    main()
