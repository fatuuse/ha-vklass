"""Slow answers and odd data must end as the integration's own errors. Invented data only."""

from __future__ import annotations

import importlib
import pathlib
import sys
import types
from datetime import datetime

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = "vklass_under_test"
if PKG not in sys.modules:
    _pkg = types.ModuleType(PKG)
    _pkg.__path__ = [str(ROOT / "custom_components" / "vklass_guardian")]
    sys.modules[PKG] = _pkg
api = importlib.import_module(f"{PKG}.api")
summaries = importlib.import_module(f"{PKG}.summaries")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _fakeaio import FakeResp, FakeSession

FILE_URL = "https://files.vklass.se/ded21ca3-709f-42f7-9373-6c5dc15ad576.pdf"


def _timing_out(method: str, url: str, **kw: object) -> FakeResp:
    # aiohttp's total timeout: a plain TimeoutError, not an aiohttp.ClientError
    raise TimeoutError


async def test_a_page_that_times_out_is_a_connection_error() -> None:
    """Else the refresh fails outright and the entities lose their last data."""
    client = api.VklassClient(FakeSession(_timing_out), cookie="test-cookie")  # type: ignore[arg-type]
    with pytest.raises(api.VklassConnectionError):
        await client.get_scoreboard()


async def test_a_sign_in_that_times_out_is_a_connection_error() -> None:
    client = api.VklassClient(  # type: ignore[arg-type]
        FakeSession(_timing_out), "test-user", "test-pass", paced=False
    )
    with pytest.raises(api.VklassConnectionError):
        await client.login()


async def test_an_attachment_that_times_out_is_a_connection_error() -> None:
    session = FakeSession(_timing_out)
    client = api.VklassClient(session, cookie="test-cookie", file_session=session)  # type: ignore[arg-type]
    with pytest.raises(api.VklassConnectionError):
        await client.download_file(FILE_URL, 1_000_000)


async def test_a_calendar_answer_that_is_not_a_list_is_a_connection_error() -> None:
    """One child's calendar then keeps its last data, instead of the whole refresh failing."""
    session = FakeSession(lambda m, u, **kw: FakeResp(status=200, text='{"error": 1}'))
    client = api.VklassClient(session, cookie="test-cookie")  # type: ignore[arg-type]
    with pytest.raises(api.VklassConnectionError):
        await client.get_calendar(222)


def test_calendar_items_skip_entries_that_are_not_objects() -> None:
    items = api._calendar_items(
        ["x", {"start": "2026-12-14 08:00", "end": "2026-12-14 09:00", "title": "Ma"}]
    )
    assert [i["title"] for i in items] == ["Ma"]


def test_news_with_odd_files_and_children_is_still_read() -> None:
    entry = api._news_entry(
        {"id": 1, "title": "T", "files": ["x", {"url": "/f.pdf"}], "children": ["x"]}
    )
    assert len(entry["files"]) == 1
    assert entry["children"] == []


def test_an_all_day_event_is_not_the_next_lesson() -> None:
    """A study day would otherwise stand first at 00:00 and swallow every lesson that day."""
    events = [
        {
            "category": "event",
            "cancelled": False,
            "all_day": True,
            "start": "2026-12-14T00:00:00",
            "end": "2026-12-15T00:00:00",
            "title": "Studiedag",
        },
        {
            "category": "lecture",
            "cancelled": False,
            "all_day": False,
            "start": "2026-12-14T09:00:00",
            "end": "2026-12-14T10:00:00",
            "title": "Matematik",
        },
    ]
    block = summaries.summarize_calendar(events, datetime(2026, 12, 14, 8))[
        "next_event"
    ]
    assert block["title"] == "09:00 Matematik"
    assert block["conflict"] is False


def test_at_school_only_while_checked_in_today() -> None:
    today = datetime(2026, 12, 14).date()
    yesterday = datetime(2026, 12, 13).date()
    assert summaries.at_school("Incheckad (08:12)", today, today) is True
    # Yesterday's check-in that nobody checked out must not last the night
    assert summaries.at_school("Incheckad (08:12)", yesterday, today) is False
    assert summaries.at_school("Utcheckad (16:05)", today, today) is False
    assert summaries.at_school("Ej närvarande", today, today) is False
    # No attendance on the page at all (no care): nothing known
    assert summaries.at_school(None, today, today) is None


def test_text_attachments_get_a_type_that_never_runs_as_a_page() -> None:
    filetypes = importlib.import_module(f"{PKG}.filetypes")
    assert filetypes.mime_type("csv") == "text/csv"
    assert filetypes.mime_type("json") == "application/json"
    # On Home Assistant's own address: shown as text, never run
    for ext in ("html", "htm", "xml"):
        assert filetypes.mime_type(ext) == "text/plain"


def test_contact_confirmation_is_told_from_an_expired_session() -> None:
    ask = api.asks_for_contact_confirmation
    assert ask("https://custodian.vklass.se/Account/Settings")
    assert ask("/Account/Settings/")
    assert ask("https://custodian.vklass.se/#/Account/Settings")
    # The login page with the settings page as return address: an expired session
    assert not ask("https://auth.vklass.se/credentials?ReturnUrl=%2FAccount%2FSettings")
    assert not ask("https://auth.vklass.se/credentials")


async def test_redirect_to_settings_asks_to_confirm_and_never_signs_in() -> None:
    """Signing in again would not help: Vklass shows nothing else until they are confirmed."""
    session = FakeSession(
        lambda m, u, **kw: FakeResp(
            status=302,
            headers={"Location": "https://custodian.vklass.se/#/Account/Settings"},
        )
    )
    client = api.VklassClient(session, "test-user-contact", "pw", paced=False)  # type: ignore[arg-type]
    client._authenticated = True
    with pytest.raises(api.VklassContactConfirmationError):
        await client.get_scoreboard()
    assert all("credentials" not in c["url"] for c in session.calls)
