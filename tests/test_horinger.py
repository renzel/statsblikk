from datetime import date
from pathlib import Path

from statsblikk.domain import Stage, Status
from statsblikk.sources.horinger import parse_hearing, parse_list

FIXTURES = Path(__file__).parent / "fixtures"


def test_parse_horing_list():
    listing = parse_list((FIXTURES / "horing_list.html").read_text(encoding="utf-8"))
    assert len(listing.items) == 20
    assert listing.pages > 1
    assert all(item.id.startswith("horing:") for item in listing.items)


def test_parse_open_horing():
    url = "https://www.regjeringen.no/no/dokumenter/horing/id3190736/"
    item = parse_hearing((FIXTURES / "horing_open.html").read_text(encoding="utf-8"), url)
    assert item.id == "horing:3190736"
    assert item.stage is Stage.HORING
    assert item.status is Status.OPEN
    assert item.ministry
    assert item.published is not None
    assert item.deadline is not None
    assert isinstance(item.deadline, date)
    assert len(item.source_text) > 100
