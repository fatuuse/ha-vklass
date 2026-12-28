"""Login with an e-ID (BankID or Freja eID) and the list of Vklass organisations.

Both e-IDs work the same way on auth.vklass.se:

1. GET /<method>/initiate?org=<id> gives a form (Key, ReturnUrl, OrganisationId, SSN,
   RememberSsn and an anti-forgery token).
2. POST that form with the personal identity number. The answer is a page with a reference for
   the status calls, a request token for their header, and for BankID a QR context and an
   autostart token (to open the BankID app on the same device).
3. POST /<method>/status (reference, returnUrl) every few seconds until "done". Freja eID sends a
   push notice to the app; BankID needs the QR code (POST /bankid/qr-code, a new one every
   second) or the autostart link.
4. When done, auth.vklass.se has set the session cookie se.vklass.authentication: the same cookie
   as after a password login. The integration then works as with a pasted cookie.

The personal identity number is only sent to Vklass and never stored or logged.
Kept free of Home Assistant imports.
"""

from __future__ import annotations

import base64
import html
import logging
import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Any, Final

import aiohttp
import yarl

from . import clock
from .const import COOKIE_NAME

_LOGGER = logging.getLogger(__name__)

AUTH_BASE: Final = "https://auth.vklass.se"
HEADERS: Final = {
    "User-Agent": (
        # The browser the working login was recorded with
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:146.0) Gecko/20100101 Firefox/146.0"
    ),
    "Accept-Language": "sv-SE,sv;q=0.9,en;q=0.5",
}
TIMEOUT: Final = aiohttp.ClientTimeout(total=20)

_SELECT_RE: Final = re.compile(
    r'<select[^>]*name="SelectedOrganisationId"[^>]*>(.*?)</select>', re.DOTALL
)
_OPTION_RE: Final = re.compile(
    r'<option[^>]*value="(\d+)"[^>]*>\s*(.*?)\s*</option>', re.DOTALL
)
_HREF_RE: Final = re.compile(r'href="([^"]+)"')
_INPUT_RE: Final = re.compile(r"<input\b[^>]*>", re.DOTALL)
_ATTR_RE: Final = re.compile(r'(\w[\w-]*)="([^"]*)"')
_REFERENCE_RE: Final = re.compile(r"reference:\s*'([^']+)'")
_QR_CONTEXT_RE: Final = re.compile(r"qrContext:\s*'([^']+)'")
_RETURN_URL_RE: Final = re.compile(r"returnUrl:\s*'([^']*)'")
_AUTOSTART_RE: Final = re.compile(r"autostarttoken=([0-9a-fA-F-]{36})")
_SSN_RE: Final = re.compile(r"^(\d{2})?(\d{6})[-+]?(\d{4})$")


class EidMethod(StrEnum):
    """The e-IDs Vklass offers."""

    BANKID = "bankid"
    FREJA = "freja"


class LoginMethod(StrEnum):
    """Login methods an organisation's login page offers."""

    PASSWORD = "password"
    BANKID = "bankid"
    FREJA = "freja"
    # The municipality's own login: not supported, the cookie is the way there
    SAML = "saml"


class EidError(Exception):
    """The e-ID login failed or was cancelled. The message is Vklass' own text, if any."""


class EidHttpError(EidError):
    """A call answered with an HTTP error. The login page tries again a few times."""


@dataclass(frozen=True, slots=True)
class Organisation:
    """An organisation (municipality or school organiser) on auth.vklass.se."""

    id: int
    name: str


@dataclass(frozen=True, slots=True)
class EidPending:
    """A started e-ID login, waiting for the user."""

    reference: str
    request_token: str
    qr_context: str | None
    autostart_token: str | None
    return_url: str = ""

    @property
    def autostart_url(self) -> str | None:
        """Opens the BankID app on the same device; None for Freja eID."""
        if self.autostart_token is None:
            return None
        return f"bankid:///?autostarttoken={self.autostart_token}&redirect=null"


@dataclass(frozen=True, slots=True)
class EidStatus:
    """One status answer. message is Vklass' Swedish text for the user, if any."""

    done: bool
    message: str | None


def _text(value: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value)).split())


def parse_organisations(page: str) -> list[Organisation]:
    """The organisations in the login page's selector, sorted by name."""
    select = _SELECT_RE.search(page)
    if select is None:
        return []
    found = {
        int(value): _text(name)
        for value, name in _OPTION_RE.findall(select.group(1))
        if _text(name)
    }
    return sorted(
        (Organisation(id_, name) for id_, name in found.items()),
        key=lambda o: o.name.casefold(),
    )


