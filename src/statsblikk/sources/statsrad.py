"""Collector and parser for Offisielt fra statsråd.

List URL: /no/aktuelt/offisielt-fra-statsrad/offisielt-fra-statsrad1/id30297/

Each Friday cabinet meeting page is split by `<h2>` section and `<h3>` ministry into grouped `SourceItem` entries.
Two sections are intentionally skipped:
  1. `Proposisjoner og meldinger` — already collected individually with richer abstracts by `dokumenter.py`.
  2. `Klagesaker` — contains individual administrative appeals naming private citizens (excluded for privacy).
"""

import html
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime

from ..domain import ItemId, SourceItem, Stage, Status, item_id
from ..fetch import Http, div_contents, html_line, html_text

BASE = "https://www.regjeringen.no"
LIST = BASE + "/no/aktuelt/offisielt-fra-statsrad/offisielt-fra-statsrad1/id30297/?page={page}"

_SKIP_SECTION_KEYWORDS = (
    "proposisjoner og meldinger",
    "proposisjonar og meldingar",
    "klagesak",
)


@dataclass(frozen=True, slots=True)
class ListEntry:
    native_id: str
    url: str
    title: str
    published: date


@dataclass(frozen=True, slots=True)
class ListPage:
    entries: tuple[ListEntry, ...]
    pages: int


def collect(http: Http, since: date) -> list[SourceItem]:
    """All kept Statsråd items from cabinet meetings on or after `since`."""
    records: dict[ItemId, SourceItem] = {}
    page = 1
    while True:
        listing = parse_list(http.text(LIST.format(page=page)))
        for entry in listing.entries:
            if entry.published < since:
                continue
            for item in parse_statsrad(http.text(entry.url), entry.url):
                records[item.id] = item
        if page >= listing.pages or min(e.published for e in listing.entries) < since:
            return list(records.values())
        page += 1


_ITEM = re.compile(r'<li class="listItem"[^>]*>(.*?)</li>', re.S)
_LINK = re.compile(r'<h2 class="title">\s*<a href="(/no/aktuelt/[^"]+?/id(\d+)/)"[^>]*>(.*?)</a>', re.S)
_DATE = re.compile(r'<span class="date">\s*(\d\d\.\d\d\.\d{4})\s*</span>')
_PAGES = re.compile(r"Side\s+\d+\s+av\s+(\d+)")


def parse_list(page: str) -> ListPage:
    entries: list[ListEntry] = []
    for block in _ITEM.findall(page):
        link, dated = _LINK.search(block), _DATE.search(block)
        if link is None or dated is None:
            raise ValueError(f"a statsrad list item without link or date: {html_line(block)[:160]}")
        entries.append(
            ListEntry(
                native_id=link[2],
                url=BASE + link[1],
                title=html_line(link[3]),
                published=datetime.strptime(dated[1], "%d.%m.%Y").date(),
            )
        )
    pages = _PAGES.search(page)
    if not entries or pages is None:
        raise ValueError("no statsrad entries on the list page")
    return ListPage(tuple(entries), int(pages[1]))


_ID = re.compile(r"/id(\d+)/")
_PAGE_DATE = re.compile(r'<span class="date">\s*Dato:\s*(\d\d\.\d\d\.\d{4})\s*</span>')
_H2 = re.compile(r"<h2\b[^>]*>(.*?)</h2>", re.S | re.I)
_H3 = re.compile(r"<h3\b[^>]*>(.*?)</h3>", re.S | re.I)
_RELATED_BLOCK = re.compile(
    r'<p[^>]*>\s*Relatert:?\s*</p>\s*<ul[^>]*link-list[^>]*>(.*?)</ul>',
    re.S | re.I,
)
_ANCHOR = re.compile(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
_LEADING_NUM = re.compile(r"^\d+\.\s*")


def parse_statsrad(page: str, url: str) -> list[SourceItem]:
    native = _ID.search(url)
    dated = _PAGE_DATE.search(page)
    body_divs = div_contents(page, 'class="article-body"')
    if native is None or dated is None or not body_divs:
        raise ValueError(f"{url}: missing id, date or article-body on statsrad page")
    published = datetime.strptime(dated[1], "%d.%m.%Y").date()
    body = body_divs[0]

    h2_matches = list(_H2.finditer(body))
    items: list[SourceItem] = []
    seen_ids: dict[str, int] = {}

    for index, h2 in enumerate(h2_matches):
        section_name = _LEADING_NUM.sub("", html_line(h2[1])).strip()
        if _skip_section(section_name):
            continue
        start = h2.end()
        end = h2_matches[index + 1].start() if index + 1 < len(h2_matches) else len(body)
        section_html = body[start:end]

        h3_matches = list(_H3.finditer(section_html))
        if not h3_matches:
            continue
        for m_idx, h3 in enumerate(h3_matches):
            ministry = html_line(h3[1]).strip()
            m_start = h3.end()
            m_end = h3_matches[m_idx + 1].start() if m_idx + 1 < len(h3_matches) else len(section_html)
            chunk = section_html[m_start:m_end]
            related = _extract_related(chunk)
            clean_chunk = _RELATED_BLOCK.sub("", chunk)
            text = html_text(clean_chunk).strip()
            if not text:
                continue
            base_slug = f"{native[1]}:{_slug(section_name)}-{_slug(ministry)}"
            count = seen_ids.get(base_slug, 0) + 1
            seen_ids[base_slug] = count
            suffix = "" if count == 1 else f"-{count}"
            first_line = text.splitlines()[0]
            title = f"{section_name} ({ministry}): {first_line}"
            if len(title) > 160:
                title = title[:157].rsplit(" ", 1)[0] + "..."
            items.append(
                SourceItem(
                    id=item_id("statsrad", base_slug + suffix),
                    stage=Stage.STATSRAD,
                    title=title,
                    ministry=ministry,
                    url=url,
                    published=published,
                    deadline=None,
                    status=Status.PUBLISHED,
                    source_text=text,
                    section=section_name,
                    related_urls=related,
                )
            )
    return items


def _skip_section(name: str) -> bool:
    lowered = name.casefold()
    return any(keyword in lowered for keyword in _SKIP_SECTION_KEYWORDS)


def _extract_related(chunk: str) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for match in _RELATED_BLOCK.finditer(chunk):
        for href, label in _ANCHOR.findall(match[1]):
            url = html.unescape(href)
            if not url.startswith("http"):
                url = BASE + url
            found.append((html_line(label), url))
    return tuple(found)


def _slug(text: str) -> str:
    folded = unicodedata.normalize("NFC", text).casefold()
    folded = folded.replace("æ", "ae").replace("ø", "o").replace("å", "a")
    return re.sub(r"[^a-z0-9]+", "-", folded).strip("-") or "sak"
