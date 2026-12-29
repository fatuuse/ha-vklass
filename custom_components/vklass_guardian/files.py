"""Attachments from Vklass: downloaded on demand and kept in a small cache on disk.

Files on files.vklass.se need the Vklass session, so they are fetched through the integration's
client, only when someone opens one (media browser, AI Task, a link in a notification). They are
kept in Home Assistant's cache folder, not in the media folder, named by Vklass' own file id.

A file is kept for ATTACHMENT_MAX_AGE, or until the cache passes ATTACHMENT_CACHE_MAX_BYTES (both
can be changed in the options). A file
that was removed is downloaded again when it is opened, as long as its link is known: the index
keeps the name and link of every file seen in the news and assignments for the same time.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import re
import shutil
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final, TypedDict

from . import clock
from .api import FILE_URL_RE, VklassConnectionError, short_file_key
from .const import (
    ATTACHMENT_CACHE_MAX_BYTES,
    ATTACHMENT_MAX_AGE,
    ATTACHMENT_MAX_BYTES,
    DOMAIN,
)
from .filetypes import actual_mime_type, mime_type

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .api import VklassClient
    from .models import NewsFile, VklassData

_LOGGER = logging.getLogger(__name__)

INDEX_FILE: Final = "index.json"
PART_SUFFIX: Final = ".part"
# A part file older than this is from an aborted download: no download takes this long
PART_MAX_AGE: Final = 600.0
# "2026-12" from a date or date-time such as "2026-12-18T08:00:00"
_MONTH_RE: Final = re.compile(r"^(\d{4}-\d{2})-(\d{2})")


class CacheState(StrEnum):
    """Whether a file can be served from the cache."""

    FRESH = "fresh"
    EXPIRED = "expired"
    MISSING = "missing"


@dataclass(frozen=True, slots=True)
class CacheStats:
    """The cache after a clean-up, for the debug log."""

    removed: int
    files: int
    bytes: int
    links: int


class FileNotKnownError(Exception):
    """The key is not an attachment the integration has seen."""


class AttachmentStoreError(VklassConnectionError):
    """A downloaded file could not be written to the cache (disk full, read-only)."""


@dataclass(frozen=True, slots=True)
class FileRef:
    """One attachment: Vklass' file id and extension, its name and link."""

    guid: str
    ext: str
    name: str
    url: str
    # Where it was attached: "news-<id>" or "assignment-<id>", and that item's title
    source: str = ""
    source_title: str = ""
    # The news article's or assignment's month, "2026-12": the folder in the media browser
    month: str = ""
    # Its day of the month, "18": the start of the file's title in the media browser
    day: str = ""
    # The child's first name when the file concerns one child only, else ""
    child: str = ""

    @property
    def key(self) -> str:
        """Name in the cache and in media source ids: hex digits, dashes and the extension."""
        return f"{self.guid}.{self.ext}"

    @property
    def mime_type(self) -> str:
        return mime_type(self.ext)

    @property
    def browse_title(self) -> str:
        """ "18_Alex_Julbrev.pdf" for one child, else "18_Julbrev.pdf"; the name if no day."""
        if not self.day:
            return self.name
        if self.child:
            return f"{self.day}_{self.child}_{self.name}"
        return f"{self.day}_{self.name}"


def month_of(value: object) -> str:
    """ "2026-12" from an ISO date or date-time, else ""."""
    match = _MONTH_RE.match(value) if isinstance(value, str) else None
    return match.group(1) if match else ""


def day_of(value: object) -> str:
    """ "18" from an ISO date or date-time, else ""."""
    match = _MONTH_RE.match(value) if isinstance(value, str) else None
    return match.group(2) if match else ""


def file_ref(
    url: object,
    name: object,
    source: str = "",
    source_title: object = "",
    month: str = "",
    day: str = "",
    child: str = "",
) -> FileRef | None:
    """A FileRef for a link to files.vklass.se, else None."""
    if not isinstance(url, str):
        return None
    match = FILE_URL_RE.match(url)
    if match is None:
        return None
    guid, ext = match.group(1).lower(), match.group(2).lower()
    shown = name.strip() if isinstance(name, str) and name.strip() else f"{guid}.{ext}"
    title = source_title if isinstance(source_title, str) else ""
    return FileRef(guid, ext, shown, url, source, title, month, day, child)


