import re
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path

from statsblikk.config import Override, load_config
from statsblikk.domain import ItemId, Significance, Stage, Status, Summary
from statsblikk.site import build_site
from statsblikk.store import RunRecord, SourceStatus, StoredItem, WeeklyBrief

REPO = Path(__file__).resolve().parents[1]


def _stored(
    item_id: str,
    *,
    stage: Stage,
    published: date,
    significance: Significance = Significance.MAJOR,
    deadline: date | None = None,
    status: Status = Status.PUBLISHED,
    topic: str = "skatt-okonomi",
) -> StoredItem:
    return StoredItem(
        id=ItemId(item_id),
        stage=stage,
        title=f"Offisiell tittel {item_id}",
        ministry="Finansdepartementet",
        url=f"https://www.regjeringen.no/no/dokumenter/{item_id}/",
        published=published,
        deadline=deadline,
        status=status,
        section="Forskrifter" if stage is Stage.STATSRAD else "",
        source_hash="hash-" + item_id,
        related=(),
        first_seen=published,
        updated_at=datetime(2026, 12, 7, 14, 0),
        summary=Summary(
            plain_title=f"Klarspråk {item_id}",
            what="En konkret oppsummering av saken for vanlige borgere.",
            who="Vanlige innbyggere",
            topics=(topic,),
            significance=significance,
            significance_reason="Berører mange husholdninger i hele landet.",
            uncertain=False,
            model="claude-sonnet-5-5",
            prompt_version="p1",
        ),
    )


def test_build_site_renders_rolling_front_page_story_pages_sections_and_overrides(tmp_path: Path):
    cfg = load_config(REPO / "config" / "topics.toml")
    items = {
        ItemId("prop:1"): _stored("prop:1", stage=Stage.PROPOSISJON, published=date(2026, 12, 4)),
        ItemId("statsrad:2"): _stored(
            "statsrad:2",
            stage=Stage.STATSRAD,
            published=date(2026, 12, 4),
            significance=Significance.MINOR,
            topic="forvaltning",
        ),
        ItemId("horing:3"): _stored(
            "horing:3",
            stage=Stage.HORING,
            published=date(2026, 11, 25),
            deadline=date(2027, 1, 15),
            status=Status.OPEN,
            topic="bolig-samferdsel",
        ),
        ItemId("prop:4"): _stored("prop:4", stage=Stage.PROPOSISJON, published=date(2026, 12, 4)),
    }
    overrides = {
        ItemId("prop:1"): Override(plain_title="Manuelt rettet tittel"),
        ItemId("prop:4"): Override(hidden=True),
    }
    run = RunRecord(
        ran_at=datetime(2026, 12, 7, 14, 5),
        sources={"horinger": SourceStatus(ok=True, items=1), "statsrad": SourceStatus(ok=False, items=0, error="503")},
        summarized=2,
        cached=1,
        failed=0,
        budget_stopped=False,
        input_tokens=1000,
        output_tokens=200,
        estimated_usd=0.004,
    )
    brief = WeeklyBrief(
        headline="Tre viktige grep denne uken",
        bullets=(("Regjeringen foreslår nye regler.", "prop:1"),),
        fingerprint="fp1",
        generated_at=datetime(2026, 12, 7, 14, 5),
        model="claude-sonnet-5-5",
    )

    counts = build_site(
        items,
        config=cfg,
        overrides=overrides,
        output_dir=tmp_path,
        today=date(2026, 12, 7),
        latest_run=run,
        brief=brief,
    )

    assert counts["items"] == 3
    assert counts["weeks"] == 2
    assert counts["open_horinger"] == 1

    # Rolling front page shows brief, lead story, statsrad band, closing soon, and failed-source notice.
    index = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "Uken på 30 sekunder" in index
    assert "Tre viktige grep denne uken" in index
    assert "Manuelt rettet tittel" in index
    assert "sak/prop-1/" in index
    assert "sak/prop-4/" not in index
    assert "Klarspråk prop:4" not in index
    assert "kunne vi ikke hente fra: statsrad" in index
    assert "Hva Statsblikk ikke dekker" in index

    # Dedicated story page has process tracker, official title, why it matters, manual badge, and error link.
    story_page = (tmp_path / "sak" / "prop-1" / "index.html").read_text(encoding="utf-8")
    assert "Manuelt rettet tittel" in story_page
    assert "Redigert manuelt" in story_page
    assert "Offisiell tittel prop:1" in story_page
    assert "Hvor i prosessen er denne saken?" in story_page
    assert "Berører mange husholdninger i hele landet." in story_page
    assert "Rapporter feil" in story_page

    # Section, topic, search, archive, and about pages exist.
    horinger_page = (tmp_path / "horinger" / "index.html").read_text(encoding="utf-8")
    assert "Klarspråk horing:3" in horinger_page
    assert "15.01.2027" in horinger_page
    assert 'href="https://www.regjeringen.no/no/dokumenter/horing:3/"' in horinger_page

    assert (tmp_path / "apne-horinger" / "index.html").exists()
    assert (tmp_path / "lovforslag" / "index.html").exists()
    assert (tmp_path / "statsrad" / "index.html").exists()
    assert (tmp_path / "tema" / "skatt-okonomi" / "index.html").exists()
    assert (tmp_path / "sok" / "index.html").exists()
    assert (tmp_path / "uke" / "2026-W49" / "index.html").exists()
    assert (tmp_path / "uke" / "2026-W48" / "index.html").exists()
    assert (tmp_path / "om" / "index.html").exists()
    assert (tmp_path / "assets" / "style.css").exists()
    assert (tmp_path / "assets" / "filter.js").exists()


