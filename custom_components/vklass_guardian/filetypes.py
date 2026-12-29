"""File types of attachments: MIME types, and a check that a download is the file it claims to be.

A sign-in or error page answered with HTTP 200 must never be saved as an attachment.
mimetypes.guess_type is avoided: it reads system files the first time it is used.
"""

from __future__ import annotations

from typing import Final

MIME_TYPES: Final[dict[str, str]] = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "txt": "text/plain",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "ppt": "application/vnd.ms-powerpoint",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "csv": "text/csv",
    "json": "application/json",
    # Served on Home Assistant's own address: a page or XML there could run scripts, so these
    # are shown as plain text (with nosniff, which Home Assistant sends)
    "html": "text/plain",
    "htm": "text/plain",
    "xml": "text/plain",
}

_ZIP: Final = (b"PK\x03\x04",)
_OLE: Final = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)

# How the known file types begin
SIGNATURES: Final[dict[str, tuple[bytes, ...]]] = {
    "pdf": (b"%PDF",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "gif": (b"GIF87a", b"GIF89a"),
    "webp": (b"RIFF",),
    "docx": _ZIP,
    "xlsx": _ZIP,
    "pptx": _ZIP,
    "doc": _OLE,
    "xls": _OLE,
    "ppt": _OLE,
}

# Vklass converts uploaded images: a .jpeg or .gif link can answer with a PNG. Any image
# signature is accepted for an image extension.
_IMAGE_EXTENSIONS: Final = frozenset({"png", "jpg", "jpeg", "gif", "webp"})
_ANY_IMAGE: Final = tuple(
    sig for ext in ("png", "jpg", "gif", "webp") for sig in SIGNATURES[ext]
)

# Types a file may be served as without being a page
_TEXT_EXTENSIONS: Final = frozenset({"txt", "html", "htm", "csv", "json", "xml"})
_PAGE_TYPES: Final = ("text/html", "application/xhtml+xml", "application/json")


def mime_type(ext: str) -> str:
    return MIME_TYPES.get(ext.lower(), "application/octet-stream")


def actual_mime_type(ext: str, head: bytes) -> str:
    """The MIME type of a downloaded file: for images by its first bytes, else by its extension.

    Vklass can answer a .jpeg link with a PNG. Readers such as AI Task models may refuse a
    file whose declared type does not match its content.
    """
    if ext.lower() in _IMAGE_EXTENSIONS:
        for image_ext in ("png", "jpg", "gif", "webp"):
            if head.startswith(SIGNATURES[image_ext]):
                return MIME_TYPES[image_ext]
    return mime_type(ext)


def incomplete(ext: str, content: bytes) -> bool:
    """Whether a file is cut off. A PDF ends with %%EOF (maybe followed by whitespace).

    A download that stopped halfway still starts with %PDF, so the end is checked too.
    """
    return ext.lower() == "pdf" and b"%%EOF" not in content[-2048:]


def content_problem(ext: str, content_type: str | None, content: bytes) -> str | None:
    """Why the content is not the file its extension promises, or None if it looks right.

    The answer names only types, never content, so it can be logged.
    """
    ext = ext.lower()
    declared = (content_type or "").split(";", 1)[0].strip().lower()
    if ext not in _TEXT_EXTENSIONS:
        if declared in _PAGE_TYPES:
            return f"got {declared} instead of a file"
        head = content[:512].lstrip().lower()
        if head.startswith((b"<!doctype html", b"<html")):
            return "got an HTML page instead of a file"
    signatures = _ANY_IMAGE if ext in _IMAGE_EXTENSIONS else SIGNATURES.get(ext)
    if signatures is not None and not content.startswith(signatures):
        return f"does not look like a .{ext} file"
    return None
