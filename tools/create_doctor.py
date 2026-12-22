"""Create a doctor account (the only way doctors get an account - there is no public sign-up).

  python -P tools/create_doctor.py --username dr.rao --name "Dr. Priya Rao"

Prints a temporary password (valid REHABNET_TEMP_PASSWORD_HOURS, default 72 h). At the first sign-in the doctor must
choose their own password and - in production - set up two-factor sign-in before seeing any patient data.
Hand the temporary password over in person or by phone after checking who you are talking to (never by plain e-mail).
Run it with the same environment (REHABNET_DATA_DIR / REHABNET_DB_URL / keys) as the server.
"""
import argparse
import datetime as dt
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app.server import security as sec  # noqa: E402
from app.server.config import TEMP_PASSWORD_HOURS  # noqa: E402
from app.server.db import AuditLog, SessionLocal, User, init_db, now  # noqa: E402


def main(role="doctor"):
    ap = argparse.ArgumentParser()
    ap.add_argument("--username", required=True)
    ap.add_argument("--name", required=True)
    a = ap.parse_args()
    uname = a.username.strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]{3,64}", uname):
        sys.exit("username: 3-64 characters, letters, digits, . _ -")
    init_db()
    s = SessionLocal()
    if s.query(User).filter(User.username == uname).first():
        sys.exit("that username is taken")
    pw = sec.new_temp_password()
    u = User(role=role, username=uname, full_name=a.name.strip()[:120], pw_hash=sec.hash_password(pw), must_change_pw=True,
             temp_pw_expires=now() + dt.timedelta(hours=TEMP_PASSWORD_HOURS))
    s.add(u)
    s.commit()
    s.add(AuditLog(user_id=None, action=f"{role}_created", detail=uname, ip="cli"))
    s.commit()
    print(f"{'Doctor' if role == 'doctor' else 'Administrator'} '{uname}' created. Temporary password (valid {TEMP_PASSWORD_HOURS:.0f} h): {pw}")


if __name__ == "__main__":
    main()