class _StoryLinkLabels(HTMLParser):
    """Records story links whose innermost list item or card carries no provenance badge."""

    def __init__(self) -> None:
        super().__init__()
        self._cards: list[list] = []  # [first story link or None, has a badge]
        self.labeled: list[str] = []
        self.unlabeled: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        href = attr.get("href") or ""
        if tag in ("li", "article"):
            self._cards.append([None, False])
        elif self._cards and tag == "a" and "sak/" in href and not href.startswith("http"):
            self._cards[-1][0] = self._cards[-1][0] or href
        elif self._cards and tag == "span" and "badge" in (attr.get("class") or "").split():
            self._cards[-1][1] = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("li", "article") and self._cards:
            href, has_badge = self._cards.pop()
            if href:
                (self.labeled if has_badge else self.unlabeled).append(href)


def test_every_story_title_sits_next_to_its_provenance_label(tmp_path: Path):
    # README: summaries are "merket som AI-oppsummert", and manual overrides show "Redigert manuelt".
    cfg = load_config(REPO / "config" / "topics.toml")
    items = {
        ItemId(f"prop:{n}"): _stored(f"prop:{n}", stage=Stage.PROPOSISJON, published=date(2026, 12, n))
        for n in range(1, 6)
    }
    items[ItemId("horing:6")] = _stored(
        "horing:6", stage=Stage.HORING, published=date(2026, 12, 1), deadline=date(2027, 1, 15), status=Status.OPEN
    )
    items[ItemId("statsrad:7")] = _stored("statsrad:7", stage=Stage.STATSRAD, published=date(2026, 12, 4))
    items[ItemId("statsrad:8")] = _stored(
        "statsrad:8", stage=Stage.STATSRAD, published=date(2026, 12, 4), significance=Significance.MINOR
    )
    overrides = {ItemId("prop:2"): Override(plain_title="Manuelt rettet tittel")}
    # No AI brief, so the front page falls back to listing top stories by their titles.
    build_site(items, config=cfg, overrides=overrides, output_dir=tmp_path, today=date(2026, 12, 7))

    # Front page: brief, lead, teasers, wire, statsråd band and drawer, deadline cards. Story page: related cards.
    for page in ("", "sok", "lovforslag", "horinger", "statsrad", "tema/skatt-okonomi", "uke/2026-W49", "sak/prop-1"):
        parser = _StoryLinkLabels()
        parser.feed((tmp_path / page / "index.html").read_text(encoding="utf-8"))
        assert parser.labeled, f"{page}: no story links found"
        assert parser.unlabeled == [], page
    index = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert '<span class="badge badge--manual">Redigert manuelt</span>' in index
    assert "Utvalgte toppsaker" in index


def _tracker(html: str) -> list[tuple[str, str]]:
    """(state class, step name) for each step of a story page's process tracker."""
    steps = re.findall(r'<li class="process-step([^"]*)"[^>]*>.*?<span class="step-name">([^<]*)</span>', html, re.S)
    return [(state.strip(), name) for state, name in steps]


