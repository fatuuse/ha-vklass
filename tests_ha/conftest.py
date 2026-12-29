"""Fixtures for tests that run in a real Home Assistant (pytest-homeassistant-custom-component).

Vklass is never called: the API client is replaced by FakeVklassClient. Invented data only.
"""

from __future__ import annotations

import sys
from collections.abc import AsyncGenerator, Generator
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

# The repository root, so Home Assistant finds custom_components/vklass_guardian
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

pytest_plugins = "pytest_homeassistant_custom_component"

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.vklass_guardian.api import VklassNotAvailableError
from custom_components.vklass_guardian.const import (
    AUTH_PASSWORD,
    CONF_AUTH_METHOD,
    DATA_PASSWORD,
    DATA_USERNAME,
    DOMAIN,
)
from custom_components.vklass_guardian.eid import LoginMethod, Organisation

STUDENT_A = 900001
STUDENT_B = 900002
SCHOOL = 9001


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load integrations from custom_components."""


@pytest.fixture(autouse=True)
def vklass_login_page() -> Generator[None]:
    """The organisation list and login methods from auth.vklass.se, without the network."""
    with (
        patch(
            "custom_components.vklass_guardian.config_flow.eid.fetch_organisations",
            return_value=[Organisation(211, "Testkommun")],
        ),
        patch(
            "custom_components.vklass_guardian.config_flow.eid.fetch_login_methods",
            return_value={
                LoginMethod.PASSWORD,
                LoginMethod.BANKID,
                LoginMethod.FREJA,
                LoginMethod.SAML,
            },
        ),
    ):
        yield


@pytest.fixture(autouse=True)
async def stockholm_time_zone(hass: HomeAssistant) -> None:
    """Home Assistant in Europe/Stockholm, as for a Swedish user (the test default is US/Pacific).

    The runner's system clock is UTC: tests use today() below, never date.today().
    """
    await hass.config.async_set_time_zone("Europe/Stockholm")


def today() -> date:
    """Today in Home Assistant's time zone."""
    return dt_util.now().date()


def make_child(student_id: int, name: str) -> dict[str, Any]:
    return {
        "name": name,
        "id": student_id,
        "school_id": SCHOOL,
        "caretime": "07:30-16:00",
        "check": None,
        "food": {"Idag": ["Testsoppa"]},
    }


class FakeVklassClient:
    """Stands in for VklassClient. Counts calls so tests can check how often Vklass is asked."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.calls: list[str] = []
        # Set to an exception to make the welcome page fail (no network, Vklass down)
        self.fail_with: Exception | None = None
        # True for an account without care: the care pages answer HTTP 403
        self.care_forbidden = False
        # Tests may add news articles between refreshes
        self.news: list[dict[str, Any]] = []
        # Calendar items per student id, as get_calendar returns them
        self.calendar: dict[int, list[dict[str, Any]]] = {}
        # Articles only on Vklass' news page, older than the news days
        self.old_news: list[dict[str, Any]] = []
        # Tests may add or remove children between refreshes
        self.children: dict[str, dict[str, Any]] = {
            str(STUDENT_A): make_child(STUDENT_A, "Test Child A"),
            str(STUDENT_B): make_child(STUDENT_B, "Test Child B"),
        }

    async def ensure_login(self) -> None:
        self.calls.append("login")

    async def login(self) -> None:
        self.calls.append("login")

    async def get_children(
        self, known: dict[int, str] | None = None
    ) -> dict[str, dict[str, Any]]:
        self.calls.append("children")
        if self.fail_with is not None:
            raise self.fail_with
        return {key: dict(child) for key, child in self.children.items()}

    async def discover_school_ids(self, student_id: int) -> list[int]:
        self.calls.append("discover")
        return [SCHOOL]

    async def get_care_schedule(self) -> dict[int, dict[str, Any]]:
        self.calls.append("care")
        if self.care_forbidden:
            raise VklassNotAvailableError("/CareSchedule/Overview/ returned HTTP 403")
        day_iso = today().isoformat()
        day = {
            "start": "07:30",
            "end": "16:00",
            "on_leave": False,
            "closed": False,
            "message": None,
        }
        return {
            STUDENT_A: {"holidays": [], "schedule": {day_iso: day}},
            STUDENT_B: {"holidays": [], "schedule": {}},
        }

    async def get_care_days(self, monday: date) -> dict[int, dict[str, Any]]:
        self.calls.append("care_days")
        if self.care_forbidden:
            raise VklassNotAvailableError("/CareSchedule/LoadDays returned HTTP 403")
        return {}

    async def get_absences(self) -> dict[int, list[dict[str, Any]]]:
        self.calls.append("absences")
        return {}

    async def get_calendar(self, student_id: int, *args: Any) -> list[dict[str, Any]]:
        self.calls.append("calendar")
        return [dict(e) for e in self.calendar.get(student_id, [])]

    async def get_grades(self, student_id: int, school_id: int) -> dict[str, Any]:
        self.calls.append("grades")
        return {"terms": [], "subjects": {}, "merit": {}}

    async def get_courses(self, student_id: int, school_id: int) -> dict[str, Any]:
        self.calls.append("courses")
        return {"courses": []}

    async def get_scoreboard(self, *, retry: bool = True) -> dict[str, Any]:
        self.calls.append("scoreboard")
        return {"messages": 2, "notifications": 0}

    async def set_care_day(self, *args: Any) -> None:
        self.calls.append("set_care_day")

    async def get_leave_applications(self) -> dict[int, list[dict[str, Any]]]:
        self.calls.append("leave")
        return {}

    async def get_assignment_details(self, url: str) -> dict[str, Any]:
        self.calls.append("assignment_details")
        return {"assessment": None, "files": []}

    async def download_file(self, url: str, max_bytes: int) -> bytes:
        self.calls.append("download")
        return b"%PDF-test\n%%EOF"

    async def get_news(self, days: int = 7) -> list[dict[str, Any]]:
        self.calls.append("news")
        return list(self.news)

    async def get_article(self, article_id: int) -> dict[str, Any] | None:
        self.calls.append("article")
        return next((dict(a) for a in self.old_news if a.get("id") == article_id), None)

    async def get_assignment(self, assignment_id: int) -> dict[str, Any]:
        self.calls.append("assignment")
        if assignment_id != 7:
            return {"kind": None, "subject": None, "assessment": None, "files": []}
        return {"kind": "Prov", "subject": "Matematik", "assessment": None, "files": []}


def make_entry() -> MockConfigEntry:
    """A password config entry with invented credentials."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Vklass (test)",
        unique_id="test-user",
        data={
            CONF_AUTH_METHOD: AUTH_PASSWORD,
            DATA_USERNAME: "test-user",
            DATA_PASSWORD: "test-pass",
        },
    )


@pytest.fixture
async def loaded_entry(
    hass: HomeAssistant, fake_client: FakeVklassClient
) -> AsyncGenerator[MockConfigEntry]:
    """A loaded entry. Unloaded afterwards, so no timers are left running."""
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    yield entry
    if entry.state is ConfigEntryState.LOADED:
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.fixture
def fake_client() -> Generator[FakeVklassClient]:
    client = FakeVklassClient()
    with patch(
        "custom_components.vklass_guardian.coordinator.client_for_data",
        return_value=client,
    ):
        yield client
