"""Test the Vklass BankID / Freja eID login step by step, outside Home Assistant.

Needs only Python 3 (no packages):

    python scripts/eid_check.py --org 211 --method freja
    python scripts/eid_check.py --org 211 --method bankid

The personal identity number is asked for (not echoed) and only sent to Vklass.
Only HTTP status, Vklass' own status text and cookie NAMES are printed: never cookie values,
tokens or page content. Nothing is saved to disk.

For BankID, open the BankID app on your phone yourself ("Mobilt BankID" asks to identify)
or note that the QR code is not shown: the test is whether the calls answer 200 or 403.

Options:
    --plain     send the status calls without the browser's Sec-Fetch headers
"""

from __future__ import annotations

import argparse
import getpass
import html
import http.cookiejar
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

AUTH = "https://auth.vklass.se"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:146.0) Gecko/20100101 Firefox/146.0"
INPUT_RE = re.compile(r"<input\b[^>]*>", re.IGNORECASE)
ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')
REFERENCE_RE = re.compile(r"reference:\s*'([^']+)'")
QR_RE = re.compile(r"qrContext:\s*'([^']+)'")
RETURN_RE = re.compile(r"returnUrl:\s*'([^']*)'")


def inputs(page: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for tag in INPUT_RE.findall(page):
        attrs = dict(ATTR_RE.findall(tag))
        key = attrs.get("name") or attrs.get("id")
        if key:
            found[key] = html.unescape(attrs.get("value", ""))
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", type=int, required=True)
    parser.add_argument("--method", choices=("bankid", "freja"), required=True)
    parser.add_argument("--plain", action="store_true")
    args = parser.parse_args()
    ssn = getpass.getpass("Personnummer (ÅÅÅÅMMDD-NNNN): ").strip()

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def names() -> list[str]:
        return sorted(cookie.name for cookie in jar)

    def call(
        url: str, data: dict[str, str] | None, headers: dict[str, str]
    ) -> tuple[int, str]:
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        request = urllib.request.Request(
            url, data=body, headers={"User-Agent": UA, **headers}
        )
        try:
            with opener.open(request, timeout=20) as resp:
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            return err.code, ""

    base = f"{AUTH}/{args.method}"
    nav = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": f"{AUTH}/",
    }
    status, page = call(f"{base}/initiate?org={args.org}", None, nav)
    print(f"GET  initiate: HTTP {status}, cookies {names()}")
    form = inputs(page)
    form["SSN"] = ssn
    form["RememberSsn"] = "false"
    status, page = call(
        f"{base}/initiate",
        form,
        {**nav, "Origin": AUTH, "Content-Type": "application/x-www-form-urlencoded"},
    )
    reference = REFERENCE_RE.search(page)
    token = inputs(page).get("requestToken")
    print(
        f"POST initiate: HTTP {status}, reference {'yes' if reference else 'NO'}, "
        f"requestToken {'yes' if token else 'NO'}, cookies {names()}"
    )
    if not reference or not token:
        return 1
    qr = QR_RE.search(page)
    return_url = RETURN_RE.search(page)
    ajax = {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "RequestVerificationToken": token,
        "X-Requested-With": "XMLHttpRequest",
        "Origin": AUTH,
        "Referer": f"{AUTH}/",
    }
    if not args.plain:
        ajax |= {
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
        }

    for attempt in range(1, 31):
        time.sleep(1)
        if qr:
            status, _ = call(f"{base}/qr-code", {"qrContext": qr.group(1)}, ajax)
            print(f"  qr-code: HTTP {status}")
        if attempt % 4:
            continue
        status, text = call(
            f"{base}/status",
            {
                "reference": reference.group(1),
                "returnUrl": return_url.group(1) if return_url else "",
            },
            ajax,
        )
        try:
            answer = json.loads(text) if text else {}
        except ValueError:
            answer = {}
        print(
            f"status: HTTP {status}, done {answer.get('done')}, error {answer.get('errorOccured')}, "
            f"text {answer.get('statusMessage')!r}, cookies {names()}"
        )
        if answer.get("done"):
            got = "se.vklass.authentication" in names()
            print(f"Klar. Sessionscookie {'finns' if got else 'SAKNAS'}.")
            return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
