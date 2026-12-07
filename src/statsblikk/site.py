"""Static site generator (Python + Jinja2 + semantic CSS + vanilla JS) for Statsblikk."""

import shutil
import urllib.parse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import AppConfig, Override
from .domain import ItemId, Significance, Stage, iso_week_key, long_date, short_date
from .sources import not_covered
from .store import RunRecord, StoredItem

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"
DEFAULT_REPO_URL = "https://github.com/renzel/statsblikk"


@dataclass(frozen=True, slots=True)
class CardView:
    id: str
    stage: Stage
    stage_label: str
    stage_css: str
    plain_title: str
    official_title: str
    ministry: str
    what_label: str
    what: str
    who: str
    topics: tuple[tuple[str, str], ...]
    topic_slugs: str
    significance: Significance
    uncertain: bool
    manual: bool
    has_summary: bool
    published_label: str
    deadline_label: str | None
    days_left: int | None
    url: str
    related: tuple[tuple[str, str], ...]
    report_url: str
    search_blob: str


@dataclass(frozen=True, slots=True)
class WeekPage:
    key: str
    label: str
    range_label: str
    major_and_normal: tuple[CardView, ...]
    minor: tuple[CardView, ...]
    total: int


def build_site(
    items: Mapping[ItemId, StoredItem],
    *,
    config: AppConfig,
    overrides: Mapping[ItemId, Override],
    output_dir: Path,
    today: date,
    latest_run: RunRecord | None = None,
    repo_url: str = DEFAULT_REPO_URL,
) -> dict[str, int]:
    """Render the full static site into `output_dir`. Returns page/item counts."""
    effective: list[StoredItem] = []
    for item in items.values():
        resolved = item.with_override(overrides.get(item.id))
        if resolved is not None:
            effective.append(resolved)

    weeks_map: dict[str, list[StoredItem]] = {}
    for item in effective:
        weeks_map.setdefault(iso_week_key(item.effective_date()), []).append(item)

    sorted_week_keys = sorted(weeks_map.keys(), reverse=True)
    week_pages = [
        _build_week_page(key, weeks_map[key], config=config, today=today, repo_url=repo_url)
        for key in sorted_week_keys
    ]

    open_horinger = sorted(
        (item for item in effective if item.is_open_horing(today)),
        key=lambda i: (i.deadline or date.max, i.id),
    )
    open_cards = tuple(_card_view(item, config=config, today=today, repo_url=repo_url) for item in open_horinger)

    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(STATIC_DIR, output_dir / "assets")

    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )

    shared = {
        "topics": config.topics,
        "stages": tuple((s.value, s.label) for s in Stage),
        "not_covered": not_covered(),
        "repo_url": repo_url.rstrip("/"),
        "latest_run": latest_run,
        "updated_label": _format_updated(latest_run),
        "failed_sources": latest_run.failed_sources() if latest_run else (),
        "open_count": len(open_cards),
        "all_weeks": tuple((w.key, w.label, w.range_label, w.total) for w in week_pages),
    }

    week_tmpl = env.get_template("week.html")
    open_tmpl = env.get_template("open_horinger.html")
    about_tmpl = env.get_template("about.html")

    # Front page: newest week with items (or an empty current-week placeholder).
    front_week = week_pages[0] if week_pages else _empty_week(today)
    (output_dir / "index.html").write_text(
        week_tmpl.render(
            **shared,
            root="./",
            active_nav="home",
            page_title="Statsblikk — Denne uken i regjeringen",
            week=front_week,
            is_front=True,
            prev_week=week_pages[1].key if len(week_pages) > 1 else None,
            next_week=None,
        ),
        encoding="utf-8",
    )

    # Individual week archive pages.
    for idx, week in enumerate(week_pages):
        week_dir = output_dir / "uke" / week.key
        week_dir.mkdir(parents=True, exist_ok=True)
        prev_key = week_pages[idx + 1].key if idx + 1 < len(week_pages) else None
        next_key = week_pages[idx - 1].key if idx > 0 else None
        (week_dir / "index.html").write_text(
            week_tmpl.render(
                **shared,
                root="../../",
                active_nav="home" if idx == 0 else "archive",
                page_title=f"Statsblikk — {week.label}",
                week=week,
                is_front=False,
                prev_week=prev_key,
                next_week=next_key,
            ),
            encoding="utf-8",
        )

    # Open consultations page.
    open_dir = output_dir / "apne-horinger"
    open_dir.mkdir(parents=True, exist_ok=True)
    (open_dir / "index.html").write_text(
        open_tmpl.render(
            **shared,
            root="../",
            active_nav="open",
            page_title="Åpne høringer — Statsblikk",
            cards=open_cards,
        ),
        encoding="utf-8",
    )

    # About / transparency page.
    about_dir = output_dir / "om"
    about_dir.mkdir(parents=True, exist_ok=True)
    (about_dir / "index.html").write_text(
        about_tmpl.render(
            **shared,
            root="../",
            active_nav="about",
            page_title="Om Statsblikk",
        ),
        encoding="utf-8",
    )

    return {
        "items": len(effective),
        "weeks": len(week_pages),
        "open_horinger": len(open_cards),
    }


