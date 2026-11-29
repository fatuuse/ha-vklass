"""The sign-in redirect is followed, and a second sign-in right after success is not started."""

from __future__ import annotations

import importlib
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = "vklass_under_test_redirect"
_pkg = types.ModuleType(PKG)
_pkg.__path__ = [str(ROOT / "custom_components" / "vklass")]
sys.modules[PKG] = _pkg

api = importlib.import_module(f"{PKG}.api")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _fakeaio import FakeResp, FakeSession, run_tests


class SignInSession(FakeSession):
    def __init__(self):
        super().__init__()
        self.gets: list[str] = []

    def respond(self, method, url, **kw):
        if method == "GET":
            self.gets.append(url)
            if "signin" in url or url == api.LOGIN_PAGE:
                return FakeResp(
                    status=200,
                    text='<input name="__RequestVerificationToken" type="hidden" value="T" />',
                )
            return FakeResp(status=200, text="")
        return FakeResp(status=302, text="", headers={"Location": "/Home/Welcome"})


class Redirecting(FakeSession):
    def respond(self, method, url, **kw):
        return FakeResp(status=302, text="", headers={})


async def test_sign_in_redirect_is_followed():
    session = SignInSession()
    client = api.VklassClient(session, "test-user", "test-pass")
    await client.login()
    assert any(u.endswith("/Home/Welcome") for u in session.gets)


async def test_no_second_sign_in_right_after_success():
    client = api.VklassClient(SignInSession(), "test-user", "test-pass")
    await client.login()

    client._session = Redirecting()
    try:
        await client.get_children()
    except api.VklassConnectionError:
        return
    raise AssertionError("expected VklassConnectionError, not a second sign-in")


if __name__ == "__main__":
    run_tests(globals())
