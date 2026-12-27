"""Shared fixtures for the offline tests."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from datetime import datetime

import pytest


@pytest.fixture(autouse=True)
def reset_login_pacing() -> Iterator[None]:
    """Sign-in pacing is kept for the whole run, so each test starts without it."""
    for module in list(sys.modules.values()):
        for name in ("_LOGIN_PACING", "_LAST_GOOD_LOGIN"):
            state = getattr(module, name, None)
            if isinstance(state, dict) and module.__name__.endswith(".api"):
                state.clear()
    yield


@pytest.fixture(autouse=True)
def clock_in_system_zone() -> Iterator[None]:
    """The tests build dates with date.today(): use the system's zone for "now".

    test_timezone.py sets Home Assistant's zone itself, apart from the system's.
    """
    zone = datetime.now().astimezone().tzinfo
    clocks = [
        m
        for name, m in list(sys.modules.items())
        if name.endswith(".clock") and hasattr(m, "set_time_zone")
    ]
    previous = [c.zone() for c in clocks]
    for clock in clocks:
        clock.set_time_zone(zone)
    yield
    for clock, old in zip(clocks, previous, strict=True):
        clock.set_time_zone(old)
