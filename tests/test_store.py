from datetime import date, datetime
from pathlib import Path

from statsblikk.config import Override
from statsblikk.domain import Significance, SourceItem, Stage, Status, Summary, item_id
from statsblikk.store import DataStore, RunRecord, SourceStatus, merge_source_item, needs_summary


def _source(text: str = "Original lovtekst fra regjeringen.no") -> SourceItem:
    return SourceItem(
        id=item_id("prop", "3195440"),
        stage=Stage.PROPOSISJON,
        title="Prop. 33 L (2026–2027)",
        ministry="Forsvarsdepartementet",
        url="https://www.regjeringen.no/no/dokumenter/prop.-33-l-20262027/id3195440/",
        published=date(2026, 12, 4),
        deadline=None,
        status=Status.PUBLISHED,
        source_text=text,
    )


def _summary() -> Summary:
    return Summary(
        plain_title="Ny lov om beskyttelse av norsk forsvarsteknologi",
        what="Regjeringen foreslår nye regler for å beskytte forsvarsviktig teknologi.",
        who="Teknologibedrifter og forsvarssektoren",
        topics=("utenriks-forsvar",),
        significance=Significance.MAJOR,
        significance_reason="Ny lov med nasjonal sikkerhetsbetydning.",
        uncertain=False,
        model="claude-sonnet-5-5",
        prompt_version="abc123",
    )


def test_store_partitions_by_month_and_never_writes_source_text(tmp_path: Path):
    store = DataStore(tmp_path)
    src = _source("UNIK_KILDE_TEKST_SOM_ALDRI_SKAL_LAGRES")
    now = datetime(2026, 12, 7, 14, 0, 0)
    stored = merge_source_item(None, src, now=now, summary=_summary())
    store.save_all({stored.id: stored})

    month_file = tmp_path / "items" / "2026-12.json"
    assert month_file.exists()
    raw = month_file.read_text(encoding="utf-8")
    assert "UNIK_KILDE_TEKST_SOM_ALDRI_SKAL_LAGRES" not in raw
    assert "source_text" not in raw

    reloaded = store.load_all()
    assert reloaded == {stored.id: stored}


def test_needs_summary_tracks_source_hash_changes():
    src_v1 = _source("Versjon 1")
    src_v2 = _source("Versjon 2")
    now = datetime(2026, 12, 7, 14, 0, 0)

    assert needs_summary(None, src_v1)
    stored_no_summary = merge_source_item(None, src_v1, now=now, summary=None)
    assert needs_summary(stored_no_summary, src_v1)

    stored_with_summary = merge_source_item(None, src_v1, now=now, summary=_summary())
    assert not needs_summary(stored_with_summary, src_v1)
    assert needs_summary(stored_with_summary, src_v2)


def test_override_replaces_fields_and_supports_hiding():
    src = _source()
    stored = merge_source_item(None, src, now=datetime(2026, 12, 7, 14, 0), summary=_summary())
    edited = stored.with_override(Override(plain_title="Manuell tittel", significance=Significance.NORMAL))
    assert edited is not None and edited.summary is not None
    assert edited.summary.plain_title == "Manuell tittel"
    assert edited.summary.significance is Significance.NORMAL
    assert edited.summary.manual is True

    assert stored.with_override(Override(hidden=True)) is None


def test_run_records_round_trip(tmp_path: Path):
    store = DataStore(tmp_path)
    run = RunRecord(
        ran_at=datetime(2026, 12, 7, 14, 0),
        sources={"horinger": SourceStatus(ok=True, items=12), "statsrad": SourceStatus(ok=False, items=0, error="503")},
        summarized=3,
        cached=9,
        failed=0,
        budget_stopped=False,
        input_tokens=5000,
        output_tokens=800,
        estimated_usd=0.018,
    )
    store.record_run(run)
    latest = store.latest_run()
    assert latest == run
    assert latest is not None and latest.failed_sources() == ("statsrad",)
