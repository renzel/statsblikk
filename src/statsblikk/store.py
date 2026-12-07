"""Git-backed partitioned JSON data store.

Stores ONLY public-safe metadata, SHA-256 `source_hash` fingerprints, and freshly written summaries
under `data/items/YYYY-MM.json`. Raw scraped HTML and document full text are NEVER written here.
"""

import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .config import Override
from .domain import ItemId, Significance, SourceItem, Stage, Status, Summary


@dataclass(frozen=True, slots=True)
class StoredItem:
    id: ItemId
    stage: Stage
    title: str
    ministry: str
    url: str
    published: date | None
    deadline: date | None
    status: Status
    section: str
    source_hash: str
    related: tuple[tuple[str, str], ...]
    first_seen: date
    updated_at: datetime
    summary: Summary | None = None

    def effective_date(self) -> date:
        return self.published or self.first_seen

    def is_open_horing(self, on: date) -> bool:
        return self.stage is Stage.HORING and self.status is Status.OPEN and (
            self.deadline is None or self.deadline >= on
        )

    def with_override(self, override: Override | None) -> StoredItem | None:
        """Apply a manual override. Returns None when hidden."""
        if override is None:
            return self
        if override.hidden:
            return None
        base = self.summary or Summary(
            plain_title=self.title,
            what="",
            who="",
            topics=("forvaltning",),
            significance=Significance.NORMAL,
            significance_reason="",
            uncertain=False,
            model="manual",
            prompt_version="manual",
            manual=True,
        )
        updated = Summary(
            plain_title=override.plain_title if override.plain_title is not None else base.plain_title,
            what=override.what if override.what is not None else base.what,
            who=override.who if override.who is not None else base.who,
            topics=override.topics if override.topics is not None else base.topics,
            significance=override.significance if override.significance is not None else base.significance,
            significance_reason=base.significance_reason,
            uncertain=False if override.what is not None else base.uncertain,
            model=base.model,
            prompt_version=base.prompt_version,
            manual=True,
        )
        return replace(self, summary=updated)

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "id": self.id,
            "stage": self.stage.value,
            "title": self.title,
            "ministry": self.ministry,
            "url": self.url,
            "published": self.published.isoformat() if self.published else None,
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "status": self.status.value,
            "section": self.section,
            "source_hash": self.source_hash,
            "related": [{"title": t, "url": u} for t, u in self.related],
            "first_seen": self.first_seen.isoformat(),
            "updated_at": self.updated_at.isoformat(timespec="seconds"),
            "summary": None,
        }
        if self.summary is not None:
            data["summary"] = {
                "plain_title": self.summary.plain_title,
                "what": self.summary.what,
                "who": self.summary.who,
                "topics": list(self.summary.topics),
                "significance": self.summary.significance.value,
                "significance_reason": self.summary.significance_reason,
                "uncertain": self.summary.uncertain,
                "model": self.summary.model,
                "prompt_version": self.summary.prompt_version,
                "manual": self.summary.manual,
            }
        return data

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> StoredItem:
        summary_raw = raw.get("summary")
        summary: Summary | None = None
        if isinstance(summary_raw, Mapping):
            summary = Summary(
                plain_title=str(summary_raw["plain_title"]),
                what=str(summary_raw["what"]),
                who=str(summary_raw["who"]),
                topics=tuple(str(t) for t in summary_raw["topics"]),
                significance=Significance(str(summary_raw["significance"])),
                significance_reason=str(summary_raw.get("significance_reason", "")),
                uncertain=bool(summary_raw.get("uncertain", False)),
                model=str(summary_raw.get("model", "")),
                prompt_version=str(summary_raw.get("prompt_version", "")),
                manual=bool(summary_raw.get("manual", False)),
            )
        related_raw = raw.get("related")
        related = (
            tuple((str(entry["title"]), str(entry["url"])) for entry in related_raw)
            if isinstance(related_raw, list)
            else ()
        )
        published = raw.get("published")
        deadline = raw.get("deadline")
        return cls(
            id=ItemId(str(raw["id"])),
            stage=Stage(str(raw["stage"])),
            title=str(raw["title"]),
            ministry=str(raw["ministry"]),
            url=str(raw["url"]),
            published=date.fromisoformat(str(published)) if published else None,
            deadline=date.fromisoformat(str(deadline)) if deadline else None,
            status=Status(str(raw["status"])),
            section=str(raw.get("section", "")),
            source_hash=str(raw["source_hash"]),
            related=related,
            first_seen=date.fromisoformat(str(raw["first_seen"])),
            updated_at=datetime.fromisoformat(str(raw["updated_at"])),
            summary=summary,
        )


@dataclass(frozen=True, slots=True)
class SourceStatus:
    ok: bool
    items: int
    error: str = ""


