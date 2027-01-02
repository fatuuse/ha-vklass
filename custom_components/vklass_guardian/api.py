"""Client for the (unofficial) Vklass web endpoints."""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from http.cookies import SimpleCookie
from typing import Any, Final, TypeVar, TypeVarTuple
from urllib.parse import urljoin, urlparse

import aiohttp
import yarl

from . import clock, pages
from .const import (
    ABSENCE_URL,
    ACCOUNT_SETTINGS_URL,
    BASE_URL,
    CALENDAR_DAYS,
    CALENDAR_URL,
    CARE_URL,
    CATEGORY_BY_CLASS,
    CATEGORY_BY_EVENT_TYPE,
    CONF_AUTH_METHOD,
    COOKIE_AUTH_METHODS,
    COOKIE_DOMAIN,
    COOKIE_NAME,
    DATA_COOKIE,
    DATA_PASSWORD,
    DATA_SESSION,
    DATA_USERNAME,
    HOME_URL,
    LEAVE_URL,
    LOGIN_BACKOFF_MAX,
    LOGIN_BACKOFF_START,
    LOGIN_BLOCK_WINDOW,
    LOGIN_MIN_GAP,
    LOGIN_PAGE,
    LOGIN_SIGNIN,
    NEWS_DAYS,
    NEWS_URL,
    REQUEST_TIMEOUT,
    SCOREBOARD_URL,
    USER_AGENT,
)
from .cookies import keep_cookies
from .filetypes import content_problem, incomplete
from .models import (
    AbsenceReport,
    AbsenceReportResult,
    AssignmentDetails,
    CalendarItem,
    CareChild,
    CareDay,
    Course,
    Courses,
    Grades,
    Holiday,
    LeaveApplication,
    NewsFile,
    NewsItem,
    RawChild,
    Scoreboard,
)

_LOGGER = logging.getLogger(__name__)

_Ts = TypeVarTuple("_Ts")
_T = TypeVar("_T")
# Runs a blocking function outside the event loop, like hass.async_add_executor_job
type Executor = Callable[..., Awaitable[Any]]

TAG_RE = re.compile(r"<[^>]+>")
NEWS_RE = re.compile(r"news-feed-model', '(\{.*?\})', '")


class VklassAuthError(Exception):
    """Wrong username or password."""


class VklassConnectionError(Exception):
    """Vklass could not be reached or returned unexpected data."""


def _ids_by_name(known: Mapping[int, str]) -> dict[str, int]:
    """Look-up from name to student id: full names, and first names when they are unique.

    The welcome page cards show only the first name, the account settings the full name.
    """
    by_name: dict[str, int] = {}
    first_names: dict[str, list[int]] = {}
    for sid, name in known.items():
        clean = name.strip().casefold()
        if not clean:
            continue
        by_name[clean] = sid
        first_names.setdefault(clean.split()[0], []).append(sid)
    for first, sids in first_names.items():
        if len(set(sids)) == 1:
            by_name.setdefault(first, sids[0])
    return by_name


def _id_by_name_prefix(known: Mapping[int, str], name: str) -> int | None:
    """The one known child whose full name starts with the card's name ("Alex" -> "Alex Testsson")."""
    prefix = f"{name.strip().casefold()} "
    hits = {sid for sid, full in known.items() if full.casefold().startswith(prefix)}
    return hits.pop() if len(hits) == 1 else None


# Monotonic time of the last successful sign-in per username, kept for the whole Home Assistant run,
# so a coordinator created again after a failed setup still knows the password worked
_LAST_GOOD_LOGIN: dict[str, float] = {}


@dataclass(slots=True)
class _LoginPacing:
    """When the next background sign-in may be tried, and how many refusals came in a row."""

    next_allowed: float = 0.0
    refusals: int = 0


# Attachments listed per news article; the rest are logged at debug level
MAX_NEWS_FILES: Final = 5

# Per username, for the whole Home Assistant run, so a reloaded entry keeps the pacing
_LOGIN_PACING: dict[str, _LoginPacing] = {}


def _pacing_key(username: str | None) -> str:
    """One key per account, however the name was typed (spaces, letter case)."""
    return (username or "").strip().casefold()


def _key_tag(key: str) -> str:
    """A short, non-reversible tag for logs, so a blocked account can be told apart without its name."""
    return hashlib.sha256(key.encode()).hexdigest()[:8]


class VklassSessionExpiredError(VklassConnectionError):
    """The session was refused and no new sign-in was attempted."""


class VklassContactConfirmationError(VklassConnectionError):
    """Vklass sends every page to the account settings: the guardian must confirm their contact
    details there (about every three months). Not an expired session: signing in again would
    not help, and the integration never confirms them itself."""


def asks_for_contact_confirmation(location: str) -> bool:
    """Whether a redirect goes to the account settings page itself.

    The login page can carry the settings page as its return address (ReturnUrl=...); that is
    an expired session, so only the path or the app's route (after #) counts.
    """
    parts = urlparse(location)
    return any(
        part.lower().rstrip("/").endswith("/account/settings")
        for part in (parts.path, parts.fragment)
    )


class VklassNotAvailableError(VklassConnectionError):
    """A page this account has no access to (HTTP 403), such as the care schedule without care."""


class VklassFileTooLargeError(VklassConnectionError):
    """An attachment is larger than the integration downloads."""


class VklassIncompleteFileError(VklassConnectionError):
    """An attachment arrived cut off. It is not saved, and can be tried again later."""


class VklassNoChildrenError(VklassConnectionError):
    """The welcome page was read, but no children were found on it. The page may have changed."""


