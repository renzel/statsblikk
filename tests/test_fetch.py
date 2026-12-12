from pathlib import Path

import pytest

from statsblikk.fetch import Blocked, FetchError, Http

FIXTURES = Path(__file__).parent / "fixtures"


def test_forbidden_logs_only_safe_diagnostics(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    calls = []

    def opener(url: str, headers: dict[str, str]):
        calls.append(url)
        if url.endswith("/robots.txt"):
            return 200, b""
        return 403, b"private body", {
            "server": "cloudflare",
            "Cf-Ray": "abcdef1234567890-OSL",
            "cf-mitigated": "challenge",
            "Set-Cookie": "private cookie",
        }

    http = Http(cache=tmp_path, opener=opener, sleep=lambda _: None)
    url = "https://www.regjeringen.no/no/dokument/prop/id1753/?page=1"
    with pytest.raises(FetchError) as error:
        http.get(url)

    assert str(error.value) == f"{url}: HTTP 403"
    assert calls == ["https://www.regjeringen.no/robots.txt", url]
    assert list(tmp_path.rglob("*")) == []
    assert "HTTP 403" in caplog.text
    assert "Server=cloudflare" in caplog.text
    assert "CF-Ray=abcdef1234567890-OSL" in caplog.text
    assert "CF-Mitigated=challenge" in caplog.text
    assert "private" not in caplog.text


def test_forbidden_omits_unsafe_header_values(caplog: pytest.LogCaptureFixture):
    def opener(url: str, headers: dict[str, str]):
        if url.endswith("/robots.txt"):
            return 200, b""
        return 403, b"", {"Server": "example\n::warning::unexpected", "CF-Ray": "x" * 500}

    http = Http(cache=None, opener=opener, sleep=lambda _: None)
    with pytest.raises(FetchError, match="HTTP 403"):
        http.get("https://www.regjeringen.no/no/dokument/prop/id1753/?private=query")
    assert "HTTP 403" in caplog.text
    assert "unexpected" not in caplog.text
    assert "private" not in caplog.text
    assert "x" * 100 not in caplog.text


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
