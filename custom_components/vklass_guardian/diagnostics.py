"""Diagnostics for Vklass.

Credentials are redacted. Child names, student ids and school ids are never included,
so the file can be attached to an issue without exposing family information.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import VklassConfigEntry
from .const import (
    DATA_COOKIE,
    DATA_KNOWN_CHILDREN,
    DATA_PASSWORD,
    DATA_SCHOOL_IDS,
    DATA_SESSION,
    DATA_USERNAME,
)

TO_REDACT = {DATA_USERNAME, DATA_PASSWORD, DATA_COOKIE, DATA_SESSION}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: VklassConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    data = coordinator.data
    stats = await coordinator.attachments.async_stats()
    # Discovered school ids are keyed by student id, so only their count is included
    # Saved school ids and children's names are keyed by student id, so only their counts are included
    config = {
        k: v
        for k, v in entry.data.items()
        if k not in (DATA_SCHOOL_IDS, DATA_KNOWN_CHILDREN)
    }

    return {
        "config": async_redact_data(config, TO_REDACT),
        "school_ids_configured": len(entry.options.get("school_ids", {})),
        "school_ids_discovered": len(entry.data.get(DATA_SCHOOL_IDS, {})),
        "children_remembered": len(entry.data.get(DATA_KNOWN_CHILDREN, {})),
        "children": [
            {
                "has_school_id": child.school_id is not None,
                "fields_with_data": sorted(
                    k
                    for k, v in asdict(child).items()
                    if v not in (None, [], {}, False, "")
                ),
            }
            for child in data.children.values()
        ],
        "news_items": len(data.news),
        "scoreboard_keys": sorted(data.scoreboard.keys()),
        # Counts only: no file names or links
        "attachments": {
            "known_now": len(coordinator.attachments.known),
            "cached_files": stats.files,
            "cached_bytes": stats.bytes,
            "known_links": stats.links,
        },
        "assignment_pages_read": len(coordinator.assignment_details),
    }