class VklassClient:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str | None = None,
        password: str | None = None,
        cookie: str | None = None,
        on_cookie_update: Callable[[str], None] | None = None,
        *,
        session_cookie: str | None = None,
        paced: bool = True,
        executor: Executor | None = None,
        file_session: aiohttp.ClientSession | None = None,
    ) -> None:
        """Use username and password, or a Vklass session cookie. Never both.

        session is an aiohttp session owned by this client alone (never shared between
        accounts), so that each account's cookies stay isolated.
        on_cookie_update is called with the new value when Vklass rotates the cookie.
        paced=False is for the setup and reauth forms: the user starts those sign-ins, so they are
        not held back by the pacing of background sign-ins.
        executor runs the HTML parsing outside the event loop. Home Assistant passes
        hass.async_add_executor_job. Without one, the loop's default executor is used.
        file_session downloads attachments. It should have no cookie jar of its own
        (aiohttp.DummyCookieJar): files.vklass.se refuses a request carrying the other Vklass
        cookies, so only the session cookie is sent. Without one, session is used.
        """
        self._paced = paced
        self._executor = executor
        self._username = username
        self._password = password
        self._cookie = cookie
        self._on_cookie_update = on_cookie_update
        self._session = session
        self._file_session = file_session if file_session is not None else session
        self._timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
        self._lock = asyncio.Lock()
        self._authenticated = False
        # No sign-in yet. Not 0.0: monotonic time starts at boot, so 0.0 would look like a
        # sign-in moments ago on a host that started less than 30 s earlier.
        self._last_login = float("-inf")
        # Sign-in redirect not followed yet. Followed only if the next request is refused.
        self._pending_redirect: str | None = None
        # The session value last seen or handed to the owner: only a new one is handed over
        self._known_cookie: str | None = (
            cookie if cookie is not None else session_cookie
        )
        if cookie is not None:
            self._seed_cookie(cookie)
            self._authenticated = True
        elif session_cookie is not None:
            # A password login's session from before a restart: used as long as Vklass accepts
            # it. A refusal signs in with the password again (self._cookie stays None).
            self._seed_cookie(session_cookie)
            self._authenticated = True

    def _seed_cookie(self, value: str) -> None:
        morsel: SimpleCookie = SimpleCookie()
        morsel[COOKIE_NAME] = value
        morsel[COOKIE_NAME]["domain"] = COOKIE_DOMAIN
        morsel[COOKIE_NAME]["path"] = "/"
        self._session.cookie_jar.update_cookies(morsel)

    async def _in_executor(self, func: Callable[[*_Ts], _T], *args: *_Ts) -> _T:
        """Run a parsing function outside the event loop."""
        if self._executor is not None:
            result: _T = await self._executor(func, *args)
            return result
        return await asyncio.get_running_loop().run_in_executor(None, func, *args)

    async def login(self) -> None:
        async with self._lock:
            await self._login()

    async def ensure_login(self) -> None:
        """Log in only if no session is known to be active. Expired sessions are renewed on demand."""
        async with self._lock:
            if not self._authenticated:
                await self._login()
            else:
                _LOGGER.debug("Login: session already active, no sign-in needed")

    async def _fetch_raw(
        self, method: str, url: str, **kwargs: Any
    ) -> aiohttp.ClientResponse:
        """One HTTP round trip. The body is read while the connection is open.

        Callers catch TimeoutError with aiohttp.ClientError: a request that passes
        REQUEST_TIMEOUT raises a plain TimeoutError, which is not a ClientError.

        aiohttp keeps the read body on the response, so `await resp.text()` still works
        after the connection has been released.
        """
        headers = {"User-Agent": USER_AGENT, **(kwargs.pop("headers", None) or {})}
        async with self._session.request(
            method, url, timeout=self._timeout, headers=headers, **kwargs
        ) as resp:
            # Every cookie Vklass sets is sent back, also those aiohttp's parser drops
            keep_cookies(self._session, resp)
            await resp.read()
            return resp

    async def _login(self) -> None:
        if self._cookie is not None:
            # Cookie sessions cannot be renewed here. An expired cookie is reported as an auth error.
            _LOGGER.debug("Login: using the session cookie, no sign-in request needed")
            self._authenticated = True
            return
        user_key = _pacing_key(self._username)
        pacing = _LOGIN_PACING.setdefault(user_key, _LoginPacing())
        now = time.monotonic()
        if self._paced and now < pacing.next_allowed:
            _LOGGER.debug(
                "Login: waiting %d s before the next sign-in attempt (account %s)",
                pacing.next_allowed - now,
                _key_tag(user_key),
            )
            raise VklassConnectionError("Waiting before signing in to Vklass again")
        if self._paced:
            # Only background sign-ins set the gap. A setup or re-authentication form is the
            # user's own attempt: it must not hold back the entry's sign-ins, nor be held back
            pacing.next_allowed = now + LOGIN_MIN_GAP.total_seconds()
        _LOGGER.debug("Login: starting sign-in with username and password")
        self._session.cookie_jar.clear()
        self._pending_redirect = None
        try:
            page = await self._fetch_raw("GET", LOGIN_PAGE)
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug(
                "Login failed: could not reach the login page (%s)", type(err).__name__
            )
            raise VklassConnectionError(str(err)) from err
        if page.status != 200:
            _LOGGER.debug("Login failed: login page returned HTTP %s", page.status)
            raise VklassConnectionError(f"Login page returned HTTP {page.status}")
        _LOGGER.debug("Login: login page read (HTTP %s)", page.status)

        token = await self._in_executor(pages.request_token, await page.text())
        if token is None:
            _LOGGER.debug("Login failed: no verification token on the login page")
            raise VklassConnectionError("Verification token not found on login page")

        try:
            response = await self._fetch_raw(
                "POST",
                LOGIN_SIGNIN,
                data={
                    "__RequestVerificationToken": token,
                    "Username": self._username,
                    "Password": self._password,
                    "RememberMe": "false",
                },
                allow_redirects=False,
            )
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug(
                "Login failed: the sign-in request could not be sent (%s)",
                type(err).__name__,
            )
            raise VklassConnectionError(str(err)) from err

        if response.status == 302:
            _LOGGER.debug("Login succeeded with username and password (HTTP 302)")
            location = response.headers.get("Location", "")
            # The browser follows this redirect. It may not be needed (it ends in HTTP 403),
            # so it is only followed if the next request is refused. Saves a request per sign-in.
            self._pending_redirect = (
                urljoin(LOGIN_SIGNIN, location) if location else None
            )
            self._authenticated = True
            self._last_login = time.monotonic()
            _LAST_GOOD_LOGIN[user_key] = self._last_login
            pacing.refusals = 0
            if not self._paced:
                # A check in the setup or re-authentication: the entry's own sign-in follows
                # right after and must not wait for the minimum gap (setup "not ready" for minutes)
                pacing.next_allowed = 0.0
            # The new session is handed to the owner, so a restart does not sign in again
            self._sync_cookie()
            return
        if response.status == 200:
            # Back off: 15 min, 30 min, 1 h, 2 h, then 3 h between attempts while refused
            backoff = min(
                LOGIN_BACKOFF_START.total_seconds() * 2**pacing.refusals,
                LOGIN_BACKOFF_MAX.total_seconds(),
            )
            pacing.refusals += 1
            pacing.next_allowed = time.monotonic() + backoff
            good = _LAST_GOOD_LOGIN.get(user_key)
            if (
                good is not None
                and time.monotonic() - good < LOGIN_BLOCK_WINDOW.total_seconds()
            ):
                # The same credentials worked minutes ago, so this is a block, not a wrong password
                _LOGGER.debug(
                    "Login rejected with HTTP 200 shortly after a successful sign-in: "
                    "treated as a temporary block"
                )
                raise VklassConnectionError("Vklass temporarily refused the sign-in")
            # 200 is also what a blocked request can look like, so the log says both possibilities
            _LOGGER.debug(
                "Login rejected: sign-in returned HTTP 200. Either the credentials are wrong, "
                "or the request was blocked before it reached the login check"
            )
            raise VklassAuthError("Wrong username or password")
        _LOGGER.debug("Login failed: sign-in returned HTTP %s", response.status)
        raise VklassConnectionError(f"Login returned HTTP {response.status}")

    async def _request(
        self,
        method: str,
        url: str,
        *,
        retry: bool = True,
        optional: bool = False,
        **kwargs: Any,
    ) -> aiohttp.ClientResponse:
        """optional=True is for pages that not every account has: HTTP 403 there raises
        VklassNotAvailableError instead of signing in again or asking for re-authentication.
        """
        async with self._lock:
            return await self._request_unlocked(
                method, url, retry=retry, optional=optional, **kwargs
            )

    async def _follow_pending_redirect(self) -> None:
        target = self._pending_redirect
        self._pending_redirect = None
        if target is None:
            return
        try:
            followed = await self._fetch_raw("GET", target, allow_redirects=True)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise VklassConnectionError(str(err)) from err
        _LOGGER.debug(
            "Login: the sign-in redirect to %s was needed (HTTP %s)",
            _path(target),
            followed.status,
        )

    async def _request_unlocked(
        self,
        method: str,
        url: str,
        *,
        retry: bool = True,
        optional: bool = False,
        **kwargs: Any,
    ) -> aiohttp.ClientResponse:
        try:
            response = await self._fetch_raw(
                method, url, allow_redirects=False, **kwargs
            )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise VklassConnectionError(str(err)) from err

        if response.status in (302, 401, 403) and self._pending_redirect:
            # Refused right after a sign-in without the redirect: follow it and try once more
            await self._follow_pending_redirect()
            return await self._request_unlocked(
                method, url, retry=retry, optional=optional, **kwargs
            )
        if response.status == 200 and self._pending_redirect:
            _LOGGER.debug("Login: the sign-in redirect was not needed")
            self._pending_redirect = None

        if response.status in (301, 302, 303) and asks_for_contact_confirmation(
            response.headers.get("Location", "")
        ):
            _LOGGER.debug(
                "%s redirects to the account settings: contact details to confirm in Vklass",
                _path(url),
            )
            raise VklassContactConfirmationError(
                "Vklass asks to confirm the contact details"
            )
        if response.status == 403 and optional:
            # The session holds (an expired one redirects to the sign-in page), the page is
            # just not open to this account. No new sign-in, no re-authentication.
            _LOGGER.debug("%s is not available to this account (HTTP 403)", _path(url))
            raise VklassNotAvailableError(f"{_path(url)} returned HTTP 403")
        if response.status != 200:
            # Session most likely expired (redirect to login). Log in once and retry.
            if retry and response.status in (302, 401, 403):
                if self._cookie is None and time.monotonic() - self._last_login < 30:
                    _LOGGER.debug(
                        "Session check: HTTP %s on %s right after a sign-in. Not signing in again",
                        response.status,
                        _path(url),
                    )
                    raise VklassConnectionError(
                        "The session did not hold after sign-in. See the debug log for details"
                    )
                _LOGGER.debug(
                    "Session check: %s on %s returned HTTP %s, logging in again",
                    method,
                    _path(url),
                    response.status,
                )
                await self._login()
                return await self._request_unlocked(
                    method, url, retry=False, optional=optional, **kwargs
                )
            if response.status in (302, 401, 403) and self._cookie is not None:
                _LOGGER.debug(
                    "Session check failed: the cookie was refused on %s (HTTP %s), re-authentication is needed",
                    _path(url),
                    response.status,
                )
                raise VklassAuthError("The Vklass session cookie has expired")
            if response.status in (302, 401, 403):
                raise VklassSessionExpiredError(
                    f"{_path(url)} returned HTTP {response.status}"
                )
            raise VklassConnectionError(f"{_path(url)} returned HTTP {response.status}")
        _LOGGER.debug(
            "%s %s (HTTP %s, %d characters)",
            method,
            _path(url),
            response.status,
            len(await response.text()),
        )
        self._sync_cookie()
        return response

    async def get_children(
        self, known: Mapping[int, str] | None = None
    ) -> dict[str, RawChild]:
        """Return children from the welcome page, keyed by student id as a string.

        Every student id referenced on the page belongs to the account. Ids without
        a readable card get a placeholder name, so they still get their data.
        `known` maps student ids to names seen before. A card with a name but no id
        (the id link is missing on holidays) is matched to a known child by name.
        """
        page = await (await self._request("GET", HOME_URL)).text()
        known = dict(known or {})
        try:
            children, unmatched = await self._in_executor(
                self._parse_children, page, known
            )
            if unmatched:
                # A card had no id and no known name: the account settings list every child
                account = await self.get_account_children()
                if any(sid not in known for sid in account):
                    known.update(account)
                    children, _ = await self._in_executor(
                        self._parse_children, page, known
                    )
        except (ValueError, IndexError, AttributeError) as err:
            raise VklassConnectionError(
                "Could not parse the Vklass welcome page"
            ) from err
        if not children:
            raise VklassNoChildrenError(
                "No children found on the Vklass welcome page. The page may have changed."
            )
        return children

    async def get_account_children(self) -> dict[int, str]:
        """Student id and full name of every child, from the account settings page.

        The page also holds phone numbers and e-mail addresses. Only ids and names are read,
        and the page is never logged.
        """
        page = await (await self._request("GET", ACCOUNT_SETTINGS_URL)).text()
        children = await self._in_executor(pages.account_children, page)
        _LOGGER.debug("Account settings: %d children", len(children))
        return children

    def _parse_children(
        self, page: str, known: Mapping[int, str]
    ) -> tuple[dict[str, RawChild], int]:
        """Children from the welcome page, and how many cards had neither an id nor a known name.

        Runs in an executor: it parses the whole page.
        """
        children: dict[str, RawChild] = {}
        id_by_name = _ids_by_name(known)
        unmatched = 0
        for card in pages.welcome_cards(page):
            student_id = card.student_id
            if student_id is None and card.name:
                student_id = id_by_name.get(card.name.casefold()) or _id_by_name_prefix(
                    known, card.name
                )
                if student_id is not None:
                    _debug_once("A welcome card had no student id: matched by name")
            if not card.name or student_id is None:
                _LOGGER.debug(
                    "Skipping a welcome card (name found: %s, student id found: %s)",
                    bool(card.name),
                    student_id is not None,
                )
                unmatched += 1
                continue
            children[str(student_id)] = {
                "name": card.name,
                "id": student_id,
                "school_id": None,
                "caretime": card.caretime,
                "check": card.check,
                "food": card.food,
            }

        for student_id in sorted(pages.referenced_student_ids(page)):
            key = str(student_id)
            if key in children:
                continue
            _LOGGER.debug("A child was referenced on the welcome page without a card")
            children[key] = {
                "name": f"Student {student_id}",
                "id": student_id,
                "school_id": None,
                "caretime": None,
                "check": None,
                "food": {},
            }

        _LOGGER.debug("Found %d children on the welcome page", len(children))
        return children, unmatched

    # end of _parse_children - the VklassConnectionError catch is in get_children

    async def get_news(self, days: int = NEWS_DAYS) -> list[NewsItem]:
        """Return news articles published within the last days days."""
        articles = await self._news_articles()
        cutoff = clock.today() - timedelta(days=days)
        news = await self._in_executor(_recent_news, articles, cutoff)
        _LOGGER.debug("News: %d articles in the last %d days", len(news), days)
        return news

    async def get_article(self, article_id: int) -> NewsItem | None:
        """One article from the news page, however old, or None if the page does not have it."""
        for article in await self._news_articles():
            if isinstance(article, dict) and article.get("id") == article_id:
                return await self._in_executor(_news_entry, article)
        _LOGGER.debug("News: the requested article is not on the news page")
        return None

    async def _news_articles(self) -> list[dict[str, Any]]:
        """The articles on the news page, as Vklass' own data.

        The news page carries the articles as data. If that data is missing, the welcome page carries
        the same articles, one per block, and they are used instead.
        """
        page = await (await self._request("GET", NEWS_URL)).text()
        articles = await self._in_executor(_articles_from_news_page, page)
        if articles is None:
            articles = await self._in_executor(
                _articles_from_welcome,
                await (await self._request("GET", HOME_URL)).text(),
            )
            if articles is None:
                _LOGGER.warning(
                    "Could not find news data on the Vklass news page or the welcome page"
                )
                return []
        return articles

    async def get_assignment(self, assignment_id: int) -> AssignmentDetails:
        """Kind, subject, assessment and attachments of one assignment, from its own page."""
        return await self.get_assignment_details(assignment_url(assignment_id))

    async def get_calendar(
        self,
        student_id: int,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[CalendarItem]:
        """Return events for one student in a time window.

        Defaults to midnight today plus CALENDAR_DAYS. Times are sent with the UTC offset of Home Assistant's time zone.
        """
        if start is None:
            start = clock.aware(
                clock.now().replace(hour=0, minute=0, second=0, microsecond=0)
            )
        if end is None:
            end = start + timedelta(days=CALENDAR_DAYS)

        response = await self._request(
            "POST",
            CALENDAR_URL,
            data={
                "students": student_id,
                "start": start.isoformat(),
                "end": end.isoformat(),
            },
            headers={"Accept": "text/html"},
            # Per child: a child without a schedule may get HTTP 403
            optional=True,
        )
        try:
            payload = json.loads(await response.text())
        except ValueError as err:
            raise VklassConnectionError("Calendar response was not JSON") from err
        if not isinstance(payload, list):
            # An error object instead of the list of events
            raise VklassConnectionError("Unexpected calendar format")

        events = await self._in_executor(_calendar_items, payload)
        _LOGGER.debug("Calendar: %d events in the requested window", len(events))
        return events

    async def get_care_schedule(self) -> dict[int, CareChild]:
        """Return care schedule and holidays per student id."""
        page = await (await self._request("GET", CARE_URL, optional=True)).text()
        children = await self._in_executor(parse_care_schedule, page)
        _LOGGER.debug("Care schedule: %d children with schedule data", len(children))
        return children

    async def set_care_day(
        self,
        student_id: int,
        school_id: int,
        day: date,
        start: str,
        end: str,
        on_leave: bool,
        message: str,
    ) -> None:
        """Save one day on the care schedule, the same way the care schedule page does. Raises on failure."""
        await self.ensure_login()
        page = await (
            await self._request(
                "GET", f"{BASE_URL}/CareSchedule/Overview/", optional=True
            )
        ).text()
        token = await self._in_executor(pages.request_token, page)
        if token is None:
            raise VklassConnectionError("Care schedule form token not found")
        response = await self._request(
            "POST",
            f"{BASE_URL}/CareSchedule/SaveChanges",
            optional=True,
            data={
                "Changes[0].DeviationScheduleDayId": "",
                "Changes[0].Date": day.isoformat(),
                "Changes[0].StudentId": str(student_id),
                "Changes[0].SchoolId": str(school_id),
                "Changes[0].IsOnLeave": "true" if on_leave else "false",
                "Changes[0].StartTime": start,
                "Changes[0].EndTime": end,
                "Changes[0].Message": message,
                "__RequestVerificationToken": token,
            },
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        try:
            alert = json.loads(await response.text()).get("alert", {})
        except (ValueError, AttributeError) as err:
            raise VklassConnectionError("Vklass did not confirm the change") from err
        if alert.get("contextCssClass") != "success":
            raise VklassConnectionError(
                alert.get("message") or "Vklass did not save the change"
            )
        _LOGGER.debug("Care day saved for one child")

    async def get_care_days(self, from_date: date) -> dict[int, dict[str, CareDay]]:
        """Care schedule for the weeks from a Monday, as the overview page loads them when you ask for more weeks."""
        response = await self._request(
            "GET",
            CARE_LOAD_URL,
            params={"fromDate": from_date.isoformat()},
            headers={"Accept": "application/json"},
            optional=True,
        )
        try:
            model = json.loads(await response.text())
        except ValueError as err:
            raise VklassConnectionError("Care days response was not JSON") from err
        if not isinstance(model, dict):
            raise VklassConnectionError("Unexpected care days format")
        try:
            return parse_care_days(model)
        except (ValueError, TypeError, AttributeError) as err:
            raise VklassConnectionError("Could not parse care days") from err

    async def get_grades(self, student_id: int, school_id: int) -> Grades:
        """Return grades per subject and term, plus merit values, for one student."""
        page = await (
            await self._request(
                "GET",
                f"{BASE_URL}/StudyOverview/Grades/{student_id}",
                params={"school": str(school_id), "X-Requested-With": "XMLHttpRequest"},
                # A child without grades (younger pupils) gets HTTP 403, also with a good session
                optional=True,
            )
        ).text()
        parsed = await self._in_executor(parse_grades, page)
        _LOGGER.debug(
            "Grades: %d subjects, %d merit values",
            len(parsed["subjects"]),
            len(parsed["merit"]),
        )
        return parsed

    async def get_courses(
        self, student_id: int, school_id: int | None = None
    ) -> Courses:
        """Return subjects with judgements, attendance and criteria for one student.

        Without school_id the server picks the student's school, which is how school ids are discovered.
        """
        params: dict[str, Any] = {"X-Requested-With": "XMLHttpRequest"}
        if school_id is not None:
            params["school"] = str(school_id)
        page = await (
            await self._request(
                "GET",
                f"{BASE_URL}/StudyOverview/Courses/{student_id}",
                params=params,
                # As for grades: not every child has the page
                optional=True,
            )
        ).text()
        parsed = await self._in_executor(parse_courses, page)
        _LOGGER.debug("Courses: %d subjects", len(parsed["courses"]))
        return parsed

    async def discover_school_ids(self, student_id: int) -> list[int]:
        """Return the school ids of the student, the selected school first. Empty if none can be read.

        The study overview page for the student has a school selector whose option values are the school ids.
        This is a best-effort lookup. It never signs in again.
        """
        try:
            page = await (
                await self._request(
                    "GET",
                    f"{BASE_URL}/StudyOverview/Student/{student_id}",
                    retry=False,
                    optional=True,
                )
            ).text()
        except (VklassConnectionError, VklassAuthError) as err:
            _LOGGER.debug(
                "School id discovery found nothing (%s), no sign-in is repeated",
                type(err).__name__,
            )
            return []
        ids = await self._in_executor(pages.school_ids, page)
        _LOGGER.debug("School id discovery: %d school(s) found", len(ids))
        return ids

    def _sync_cookie(self) -> None:
        """Pick up a new session cookie from the response and tell the owner about it.

        Covers cookie logins (rotated values) and password logins (the session the owner keeps
        so that a restart does not sign in again).
        """
        jar_cookies = self._session.cookie_jar.filter_cookies(yarl.URL(BASE_URL))
        morsel = jar_cookies.get(COOKIE_NAME)
        if morsel is None or morsel.value == self._known_cookie:
            return
        self._known_cookie = morsel.value
        if self._cookie is not None:
            self._cookie = morsel.value
        if self._on_cookie_update is not None:
            self._on_cookie_update(morsel.value)

    async def download_file(self, url: str, max_bytes: int) -> bytes:
        """Download an attachment from files.vklass.se with the session.

        Only the session cookie is sent (through file_session, which keeps no cookies) with a
        Referer from a Vklass page: the file server refuses the other cookies. A redirect, 401
        or a sign-in page instead of the file means the session is gone: with a password the client
        signs in once and tries again, but never waits for the sign-in pacing. HTTP 403 is the
        file being refused: no new sign-in. A refused file raises VklassNotAvailableError and
        never asks for re-authentication. The client's lock is only held to sign in.
        """
        if not is_file_url(url):
            _LOGGER.debug(
                "Attachment: refused to download a link outside files.vklass.se"
            )
            raise VklassNotAvailableError("Not a Vklass file link")
        key = _log_key(url)
        ext = url.rsplit(".", 1)[-1].lower()
        started = time.monotonic()
        problem: str | None = None
        for attempt in range(2):
            session_cookie = self._session_cookie()
            headers = dict(FILE_HEADERS)
            if session_cookie is not None:
                headers["Cookie"] = f"{COOKIE_NAME}={session_cookie}"
            try:
                async with self._file_session.get(
                    url,
                    allow_redirects=False,
                    timeout=self._timeout,
                    headers=headers,
                ) as resp:
                    status = resp.status
                    if status == 200:
                        content = await self._read_file(resp, key, max_bytes, started)
                        problem = content_problem(
                            ext, resp.headers.get("Content-Type"), content
                        )
                        if problem is None and incomplete(ext, content):
                            _LOGGER.debug(
                                "Attachment %s: the PDF has no end marker, not saved",
                                key,
                            )
                            raise VklassIncompleteFileError("The PDF is cut off")
                        if problem is None:
                            return content
                        # Most likely a sign-in or error page: treated like a lost session
                        _LOGGER.debug("Attachment %s: %s, not saved", key, problem)
                    else:
                        _LOGGER.debug(
                            "Attachment %s: HTTP %s from %s (session cookie %s)",
                            key,
                            status,
                            resp.headers.get("Server", "?"),
                            "sent" if session_cookie is not None else "missing",
                        )
            except (aiohttp.ClientError, TimeoutError) as err:
                _LOGGER.debug("Attachment %s: connection failed: %s", key, err)
                raise VklassConnectionError(str(err)) from err
            if (
                attempt == 0
                and (status in (301, 302, 303, 401) or problem is not None)
                and self._cookie is None
                and time.monotonic() - self._last_login >= LOGIN_MIN_GAP.total_seconds()
            ):
                _LOGGER.debug(
                    "Attachment %s: the session seems gone, signing in again", key
                )
                async with self._lock:
                    await self._login()
                continue
            break
        if problem is not None:
            raise VklassNotAvailableError(f"File {problem}")
        _LOGGER.debug("Attachment %s: HTTP %s", key, status)
        if status >= 500 or status == 429:
            # Temporary: the file may be there next time. Not "removed" (NotAvailable)
            raise VklassConnectionError(f"File returned HTTP {status}")
        raise VklassNotAvailableError(f"File returned HTTP {status}")

    def _session_cookie(self) -> str | None:
        """The Vklass session cookie's value, the only cookie files.vklass.se is sent."""
        morsel = self._session.cookie_jar.filter_cookies(yarl.URL(BASE_URL)).get(
            COOKIE_NAME
        )
        return morsel.value if morsel is not None else None

    @staticmethod
    async def _read_file(
        resp: aiohttp.ClientResponse, key: str, max_bytes: int, started: float
    ) -> bytes:
        if (resp.content_length or 0) > max_bytes:
            _LOGGER.debug(
                "Attachment %s: %d bytes, over the limit of %d, not downloaded",
                key,
                resp.content_length,
                max_bytes,
            )
            raise VklassFileTooLargeError(f"Over {max_bytes} bytes")
        content = bytearray()
        async for chunk in resp.content.iter_chunked(65536):
            content += chunk
            if len(content) > max_bytes:
                _LOGGER.debug(
                    "Attachment %s: over the limit of %d bytes, download stopped",
                    key,
                    max_bytes,
                )
                raise VklassFileTooLargeError(f"Over {max_bytes} bytes")
        # Content-Length counts the bytes sent, so it only compares when nothing was compressed
        expected = resp.content_length
        encoding = resp.headers.get("Content-Encoding", "identity").lower()
        if expected is not None and encoding == "identity" and len(content) != expected:
            _LOGGER.debug(
                "Attachment %s: got %d of %d bytes, not saved",
                key,
                len(content),
                expected,
            )
            raise VklassIncompleteFileError(f"Got {len(content)} of {expected} bytes")
        _LOGGER.debug(
            "Attachment %s: downloaded %d bytes in %.1f s",
            key,
            len(content),
            time.monotonic() - started,
        )
        return bytes(content)

    async def get_assignment_details(self, url: str) -> AssignmentDetails:
        """Attachments and assessment type from an assignment's page on Vklass.

        Optional: a page the account cannot open raises VklassNotAvailableError, never asks for
        re-authentication.
        """
        if not url.startswith(f"{BASE_URL}/"):
            raise VklassNotAvailableError("Not a Vklass page")
        page = await (await self._request("GET", url, optional=True)).text()
        return await self._in_executor(pages.assignment_details, page)

    async def ping(self) -> None:
        """Keep the session alive. Uses the scoreboard, which the Vklass start page polls too."""
        await self.get_scoreboard()

    async def report_absence_today(
        self, student_id: int, now: datetime
    ) -> AbsenceReportResult:
        """Report an absence for one child from now until the end of the day.

        Returns an AbsenceReportResult. Raises VklassConnectionError when the form
        cannot be used or when Vklass does not show the new report afterwards, so the caller
        never assumes success. HTTP 403 on the absence pages is "not available"
        (VklassNotAvailableError), not an expired session.
        """
        page = await (await self._request("GET", ABSENCE_URL, optional=True)).text()
        if _covers(await self._in_executor(parse_absences, page), student_id, now):
            return AbsenceReportResult.ALREADY_ABSENT

        token = await self._in_executor(pages.request_token, page)
        if token is None:
            raise VklassConnectionError("Absence form token not found")
        minimum = await self._in_executor(
            pages.input_value, page, "Notify_MinimumStartDateTime"
        )
        maximum = await self._in_executor(
            pages.input_value, page, "Notify_MaximumEndDateTime"
        )

        window_min = datetime.strptime(minimum, "%Y-%m-%d %H:%M:%S") if minimum else now
        window_max = (
            datetime.strptime(maximum, "%Y-%m-%d %H:%M:%S") if maximum else None
        )
        start = max(now.replace(second=0, microsecond=0), window_min)
        end = now.replace(hour=23, minute=59, second=0, microsecond=0)
        if start.date() != now.date() or (window_max is not None and end > window_max):
            raise VklassConnectionError("The absence window for today is closed")

        await self._request(
            "POST",
            f"{BASE_URL}/Absence/Notify",
            optional=True,
            data={
                "__RequestVerificationToken": token,
                "Notify.FormOnly": "False",
                "Notify.MinimumStartDateTime": minimum or "",
                "Notify.MaximumEndDateTime": maximum or "",
                "Notify.QuickOptionDate": "",
                "Notify.QuickOptionDateIsNull": "True",
                "Notify.StartDate": start.strftime("%Y-%m-%d"),
                "Notify.StartTime": start.strftime("%H:%M"),
                "Notify.EndDate": end.strftime("%Y-%m-%d"),
                "Notify.EndTime": end.strftime("%H:%M"),
                "Notify.SelectedStudentIds": str(student_id),
            },
        )

        confirmed = await self._in_executor(
            parse_absences,
            await (await self._request("GET", ABSENCE_URL, optional=True)).text(),
        )
        if not _covers(confirmed, student_id, now):
            raise VklassConnectionError("Vklass did not confirm the absence report")
        return AbsenceReportResult.REPORTED

    async def get_leave_applications(self) -> dict[int, list[LeaveApplication]]:
        """Leave applications per student id (read-only). Optional: not every account has them."""
        page = await (await self._request("GET", LEAVE_URL, optional=True)).text()
        parsed = await self._in_executor(parse_leave_applications, page)
        _LOGGER.debug(
            "Leave applications: %d in all", sum(len(v) for v in parsed.values())
        )
        return parsed

    async def get_absences(self) -> dict[int, list[AbsenceReport]]:
        """Return current and upcoming absence reports per student id (read-only)."""
        page = await (await self._request("GET", ABSENCE_URL, optional=True)).text()
        parsed = await self._in_executor(parse_absences, page)
        _LOGGER.debug("Absences: %d students with reports", len(parsed))
        return parsed

    async def get_scoreboard(self, *, retry: bool = True) -> Scoreboard:
        """Return unread counters, e.g. {"notifications": 0, "messages": 0}."""
        response = await self._request(
            "GET",
            SCOREBOARD_URL,
            retry=retry,
            params={
                "X-Requested-With": "XMLHttpRequest",
                "_": str(int(time.time() * 1000)),
            },
        )
        try:
            data = json.loads(await response.text())
        except ValueError as err:
            # A login page instead of JSON means the session has expired
            raise VklassAuthError(
                "Scoreboard did not return JSON; the session has probably expired"
            ) from err
        if not isinstance(data, dict):
            raise VklassConnectionError("Unexpected scoreboard format")
        _LOGGER.debug("Scoreboard: keys %s", sorted(data))
        # Keep only the counters, and only when they are counts
        scoreboard: Scoreboard = {}
        if (messages := _count(data.get("messages"))) is not None:
            scoreboard["messages"] = messages
        if (notifications := _count(data.get("notifications"))) is not None:
            scoreboard["notifications"] = notifications
        return scoreboard


def _count(value: object) -> int | None:
    """A counter as an int: whole numbers, also as text or whole floats. None for anything else."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdecimal():
        return int(value.strip())
    return None


# The care schedule overview page has no JSON endpoint we use, but it embeds
# its full view model as a JSON string passed to enhanceServerHtml().
CARE_JSON_RE = re.compile(
    r"enhanceServerHtml\('careschedule-overview',.*?,\s*'(\{.*\})',\s*'careScheduleOverviewClientModel'",
    re.DOTALL,
)


_JS_ESCAPE_RE = re.compile(r"\\(u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)", re.DOTALL)
_JS_SIMPLE_ESCAPES: Final = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "0": "\0",
}


def _fix_invalid_json_escapes(raw: str) -> str:
    """Keep escapes JSON allows. Turn \\xHH into \\u00HH and drop the backslash from others (\\', \\&)."""

    def repl(match: re.Match[str]) -> str:
        seq = match.group(1)
        if seq[0] == "x" and len(seq) > 1:
            return f"\\u00{seq[1:]}"
        if seq[0] in '"\\/bfnrt' or (seq[0] == "u" and len(seq) > 1):
            return match.group(0)
        if seq in "\r\n":
            return ""  # line continuation
        return seq

    return _JS_ESCAPE_RE.sub(repl, raw)


def _unescape_js_string(raw: str) -> str:
    """Decode a JavaScript single-quoted string literal's escapes."""

    def repl(match: re.Match[str]) -> str:
        seq = match.group(1)
        if seq[0] in "ux" and len(seq) > 1:
            return chr(int(seq[1:], 16))
        return _JS_SIMPLE_ESCAPES.get(seq, seq)

    return _JS_ESCAPE_RE.sub(repl, raw)


def _decode_embedded_json(raw: str) -> Any:
    """JSON embedded in a JavaScript string. Tries increasingly forgiving decodings.

    Raises ValueError from the last attempt if none works.
    """
    last_err: ValueError | None = None
    # A JavaScript string literal is unescaped first: otherwise JSON that Vklass escaped once
    # more (\\r\\n) parses too, but with a literal backslash-r-backslash-n in the text.
    for candidate in (
        _unescape_js_string(raw),
        raw,
        raw.replace("\\'", "'"),
        _fix_invalid_json_escapes(raw),
    ):
        try:
            return json.loads(candidate)
        except ValueError as err:
            last_err = err
    assert last_err is not None
    raise last_err


def parse_care_schedule(page: str) -> dict[int, CareChild]:
    """Parse the embedded view model of the care schedule overview page."""
    match = CARE_JSON_RE.search(page)
    if match is None:
        raise VklassConnectionError("Care schedule data not found on overview page")
    raw = match.group(1)
    try:
        model = _decode_embedded_json(raw)
    except ValueError as err:
        # Log only the length, the error and the escape at fault, never the content (CWE-532).
        pos = getattr(err, "pos", None)
        near = (
            raw[pos : pos + 2]
            if isinstance(pos, int) and raw[pos : pos + 1] == "\\"
            else ""
        )
        _LOGGER.debug(
            "Care schedule JSON decode failed (%d bytes): %s %s",
            len(raw),
            err,
            f"(escape {near!r})" if near else "",
        )
        raise VklassConnectionError("Could not decode care schedule data") from err
    if not isinstance(model, dict):
        raise VklassConnectionError("Unexpected care schedule format")
    _debug_once(
        "Care schedule model keys: %s",
        sorted(k for k in model if not isinstance(model[k], (list, dict)) or model[k]),
    )

    try:
        closed_by_school = {
            int(k): set(v) for k, v in (model.get("schoolClosedData") or {}).items()
        }
        holidays_by_school = {
            int(k): v for k, v in (model.get("schoolHolidayData") or {}).items()
        }

        children: dict[int, CareChild] = {}
        for item in model.get("childInSchoolItems") or []:
            student_id = item["student"]["id"]
            school_id = item["schoolId"]
            holiday_state = item.get("holidayData") or {}

            holidays: list[Holiday] = []
            for holiday in holidays_by_school.get(school_id, []):
                key = str(holiday.get("holidayId"))
                if key in holiday_state:
                    holidays.append(
                        {
                            "name": holiday.get("name"),
                            "start": holiday.get("startDate"),
                            "end": holiday.get("endDate"),
                            "confirm_by": holiday.get("confirmationDeadlineDate"),
                            "confirmed": bool(holiday_state[key].get("isConfirmed")),
                        }
                    )
            children[student_id] = {"holidays": holidays, "schedule": {}}

        for day in model.get("scheduleData") or []:
            student_id = day.get("studentId")
            if student_id not in children:
                continue
            date_str = day["date"]
            children[student_id]["schedule"][date_str] = {
                "start": day.get("startTime"),
                "end": day.get("endTime"),
                "on_leave": bool(day.get("isOnLeave")),
                "closed": date_str in closed_by_school.get(day.get("schoolId"), set()),
                "message": (day.get("message") or "").strip() or None,
            }
        return children
    except (ValueError, IndexError, AttributeError, KeyError) as err:
        raise VklassConnectionError("Could not parse care schedule data") from err


GRADES_JSON_RE = re.compile(
    r"enhanceServerHtml\('results-gradeselementaryschool',.*?'(\{.*?\})',\s*'",
    re.DOTALL,
)


def parse_grades(page: str) -> Grades:
    """Parse grades and merit values from the elementary school grades view model."""
    match = GRADES_JSON_RE.search(page)
    if match is None:
        raise VklassConnectionError("Grades data not found")
    try:
        model = _decode_embedded_json(match.group(1))
    except ValueError as err:
        raise VklassConnectionError("Could not decode grades data") from err

    try:
        # Term labels come from the column headers, gradeTerm1..5 in chronological order
        header_labels = pages.grade_terms(page)
        labels = [header_labels.get(i, f"Term {i}") for i in range(1, 6)]

        subjects: dict[str, dict[str, str]] = {}
        for item in model.get("items") or []:
            grades = {}
            for i, label in enumerate(labels, start=1):
                value = (item.get(f"gradeTerm{i}") or "").strip()
                if value:
                    grades[label] = value
            subjects[item["subjectName"]] = grades

        merit: dict[str, float] = {}
        cells = pages.merit_cells(page)
        if len(cells) != len(labels):
            # Shorter lists would silently drop merit values: say so in the debug log
            _LOGGER.debug(
                "Grades: %d merit cells for %d terms, merit values may be missing",
                len(cells),
                len(labels),
            )
        for label, value in zip(labels, cells):
            if value and value != "-":
                try:
                    merit[label] = float(value.replace(",", "."))
                except ValueError:
                    pass

        return {"terms": labels, "subjects": subjects, "merit": merit}
    except (ValueError, IndexError, AttributeError, KeyError) as err:
        raise VklassConnectionError("Could not parse grades data") from err


LEAVE_JSON_RE: Final = re.compile(
    r"enhanceServerHtml\('[^']*',\s*'common/views/absence/absence-apply',\s*'(\{.*?\})',\s*'",
    re.DOTALL,
)


def parse_leave_applications(page: str) -> dict[int, list[LeaveApplication]]:
    """Leave applications per student id, from the leave application page.

    Status 2 is decided ("Beviljad"); the text Vklass shows is kept as the status. The reason the
    guardian wrote and who decided are not read.
    """
    match = LEAVE_JSON_RE.search(page)
    if match is None:
        raise VklassConnectionError("Leave application data not found")
    try:
        model = _decode_embedded_json(match.group(1))
        result: dict[int, list[LeaveApplication]] = {}
        for raw in model.get("existingAbsenceApplications") or []:
            try:
                start = date.fromisoformat(raw["startDate"]).isoformat()
                end = date.fromisoformat(raw["endDate"]).isoformat()
                student_id = int(raw["userId"])
            except (KeyError, TypeError, ValueError):
                continue
            result.setdefault(student_id, []).append(
                {
                    "id": raw.get("applicationId"),
                    "start": start,
                    "end": end,
                    "status": raw.get("statusText") or None,
                    "decided": bool(raw.get("decided")),
                }
            )
        return result
    except (ValueError, AttributeError) as err:
        raise VklassConnectionError("Could not parse leave application data") from err


COURSES_JSON_RE = re.compile(
    r"enhanceServerHtml\('studyoverview-courses',.*?'(\{.*?\})',\s*'", re.DOTALL
)


def _percent(value: object) -> float | None:
    """Turn "100 %" into 100.0."""
    if not value:
        return None
    digits = re.sub(r"[^\d,.]", "", str(value)).replace(",", ".")
    try:
        return float(digits)
    except ValueError:
        return None


def parse_courses(page: str) -> Courses:
    """Parse the study overview courses view model (judgements, attendance, criteria)."""
    match = COURSES_JSON_RE.search(page)
    if match is None:
        raise VklassConnectionError("Courses data not found")
    try:
        model = _decode_embedded_json(match.group(1))
    except ValueError as err:
        raise VklassConnectionError("Could not decode courses data") from err

    try:
        courses: list[Course] = []
        for item in (model.get("items") or []) + (model.get("inactiveItems") or []):
            criterias = item.get("criterias") or {}
            judgement = item.get("judgement") or None
            date_str = item.get("date")
            courses.append(
                {
                    "subject": item.get("subjectName"),
                    "active": bool(item.get("courseActive")),
                    "judgement": judgement,
                    # Vklass uses 0001-01-01 as "no date"
                    "judgement_date": date_str
                    if judgement and date_str and not date_str.startswith("0001")
                    else None,
                    "judgement_author": item.get("judgementAuthorFullName"),
                    "published": bool(item.get("isPublished")),
                    "attendance_percent": _percent(
                        item.get("attendancePresentTimePercent")
                    ),
                    "criteria_achieved": criterias.get("achievedCriteriasCount"),
                    "criteria_total": criterias.get("totalCriteriasCount"),
                }
            )
        return {"courses": courses, "school_id": model.get("schoolId")}
    except (ValueError, IndexError, AttributeError, KeyError) as err:
        raise VklassConnectionError("Could not parse courses data") from err


# The absence page embeds its list as an HTML-escaped JSON object in a template attribute.


def parse_absences(page: str) -> dict[int, list[AbsenceReport]]:
    """Parse absence reports from the absence notify page, grouped by student id."""
    found = pages.bound_json(page, "with.bind", "absences")
    if not found:
        raise VklassConnectionError("Absence data not found")
    model = found[0]

    try:
        result: dict[int, list[AbsenceReport]] = {}
        for raw in model.get("absences") or []:
            try:
                start = datetime.strptime(
                    raw["startDateTime"], "%Y-%m-%d %H:%M"
                ).isoformat()
                end = datetime.strptime(
                    raw["endDateTime"], "%Y-%m-%d %H:%M"
                ).isoformat()
            except (KeyError, TypeError, ValueError):
                continue
            result.setdefault(raw.get("studentId"), []).append(
                {
                    "id": raw.get("id"),
                    "start": start,
                    "end": end,
                    "type": raw.get("absenceType"),
                    "created": raw.get("created"),
                    "created_by": raw.get("createdBy"),
                }
            )
        return result
    except (ValueError, IndexError, AttributeError, KeyError) as err:
        raise VklassConnectionError("Could not parse absence data") from err


def _path(url: str) -> str:
    """The path of a URL, for log messages. Query strings and long numbers (ids) are left out."""
    path = url.split("?")[0].replace(BASE_URL, "")
    return re.sub(r"\d{4,}", "<id>", path)


def _covers(
    absences: Mapping[int, Sequence[AbsenceReport]], student_id: int, now: datetime
) -> bool:
    """True if an absence report for the student is active at this moment."""
    return any(
        datetime.fromisoformat(a["start"]) <= now <= datetime.fromisoformat(a["end"])
        for a in absences.get(student_id, [])
    )


def client_for_data(
    session: aiohttp.ClientSession,
    data: Mapping[str, Any],
    on_cookie_update: Callable[[str], None] | None = None,
    executor: Executor | None = None,
    file_session: aiohttp.ClientSession | None = None,
) -> VklassClient:
    """Build a client from config entry data, using either a cookie or username and password.

    A password entry also keeps its session cookie (DATA_SESSION), so a restart does not sign in
    again. Without it, or once Vklass refuses it, the password is used.
    """
    # BankID and Freja eID end with the same session cookie as a pasted one
    if data.get(CONF_AUTH_METHOD) in COOKIE_AUTH_METHODS:
        cookie = data.get(DATA_COOKIE)
        if not cookie:
            raise VklassAuthError("The session cookie is missing")
        return VklassClient(
            session,
            cookie=cookie,
            on_cookie_update=on_cookie_update,
            executor=executor,
            file_session=file_session,
        )
    return VklassClient(
        session,
        data[DATA_USERNAME],
        data[DATA_PASSWORD],
        session_cookie=data.get(DATA_SESSION),
        on_cookie_update=on_cookie_update,
        executor=executor,
        file_session=file_session,
    )


def _articles_from_news_page(page: str) -> list[dict[str, Any]] | None:
    """The articles in the news page's data, or None if the data is missing."""
    match = NEWS_RE.search(page)
    if match is None:
        return None
    try:
        # A JavaScript string: the JSON's quotes and backslashes are escaped once more
        data = _decode_embedded_json(match.group(1))
    except ValueError as err:
        _LOGGER.debug(
            "News page data could not be decoded (%s), using the welcome page", err
        )
        return None
    if not isinstance(data, dict):
        return None
    articles = data.get("newsArticles")
    return articles if isinstance(articles, list) else None


def _articles_from_welcome(page: str) -> list[dict[str, Any]] | None:
    """The same articles, as the welcome page carries them (one escaped JSON block each)."""
    found = [
        article
        for article in pages.bound_json(page, "article.bind", "id")
        if isinstance(article, dict)
    ]
    return found or None


# An attachment: https://files.vklass.se/<GUID>.<extension>
FILE_URL_RE: Final = re.compile(
    r"^https://files\.vklass\.se/"
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
    r"\.([A-Za-z0-9]{1,8})$"
)


# Headers for files.vklass.se, like the browser's. It answers HTTP 403 when the request carries
# the other Vklass cookies (verified with scripts/file_check.py): only the session cookie is sent.
FILE_HEADERS: Final = {
    "User-Agent": USER_AGENT,
    "Referer": f"{BASE_URL}/",
    "Accept": "*/*",
    "Sec-Fetch-Site": "same-site",
    "Sec-Fetch-Mode": "no-cors",
}


# Debug lines already written since Home Assistant started (see _debug_once)
_LOGGED_ONCE: Final[set[str]] = set()


def _debug_once(message: str, *args: object) -> None:
    """A debug line that would repeat on every refresh: written once, and again if it changes."""
    line = message % args
    if line in _LOGGED_ONCE:
        return
    _LOGGED_ONCE.add(line)
    _LOGGER.debug("%s (shown once)", line)


def assignment_url(assignment_id: int) -> str:
    """The assignment's own page on Vklass."""
    return f"{BASE_URL}/Calendar/Assignment/{assignment_id}"


def is_file_url(url: str) -> bool:
    return FILE_URL_RE.match(url) is not None


def short_file_key(key: str) -> str:
    """A file key for logs: the start of Vklass' file id and the extension, never the file name."""
    guid, _, ext = key.partition(".")
    return f"{guid[:8]}\u2026.{ext}" if ext else f"{guid[:8]}\u2026"


def _log_key(url: str) -> str:
    match = FILE_URL_RE.match(url)
    if match is None:
        return "?"
    return short_file_key(f"{match.group(1)}.{match.group(2)}".lower())


# Id of a calendar item, from its detail link such as /Calendar/Assignment/4945392
_DETAIL_ID_RE: Final = re.compile(r"/Calendar/\w+/(\d+)")


def _calendar_time(value: Any) -> str | None:
    """Vklass sends "YYYY-MM-DD HH:MM", or null for open-ended items."""
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M").isoformat()
    except (TypeError, ValueError):
        return None


def _calendar_items(payload: list[dict[str, Any]]) -> list[CalendarItem]:
    """Calendar items from the FullCalendar response. Runs in an executor: texts are parsed as HTML."""
    events: list[CalendarItem] = []
    for raw in payload:
        if not isinstance(raw, dict):
            continue
        start_iso = _calendar_time(raw.get("start"))
        if start_iso is None:
            continue
        class_name = raw.get("className") or ""
        event_type = raw.get("eventType")
        category = CATEGORY_BY_CLASS.get(class_name) or (
            CATEGORY_BY_EVENT_TYPE.get(event_type, "other")
            if isinstance(event_type, int)
            else "other"
        )
        text = raw.get("text") or ""
        detail = raw.get("detailUrl") or ""
        detail_id = _DETAIL_ID_RE.search(detail) if isinstance(detail, str) else None
        events.append(
            {
                "title": raw.get("title"),
                # For lessons the text is the room or course code
                "code": html.unescape(TAG_RE.sub("", text)).strip(),
                "start": start_iso,
                "end": _calendar_time(raw.get("end")),
                "event_type": event_type,
                "class_name": class_name,
                "category": category,
                "location": raw.get("location") or None,
                "cancelled": bool(raw.get("cancelled")),
                "all_day": bool(raw.get("allDay")),
                "description": "" if category == "lecture" else pages.html_text(text),
                "id": int(detail_id.group(1)) if detail_id else None,
                "url": urljoin(f"{BASE_URL}/", detail) if detail_id else None,
            }
        )
    return events


def _recent_news(articles: list[dict[str, Any]], cutoff: date) -> list[NewsItem]:
    """Articles published after cutoff. Runs in an executor: the body text is parsed as HTML."""
    news: list[NewsItem] = []
    for article in articles:
        try:
            published = datetime.strptime(article["publishDate"], "%Y-%m-%d").date()
        except (KeyError, TypeError, ValueError):
            continue
        if published > cutoff:
            news.append(_news_entry(article))
    return news


def _news_entry(article: dict[str, Any]) -> NewsItem:
    files: list[NewsFile] = []
    # The article's picture is not among its files: it is in imagePath. It is listed first, so
    # it can be opened and given to AI Task like an attachment.
    image = article.get("imagePath")
    if isinstance(image, str) and image:
        ext = image.rsplit(".", 1)[-1] if "." in image.rsplit("/", 1)[-1] else "png"
        files.append(
            {
                "name": f"{(article.get('title') or 'Bild').strip()} (bild).{ext}",
                "url": urljoin(BASE_URL + "/", image),
            }
        )
    for f in article.get("files") or []:
        if not isinstance(f, dict):
            continue
        url = f.get("url")
        if url:
            files.append(
                {
                    "name": f.get("nameWithExtension") or f.get("name") or "Attachment",
                    "url": urljoin(BASE_URL + "/", url),
                }
            )
    shown_files = files[:MAX_NEWS_FILES]
    if len(shown_files) < len(files):
        _LOGGER.debug(
            "News article %s: %d attachments, the first %d are listed",
            article.get("id"),
            len(files),
            len(shown_files),
        )
    return {
        "id": article.get("id"),
        "url": f"{BASE_URL}/Home/News/{article['id']}" if article.get("id") else None,
        "title": article.get("title"),
        "publish_date": article.get("publishDate"),
        "author": article.get("authorName"),
        "intro": pages.html_text(article.get("introText")),
        "text": pages.html_text(article.get("text")),
        "tags": article.get("tags"),
        "files": shown_files,
        "children": [
            c.get("name") for c in article.get("children") or [] if isinstance(c, dict)
        ],
    }


CARE_LOAD_URL = f"{BASE_URL}/CareSchedule/LoadDays"


def parse_care_days(model: dict[str, Any]) -> dict[int, dict[str, CareDay]]:
    """Schedule days per student id. Only the fields the integration uses are kept."""
    closed_by_school = {
        int(k): set(v) for k, v in (model.get("schoolClosedData") or {}).items()
    }
    result: dict[int, dict[str, CareDay]] = {}
    for day in model.get("scheduleData") or []:
        student_id = day.get("studentId")
        date_str = day.get("date")
        if student_id is None or not date_str:
            continue
        result.setdefault(student_id, {})[date_str] = {
            "start": day.get("startTime"),
            "end": day.get("endTime"),
            "on_leave": bool(day.get("isOnLeave")),
            "closed": date_str in closed_by_school.get(day.get("schoolId"), set()),
            "message": (day.get("message") or "").strip() or None,
        }
    return result
