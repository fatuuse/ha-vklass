"""Test downloading a Vklass attachment step by step, outside Home Assistant.

Needs only Python 3 (no packages):

    python scripts/file_check.py "https://files.vklass.se/<guid>.pdf"

Username and password are asked for (or read from VKLASS_USERNAME / VKLASS_PASSWORD).
Only HTTP status, server and cookie NAMES are printed: never cookie values, never page content.
Nothing is saved to disk.

Options:
    --plain     send the sign-in redirect without browser navigation headers
    --skip      do not follow the sign-in redirect at all (how the integration used to work)
    --firefox   use the Firefox User-Agent from the browser HAR instead of Chrome
"""

from __future__ import annotations

import getpass
import http.cookiejar
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from email.message import Message

LOGIN_PAGE = "https://auth.vklass.se/credentials"
LOGIN_SIGNIN = f"{LOGIN_PAGE}/signin"
BASE_URL = "https://custodian.vklass.se"
CHROME = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
FIREFOX = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:146.0) Gecko/20100101 Firefox/146.0"
)
NAVIGATION = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "sv-SE,sv;q=0.8,en-US;q=0.5,en;q=0.3",
    "Referer": "https://auth.vklass.se/",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
    "Sec-Fetch-User": "?1",
}
FILE_HEADERS = {
    "Referer": f"{BASE_URL}/",
    "Accept": "*/*",
    "Sec-Fetch-Site": "same-site",
    "Sec-Fetch-Mode": "no-cors",
}
TOKEN_RE = re.compile(
    r'name="__RequestVerificationToken"[^>]*value="([^"]+)"'
    r'|value="([^"]+)"[^>]*name="__RequestVerificationToken"'
)
FILE_RE = re.compile(r"^https://files\.vklass\.se/[0-9a-fA-F-]{36}\.\w{1,8}$")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Return redirects as they are, like allow_redirects=False."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self, agent: str) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.agent = agent
        self.plain = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), NoRedirect()
        )
        self.follow = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )

    def names(self, url: str) -> str:
        host = urllib.parse.urlparse(url).hostname or ""
        found = sorted(
            {
                c.name
                for c in self.jar
                if host == c.domain.lstrip(".") or host.endswith(c.domain)
            }
        )
        return ", ".join(found) or "none"

    def get(
        self,
        label: str,
        url: str,
        headers: dict[str, str],
        *,
        data: dict[str, str] | None = None,
        redirects: bool = False,
    ) -> tuple[int, Message, bytes]:
        body = urllib.parse.urlencode(data).encode() if data else None
        req = urllib.request.Request(
            url, data=body, headers={"User-Agent": self.agent, **headers}
        )
        opener = self.follow if redirects else self.plain
        try:
            with opener.open(req, timeout=30) as resp:
                status, head, content = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as err:
            status, head, content = err.code, err.headers, err.read()
        set_names = sorted(
            {v.split("=", 1)[0] for v in head.get_all("Set-Cookie") or []}
        )
        location = head.get("Location", "")
        where = f" -> {location.split('?')[0][:60]}" if location else ""
        print(
            f"{label:<22} HTTP {status} from {head.get('Server', '?')}{where}\n"
            f"{'':<22} set: {', '.join(set_names) or 'none'}"
        )
        return status, head, content


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    if len(args) != 1 or not FILE_RE.match(args[0]):
        print(__doc__)
        return 2
    file_url = args[0]
    username = os.environ.get("VKLASS_USERNAME") or input("Username: ")
    password = os.environ.get("VKLASS_PASSWORD") or getpass.getpass("Password: ")
    client = Client(FIREFOX if "--firefox" in flags else CHROME)

    _, _, page = client.get("1 login page", LOGIN_PAGE, NAVIGATION)
    match = TOKEN_RE.search(page.decode("utf-8", "replace"))
    if not match:
        print("No verification token on the login page")
        return 1
    status, head, _ = client.get(
        "2 sign in",
        LOGIN_SIGNIN,
        {**NAVIGATION, "Origin": "https://auth.vklass.se"},
        data={
            "__RequestVerificationToken": match.group(1) or match.group(2),
            "Username": username,
            "Password": password,
            "RememberMe": "false",
        },
    )
    if status != 302:
        print("Sign-in failed (wrong username or password?)")
        return 1

    location = head.get("Location", "")
    if "--skip" not in flags and location:
        target = urllib.parse.urljoin(LOGIN_SIGNIN, location)
        print(f"{'':<22} sending to redirect: {client.names(target)}")
        client.get(
            "3 sign-in redirect", target, {} if "--plain" in flags else NAVIGATION
        )

    client.get("4 custodian page", f"{BASE_URL}/Home/Welcome/", {}, redirects=True)

    print(f"{'':<22} sending to files: {client.names(file_url)}")
    status, head, body = client.get("5 file", file_url, FILE_HEADERS)
    kind = head.get("Content-Type", "?")
    print(f"{'':<22} {len(body)} bytes, {kind}, starts with {body[:5]!r}")
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main())
