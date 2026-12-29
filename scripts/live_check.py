"""Check the public Vklass pages that the integration depends on. No sign-in, no credentials.

Run from the repository root: python scripts/live_check.py
Prints only what was checked and whether it passed, never page contents.
Exits with 1 if a check fails, so CI shows that Vklass has changed.
"""

from __future__ import annotations

import asyncio
import importlib
import pathlib
import sys
import types
from dataclasses import dataclass

import aiohttp

ROOT = pathlib.Path(__file__).resolve().parents[1]
# Load the integration's own modules without Home Assistant
_pkg = types.ModuleType("vklass_live")
_pkg.__path__ = [str(ROOT / "custom_components" / "vklass_guardian")]
sys.modules["vklass_live"] = _pkg
const = importlib.import_module("vklass_live.const")
pages = importlib.import_module("vklass_live.pages")

USER_AGENT = "ha-vklass live check (github.com/fatuuse/ha-vklass_guardian)"
TIMEOUT = aiohttp.ClientTimeout(total=30)


@dataclass(slots=True)
class Result:
    name: str
    ok: bool
    detail: str


def _login_form(page: str) -> list[Result]:
    """The sign-in form must have the token and the fields the integration posts."""
    document = pages.soup(page)
    results = [
        Result(
            "login page: verification token",
            pages.request_token(page) is not None,
            "input __RequestVerificationToken",
        )
    ]
    for field in ("Username", "Password"):
        results.append(
            Result(
                f"login page: field {field}",
                document.find("input", attrs={"name": field}) is not None,
                f"input name={field}",
            )
        )
    return results


async def _check() -> list[Result]:
    results: list[Result] = []
    jar = aiohttp.CookieJar()
    async with aiohttp.ClientSession(
        cookie_jar=jar, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT
    ) as session:
        async with session.get(const.LOGIN_PAGE, allow_redirects=False) as resp:
            body = await resp.text()
            results.append(
                Result(
                    "login page: HTTP 200", resp.status == 200, f"HTTP {resp.status}"
                )
            )
        if resp.status == 200:
            results.extend(_login_form(body))

        # Without a session, protected pages must send the visitor to the sign-in page.
        # The integration relies on that to tell an expired session (redirect) from a
        # page the account has no access to (HTTP 403).
        for name, url in (
            ("welcome page", const.HOME_URL),
            ("care schedule", const.CARE_URL),
            ("scoreboard", const.SCOREBOARD_URL),
        ):
            async with session.get(url, allow_redirects=False) as resp:
                await resp.read()
                location = resp.headers.get("Location", "")
            results.append(
                Result(
                    f"{name}: redirect to sign-in without a session",
                    resp.status in (301, 302, 303, 401),
                    f"HTTP {resp.status}"
                    + (" to auth.vklass.se" if "auth.vklass.se" in location else ""),
                )
            )
    return results


def main() -> int:
    try:
        results = asyncio.run(_check())
    except (aiohttp.ClientError, TimeoutError) as err:
        print(f"::error::Could not reach Vklass: {type(err).__name__}")
        return 1
    failed = 0
    for result in results:
        mark = "ok  " if result.ok else "FAIL"
        print(f"{mark} {result.name} ({result.detail})")
        if not result.ok:
            failed += 1
            print(f"::error::{result.name} ({result.detail})")
    print(f"{len(results) - failed}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
