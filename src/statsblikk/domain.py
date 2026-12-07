"""Core immutable domain types for Statsblikk.

`SourceItem.source_text` exists only in memory during collection and AI summarization. It is hashed via
`source_hash()` for change detection and must never be written to the committed git data store.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import NewType

ItemId = NewType("ItemId", str)


def item_id(stream: str, native: str) -> ItemId:
    return ItemId(f"{stream}:{native}")


class Stage(StrEnum):
    HORING = "horing"
    PROPOSISJON = "proposisjon"
    MELDING = "melding"
    STATSRAD = "statsrad"

    @property
    def label(self) -> str:
        return _STAGE_LABELS[self]


_STAGE_LABELS = {
    Stage.HORING: "Høring",
    Stage.PROPOSISJON: "Lovforslag / proposisjon",
    Stage.MELDING: "Stortingsmelding",
    Stage.STATSRAD: "Vedtatt i statsråd",
}
assert _STAGE_LABELS.keys() == set(Stage), "every stage needs a label"


class Significance(StrEnum):
    MAJOR = "major"
    NORMAL = "normal"
    MINOR = "minor"


class Status(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    PUBLISHED = "published"


@dataclass(frozen=True, slots=True)
class SourceItem:
    """One collected item from regjeringen.no. `source_text` is ephemeral and never persisted to git."""

    id: ItemId
    stage: Stage
    title: str
    ministry: str
    url: str
    published: date | None
    deadline: date | None
    status: Status
    source_text: str
    pdf_url: str | None = None
    section: str = ""
    related_urls: tuple[tuple[str, str], ...] = ()

    @property
    def stream(self) -> str:
        return self.id.split(":", 1)[0]

    def source_hash(self) -> str:
        """Content fingerprint used to decide whether an item needs (re-)summarization."""
        payload = {
            "id": self.id,
            "stage": self.stage.value,
            "title": self.title,
            "ministry": self.ministry,
            "published": self.published.isoformat() if self.published else None,
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "status": self.status.value,
            "section": self.section,
            "source_text": self.source_text,
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(canonical.encode()).hexdigest()

    def is_open_horing(self, on: date) -> bool:
        return self.stage is Stage.HORING and self.status is Status.OPEN and (
            self.deadline is None or self.deadline >= on
        )

    def metadata_dict(self) -> dict[str, object]:
        """Public-safe metadata suitable for committing to git (excludes `source_text`)."""
        return {
            "id": self.id,
            "stage": self.stage.value,
            "title": self.title,
            "ministry": self.ministry,
            "url": self.url,
            "published": self.published.isoformat() if self.published else None,
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "status": self.status.value,
            "section": self.section,
            "source_hash": self.source_hash(),
            "related": [{"title": title, "url": url} for title, url in self.related_urls],
        }


@dataclass(frozen=True, slots=True)
class Summary:
    plain_title: str
    what: str
    who: str
    topics: tuple[str, ...]
    significance: Significance
    significance_reason: str
    uncertain: bool
    model: str
    prompt_version: str = ""
    manual: bool = False


_MONTHS = (
    "januar februar mars april mai juni juli august september oktober november desember"
).split()


def long_date(day: date) -> str:
    return f"{day.day}. {_MONTHS[day.month - 1]} {day.year}"


def short_date(day: date) -> str:
    return f"{day.day:02d}.{day.month:02d}.{day.year}"


def iso_week_key(day: date) -> str:
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"
