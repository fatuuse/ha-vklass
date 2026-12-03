"""Internal data models."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class AbsenceReportResult(StrEnum):
    """What happened when an absence was reported."""

    REPORTED = "reported"
    ALREADY_ABSENT = "already_absent"


@dataclass(frozen=True, slots=True)
class NewsSummary:
    """The news sensor's value and attributes, built once per refresh."""

    count: int
    articles: list[dict[str, Any]]
    latest_text: str

    def as_attributes(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "articles": self.articles,
            "latest_text": self.latest_text,
        }


@dataclass(slots=True)
class VklassData:
    """Everything one refresh fetches. The coordinator's `data`."""

    children: dict[str, dict[str, Any]]
    news: list[dict[str, Any]]
    news_summary: NewsSummary
    scoreboard: dict[str, Any]