def _build_week_page(
    key: str,
    week_items: Sequence[StoredItem],
    *,
    config: AppConfig,
    today: date,
    repo_url: str,
) -> WeekPage:
    sig_rank = {Significance.MAJOR: 0, Significance.NORMAL: 1, Significance.MINOR: 2}
    cards = [_card_view(item, config=config, today=today, repo_url=repo_url) for item in week_items]
    ordered = sorted(
        zip(week_items, cards, strict=True),
        key=lambda pair: (sig_rank[pair[1].significance], -pair[0].effective_date().toordinal(), pair[0].id),
    )
    main = tuple(card for _, card in ordered if card.significance is not Significance.MINOR)
    minor = tuple(card for _, card in ordered if card.significance is Significance.MINOR)
    label, range_label = _week_labels(key)
    return WeekPage(
        key=key,
        label=label,
        range_label=range_label,
        major_and_normal=main,
        minor=minor,
        total=len(cards),
    )


def _empty_week(today: date) -> WeekPage:
    key = iso_week_key(today)
    label, range_label = _week_labels(key)
    return WeekPage(key=key, label=label, range_label=range_label, major_and_normal=(), minor=(), total=0)


def _card_view(item: StoredItem, *, config: AppConfig, today: date, repo_url: str) -> CardView:
    summary = item.summary
    if summary is not None:
        plain_title = summary.plain_title
        what = summary.what
        who = summary.who
        topic_pairs = tuple(
            (slug, config.topic_by_slug[slug].label) for slug in summary.topics if slug in config.topic_by_slug
        )
        significance = summary.significance
        uncertain = summary.uncertain
        manual = summary.manual
        has_summary = True
    else:
        plain_title = item.title
        what = "Oppsummering venter på neste KI-kjøring. Les saken direkte på regjeringen.no."
        who = ""
        fallback_topic = config.topic_by_slug.get("forvaltning")
        topic_pairs = ((fallback_topic.slug, fallback_topic.label),) if fallback_topic else ()
        significance = Significance.NORMAL
        uncertain = True
        manual = False
        has_summary = False

    what_label = "Hva er vedtatt" if item.stage is Stage.STATSRAD else "Hva foreslås"
    days = (item.deadline - today).days if item.deadline is not None else None
    deadline_label = short_date(item.deadline) if item.deadline is not None else None
    published_label = long_date(item.effective_date())
    report_url = _report_issue_url(repo_url, item)
    search_blob = " ".join(
        part
        for part in (
            plain_title,
            item.title,
            item.ministry,
            what,
            who,
            item.section,
            " ".join(label for _, label in topic_pairs),
        )
        if part
    ).casefold()

    return CardView(
        id=item.id,
        stage=item.stage,
        stage_label=item.stage.label,
        stage_css=item.stage.value,
        plain_title=plain_title,
        official_title=item.title,
        ministry=item.ministry,
        what_label=what_label,
        what=what,
        who=who,
        topics=topic_pairs,
        topic_slugs=" ".join(slug for slug, _ in topic_pairs),
        significance=significance,
        uncertain=uncertain,
        manual=manual,
        has_summary=has_summary,
        published_label=published_label,
        deadline_label=deadline_label,
        days_left=days,
        url=item.url,
        related=item.related,
        report_url=report_url,
        search_blob=search_blob,
    )


def _report_issue_url(repo_url: str, item: StoredItem) -> str:
    base = repo_url.rstrip("/") + "/issues/new"
    params = urllib.parse.urlencode(
        {
            "title": f"Feil i oppsummering: {item.id}",
            "body": (
                f"**Sak-ID:** `{item.id}`\n"
                f"**Offisiell tittel:** {item.title}\n"
                f"**Kilde:** {item.url}\n\n"
                "**Hva er feil eller misvisende?**\n"
            ),
        }
    )
    return f"{base}?{params}"


def _week_labels(key: str) -> tuple[str, str]:
    year_str, week_str = key.split("-W")
    year, week = int(year_str), int(week_str)
    monday = date.fromisocalendar(year, week, 1)
    sunday = monday + timedelta(days=6)
    return f"Uke {week}, {year}", f"{long_date(monday)} – {long_date(sunday)}"


def _format_updated(run: RunRecord | None) -> str:
    if run is None:
        return ""
    return f"{long_date(run.ran_at.date())} kl. {run.ran_at.strftime('%H:%M')}"
