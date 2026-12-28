"""BankID and Freja eID login, and the organisation list, against made-up pages."""

from __future__ import annotations

import base64
import importlib
import json
import pathlib
import sys
import types
from datetime import date

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _fakeaio import FakeResp, FakeSession

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = "vklass_under_test"
if PKG not in sys.modules:
    _pkg = types.ModuleType(PKG)
    _pkg.__path__ = [str(ROOT / "custom_components" / "vklass")]
    sys.modules[PKG] = _pkg
eid = importlib.import_module(f"{PKG}.eid")

LOGIN_PAGE = """
<select data-val="true" id="SelectedOrganisationId" name="SelectedOrganisationId">
<option value="">--- Välj organisation ---</option>
<option class="" value="211"> V&#xE4;rmd&#xF6; kommun </option>
<option class="" value="94"> Testkommun </option>
<option class="" value="136"> (APL) Arvika kommun </option>
</select>
"""
ORGANISATION_PAGE = """
<a href="/">Start</a>
<a href="/freja/initiate?org=211">Freja</a>
<a href="/bankid/initiate?org=211">BankID</a>
<a href="/credentials">Vklass</a>
<a href="/saml/initiate?idp=https%3A%2F%2Flogin.example%2Fidp&amp;org=211">Kommunen</a>
"""
INITIATE_PAGE = """
<form method="post" action="/bankid/initiate">
<input name="Key" type="hidden" value="">
<input name="ReturnUrl" type="hidden" value="">
<input name="OrganisationId" type="hidden" value="211">
<input name="SSN" type="text" value="">
<input name="__RequestVerificationToken" type="hidden" value="form-token">
</form>
"""
PENDING_BANKID = """
<a href='bankid:///?autostarttoken=11111111-2222-3333-4444-555555555555&amp;redirect=null'>Öppna</a>
<input id="requestToken" type="hidden" aria-hidden="true" value="ajax-token">
<script>
$.ajax({ url: '/bankid/qr-code', type: 'post', data: { qrContext: 'test-qr-context', } });
$.ajax({ url: '/bankid/status', type: 'post', data: { reference: 'test-reference', returnUrl: 'http://custodian.vklass.se/' } });
</script>
"""
PENDING_FREJA = """
<input id="requestToken" type="hidden" value="ajax-token">
<script>
$.ajax({ url: '/freja/status', type: 'post', data: { reference: 'test-reference', returnUrl: '' } });
</script>
"""


def test_organisations_sorted_and_unescaped():
    found = eid.parse_organisations(LOGIN_PAGE)
    assert [(o.id, o.name) for o in found] == [
        (136, "(APL) Arvika kommun"),
        (94, "Testkommun"),
        (211, "Värmdö kommun"),
    ]
    assert eid.parse_organisations("<html></html>") == []


def test_login_methods_of_an_organisation():
    assert eid.parse_login_methods(ORGANISATION_PAGE) == {
        eid.LoginMethod.PASSWORD,
        eid.LoginMethod.BANKID,
        eid.LoginMethod.FREJA,
        eid.LoginMethod.SAML,
    }
    # An organisation with only its own login
    assert eid.parse_login_methods('<a href="/saml/initiate?org=190">x</a>') == {
        eid.LoginMethod.SAML
    }


def test_pending_bankid_and_freja():
    bankid = eid.parse_pending(PENDING_BANKID)
    assert bankid.reference == "test-reference"
    assert bankid.request_token == "ajax-token"
    assert bankid.qr_context == "test-qr-context"
    # Sent back with every status call, as the login page does
    assert bankid.return_url == "http://custodian.vklass.se/"
    assert bankid.autostart_url == (
        "bankid:///?autostarttoken=11111111-2222-3333-4444-555555555555&redirect=null"
    )
    freja = eid.parse_pending(PENDING_FREJA)
    assert freja.qr_context is None
    assert freja.autostart_url is None
    assert freja.return_url == ""
    with pytest.raises(eid.EidError):
        eid.parse_pending("<html>Fel</html>")


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("19121212-1212", "19121212-1212"),
        ("191212121212", "19121212-1212"),
        ("121212-1212", "20121212-1212"),
        ("121212+1212", "19121212-1212"),
        (" 19121212 1212 ", "19121212-1212"),
        ("19121212-1213", None),  # wrong control digit
        ("19121312-1212", None),  # no 13th month
        ("abc", None),
    ],
)
def test_personal_identity_numbers(given, expected):
    assert eid.normalize_ssn(given, today=date(2026, 12, 28)) == expected


def _session(status_payloads: list[dict]) -> FakeSession:
    statuses = iter(status_payloads)

    def respond(method, url, **kw):
        if method == "GET" and "/initiate" in url:
            return FakeResp(status=200, text=INITIATE_PAGE)
        if method == "POST" and url.endswith("/initiate"):
            # The personal identity number goes to Vklass, with the form's token
            assert kw["data"]["SSN"] == "19121212-1212"
            assert kw["data"]["__RequestVerificationToken"] == "form-token"
            assert kw["data"]["OrganisationId"] == "211"
            return FakeResp(status=200, text=PENDING_BANKID)
        if url.endswith("/qr-code"):
            assert kw["headers"]["RequestVerificationToken"] == "ajax-token"
            png = base64.b64encode(b"\x89PNG-test").decode()
            return FakeResp(status=200, text=json.dumps({"base64QrCode": png}))
        if url.endswith("/status"):
            assert kw["data"]["reference"] == "test-reference"
            payload = next(statuses)
            if payload.get("done"):
                session.cookie_jar.update_cookies(
                    {"se.vklass.authentication": "test-session"}
                )
            return FakeResp(status=200, text=json.dumps(payload))
        raise AssertionError(url)

    session = FakeSession(respond)
    return session


async def test_bankid_login_ends_with_the_session_cookie():
    session = _session(
        [
            {"done": False, "statusMessage": "Starta BankID-appen."},
            {"done": True, "statusMessage": None, "redirectUrl": "/process"},
        ]
    )
    login = eid.EidLogin(session, eid.EidMethod.BANKID, 211)
    pending = await login.start("19121212-1212")
    assert pending.autostart_token is not None
    assert await login.qr_code() == b"\x89PNG-test"
    first = await login.poll()
    assert (first.done, first.message) == (False, "Starta BankID-appen.")
    assert login.session_cookie() is None
    assert (await login.poll()).done
    assert login.session_cookie() == "test-session"


async def test_cancelled_login_raises():
    session = _session(
        [{"done": False, "errorOccured": True, "statusMessage": "Avbruten."}]
    )
    login = eid.EidLogin(session, eid.EidMethod.BANKID, 211)
    await login.start("19121212-1212")
    with pytest.raises(eid.EidError, match="Avbruten"):
        await login.poll()


def test_cookies_the_strict_parser_drops_are_kept():
    """Vklass answers the status calls with HTTP 403 unless every cookie is sent back."""
    session = FakeSession()
    resp = FakeResp(
        headers={
            "Set-Cookie": [
                "bbn_client_id=a:b/c; domain=.vklass.se; path=/; secure",
                "kept=1; path=/",
                "broken-without-value",
                "vk-rmbk=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/",
            ]
        }
    )
    session.cookie_jar.update_cookies({"kept": "old"})
    eid._keep_cookies(session, resp)
    cookies = session.cookie_jar.filter_cookies(None)
    assert cookies["bbn_client_id"].value == "a:b/c"
    # A cookie already in the jar is left as aiohttp parsed it
    assert cookies["kept"].value == "old"
    assert "broken-without-value" not in cookies
    # Deleted by the server: not brought back
    assert "vk-rmbk" not in cookies
