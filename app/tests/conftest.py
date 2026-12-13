"""Shared test setup: every test starts without a sign-in cookie and with empty rate-limit counters."""
import pytest


@pytest.fixture(autouse=True)
def _fresh_client_state():
    from app.server.ratelimit import limiter
    from app.tests.test_api import client
    client.cookies.clear()
    limiter.reset()
    yield
    client.cookies.clear()
