"""Configuration loading and validation for `config/topics.toml` and `config/overrides.toml`."""

import tomllib
from collections.abc import Mapping, Set
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .domain import ItemId, Significance

type Effort = Literal["low", "medium", "high", "xhigh", "max"]
_EFFORTS: tuple[Effort, ...] = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True, slots=True)
class Topic:
    slug: str
    label: str


@dataclass(frozen=True, slots=True)
class ClaudeConfig:
    model: str
    effort: Effort
    max_chars: int
    max_run_usd: float
    usd_per_million_input: float
    usd_per_million_output: float


@dataclass(frozen=True, slots=True)
class AppConfig:
    claude: ClaudeConfig
    topics: tuple[Topic, ...]
    topic_by_slug: Mapping[str, Topic]


@dataclass(frozen=True, slots=True)
class Override:
    plain_title: str | None = None
    what: str | None = None
    who: str | None = None
    topics: tuple[str, ...] | None = None
    significance: Significance | None = None
    hidden: bool = False


def usd(cfg: ClaudeConfig, input_tokens: int, output_tokens: int) -> float:
    return (input_tokens * cfg.usd_per_million_input + output_tokens * cfg.usd_per_million_output) / 1_000_000


def load_config(path: Path) -> AppConfig:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    claude_raw = raw.get("claude")
    if not isinstance(claude_raw, dict):
        raise ValueError(f"{path}: missing [claude] section")
    effort = claude_raw.get("effort", "low")
    if effort not in _EFFORTS:
        raise ValueError(f"{path}: claude.effort must be one of {', '.join(_EFFORTS)}")
    model = claude_raw.get("model")
    if not isinstance(model, str) or not model.strip():
        raise ValueError(f"{path}: claude.model must be a non-empty string")
    max_chars = claude_raw.get("max_chars")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 500:
        raise ValueError(f"{path}: claude.max_chars must be an integer >= 500")
    max_run_usd = _nonneg_float(claude_raw.get("max_run_usd"), f"{path}: claude.max_run_usd")
    in_price = _nonneg_float(claude_raw.get("usd_per_million_input"), f"{path}: claude.usd_per_million_input")
    out_price = _nonneg_float(claude_raw.get("usd_per_million_output"), f"{path}: claude.usd_per_million_output")
    claude = ClaudeConfig(
        model=model.strip(),
        effort=effort,
        max_chars=max_chars,
        max_run_usd=max_run_usd,
        usd_per_million_input=in_price,
        usd_per_million_output=out_price,
    )

    topics_raw = raw.get("topic")
    if not isinstance(topics_raw, list) or not topics_raw:
        raise ValueError(f"{path}: must define at least one [[topic]]")
    topics: list[Topic] = []
    seen: set[str] = set()
    for entry in topics_raw:
        if not isinstance(entry, dict):
            raise ValueError(f"{path}: each [[topic]] must be a table")
        slug = entry.get("slug")
        label = entry.get("label")
        if not isinstance(slug, str) or not slug.strip() or not isinstance(label, str) or not label.strip():
            raise ValueError(f"{path}: each [[topic]] needs non-empty slug and label")
        if slug in seen:
            raise ValueError(f"{path}: duplicate topic slug {slug!r}")
        seen.add(slug)
        topics.append(Topic(slug=slug.strip(), label=label.strip()))
    return AppConfig(claude=claude, topics=tuple(topics), topic_by_slug={t.slug: t for t in topics})


def load_overrides(path: Path, valid_topics: Set[str]) -> dict[ItemId, Override]:
    if not path.exists():
        return {}
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    allowed_keys = {"plain_title", "what", "who", "topics", "significance", "hidden"}
    result: dict[ItemId, Override] = {}
    for key, entry in raw.items():
        if not isinstance(entry, dict):
            raise ValueError(f"{path}: override for {key!r} must be a table")
        unknown = set(entry) - allowed_keys
        if unknown:
            raise ValueError(f"{path}: unknown keys for {key!r}: {', '.join(sorted(unknown))}")
        topics: tuple[str, ...] | None = None
        if "topics" in entry:
            raw_topics = entry["topics"]
            if not isinstance(raw_topics, list) or not all(isinstance(t, str) for t in raw_topics):
                raise ValueError(f"{path}: {key!r}.topics must be a list of topic slugs")
            bad = [t for t in raw_topics if t not in valid_topics]
            if bad:
                raise ValueError(f"{path}: {key!r}.topics has unknown slugs: {', '.join(bad)}")
            topics = tuple(raw_topics)
        significance: Significance | None = None
        if "significance" in entry:
            try:
                significance = Significance(entry["significance"])
            except ValueError as err:
                raise ValueError(f"{path}: {key!r}.significance invalid: {entry['significance']!r}") from err
        hidden = entry.get("hidden", False)
        if not isinstance(hidden, bool):
            raise ValueError(f"{path}: {key!r}.hidden must be a boolean")
        result[ItemId(key)] = Override(
            plain_title=_opt_str(entry.get("plain_title"), f"{path}: {key}.plain_title"),
            what=_opt_str(entry.get("what"), f"{path}: {key}.what"),
            who=_opt_str(entry.get("who"), f"{path}: {key}.who"),
            topics=topics,
            significance=significance,
            hidden=hidden,
        )
    return result


def _nonneg_float(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        raise ValueError(f"{name} must be a number >= 0")
    return float(value)


def _opt_str(value: object, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()
