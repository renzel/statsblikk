from datetime import date, datetime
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
    assert "prop:4" not in index
    assert "statsrad" in index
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
