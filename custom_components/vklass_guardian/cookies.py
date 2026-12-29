"""Cookies as Vklass needs them, for every session that talks to vklass.se.

Two things in aiohttp's default cookie jar make Vklass refuse requests (HTTP 403 for the e-ID
calls, a sign-in that answers 200 as if the password were wrong):

- values with characters like "/" or ":" are sent quoted, so the server does not recognise them;
- its strict parser drops some Set-Cookie headers, so a cookie Vklass sets is never sent back.

Which values a cookie gets varies, so the failures come and go. Kept free of Home Assistant imports.
"""

from __future__ import annotations

import aiohttp


def new_cookie_jar() -> aiohttp.CookieJar:
    """A cookie jar that sends values as received, never quoted."""
    return aiohttp.CookieJar(quote_cookie=False)


def new_session() -> aiohttp.ClientSession:
    """A short-lived session with that jar (for one e-ID login or one validation)."""
    return aiohttp.ClientSession(cookie_jar=new_cookie_jar())


def keep_cookies(session: aiohttp.ClientSession, resp: aiohttp.ClientResponse) -> None:
    """Keep every cookie the response sets, also those aiohttp's strict parser drops.

    Vklass answers the e-ID status calls with HTTP 403 without them; the standard library's
    cookie jar keeps them and the login works.
    """
    jar = session.cookie_jar.filter_cookies(resp.url)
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
        value = value.strip()
        if not sep or not name or deleted:
            continue
        # Already in the jar with this value (aiohttp took it): nothing to do. A new value for
        # a cookie aiohttp kept from before (rotated, and dropped this time) replaces it.
        known = jar.get(name)
        if known is not None and value in (known.value, known.coded_value):
            continue
        session.cookie_jar.update_cookies({name: value}, resp.url)
