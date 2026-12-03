"""Load remittance emails and resolve their attachments safely.

The `Attachment:` header is untrusted input. `llm.complete(images=[path])` reads the file and
uploads it, so a header such as `../../.env` must never reach it. Only a plain file name that
exists inside the remittances folder, is small, and really is an image is accepted.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from ..money import parse_date
from datetime import date

MAX_EMAIL_BYTES = 200_000
MAX_IMAGE_BYTES = 5 * 2**20
MAX_EMAILS = 20_000
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,120}\.(?:jpe?g|png)$", re.I)
_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")


@dataclass
class Email:
    id: str
    sender: str
    date: date | None
    body: str
    attachment: str | None      # absolute, validated path or None


def safe_attachment(folder: str, name: str) -> str | None:
    name = (name or "").strip()
    if not _SAFE_NAME.match(name) or os.path.basename(name) != name:
        return None
    root = os.path.realpath(folder)
    path = os.path.realpath(os.path.join(root, name))
    if os.path.dirname(path) != root or not os.path.isfile(path):
        return None
    if os.path.getsize(path) > MAX_IMAGE_BYTES:
        return None
    with open(path, "rb") as f:
        head = f.read(8)
    return path if any(head.startswith(m) for m in _MAGIC) else None


def load_emails(folder: str) -> list[Email]:
    if not os.path.isdir(folder):
        return []
    out = []
    for name in sorted(os.listdir(folder))[:MAX_EMAILS]:
        if not name.lower().endswith(".txt"):
            continue
        path = os.path.join(folder, name)
        if not os.path.isfile(path) or os.path.getsize(path) > MAX_EMAIL_BYTES:
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        head, _, body = text.partition("\n\n")
        headers = {}
        for line in head.splitlines():
            k, sep, v = line.partition(":")
            if sep:
                headers[k.strip().lower()] = v.strip()
        attachment = safe_attachment(folder, headers["attachment"]) if headers.get("attachment") else None
        out.append(Email(os.path.splitext(name)[0], headers.get("from", ""),
                         parse_date(headers.get("date", "")), body or text, attachment))
    return out
