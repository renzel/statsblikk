"""Static newspaper site generator (Python + Jinja2 + editorial CSS + vanilla JS) for Statsblikk."""

import re
import shutil
import urllib.parse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import AppConfig, Override, Topic
from .domain import ItemId, Significance, Stage, iso_week_key, long_date, short_date
from .sources import not_covered
from .store import RunRecord, StoredItem, WeeklyBrief

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"
DEFAULT_REPO_URL = "https://github.com/renzel/statsblikk"

_WEEKDAYS_NB = ("Mandag", "Tirsdag", "Onsdag", "Torsdag", "Fredag", "Lørdag", "Søndag")

_STAGE_SHORT = {
    Stage.HORING: "Høring",
    Stage.PROPOSISJON: "Lovforslag",
    Stage.MELDING: "Stortingsmelding",
    Stage.STATSRAD: "Vedtatt i statsråd",
}

_STAGE_EXPLAINER = {
    Stage.HORING: (
        "Høring betyr at departementet har sendt ut et forslag for å få innspill før regjeringen bestemmer seg. "
        "Ingenting er vedtatt ennå."
    ),
    Stage.PROPOSISJON: (
        "Proposisjon betyr at regjeringen nå ber Stortinget om å vedta et konkret lov- eller budsjettforslag. "
        "Det er Stortinget som avgjør om forslaget blir vedtatt. Statsblikk følger ikke behandlingen i Stortinget."
    ),
    Stage.MELDING: (
        "Stortingsmelding betyr at regjeringen legger fram en større drøfting eller strategi for Stortinget, "
        "uten et direkte lovvedtak i denne omgang. Statsblikk følger ikke behandlingen i Stortinget."
    ),
    Stage.STATSRAD: (
        "Vedtatt i statsråd betyr at Kongen i statsråd har fattet et formelt vedtak — for eksempel fastsatt en "
        "forskrift, sanksjonert en lov eller gjort en utnevnelse."
    ),
}

_CLOSED_HORING_EXPLAINER = (
    "Høringsfristen er ute. Departementet går nå gjennom innspillene før regjeringen bestemmer seg. "
    "Statsblikk følger ikke saken videre, så sjekk originalsiden for siste status."
)

# The usual path for each kind of document. Every path starts at the step the document itself is, so the tracker
# never claims that an earlier step happened: an appointment never went on høring, and a budget bill rarely does.
_PROCESS_PATHS: dict[Stage, tuple[tuple[str, str], ...]] = {
    Stage.HORING: (
        ("Høring", "Alle kan gi innspill til forslaget"),
        ("Departementet vurderer", "Innspillene gås gjennom, og forslaget kan endres"),
        ("Vedtak", "Regjeringen fastsetter reglene, eller sender et lovforslag til Stortinget"),
    ),
    Stage.PROPOSISJON: (
        ("Lagt fram", "Regjeringen sender forslaget til Stortinget"),
        ("Stortinget behandler", "En komité går gjennom forslaget før Stortinget stemmer"),
        ("Vedtak", "Stortinget avgjør. Nye lover må så godkjennes av Kongen i statsråd"),
    ),
    Stage.MELDING: (
        ("Lagt fram", "Regjeringen sender meldingen til Stortinget"),
        ("Stortinget behandler", "Meldingen debatteres, men fører ikke direkte til et lovvedtak"),
    ),
    Stage.STATSRAD: (("Vedtatt i statsråd", "Kongen i statsråd har fattet et formelt vedtak"),),
}

assert _STAGE_SHORT.keys() == _STAGE_EXPLAINER.keys() == _PROCESS_PATHS.keys() == set(Stage), "every stage needs copy"


class StepState(StrEnum):
    DONE = "done"
    CURRENT = "current"
    NEXT = "next"


@dataclass(frozen=True, slots=True)
class ProcessStep:
    name: str
    description: str
    state: StepState


def _process_steps(stage: Stage, *, current: int) -> tuple[ProcessStep, ...]:
    """The stage's usual path, with steps before `current` done and steps after it still to come."""
    return tuple(
        ProcessStep(
            name=name,
            description=description,
            state=StepState.DONE if index < current else StepState.CURRENT if index == current else StepState.NEXT,
        )
        for index, (name, description) in enumerate(_PROCESS_PATHS[stage])
    )