def parse_login_methods(page: str) -> set[LoginMethod]:
    """The login methods an organisation's login page links to."""
    methods: set[LoginMethod] = set()
    for href in (html.unescape(h) for h in _HREF_RE.findall(page)):
        path = href.split("?", 1)[0]
        if path in ("/credentials", "/credentials/"):
            methods.add(LoginMethod.PASSWORD)
        elif path.startswith("/bankid/initiate"):
            methods.add(LoginMethod.BANKID)
        elif path.startswith("/freja/initiate"):
            methods.add(LoginMethod.FREJA)
        elif path.startswith("/saml/"):
            methods.add(LoginMethod.SAML)
    return methods


def _inputs(page: str) -> dict[str, str]:
    """Hidden and text inputs by name (or by id when there is no name)."""
    found: dict[str, str] = {}
    for tag in _INPUT_RE.findall(page):
        attrs = dict(_ATTR_RE.findall(tag))
        key = attrs.get("name") or attrs.get("id")
        if key:
            found[key] = html.unescape(attrs.get("value", ""))
    return found


def parse_initiate_form(page: str) -> dict[str, str]:
    """The fields of the e-ID start form, with the anti-forgery token."""
    inputs = _inputs(page)
    if "__RequestVerificationToken" not in inputs:
        raise EidError("The login form has no token")
    return {
        key: inputs.get(key, "")
        for key in (
            "Key",
            "ReturnUrl",
            "OrganisationId",
            "__RequestVerificationToken",
        )
    }


def parse_pending(page: str) -> EidPending:
    """What the page after the start form holds for the status and QR calls."""
    reference = _REFERENCE_RE.search(page)
    token = _inputs(page).get("requestToken")
    if reference is None or not token:
        raise EidError("The e-ID login did not start")
    qr_context = _QR_CONTEXT_RE.search(page)
    autostart = _AUTOSTART_RE.search(page)
    return_url = _RETURN_URL_RE.search(page)
    return EidPending(
        reference=reference.group(1),
        request_token=token,
        qr_context=qr_context.group(1) if qr_context else None,
        autostart_token=autostart.group(1) if autostart else None,
        return_url=html.unescape(return_url.group(1)) if return_url else "",
    )


