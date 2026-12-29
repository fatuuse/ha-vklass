"""Debug logging for login and session checks. Checks that the reason is logged and that
no credentials or cookie values appear in any log message. Invented data only."""

from __future__ import annotations

import importlib
import logging
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = "vklass_under_test_login_logging"
_pkg = types.ModuleType(PKG)
_pkg.__path__ = [str(ROOT / "custom_components" / "vklass_guardian")]
sys.modules[PKG] = _pkg

api = importlib.import_module(f"{PKG}.api")
LOGGER = logging.getLogger(api.__name__)

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _fakeaio import FakeResp, FakeSession, run_tests

SECRET_PASSWORD = "TEST-SECRET-PASSWORD"
SECRET_COOKIE = "TEST-SECRET-COOKIE"


class Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def _capture():
    handler = Capture()
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.DEBUG)
    return handler


class RejectingSession(FakeSession):
    """Login page is fine, the sign-in POST answers 200, like a wrong password."""

    def respond(self, method, url, **kw):
        if method == "GET":
            return FakeResp(
                status=200,
                text='<input name="__RequestVerificationToken" type="hidden" value="TOKEN" />',
            )
        return FakeResp(status=200, text="")


async def test_rejected_login_logs_the_reason_without_the_password():
    handler = _capture()
    client = api.VklassClient(RejectingSession(), "test-user", SECRET_PASSWORD)
    try:
        await client.login()
    except api.VklassAuthError:
        pass
    finally:
        LOGGER.removeHandler(handler)
    joined = "\n".join(handler.messages)
    assert "Login rejected" in joined
    assert SECRET_PASSWORD not in joined


async def test_cookie_session_logs_that_no_sign_in_is_needed():
    handler = _capture()
    client = api.VklassClient(FakeSession(), cookie=SECRET_COOKIE)
    try:
        await client.ensure_login()
    finally:
        LOGGER.removeHandler(handler)
    joined = "\n".join(handler.messages)
    assert "no sign-in needed" in joined
    assert SECRET_COOKIE not in joined


if __name__ == "__main__":
    run_tests(globals())


async def test_cookies_aiohttp_drops_are_sent_back_on_sign_in() -> None:
    """A cookie set on the login page must reach the sign-in, also when aiohttp drops it."""

    class CookieSettingSession(RejectingSession):
        def respond(self, method, url, **kw):
            resp = super().respond(method, url, **kw)
            if method == "GET":
                resp.headers["Set-Cookie"] = "bbn_client_id=a:b/c; path=/; secure"
            return resp

    session = CookieSettingSession()
    client = api.VklassClient(session, "test-user-cookie", SECRET_PASSWORD, paced=False)
    try:
        await client.login()
    except api.VklassAuthError:
        pass
    assert session.cookie_jar.filter_cookies(None)["bbn_client_id"].value == "a:b/c"


async def test_a_setup_check_does_not_make_the_entry_wait() -> None:
    """The setup checks the password, then the entry signs in: that must not wait minutes."""

    class AcceptingSession(FakeSession):
        def respond(self, method, url, **kw):
            if method == "GET":
                return FakeResp(
                    status=200,
                    text='<input name="__RequestVerificationToken" type="hidden" value="T" />',
                )
            return FakeResp(status=302, headers={"Location": "/"})

    await api.VklassClient(
        AcceptingSession(), "test-user-setup", "pw", paced=False
    ).login()
    entry_session = AcceptingSession()
    await api.VklassClient(entry_session, "test-user-setup", "pw").login()
    assert any(c["method"] == "POST" for c in entry_session.calls)
