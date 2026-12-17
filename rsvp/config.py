"""Settings from the environment. Database settings use libpq's own PG* variables (PGHOST, PGDATABASE, ...)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime

LANGUAGES = ("he", "ru", "en")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Meal:
    id: str
    labels: dict[str, str]

    def label(self, lang: str) -> str:
        return self.labels.get(lang) or self.labels.get("en") or self.id


@dataclass(frozen=True)
class Settings:
    secret: bytes
    public_base_url: str
    deadline: datetime
    meals: tuple[Meal, ...]
    couple: dict[str, str] = field(default_factory=dict)
    when: dict[str, str] = field(default_factory=dict)
    # Language of the meal labels in the planner's export (her sheet is in Russian).
    export_language: str = "ru"

    def meal(self, meal_id: str) -> Meal | None:
        return next((m for m in self.meals if m.id == meal_id), None)

    def closed(self, now: datetime) -> bool:
        return now >= self.deadline


def _per_language(raw: str, name: str) -> dict[str, str]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{name} is not JSON: {exc}") from exc
    if not isinstance(value, dict) or not all(isinstance(v, str) for v in value.values()):
        raise ConfigError(f"{name} must be a JSON object of language to text")
    unknown = set(value) - set(LANGUAGES)
    if unknown:
        raise ConfigError(f"{name} has unknown languages: {sorted(unknown)}")
    return value


def parse_meals(raw: str) -> tuple[Meal, ...]:
    try:
        items = json.loads(raw or "[]")
    except json.JSONDecodeError as exc:
        raise ConfigError(f"RSVP_MEALS is not JSON: {exc}") from exc
    if not isinstance(items, list):
        raise ConfigError("RSVP_MEALS must be a JSON list")
    meals = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            raise ConfigError("each RSVP_MEALS entry needs a non-empty string id")
        labels = {k: v for k, v in item.items() if k in LANGUAGES and isinstance(v, str)}
        meals.append(Meal(item["id"], labels))
    ids = [m.id for m in meals]
    if len(ids) != len(set(ids)):
        raise ConfigError("RSVP_MEALS ids must be unique")
    return tuple(meals)


def from_env(env: dict[str, str] | None = None) -> Settings:
    env = dict(os.environ if env is None else env)
    secret = env.get("RSVP_SECRET", "")
    if len(secret) < 32:
        raise ConfigError("RSVP_SECRET must be set, at least 32 characters")
    base = env.get("RSVP_PUBLIC_BASE_URL", "").rstrip("/")
    if not base.startswith("https://") and not base.startswith("http://"):
        raise ConfigError("RSVP_PUBLIC_BASE_URL must be an http(s) URL")
    try:
        deadline = datetime.fromisoformat(env.get("RSVP_DEADLINE", ""))
    except ValueError as exc:
        raise ConfigError("RSVP_DEADLINE must be an ISO 8601 time with an offset") from exc
    if deadline.tzinfo is None:
        raise ConfigError("RSVP_DEADLINE needs a UTC offset, for example 2027-05-05T23:59:00+03:00")
    export_language = env.get("RSVP_EXPORT_LANGUAGE", "ru")
    if export_language not in LANGUAGES:
        raise ConfigError(f"RSVP_EXPORT_LANGUAGE must be one of {LANGUAGES}")
    return Settings(
        secret=secret.encode(),
        public_base_url=base,
        deadline=deadline,
        meals=parse_meals(env.get("RSVP_MEALS", "")),
        couple=_per_language(env.get("RSVP_COUPLE", ""), "RSVP_COUPLE"),
        when=_per_language(env.get("RSVP_WHEN", ""), "RSVP_WHEN"),
        export_language=export_language,
    )
