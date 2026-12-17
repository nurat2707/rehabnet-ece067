"""Loaded by pytest before any test module: every test uses a throw-away data folder and database, whatever order
the test files are run or imported in - never app/data (the real database)."""
import os
import tempfile

TMP = os.environ.get("REHABNET_TEST_TMP") or tempfile.mkdtemp(prefix="rehabnet_test_")
os.environ["REHABNET_TEST_TMP"] = TMP
os.environ["REHABNET_ENV"] = "development"          # two-factor optional for doctors in these tests
os.environ["REHABNET_DATA_DIR"] = TMP
os.environ["REHABNET_DB_URL"] = "sqlite:///" + os.path.join(TMP, "t.db").replace("\\", "/")

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Every test starts with empty sign-in rate limits: the whole suite signs in from one address ("testclient"),
    so without this, adding tests would trip the limit for the tests that run after them."""
    from app.server.ratelimit import limiter
    limiter.reset()
    yield
