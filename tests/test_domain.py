from datetime import date

from statsblikk.domain import SourceItem, Stage, Status, iso_week_key, item_id, long_date, short_date


def _item(**overrides: object) -> SourceItem:
    defaults: dict[str, object] = {
        "id": item_id("prop", "3195440"),
        "stage": Stage.PROPOSISJON,
        "title": "Prop. 33 L (2026–2027)",
        "ministry": "Forsvarsdepartementet",
        "url": "https://www.regjeringen.no/no/dokumenter/prop.-33-l-20262027/id3195440/",
        "published": date(2026, 12, 4),
        "deadline": None,
        "status": Status.PUBLISHED,
        "source_text": "Hemmelig eller kopibeskyttet brødtekst skal aldri ut i metadata_dict.",
    }
    defaults.update(overrides)
    return SourceItem(**defaults)  # type: ignore[arg-type]


def test_metadata_dict_excludes_source_text():
    item = _item()
    meta = item.metadata_dict()
    assert "source_text" not in meta
    assert meta["id"] == "prop:3195440"
    assert meta["source_hash"] == item.source_hash()


def test_source_hash_changes_when_source_text_changes():
    a = _item(source_text="Versjon A")
    b = _item(source_text="Versjon B")
    assert a.source_hash() != b.source_hash()


def test_open_horing_checks_stage_status_and_deadline():
    open_item = _item(stage=Stage.HORING, status=Status.OPEN, deadline=date(2026, 12, 15))
    assert open_item.is_open_horing(date(2026, 12, 7))
    assert open_item.is_open_horing(date(2026, 12, 15))
    assert not open_item.is_open_horing(date(2026, 12, 16))


def test_date_helpers():
    day = date(2026, 12, 4)
    assert long_date(day) == "4. desember 2026"
    assert short_date(day) == "04.12.2026"
    assert iso_week_key(day) == "2026-W49"
