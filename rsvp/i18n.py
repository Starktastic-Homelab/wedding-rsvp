from __future__ import annotations

import json
from datetime import datetime
from functools import cache
from importlib import resources

from .config import LANGUAGES


@cache
def strings(lang: str) -> dict[str, str]:
    if lang not in LANGUAGES:
        lang = "en"
    return json.loads(resources.files("rsvp.locales").joinpath(f"{lang}.json").read_text(encoding="utf-8"))


def pick_language(requested: str | None, default: str) -> str:
    return requested if requested in LANGUAGES else default


def format_deadline(deadline: datetime) -> str:
    # Shown in the deadline's own offset, as the couple wrote it: 05.05.2027 23:59
    return deadline.strftime("%d.%m.%Y %H:%M")
