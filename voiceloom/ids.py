"""ULID ids: every voice, generation, segment and job is addressed by one."""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import Path
from ulid import ULID

ULID_PATTERN = r"^[0-7][0-9A-HJKMNP-TV-Z]{25}$"
_ULID_RE = re.compile(ULID_PATTERN)


def new_id() -> str:
    return str(ULID())


def is_valid_id(value: object) -> bool:
    if not isinstance(value, str) or not _ULID_RE.fullmatch(value):
        return False
    try:
        ULID.from_str(value)
    except ValueError:
        return False
    return True


IdPath = Annotated[str, Path(pattern=ULID_PATTERN, description="ULID")]
