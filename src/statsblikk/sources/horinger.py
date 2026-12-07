"""Collector and parser for regjeringen.no Høringer (open public consultations).

Ported from Høringsradar Energi, simplified for Statsblikk: drops consultation answer lists
(`?showSvar=true`) and listed-organisation matching.
"""

import html
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from ..domain import ItemId, SourceItem, Stage, Status, item_id
from ..fetch import Http, div_contents, html_line, html_text

BASE = "https://www.regjeringen.no"
LIST = BASE + "/no/dokument/hoyringar/id1763/?page={page}"
LONGEST_HEARING_DAYS = 200
OPEN_WORDS = ("På høring", "På høyring")


@dataclass(frozen=True, slots=True)
class ListItem:
    id: ItemId
    url: str
    listed: date
    deadline: date | None


@dataclass(frozen=True, slots=True)
class ListPage:
    items: tuple[ListItem, ...]
    pages: int


def collect(http: Http, since: date) -> list[SourceItem]:
    """Every hearing whose deadline is on or after `since`, built from its hearing page."""
    oldest = since - timedelta(days=LONGEST_HEARING_DAYS)
    records: dict[ItemId, SourceItem] = {}
    page = 1
    while True:
        listing = parse_list(http.text(LIST.format(page=page)))
        for entry in listing.items:
            if entry.id not in records and (entry.deadline is None or entry.deadline >= since):
                record = parse_hearing(http.text(entry.url), entry.url)
                published = min(filter(None, (record.published, entry.listed)), default=entry.listed)
                records[entry.id] = replace(record, published=published)
        if page >= listing.pages or max(item.listed for item in listing.items) < oldest:
            return list(records.values())
        page += 1


_ITEM = re.compile(r'<li class="listItem"[^>]*>(.*?)</li>', re.S)
_ITEM_LINK = re.compile(r'<h2 class="title">\s*<a href="(/no/dokumenter/[^"]+?/id(\d+)/)"')
_ITEM_DATE = re.compile(r'<span class="date">\s*(\d\d\.\d\d\.\d{4})\s*</span>')
_DEADLINE = re.compile(r"H(?:ø|øy)ringsfrist:\s*(\d\d\.\d\d\.\d{4})")
_PAGES = re.compile(r"Side\s+\d+\s+av\s+(\d+)")


def parse_list(page: str) -> ListPage:
    items: list[ListItem] = []
    for block in _ITEM.findall(page):
        link, listed = _ITEM_LINK.search(block), _ITEM_DATE.search(block)
        if link is None or listed is None:
            raise ValueError(f"a hearing list item without a link or date: {html_line(block)[:160]}")
        deadline = _DEADLINE.search(html_line(block))
        items.append(
            ListItem(
                item_id("horing", link[2]),
                BASE + link[1],
                _day(listed[1]),
                _day(deadline[1]) if deadline else None,
            )
        )
    pages = _PAGES.search(page)
    if not items or pages is None:
        raise ValueError("no hearings on the list page")
    return ListPage(tuple(items), int(pages[1]))


_ID = re.compile(r"/id(\d+)/")
_TITLE = re.compile(r'<header class="article-header">.*?<h1>(.*?)</h1>', re.S)
_OWNER = re.compile(r'<span class="owner">(.*?)</span>', re.S)
_ANCHOR = re.compile(r"<a\b[^>]*>(.*?)</a>", re.S)
_PAGE_DATE = re.compile(r'<span class="date">\s*Dato:\s*(\d\d\.\d\d\.\d{4})\s*</span>')
_STATUS = re.compile(r"^Status:\s*(.+)$", re.M)
_FACTBOX = re.compile(r'<div id="([\w-]+)" class="factbox-content">')
_REFERENCE = re.compile(r'<div class="horing-ref">.*?</div>', re.S)
_PDF = re.compile(r'href="((?:https?://www\.regjeringen\.no)?/(?:contentassets|globalassets)/[^"]+?\.pdf)"', re.I)


def parse_hearing(page: str, url: str) -> SourceItem:
    native = _ID.search(url)
    title, owner = _TITLE.search(page), _OWNER.search(page)
    owners = ", ".join(html_line(name) for name in _ANCHOR.findall(owner[1])) if owner else ""
    body = div_contents(page, 'class="article-body"')
    facts = html_text(body[0]) if body else ""
    status = _STATUS.search(facts)
    if native is None or title is None or not owners or status is None:
        raise ValueError(f"{url}: missing title, owner or status on hearing page")
    boxes = {
        key: found[0]
        for key in _FACTBOX.findall(page)
        if (found := div_contents(page, f'id="{key}"'))
    }
    deadline, published = _DEADLINE.search(facts), _PAGE_DATE.search(page)
    letter = html_text(_REFERENCE.sub("", boxes.get("horingsbrev", "")))
    pdf_url = _first_pdf(boxes)
    return SourceItem(
        id=item_id("horing", native[1]),
        stage=Stage.HORING,
        title=html_line(title[1]),
        ministry=owners,
        url=url,
        published=_day(published[1]) if published else None,
        deadline=_day(deadline[1]) if deadline else None,
        status=Status.OPEN if status[1].strip() in OPEN_WORDS else Status.CLOSED,
        source_text=letter,
        pdf_url=pdf_url,
    )


def _first_pdf(boxes: dict[str, str]) -> str | None:
    for key, box in boxes.items():
        if key == "horingssvar":
            continue
        if match := _PDF.search(box):
            href = html.unescape(match[1])
            return href if href.startswith("http") else BASE + href
    return None


def _day(text: str) -> date:
    return datetime.strptime(text, "%d.%m.%Y").date()
