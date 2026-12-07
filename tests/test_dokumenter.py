from datetime import date
from pathlib import Path

from statsblikk.domain import Stage, Status
from statsblikk.sources.dokumenter import parse_document, parse_list

FIXTURES = Path(__file__).parent / "fixtures"


def test_parse_proposisjoner_list():
    listing = parse_list((FIXTURES / "prop_list.html").read_text(encoding="utf-8"), stream="prop")
    assert len(listing.items) == 50
    assert listing.pages == 117
    first = listing.items[0]
    assert first.id == "prop:3195440"
    assert first.published == date(2026, 12, 4)
    assert first.ministry == "Forsvarsdepartementet"


def test_parse_proposisjon_detail():
    url = "https://www.regjeringen.no/no/dokumenter/prop.-33-l-20262027/id3195440/"
    item = parse_document(
        (FIXTURES / "prop_detail.html").read_text(encoding="utf-8"),
        url,
        stream="prop",
        stage=Stage.PROPOSISJON,
    )
    assert item.id == "prop:3195440"
    assert item.stage is Stage.PROPOSISJON
    assert item.status is Status.PUBLISHED
    assert item.ministry == "Forsvarsdepartementet"
    assert item.published == date(2026, 12, 4)
    assert "forsvarsteknologi" in item.title.lower()
    assert "forsvarsteknologi" in item.source_text.lower()
    assert item.pdf_url is not None and item.pdf_url.endswith(".pdf")


def test_parse_meldinger_list_and_detail():
    listing = parse_list((FIXTURES / "meldst_list.html").read_text(encoding="utf-8"), stream="meldst")
    assert len(listing.items) == 20
    assert listing.items[0].id == "meldst:3194007"
    assert "Likestilling for gutar og menn" in listing.items[0].title

    url = "https://www.regjeringen.no/no/dokumenter/meld.-st.-5-20262027/id3194007/"
    item = parse_document(
        (FIXTURES / "meldst_detail.html").read_text(encoding="utf-8"),
        url,
        stream="meldst",
        stage=Stage.MELDING,
    )
    assert item.id == "meldst:3194007"
    assert item.stage is Stage.MELDING
    assert item.ministry == "Kultur- og likestillingsdepartementet"
    assert item.published == date(2026, 11, 20)
    assert "Likestilling for gutar og menn" in item.title
    assert "Mannsutvalet" in item.source_text