@dataclass(frozen=True, slots=True)
class RunRecord:
    ran_at: datetime
    sources: Mapping[str, SourceStatus]
    summarized: int
    cached: int
    failed: int
    budget_stopped: bool
    input_tokens: int
    output_tokens: int
    estimated_usd: float

    def failed_sources(self) -> tuple[str, ...]:
        return tuple(key for key, status in self.sources.items() if not status.ok)

    def to_dict(self) -> dict[str, object]:
        return {
            "ran_at": self.ran_at.isoformat(timespec="seconds"),
            "sources": {
                key: {"ok": s.ok, "items": s.items, "error": s.error} for key, s in sorted(self.sources.items())
            },
            "summarized": self.summarized,
            "cached": self.cached,
            "failed": self.failed,
            "budget_stopped": self.budget_stopped,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "estimated_usd": round(self.estimated_usd, 6),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> RunRecord:
        sources_raw = raw.get("sources")
        sources: dict[str, SourceStatus] = {}
        if isinstance(sources_raw, Mapping):
            for key, entry in sources_raw.items():
                if isinstance(entry, Mapping):
                    sources[str(key)] = SourceStatus(
                        ok=bool(entry["ok"]),
                        items=int(entry["items"]),
                        error=str(entry.get("error", "")),
                    )
        return cls(
            ran_at=datetime.fromisoformat(str(raw["ran_at"])),
            sources=sources,
            summarized=int(raw.get("summarized", 0)),
            cached=int(raw.get("cached", 0)),
            failed=int(raw.get("failed", 0)),
            budget_stopped=bool(raw.get("budget_stopped", False)),
            input_tokens=int(raw.get("input_tokens", 0)),
            output_tokens=int(raw.get("output_tokens", 0)),
            estimated_usd=float(raw.get("estimated_usd", 0.0)),
        )


def merge_source_item(
    existing: StoredItem | None,
    source: SourceItem,
    *,
    now: datetime,
    summary: Summary | None = None,
) -> StoredItem:
    """Create or update a StoredItem from an ephemeral SourceItem without ever storing `source_text`."""
    new_hash = source.source_hash()
    kept_summary = summary
    if kept_summary is None and existing is not None and existing.source_hash == new_hash:
        kept_summary = existing.summary
    return StoredItem(
        id=source.id,
        stage=source.stage,
        title=source.title,
        ministry=source.ministry,
        url=source.url,
        published=source.published,
        deadline=source.deadline,
        status=source.status,
        section=source.section,
        source_hash=new_hash,
        related=source.related_urls,
        first_seen=existing.first_seen if existing is not None else now.date(),
        updated_at=now,
        summary=kept_summary,
    )


def needs_summary(existing: StoredItem | None, source: SourceItem) -> bool:
    """True when an item is new, unsummarized, or its source content changed."""
    if existing is None or existing.summary is None:
        return True
    return existing.source_hash != source.source_hash()


@dataclass(frozen=True, slots=True)
class WeeklyBrief:
    """Short 3-4 bullet front-page briefing ("Uken på 30 sekunder"), cached by source fingerprint."""

    headline: str
    bullets: tuple[tuple[str, str], ...]  # (text, item_id)
    fingerprint: str
    generated_at: datetime
    model: str

    def to_dict(self) -> dict[str, object]:
        return {
            "headline": self.headline,
            "bullets": [{"text": text, "item_id": item_id} for text, item_id in self.bullets],
            "fingerprint": self.fingerprint,
            "generated_at": self.generated_at.isoformat(timespec="seconds"),
            "model": self.model,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> WeeklyBrief:
        bullets_raw = raw.get("bullets")
        bullets = (
            tuple((str(b["text"]), str(b.get("item_id", ""))) for b in bullets_raw)
            if isinstance(bullets_raw, list)
            else ()
        )
        return cls(
            headline=str(raw.get("headline", "")),
            bullets=bullets,
            fingerprint=str(raw.get("fingerprint", "")),
            generated_at=datetime.fromisoformat(str(raw["generated_at"])),
            model=str(raw.get("model", "")),
        )


class DataStore:
    """Partitioned JSON store under `<root>/items/YYYY-MM.json`, `<root>/runs.json`, and `<root>/brief.json`."""

    MAX_RUNS = 30

    def __init__(self, root: Path) -> None:
        self.root = root
        self.items_dir = root / "items"
        self.runs_path = root / "runs.json"
        self.brief_path = root / "brief.json"

    def load_all(self) -> dict[ItemId, StoredItem]:
        if not self.items_dir.exists():
            return {}
        loaded: dict[ItemId, StoredItem] = {}
        for path in sorted(self.items_dir.glob("*.json")):
            entries = json.loads(path.read_text(encoding="utf-8"))
            for raw in entries:
                item = StoredItem.from_dict(raw)
                loaded[item.id] = item
        return loaded

    def save_all(self, items: Mapping[ItemId, StoredItem]) -> None:
        self.items_dir.mkdir(parents=True, exist_ok=True)
        buckets: dict[str, list[StoredItem]] = {}
        for item in items.values():
            day = item.effective_date()
            key = f"{day.year:04d}-{day.month:02d}"
            buckets.setdefault(key, []).append(item)

        written: set[Path] = set()
        for key, group in sorted(buckets.items()):
            ordered = sorted(group, key=lambda i: (i.effective_date(), i.id), reverse=True)
            target = self.items_dir / f"{key}.json"
            payload = json.dumps([item.to_dict() for item in ordered], ensure_ascii=False, indent=2) + "\n"
            _atomic_write(target, payload)
            written.add(target)

        for stale in self.items_dir.glob("*.json"):
            if stale not in written:
                stale.unlink()

    def load_runs(self) -> list[RunRecord]:
        if not self.runs_path.exists():
            return []
        entries = json.loads(self.runs_path.read_text(encoding="utf-8"))
        return [RunRecord.from_dict(entry) for entry in entries]

    def latest_run(self) -> RunRecord | None:
        runs = self.load_runs()
        return runs[0] if runs else None

    def record_run(self, run: RunRecord) -> None:
        runs = [run, *self.load_runs()][: self.MAX_RUNS]
        self.root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps([r.to_dict() for r in runs], ensure_ascii=False, indent=2) + "\n"
        _atomic_write(self.runs_path, payload)

    def load_brief(self) -> WeeklyBrief | None:
        if not self.brief_path.exists():
            return None
        return WeeklyBrief.from_dict(json.loads(self.brief_path.read_text(encoding="utf-8")))

    def save_brief(self, brief: WeeklyBrief) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(brief.to_dict(), ensure_ascii=False, indent=2) + "\n"
        _atomic_write(self.brief_path, payload)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        out.write(text)
    os.replace(tmp, path)