def _luhn_ok(digits: str) -> bool:
    total = 0
    for index, char in enumerate(digits):
        value = int(char) * (2 if index % 2 == 0 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def normalize_ssn(value: str, today: date | None = None) -> str | None:
    """A Swedish personal identity number as Vklass wants it, "YYYYMMDD-NNNN", or None.

    Takes 12 or 10 digits, with or without "-" (or "+" for 100 years or older). Checks the date
    and the control digit.
    """
    cleaned = value.strip().replace(" ", "")
    match = _SSN_RE.match(cleaned)
    if match is None:
        return None
    century, birth, last = match.groups()
    if century is None:
        today = today or clock.today()
        year = int(birth[:2])
        century_year = today.year - (100 if "+" in cleaned else 0)
        full = century_year - (century_year - year) % 100
        century = str(full // 100)
    try:
        date(int(century + birth[:2]), int(birth[2:4]), int(birth[4:6]))
    except ValueError:
        # A coordination number adds 60 to the day
        try:
            date(int(century + birth[:2]), int(birth[2:4]), int(birth[4:6]) - 60)
        except ValueError:
            return None
    if not _luhn_ok(birth + last):
        return None
    return f"{century}{birth}-{last}"


def _keep_cookies(session: aiohttp.ClientSession, resp: aiohttp.ClientResponse) -> None:
    """Keep every cookie the response sets, also those aiohttp's strict parser drops.

    Vklass answers the e-ID status calls with HTTP 403 without them; the standard library's
    cookie jar keeps them and the login works.
    """
    kept = set(session.cookie_jar.filter_cookies(resp.url))
    for header in resp.headers.getall("Set-Cookie", []):
        pair = header.split(";", 1)[0]
        name, sep, value = pair.partition("=")
        name = name.strip()
        attributes = header.lower()
        # A cookie the server deletes (expired, max-age=0, no value) must not come back
        deleted = (
            not value.strip()
            or "max-age=0" in attributes
            or "expires=thu, 01 jan 1970" in attributes
        )
        if sep and name and name not in kept and not deleted:
            session.cookie_jar.update_cookies({name: value.strip()}, resp.url)


def new_session() -> aiohttp.ClientSession:
    """A session for one e-ID login. Cookie values are sent as received, never quoted.

    aiohttp quotes values with characters like "/" or ":"; Vklass then answers HTTP 403.
    """
    return aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(quote_cookie=False))


async def _get_text(session: aiohttp.ClientSession, url: str) -> str:
    async with session.get(url, headers=HEADERS, timeout=TIMEOUT) as resp:
        _keep_cookies(session, resp)
        if resp.status != 200:
            raise EidError(f"{yarl.URL(url).path} returned HTTP {resp.status}")
        return await resp.text()


async def fetch_organisations(session: aiohttp.ClientSession) -> list[Organisation]:
    """The organisations offered on the Vklass login page."""
    organisations = parse_organisations(await _get_text(session, f"{AUTH_BASE}/"))
    _LOGGER.debug("Login page: %d organisations", len(organisations))
    return organisations


async def fetch_login_methods(
    session: aiohttp.ClientSession, organisation_id: int
) -> set[LoginMethod]:
    """The login methods of one organisation."""
    page = await _get_text(session, f"{AUTH_BASE}/organisation/{organisation_id}")
    methods = parse_login_methods(page)
    _LOGGER.debug("Organisation login methods: %s", sorted(methods))
    return methods


class EidLogin:
    """One e-ID login. Keep the same session from start() to the cookie."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        method: EidMethod,
        organisation_id: int | None = None,
    ) -> None:
        self._session = session
        self.method = method
        self._organisation_id = organisation_id
        self.pending: EidPending | None = None

    def _url(self, action: str) -> str:
        return f"{AUTH_BASE}/{self.method}/{action}"

    async def start(self, ssn: str) -> EidPending:
        """Send the personal identity number. The user then confirms in the app."""
        url = self._url("initiate")
        if self._organisation_id is not None:
            url = f"{url}?org={self._organisation_id}"
        form = parse_initiate_form(await _get_text(self._session, url))
        form["SSN"] = ssn
        form["RememberSsn"] = "false"
        async with self._session.post(
            self._url("initiate"),
            data=form,
            headers={**HEADERS, "Origin": AUTH_BASE, "Referer": f"{AUTH_BASE}/"},
            timeout=TIMEOUT,
        ) as resp:
            _keep_cookies(self._session, resp)
            if resp.status != 200:
                raise EidError(f"The e-ID start returned HTTP {resp.status}")
            self.pending = parse_pending(await resp.text())
        # Cookie names only, never values: shows whether the anti-forgery cookie was kept
        _LOGGER.debug(
            "%s login started (cookies: %s)",
            self.method,
            sorted({cookie.key for cookie in self._session.cookie_jar}),
        )
        return self.pending

    def _ajax_headers(self) -> dict[str, str]:
        if self.pending is None:
            raise EidError("The e-ID login has not started")
        return {
            **HEADERS,
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
            "RequestVerificationToken": self.pending.request_token,
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Origin": AUTH_BASE,
            "Referer": f"{AUTH_BASE}/",
            # As the browser's own calls from the login page
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
        }

    async def _post_json(self, action: str, data: dict[str, str]) -> dict[str, Any]:
        async with self._session.post(
            self._url(action),
            data=data,
            headers=self._ajax_headers(),
            timeout=TIMEOUT,
        ) as resp:
            _keep_cookies(self._session, resp)
            if resp.status != 200:
                raise EidHttpError(f"{action} returned HTTP {resp.status}")
            payload = await resp.json(content_type=None)
        if not isinstance(payload, dict):
            raise EidError(f"{action} did not answer with an object")
        return payload

    async def qr_code(self) -> bytes | None:
        """The current BankID QR code as a PNG; None for Freja eID. It changes every second."""
        if self.pending is None or self.pending.qr_context is None:
            return None
        payload = await self._post_json(
            "qr-code", {"qrContext": self.pending.qr_context}
        )
        if payload.get("errorOccured"):
            raise EidError(str(payload.get("errorMessage") or "QR code failed"))
        encoded = payload.get("base64QrCode")
        if not isinstance(encoded, str) or not encoded:
            return None
        if "," in encoded and encoded.startswith("data:"):
            encoded = encoded.split(",", 1)[1]
        return base64.b64decode(encoded)

    async def poll(self) -> EidStatus:
        """Ask whether the user has confirmed. Raises EidError when it failed or was cancelled."""
        if self.pending is None:
            raise EidError("The e-ID login has not started")
        payload = await self._post_json(
            "status",
            {"reference": self.pending.reference, "returnUrl": self.pending.return_url},
        )
        message = payload.get("statusMessage")
        text = message if isinstance(message, str) and message else None
        if payload.get("errorOccured"):
            raise EidError(text or "The e-ID login failed")
        return EidStatus(done=bool(payload.get("done")), message=text)

    def session_cookie(self) -> str | None:
        """The Vklass session cookie set when the login is done."""
        morsel = self._session.cookie_jar.filter_cookies(yarl.URL(f"{AUTH_BASE}/")).get(
            COOKIE_NAME
        )
        return morsel.value if morsel is not None else None