def known_files(data: VklassData | None) -> dict[str, FileRef]:
    """The attachments of the current news and of the children's assignments, by key.

    A file that concerns one child only carries that child's first name (see FileRef.child).
    """
    found: dict[str, FileRef] = {}
    children_of: dict[str, set[str]] = {}
    if data is None:
        return found

    def add(ref: FileRef | None, children: set[str]) -> None:
        if ref is None:
            return
        found.setdefault(ref.key, ref)
        children_of.setdefault(ref.key, set()).update(children)

    for article in data.news:
        names = {first_name(n) for n in article.get("children") or []} - {""}
        for file in article.get("files") or []:
            add(
                file_ref(
                    file.get("url"),
                    file.get("name"),
                    f"news-{article.get('id')}",
                    article.get("title"),
                    month_of(article.get("publish_date")),
                    day_of(article.get("publish_date")),
                ),
                names,
            )
    for child in data.children.values():
        names = {first_name(child.name)} - {""}
        for item in child.calendar_events:
            for file in item.get("files") or []:
                add(
                    file_ref(
                        file.get("url"),
                        file.get("name"),
                        f"assignment-{item.get('id')}",
                        item.get("title"),
                        month_of(item.get("start")),
                        day_of(item.get("start")),
                    ),
                    names,
                )
    return {
        key: dataclasses.replace(ref, child=next(iter(children_of[key])))
        if len(children_of[key]) == 1
        else ref
        for key, ref in found.items()
    }


def first_name(name: object) -> str:
    """The first word of a child's name, "" if none."""
    return name.split()[0] if isinstance(name, str) and name.split() else ""


def add_media_ids(files: Iterable[NewsFile], entry_id: str) -> None:
    """Add media_content_id and media_content_type to attachments on files.vklass.se."""
    for file in files:
        ref = file_ref(file.get("url"), file.get("name"))
        if ref is not None:
            file["media_content_id"] = media_content_id(entry_id, ref.key)
            file["media_content_type"] = ref.mime_type


def cache_directory(hass: HomeAssistant, entry_id: str) -> Path:
    """The entry's folder in Home Assistant's cache folder: <config>/.cache/vklass_guardian/<entry_id>.

    Built from config.path, because Config.cache_path only exists in newer Home Assistant.
    """
    return Path(hass.config.path(".cache", DOMAIN, entry_id))


def media_content_id(entry_id: str, key: str) -> str:
    return f"media-source://{DOMAIN}/{entry_id}/{key}"


def file_view_path(entry_id: str, key: str) -> str:
    return f"/api/{DOMAIN}/file/{entry_id}/{key}"


class _IndexEntry(TypedDict, total=False):
    name: str
    url: str
    seen: float
    source: str
    source_title: str
    month: str
    day: str
    child: str


def _seen(entry: object) -> float:
    """When an index entry was last seen; 0 for a damaged value, so it is dropped."""
    value = entry.get("seen", 0) if isinstance(entry, dict) else 0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