def test_process_tracker_only_marks_steps_a_document_has_actually_been_through(tmp_path: Path):
    cfg = load_config(REPO / "config" / "topics.toml")
    items = {
        ItemId("horing:1"): _stored(
            "horing:1", stage=Stage.HORING, published=date(2026, 12, 1), deadline=date(2027, 1, 15), status=Status.OPEN
        ),
        ItemId("horing:2"): _stored(
            "horing:2",
            stage=Stage.HORING,
            published=date(2026, 10, 1),
            deadline=date(2026, 11, 1),
            status=Status.CLOSED,
        ),
        # Still marked open at the source, but the deadline has passed.
        ItemId("horing:3"): _stored(
            "horing:3", stage=Stage.HORING, published=date(2026, 10, 1), deadline=date(2026, 12, 6), status=Status.OPEN
        ),
        ItemId("prop:4"): _stored("prop:4", stage=Stage.PROPOSISJON, published=date(2026, 12, 4)),
        ItemId("statsrad:5"): _stored("statsrad:5", stage=Stage.STATSRAD, published=date(2026, 12, 4)),
        ItemId("melding:6"): _stored("melding:6", stage=Stage.MELDING, published=date(2026, 12, 4)),
    }
    build_site(items, config=cfg, overrides={}, output_dir=tmp_path, today=date(2026, 12, 7))

    def page(slug: str) -> str:
        return (tmp_path / "sak" / slug / "index.html").read_text(encoding="utf-8")

    open_horing = [("is-current", "Høring"), ("", "Departementet vurderer"), ("", "Vedtak")]
    closed_horing = [("is-passed", "Høring"), ("is-current", "Departementet vurderer"), ("", "Vedtak")]
    assert _tracker(page("horing-1")) == open_horing
    assert _tracker(page("horing-2")) == closed_horing
    assert _tracker(page("horing-3")) == closed_horing
    assert "Høringsfristen er ute" in page("horing-3")
    # A proposition or a cabinet decision never claims an earlier høring or Stortinget step.
    assert _tracker(page("prop-4")) == [("is-current", "Lagt fram"), ("", "Stortinget behandler"), ("", "Vedtak")]
    assert _tracker(page("melding-6")) == [("is-current", "Lagt fram"), ("", "Stortinget behandler")]
    assert _tracker(page("statsrad-5")) == [("is-current", "Vedtatt i statsråd")]
    assert '<li class="process-step is-current" aria-current="step">' in page("statsrad-5")


def test_ai_brief_falls_back_to_headlines_when_a_bullet_points_at_a_hidden_unknown_or_old_item(tmp_path: Path):
    cfg = load_config(REPO / "config" / "topics.toml")
    recent = {
        ItemId(f"prop:{n}"): _stored(f"prop:{n}", stage=Stage.PROPOSISJON, published=date(2026, 12, n))
        for n in range(1, 8)
    }
    old = {ItemId("prop:old"): _stored("prop:old", stage=Stage.PROPOSISJON, published=date(2026, 10, 1))}

    def front_page(name: str, bullets: tuple[tuple[str, str], ...], overrides: dict[ItemId, Override] | None = None):
        brief = WeeklyBrief(
            headline="KI-skrevet overskrift",
            bullets=bullets,
            fingerprint="fp",
            generated_at=datetime(2026, 12, 7, 14, 0),
            model="claude-sonnet-5-5",
        )
        out = tmp_path / name
        build_site(
            recent | old, config=cfg, overrides=overrides or {}, output_dir=out, today=date(2026, 12, 7), brief=brief
        )
        return (out / "index.html").read_text(encoding="utf-8")

    two_bullets = (("Punkt om sak 1.", "prop:1"), ("Punkt om sak 2.", "prop:2"))
    shown = front_page("shown", two_bullets)
    assert "KI-skrevet overskrift" in shown
    assert "Punkt om sak 2." in shown

    for page in (
        front_page("hidden", two_bullets, {ItemId("prop:2"): Override(hidden=True)}),
        front_page("unknown", (("Punkt uten sak.", ""),)),
        front_page("old", (("Punkt om en gammel sak.", "prop:old"),)),
    ):
        assert "KI-skrevet overskrift" not in page
        assert "Punkt om" not in page
        assert "Punkt uten sak." not in page
        assert "Utvalgte toppsaker" in page