def item_slug(item_id: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", item_id.casefold()).strip("-") or "sak"


@dataclass(frozen=True, slots=True)
class StoryView:
    id: str
    slug: str
    story_path: str
    stage: Stage
    stage_label: str
    stage_short: str
    stage_css: str
    process: tuple[ProcessStep, ...]
    stage_explainer: str
    plain_title: str
    official_title: str
    ministry: str
    section: str
    what_label: str
    what: str
    lead: str
    who: str
    why_important: str
    topics: tuple[tuple[str, str], ...]
    primary_topic: tuple[str, str] | None
    topic_slugs: str
    significance: Significance
    uncertain: bool
    manual: bool
    has_summary: bool
    model: str
    published: date
    published_label: str
    published_short: str
    deadline: date | None
    deadline_label: str | None
    days_left: int | None
    is_open: bool
    url: str
    related: tuple[tuple[str, str], ...]
    report_url: str
    search_blob: str


@dataclass(frozen=True, slots=True)
class BriefBullet:
    text: str
    story_path: str | None
    stage_short: str
    stage_css: str
    # Provenance of the linked story. The fallback brief shows that story's title, so it needs the story's label.
    manual: bool
    has_summary: bool


@dataclass(frozen=True, slots=True)
class BriefView:
    headline: str
    bullets: tuple[BriefBullet, ...]
    ai_generated: bool


@dataclass(frozen=True, slots=True)
class WeekPage:
    key: str
    label: str
    range_label: str
    major_and_normal: tuple[StoryView, ...]
    minor: tuple[StoryView, ...]
    total: int


@dataclass(frozen=True, slots=True)
class StatsradDay:
    day: date
    label: str
    url: str
    main: tuple[StoryView, ...]
    minor: tuple[StoryView, ...]


def build_site(
    items: Mapping[ItemId, StoredItem],
    *,
    config: AppConfig,
    overrides: Mapping[ItemId, Override],
    output_dir: Path,
    today: date,
    latest_run: RunRecord | None = None,
    brief: WeeklyBrief | None = None,
    repo_url: str = DEFAULT_REPO_URL,
) -> dict[str, int]:
    """Render the full newspaper static site into `output_dir`. Returns page/item counts."""
    effective: list[StoredItem] = []
    for item in items.values():
        resolved = item.with_override(overrides.get(item.id))
        if resolved is not None:
            effective.append(resolved)

    stories = [_story_view(item, config=config, today=today, repo_url=repo_url) for item in effective]
    stories.sort(key=lambda s: (s.published, s.id), reverse=True)

    open_horinger = sorted(
        (s for s in stories if s.is_open),
        key=lambda s: (s.deadline or date.max, s.id),
    )
    closing_soon = tuple(s for s in open_horinger if s.deadline is not None)[:6]

    proposisjoner = [s for s in stories if s.stage in (Stage.PROPOSISJON, Stage.MELDING)]
    statsrad_stories = [s for s in stories if s.stage is Stage.STATSRAD]
    statsrad_days = _group_statsrad_days(statsrad_stories)

    # Rolling front page: prioritize recent major/normal stories so Monday morning is never empty.
    non_minor = [s for s in stories if s.significance is not Significance.MINOR]
    recent_cutoff = today - timedelta(days=14)
    recent_pool = [s for s in non_minor if s.published >= recent_cutoff]
    if len(recent_pool) < 7:
        recent_pool = non_minor[:14]

    sig_rank = {Significance.MAJOR: 0, Significance.NORMAL: 1, Significance.MINOR: 2}
    ranked_front = sorted(
        recent_pool,
        key=lambda s: (sig_rank[s.significance], -s.published.toordinal(), s.id),
    )
    lead_story = ranked_front[0] if ranked_front else (stories[0] if stories else None)
    featured_stories = tuple(s for s in ranked_front[1:7])
    featured_ids = {s.id for s in (lead_story, *featured_stories) if s is not None}

    latest_wire = tuple(s for s in non_minor if s.id != (lead_story.id if lead_story else ""))[:12]
    more_stories = tuple(s for s in non_minor if s.id not in featured_ids)[:12]
    latest_statsrad = statsrad_days[0] if statsrad_days else None

    brief_view = _build_brief_view(brief, ranked_front)

    # Week archive pages.
    weeks_map: dict[str, list[StoryView]] = {}
    for story in stories:
        weeks_map.setdefault(iso_week_key(story.published), []).append(story)
    week_pages = [_build_week_page(key, weeks_map[key]) for key in sorted(weeks_map.keys(), reverse=True)]

    # Topic pages (only topics with items appear in the active strip, though all topic pages are generated).
    topic_map: dict[str, list[StoryView]] = {t.slug: [] for t in config.topics}
    for story in stories:
        for slug, _ in story.topics:
            if slug in topic_map:
                topic_map[slug].append(story)
    active_topics = tuple((t, len(topic_map[t.slug])) for t in config.topics if topic_map[t.slug])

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
        "today_label": f"{_WEEKDAYS_NB[today.weekday()]} {long_date(today)}",
        "topics": config.topics,
        "active_topics": active_topics,
        "stages": tuple((s.value, _STAGE_SHORT[s]) for s in Stage),
        "not_covered": not_covered(),
        "repo_url": repo_url.rstrip("/"),
        "latest_run": latest_run,
        "updated_label": _format_updated(latest_run),
        "failed_sources": latest_run.failed_sources() if latest_run else (),
        "open_count": len(open_horinger),
        "total_count": len(stories),
        "all_weeks": tuple((w.key, w.label, w.range_label, w.total) for w in week_pages),
    }

    # 1. Front page (/)
    front_tmpl = env.get_template("front.html")
    (output_dir / "index.html").write_text(
        front_tmpl.render(
            **shared,
            root="./",
            active_nav="home",
            page_title="Statsblikk — Regjeringen i klartekst",
            brief=brief_view,
            lead_story=lead_story,
            featured_stories=featured_stories,
            latest_wire=latest_wire,
            latest_statsrad=latest_statsrad,
            closing_soon=closing_soon,
            more_stories=more_stories,
        ),
        encoding="utf-8",
    )

    # 2. Dedicated story pages (/sak/<slug>/)
    story_tmpl = env.get_template("story.html")
    for story in stories:
        related_stories = _related_stories(story, non_minor, limit=3)
        story_dir = output_dir / "sak" / story.slug
        story_dir.mkdir(parents=True, exist_ok=True)
        (story_dir / "index.html").write_text(
            story_tmpl.render(
                **shared,
                root="../../",
                active_nav=_nav_for_stage(story.stage),
                page_title=f"{story.plain_title} — Statsblikk",
                story=story,
                related_stories=related_stories,
            ),
            encoding="utf-8",
        )

    # 3. Stage section pages (/horinger/, /apne-horinger/, /lovforslag/, /statsrad/)
    horinger_tmpl = env.get_template("open_horinger.html")
    for folder in ("horinger", "apne-horinger"):
        target_dir = output_dir / folder
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / "index.html").write_text(
            horinger_tmpl.render(
                **shared,
                root="../",
                active_nav="horinger",
                page_title="Åpne høringer — Statsblikk",
                stories=open_horinger,
            ),
            encoding="utf-8",
        )

    section_tmpl = env.get_template("section.html")
    lov_dir = output_dir / "lovforslag"
    lov_dir.mkdir(parents=True, exist_ok=True)
    (lov_dir / "index.html").write_text(
        section_tmpl.render(
            **shared,
            root="../",
            active_nav="lovforslag",
            page_title="Lovforslag og meldinger — Statsblikk",
            eyebrow="Til Stortinget",
            heading="Lovforslag og stortingsmeldinger",
            subtitle=(
                f"{len(proposisjoner)} proposisjoner og meldinger fra regjeringen til Stortinget, "
                "sortert med nyeste først."
            ),
            stories=proposisjoner,
        ),
        encoding="utf-8",
    )

    statsrad_tmpl = env.get_template("statsrad.html")
    sr_dir = output_dir / "statsrad"
    sr_dir.mkdir(parents=True, exist_ok=True)
    (sr_dir / "index.html").write_text(
        statsrad_tmpl.render(
            **shared,
            root="../",
            active_nav="statsrad",
            page_title="Offisielt fra statsråd — Statsblikk",
            days=statsrad_days,
        ),
        encoding="utf-8",
    )

    # 4. Topic pages (/tema/<slug>/)
    for topic in config.topics:
        t_stories = topic_map[topic.slug]
        t_dir = output_dir / "tema" / topic.slug
        t_dir.mkdir(parents=True, exist_ok=True)
        (t_dir / "index.html").write_text(
            section_tmpl.render(
                **shared,
                root="../../",
                active_nav=f"topic:{topic.slug}",
                page_title=f"{topic.label} — Statsblikk",
                eyebrow="Tema",
                heading=topic.label,
                subtitle=f"{len(t_stories)} {'sak' if len(t_stories) == 1 else 'saker'} innen {topic.label.lower()}.",
                stories=t_stories,
            ),
            encoding="utf-8",
        )

    # 5. Archive-wide search & filter page (/sok/)
    search_tmpl = env.get_template("search.html")
    sok_dir = output_dir / "sok"
    sok_dir.mkdir(parents=True, exist_ok=True)
    (sok_dir / "index.html").write_text(
        search_tmpl.render(
            **shared,
            root="../",
            active_nav="search",
            page_title="Søk i alle saker — Statsblikk",
            stories=stories,
        ),
        encoding="utf-8",
    )

    # 6. Week archive pages (/uke/<YYYY>-W<WW>/)
    week_tmpl = env.get_template("week.html")
    for idx, week in enumerate(week_pages):
        week_dir = output_dir / "uke" / week.key
        week_dir.mkdir(parents=True, exist_ok=True)
        prev_key = week_pages[idx + 1].key if idx + 1 < len(week_pages) else None
        next_key = week_pages[idx - 1].key if idx > 0 else None
        (week_dir / "index.html").write_text(
            week_tmpl.render(
                **shared,
                root="../../",
                active_nav="archive",
                page_title=f"{week.label} — Statsblikk",
                week=week,
                prev_week=prev_key,
                next_week=next_key,
            ),
            encoding="utf-8",
        )

    # 7. About page (/om/)
    about_tmpl = env.get_template("about.html")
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
        "items": len(stories),
        "weeks": len(week_pages),
        "open_horinger": len(open_horinger),
        "topics": len(config.topics),
    }