class AttachmentCache:
    """The files on disk and the index of known links. Blocking: call it from an executor."""

    def __init__(
        self,
        directory: Path,
        max_age: timedelta = ATTACHMENT_MAX_AGE,
        max_bytes: int = ATTACHMENT_CACHE_MAX_BYTES,
    ) -> None:
        self.directory = directory
        self._max_age = max_age.total_seconds()
        self._max_bytes = max_bytes
        self.max_days = max_age.days
        # The index is read, changed and written back from several executor threads at once
        # (a refresh, a download from the file view, the clean-up): one at a time
        self._index_lock = threading.Lock()

    @property
    def _index_path(self) -> Path:
        return self.directory / INDEX_FILE

    def _read_index(self) -> dict[str, _IndexEntry]:
        try:
            index = json.loads(self._index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return index if isinstance(index, dict) else {}

    def _write_index(self, index: dict[str, _IndexEntry]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        temp = self._index_path.with_name(INDEX_FILE + PART_SUFFIX)
        temp.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, self._index_path)

    def remember(self, refs: Iterable[FileRef]) -> None:
        """Note the name and link of files seen now, so they can be fetched again later."""
        refs = list(refs)
        if not refs:
            return
        with self._index_lock:
            self._remember(refs)

    def _remember(self, refs: list[FileRef]) -> None:
        index = self._read_index()
        now = time.time()
        for ref in refs:
            index[ref.key] = {
                "name": ref.name,
                "url": ref.url,
                "seen": now,
                "source": ref.source,
                "source_title": ref.source_title,
                "month": ref.month,
                "day": ref.day,
                "child": ref.child,
            }
        self._write_index(index)

    @staticmethod
    def _ref(key: str, entry: object) -> FileRef | None:
        if not isinstance(entry, dict):
            return None
        # Entries written before 0.5.1 have no month: the month the link was last seen
        month = entry.get("month")
        if not isinstance(month, str) or not month:
            month = clock.from_timestamp(_seen(entry)).strftime("%Y-%m")
        ref = file_ref(
            entry.get("url"),
            entry.get("name"),
            str(entry.get("source") or ""),
            entry.get("source_title"),
            month,
            str(entry.get("day") or ""),
            str(entry.get("child") or ""),
        )
        return ref if ref is not None and ref.key == key else None

    def lookup(self, key: str) -> FileRef | None:
        return self._ref(key, self._read_index().get(key))

    def entries(self) -> list[FileRef]:
        """Every file in the index, newest first: the attachments of the last ATTACHMENT_MAX_AGE."""
        index = self._read_index()
        newest = sorted(
            (k for k in index if isinstance(index[k], dict)),
            key=lambda k: -_seen(index[k]),
        )
        return [
            ref for key in newest if (ref := self._ref(key, index[key])) is not None
        ]

    def state(self, ref: FileRef) -> CacheState:
        try:
            age = time.time() - (self.directory / ref.key).stat().st_mtime
        except OSError:
            return CacheState.MISSING
        return CacheState.FRESH if age <= self._max_age else CacheState.EXPIRED

    def get(self, ref: FileRef) -> Path | None:
        """The cached file, if it is there and not too old."""
        if self.state(ref) is CacheState.FRESH:
            return self.directory / ref.key
        return None

    def store(self, ref: FileRef, content: bytes) -> Path:
        """Write a downloaded file. A partly written file never gets the real name."""
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / ref.key
        temp = path.with_name(ref.key + PART_SUFFIX)
        temp.write_bytes(content)
        os.replace(temp, path)
        self.remember([ref])
        return path

    def cleanup(self) -> CacheStats:
        """Remove old files, then the oldest until the cache fits, and forget old links."""
        try:
            return self._cleanup()
        except OSError as err:
            _LOGGER.debug("Attachment cache: clean-up failed: %s", err)
            return CacheStats(removed=0, files=0, bytes=0, links=0)

    def stats(self) -> CacheStats:
        """The cache now, without changing it. For diagnostics."""
        try:
            sizes = [
                path.stat().st_size
                for path in self.directory.iterdir()
                if path.is_file() and path.name != INDEX_FILE
            ]
        except OSError:
            sizes = []
        return CacheStats(
            removed=0, files=len(sizes), bytes=sum(sizes), links=len(self._read_index())
        )

    def _cleanup(self) -> CacheStats:
        if not self.directory.is_dir():
            return CacheStats(removed=0, files=0, bytes=0, links=0)
        now = time.time()
        kept: list[tuple[float, int, Path]] = []
        removed = 0
        for path in self.directory.iterdir():
            if path.name == INDEX_FILE or not path.is_file():
                continue
            stat = path.stat()
            age = now - stat.st_mtime
            # A part file is left over from an aborted download, unless one is being written now
            if path.name.endswith(PART_SUFFIX):
                # Left over from an aborted download, unless one is being written now. Never
                # counted for the size limit, so a download in progress is not removed.
                if age > PART_MAX_AGE:
                    path.unlink(missing_ok=True)
                    removed += 1
            elif age > self._max_age:
                path.unlink(missing_ok=True)
                removed += 1
            else:
                kept.append((stat.st_mtime, stat.st_size, path))
        total = sum(size for _, size, _ in kept)
        count = len(kept)
        for _, size, path in sorted(kept):
            if total <= self._max_bytes:
                break
            path.unlink(missing_ok=True)
            total -= size
            count -= 1
            removed += 1

        with self._index_lock:
            index = self._read_index()
            fresh = {
                key: entry
                for key, entry in index.items()
                if isinstance(entry, dict) and now - _seen(entry) <= self._max_age
            }
            if fresh != index:
                self._write_index(fresh)
        return CacheStats(removed=removed, files=count, bytes=total, links=len(fresh))

    def content_type(self, ref: FileRef) -> str:
        """The cached file's real MIME type (an image may be another type than its extension)."""
        try:
            with (self.directory / ref.key).open("rb") as file:
                head = file.read(16)
        except OSError:
            return ref.mime_type
        return actual_mime_type(ref.ext, head)

    def remove_all(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)


class VklassAttachments:
    """Async access to attachments, for the media source and the file view."""

    def __init__(
        self, hass: HomeAssistant, client: VklassClient, cache: AttachmentCache
    ) -> None:
        self._hass = hass
        self._client = client
        self.cache = cache
        self._known: dict[str, FileRef] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    @property
    def known(self) -> dict[str, FileRef]:
        """Attachments of the current news and assignments."""
        return self._known

    async def async_update(self, data: VklassData) -> None:
        """Take the attachments of new data and remember their links."""
        self._known = known_files(data)
        try:
            await self._hass.async_add_executor_job(
                self.cache.remember, self._known.values()
            )
        except OSError as err:
            _LOGGER.debug("Attachment cache: could not write the index: %s", err)

    async def async_remember(self, refs: Iterable[FileRef]) -> None:
        """Remember files found by a lookup outside the current data, so they can be opened."""
        try:
            await self._hass.async_add_executor_job(self.cache.remember, list(refs))
        except OSError as err:
            _LOGGER.debug("Attachment cache: could not write the index: %s", err)

    async def async_entries(self) -> list[FileRef]:
        """Attachments of the last ATTACHMENT_MAX_AGE, for the media browser."""
        return await self._hass.async_add_executor_job(self.cache.entries)

    async def async_stats(self) -> CacheStats:
        return await self._hass.async_add_executor_job(self.cache.stats)

    async def async_cleanup(self) -> CacheStats:
        stats = await self._hass.async_add_executor_job(self.cache.cleanup)
        _LOGGER.debug(
            "Attachment cache: %d file(s), %.1f MB, %d known link(s), %d removed",
            stats.files,
            stats.bytes / 1_048_576,
            stats.links,
            stats.removed,
        )
        return stats

    async def async_ref(self, key: str) -> FileRef:
        if (ref := self._known.get(key)) is not None:
            _LOGGER.debug(
                "Attachment %s: link from the current news", short_file_key(key)
            )
            return ref
        ref = await self._hass.async_add_executor_job(self.cache.lookup, key)
        if ref is not None:
            _LOGGER.debug(
                "Attachment %s: link from the cache index", short_file_key(key)
            )
            return ref
        _LOGGER.debug(
            "Attachment %s: unknown, neither in the current news nor in the last %d days",
            short_file_key(key),
            self.cache.max_days,
        )
        raise FileNotKnownError(key)

    async def async_file(self, key: str) -> tuple[FileRef, Path, str]:
        """The file on disk and its real MIME type, downloaded first if needed."""
        ref, path = await self.async_path(key)
        mime = await self._hass.async_add_executor_job(self.cache.content_type, ref)
        return ref, path, mime

    async def async_path(self, key: str) -> tuple[FileRef, Path]:
        """The file on disk, downloaded first if it is not in the cache.

        Raises FileNotKnownError for an unknown key, and the client's errors when the download fails.
        """
        ref = await self.async_ref(key)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            state = await self._hass.async_add_executor_job(self.cache.state, ref)
            if state is CacheState.FRESH:
                _LOGGER.debug(
                    "Attachment %s: served from the cache", short_file_key(key)
                )
                return ref, self.cache.directory / ref.key
            _LOGGER.debug(
                "Attachment %s: %s, downloading",
                short_file_key(key),
                "older than the cache keeps"
                if state is CacheState.EXPIRED
                else "not in the cache",
            )
            content = await self._client.download_file(ref.url, ATTACHMENT_MAX_BYTES)
            try:
                path = await self._hass.async_add_executor_job(
                    self.cache.store, ref, content
                )
            except OSError as err:
                _LOGGER.debug(
                    "Attachment %s: could not be saved in the cache: %s",
                    short_file_key(key),
                    err,
                )
                raise AttachmentStoreError(str(err)) from err
        return ref, path
