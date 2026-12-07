"""Collector and parser for Proposisjoner (/no/dokument/prop/id1753/) and Meldinger (/no/dokument/meldst/id1754/)."""

import html
import re
from dataclasses import dataclass
from datetime import date, datetime

from ..domain import ItemId, SourceItem, Stage, Status, item_id
from ..fetch import Http, div_contents, html_line, html_text

BASE = "https://www.regjeringen.no"
PROP_LIST = BASE + "/no/dokument/prop/id1753/?page={page}"
MELDST_LIST = BASE + "/no/dokument/meldst/id1754/?page={page}"


@dataclass(frozen=True, slots=True)
class ListItem:
    id: ItemId
    url: str
    title: str
    ministry: str
    published: date
    excerpt: str


@dataclass(frozen=True, slots=True)
class ListPage:
    items: tuple[ListItem, ...]
    pages: int


def collect_proposisjoner(http: Http, since: date) -> list[SourceItem]:
    return _collect(http, PROP_LIST, "prop", Stage.PROPOSISJON, since)


def collect_meldinger(http: Http, since: date) -> list[SourceItem]:
    return _collect(http, MELDST_LIST, "meldst", Stage.MELDING, since)


def _collect(http: Http, template: str, stream: str, stage: Stage, since: date) -> list[SourceItem]:
    records: dict[ItemId, SourceItem] = {}
    page = 1
    while True:
        listing = parse_list(http.text(template.format(page=page)), stream=stream)
        for entry in listing.items:
            if entry.published < since:
                continue
            if entry.id not in records:
                records[entry.id] = parse_document(http.text(entry.url), entry.url, stream=stream, stage=stage)
        if page >= listing.pages or min(item.published for item in listing.items) < since:
            return list(records.values())
        page += 1


_ITEM = re.compile(r'<li class="listItem"[^>]*>(.*?)</li>', re.S)
_LINK = re.compile(r'<h2 class="title">\s*<a href="(/no/dokumenter/[^"]+?/id(\d+)/)"[^>]*>(.*?)</a>', re.S)
_SUBTITLE = re.compile(r'<h3 class="sub-title"[^>]*>(.*?)</h3>', re.S)
_DATE = re.compile(r'<span class="date">\s*(\d\d\.\d\d\.\d{4})\s*</span>')
_DEPT = re.compile(r'<span class="department"[^>]*>(.*?)</span>', re.S)
_EXCERPT = re.compile(r'<p class="excerpts"[^>]*>(.*?)</p>', re.S)
_PAGES = re.compile(r"Side\s+\d+\s+av\s+(\d+)")


def parse_list(page: str, *, stream: str) -> ListPage:
    items: list[ListItem] = []
    for block in _ITEM.findall(page):
        link, dated = _LINK.search(block), _DATE.search(block)
        if link is None or dated is None:
            raise ValueError(f"a document list item without link or date: {html_line(block)[:160]}")
        title = html_line(link[3])
        if sub := _SUBTITLE.search(block):
            sub_text = html_line(sub[1])
            if sub_text and sub_text not in title:
                title = f"{title} — {sub_text}"
        dept = html_line(m[1]) if (m := _DEPT.search(block)) else ""
        excerpt = html_line(m[1]) if (m := _EXCERPT.search(block)) else ""
        items.append(
            ListItem(
                id=item_id(stream, link[2]),
                url=BASE + link[1],
                title=title,
                ministry=dept,
                published=datetime.strptime(dated[1], "%d.%m.%Y").date(),
                excerpt=excerpt,
            )
        )
    pages = _PAGES.search(page)
    if not items or pages is None:
        raise ValueError("no documents on the list page")
    return ListPage(tuple(items), int(pages[1]))


_ID = re.compile(r"/id(\d+)/")
_META = re.compile(r'<meta\s+name="([^"]+)"\s+content="([^"]*)"', re.I)
_H1 = re.compile(r"<h1[^>]*>(.*?)</h1>", re.S)
_SUBHEADER = re.compile(r'<h2 class="subheader"[^>]*>(.*?)</h2>', re.S)
_H3 = re.compile(r'<header[^>]*class="article-header"[^>]*>.*?<h3[^>]*>(.*?)</h3>', re.S)
_PDF = re.compile(r'href="((?:https?://www\.regjeringen\.no)?/contentassets/[^"]+?\.pdf)"', re.I)


def parse_document(page: str, url: str, *, stream: str, stage: Stage) -> SourceItem:
    native = _ID.search(url)
    if native is None:
        raise ValueError(f"{url}: missing id segment")
    meta = {name.lower(): html.unescape(val).strip() for name, val in _META.findall(page)}
    title = meta.get("dc.title") or meta.get("title") or _fallback_title(page)
    if sub_h3 := _H3.search(page):
        sub_text = html_line(sub_h3[1])
        if sub_text and sub_text not in title:
            title = f"{title} — {sub_text}"
    ministry = meta.get("dc.creator") or meta.get("author") or ""
    published = _iso_date(meta.get("dc.date", ""))
    if not title or not ministry:
        raise ValueError(f"{url}: missing title or ministry on document page")
    ingress_divs = div_contents(page, 'class="article-ingress"')
    ingress = html_text(ingress_divs[0]) if ingress_divs else meta.get("dc.description", "")
    pdf_match = _PDF.search(page)
    pdf_url: str | None = None
    if pdf_match:
        href = html.unescape(pdf_match[1])
        pdf_url = href if href.startswith("http") else BASE + href
    return SourceItem(
        id=item_id(stream, native[1]),
        stage=stage,
        title=title,
        ministry=ministry,
        url=url,
        published=published,
        deadline=None,
        status=Status.PUBLISHED,
        source_text=ingress,
        pdf_url=pdf_url,
    )


def _fallback_title(page: str) -> str:
    parts = []
    if h1 := _H1.search(page):
        parts.append(html_line(h1[1]))
    if sub := _SUBHEADER.search(page):
        parts.append(html_line(sub[1]))
    return " - ".join(p for p in parts if p)


def _iso_date(text: str) -> date | None:
    text = text.strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None