def _build_brief_view(brief: WeeklyBrief | None, ranked_front: Sequence[StoryView]) -> BriefView | None:
    # Show the AI brief only while every bullet points at a story still on the front page. A bullet about a hidden,
    # removed or aged-out item means the brief, headline included, is outdated: use the headline fallback instead.
    front_by_id = {s.id: s for s in ranked_front}
    if brief is not None and brief.bullets and all(ref_id in front_by_id for _, ref_id in brief.bullets):
        return BriefView(
            headline=brief.headline,
            bullets=tuple(_brief_bullet(text, front_by_id[ref_id]) for text, ref_id in brief.bullets),
            ai_generated=True,
        )

    # Deterministic editorial fallback from top recent major/normal items until an AI brief is generated.
    picks = ranked_front[:3]
    if not picks:
        return None
    return BriefView(
        headline="De viktigste sakene fra regjeringen den siste tiden",
        bullets=tuple(_brief_bullet(s.plain_title, s) for s in picks),
        ai_generated=False,
    )


def _brief_bullet(text: str, story: StoryView) -> BriefBullet:
    return BriefBullet(
        text=text,
        story_path=story.story_path,
        stage_short=story.stage_short,
        stage_css=story.stage_css,
        manual=story.manual,
        has_summary=story.has_summary,
    )


