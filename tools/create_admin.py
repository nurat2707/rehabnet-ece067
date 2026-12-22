"""Create an administrator: answers patients' data requests and complaints, sends breach notices, reads the access log.

  python -P tools/create_admin.py --username admin --name "Meera Nair"

Administrators cannot open health records, prescribe or record sessions. Works like tools/create_doctor.py: prints a
temporary password; at the first sign-in they choose their own and - in production - set up two-factor sign-in.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.create_doctor import main  # noqa: E402

if __name__ == "__main__":
    main("admin")
