from pathlib import Path

import pytest

from statsblikk.fetch import Blocked, Http

FIXTURES = Path(__file__).parent / "fixtures"


def test_robots_blocks_rss_and_query_filters_but_allows_paginated_lists():
    robots = (FIXTURES / "robots.txt").read_bytes()

    def opener(url: str, headers: dict[str, str]):
        if url.endswith("/robots.txt"):
            return 200, robots, {"Content-Type": "text/plain"}
        return 200, b"ok", {"Content-Type": "text/html; charset=utf-8"}

    http = Http(cache=None, opener=opener, sleep=lambda _: None)

    assert http.text("https://www.regjeringen.no/no/dokument/prop/id1753/?page=2") == "ok"
    assert http.text("https://www.regjeringen.no/no/dokument/meldst/id1754/?page=1") == "ok"
    statsrad_url = (
        "https://www.regjeringen.no/no/aktuelt/offisielt-fra-statsrad/offisielt-fra-statsrad1/id30297/"
    )
    assert http.text(statsrad_url) == "ok"

    with pytest.raises(Blocked):
        http.text("https://www.regjeringen.no/Utilities/RSSEngine/feed")

    with pytest.raises(Blocked):
        http.text("https://www.regjeringen.no/no/dokument/prop/id1753/?ownerid=123")


def test_show_svar_is_never_written_to_cache(tmp_path: Path):
    robots = (FIXTURES / "robots.txt").read_bytes()

    def opener(url: str, headers: dict[str, str]):
        if url.endswith("/robots.txt"):
            return 200, robots, {}
        return 200, b"sensitive", {}

    http = Http(cache=tmp_path, opener=opener, sleep=lambda _: None)
    http.text("https://www.regjeringen.no/no/dokumenter/x/id1/?showSvar=true")
    assert list(tmp_path.rglob("*")) == []