def _group_statsrad_days(stories: Sequence[StoryView]) -> list[StatsradDay]:
    by_day: dict[date, list[StoryView]] = {}
    for story in stories:
        by_day.setdefault(story.published, []).append(story)
    sig_rank = {Significance.MAJOR: 0, Significance.NORMAL: 1, Significance.MINOR: 2}
    days: list[StatsradDay] = []
    for day in sorted(by_day.keys(), reverse=True):
        group = sorted(by_day[day], key=lambda s: (sig_rank[s.significance], s.id))
        main = tuple(s for s in group if s.significance is not Significance.MINOR)
        minor = tuple(s for s in group if s.significance is Significance.MINOR)
        days.append(StatsradDay(day=day, label=long_date(day), url=group[0].url, main=main, minor=minor))
    return days


def _build_week_page(key: str, week_stories: Sequence[StoryView]) -> WeekPage:
    sig_rank = {Significance.MAJOR: 0, Significance.NORMAL: 1, Significance.MINOR: 2}
    ordered = sorted(week_stories, key=lambda s: (sig_rank[s.significance], -s.published.toordinal(), s.id))
    main = tuple(s for s in ordered if s.significance is not Significance.MINOR)
    minor = tuple(s for s in ordered if s.significance is Significance.MINOR)
    label, range_label = _week_labels(key)
    return WeekPage(
        key=key,
        label=label,
        range_label=range_label,
        major_and_normal=main,
        minor=minor,
        total=len(ordered),
    )


