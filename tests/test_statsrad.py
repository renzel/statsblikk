from datetime import date
from pathlib import Path

from statsblikk.domain import Stage
from statsblikk.sources.statsrad import parse_list, parse_statsrad

FIXTURES = Path(__file__).parent / "fixtures"


def test_parse_statsrad_list():
    listing = parse_list((FIXTURES / "statsrad_list.html").read_text(encoding="utf-8"))
    assert len(listing.entries) == 20
    assert listing.pages == 70
    first = listing.entries[0]
    assert first.native_id == "3195786"
    assert first.published == date(2026, 12, 4)


def test_parse_statsrad_splits_by_section_and_ministry_and_excludes_proposisjoner_and_klagesaker():
    url = "https://www.regjeringen.no/no/aktuelt/offisielt-fra-statsrad-4.-desember-2026/id3195786/"
    items = parse_statsrad((FIXTURES / "statsrad_detail.html").read_text(encoding="utf-8"), url)

    assert len(items) >= 7
    assert all(item.stage is Stage.STATSRAD for item in items)
    assert all(item.published == date(2026, 12, 4) for item in items)

    sections = {item.section for item in items}
    assert "Forskrifter" in sections
    assert "Utnevnelser mv." in sections
    assert "Andre saker" in sections

    # Section 1 (Proposisjoner og meldinger) is skipped to avoid duplicates with dokumenter.py.
    assert not any("proposisjon" in s.lower() for s in sections)
    # Section 4 (Klagesaker mv.) is skipped completely for privacy.
    assert not any("klagesak" in s.lower() for s in sections)
    assert all("Ola Nordmann" not in item.source_text and "Kari Nordmann" not in item.source_text for item in items)

    # Check the cruise tax regulation item and its related press-release link.
    cruise = [item for item in items if "cruiseavgift" in item.source_text.lower()]
    assert len(cruise) == 1
    assert cruise[0].ministry == "Nærings- og fiskeridepartementet"
    assert cruise[0].section == "Forskrifter"
    assert len(cruise[0].related_urls) == 1
    assert "cruiseavgift" in cruise[0].related_urls[0][0].lower()