def _related_stories(target: StoryView, pool: Sequence[StoryView], *, limit: int) -> tuple[StoryView, ...]:
    target_topics = {slug for slug, _ in target.topics}
    matches = [
        s
        for s in pool
        if s.id != target.id and target_topics.intersection(slug for slug, _ in s.topics)
    ]
    return tuple(matches[:limit])


def _story_view(item: StoredItem, *, config: AppConfig, today: date, repo_url: str) -> StoryView:
    summary = item.summary
    if summary is not None:
        plain_title = summary.plain_title
        what = summary.what
        who = summary.who
        why_important = summary.significance_reason
        topic_pairs = tuple(
            (slug, config.topic_by_slug[slug].label) for slug in summary.topics if slug in config.topic_by_slug
        )
        significance = summary.significance
        uncertain = summary.uncertain
        manual = summary.manual
        has_summary = True
        model = summary.model
    else:
        plain_title = item.title
        what = "Oppsummering venter på neste KI-kjøring. Les saken direkte på regjeringen.no."
        who = ""
        why_important = ""
        fallback_topic: Topic | None = config.topic_by_slug.get("forvaltning")
        topic_pairs = ((fallback_topic.slug, fallback_topic.label),) if fallback_topic else ()
        significance = Significance.NORMAL
        uncertain = True
        manual = False
        has_summary = False
        model = ""

    slug = item_slug(item.id)
    published = item.effective_date()
    days = (item.deadline - today).days if item.deadline is not None else None
    deadline_label = short_date(item.deadline) if item.deadline is not None else None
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
    is_open = item.is_open_horing(today)
    closed_horing = item.stage is Stage.HORING and not is_open

    return StoryView(
        id=item.id,
        slug=slug,
        story_path=f"sak/{slug}/",
        stage=item.stage,
        stage_label=item.stage.label,
        stage_short=_STAGE_SHORT[item.stage],
        stage_css=item.stage.value,
        process=_process_steps(item.stage, current=1 if closed_horing else 0),
        stage_explainer=_CLOSED_HORING_EXPLAINER if closed_horing else _STAGE_EXPLAINER[item.stage],
        plain_title=plain_title,
        official_title=item.title,
        ministry=item.ministry,
        section=item.section,
        what_label="Hva er vedtatt" if item.stage is Stage.STATSRAD else "Hva foreslås",
        what=what,
        lead=_truncate(what, 190),
        who=who,
        why_important=why_important,
        topics=topic_pairs,
        primary_topic=topic_pairs[0] if topic_pairs else None,
        topic_slugs=" ".join(s for s, _ in topic_pairs),
        significance=significance,
        uncertain=uncertain,
        manual=manual,
        has_summary=has_summary,
        model=model,
        published=published,
        published_label=long_date(published),
        published_short=short_date(published),
        deadline=item.deadline,
        deadline_label=deadline_label,
        days_left=days,
        is_open=is_open,
        url=item.url,
        related=item.related,
        report_url=report_url,
        search_blob=search_blob,
    )


def _nav_for_stage(stage: Stage) -> str:
    if stage is Stage.HORING:
        return "horinger"
    if stage in (Stage.PROPOSISJON, Stage.MELDING):
        return "lovforslag"
    return "statsrad"


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0].rstrip(".,;:") + "…"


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
