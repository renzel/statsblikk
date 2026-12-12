"""Polite HTTP client and text extraction helpers, ported from Høringsradar."""

import codecs
import contextlib
import email.utils
import hashlib
import html
import http.client
import io
import json
import logging
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pypdf

log = logging.getLogger(__name__)

USER_AGENT = "Statsblikk/0.1 (offentlig ukesoversikt over regjeringen.no)"
PAUSE = 1.2
NEVER_WRITTEN = ("showSvar=true",)
RETRIES = 3
RETRY_PAUSE = 5.0
MAX_RETRY_AFTER = 120.0
TOO_MANY_REQUESTS = 429
TIMEOUT = 40
MAX_BYTES = 30 * 1024 * 1024

type RawResponse = tuple[int, bytes] | tuple[int, bytes, Mapping[str, str]]
type Opener = Callable[[str, dict[str, str]], RawResponse]

_PRODUCT = USER_AGENT.split("/", 1)[0].lower()
_HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "nb-NO,nb;q=0.9,no;q=0.8"}


class Blocked(Exception):
    """robots.txt bars the url, or robots.txt could not be read and the host is refused."""


class FetchError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class _Robots:
    """A host's robots.txt as Python 3.14's parser reads it, with `*` and `$` wildcards. No parser allows all."""

    parser: urllib.robotparser.RobotFileParser | None = None

    def allows(self, url: str) -> bool:
        return self.parser is None or self.parser.can_fetch(_PRODUCT, url)

    @property
    def delay(self) -> float:
        return float(self.parser.crawl_delay(_PRODUCT) or 0) if self.parser else 0.0


def _parse_robots(text: str) -> _Robots:
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(text.splitlines())
    return _Robots(parser)


@dataclass(slots=True)
class _Host:
    robots: _Robots | None = None
    last: float = float("-inf")


class Http:
    """Polite single-request-at-a-time HTTP client enforcing robots.txt, Crawl-delay, and bounded retries.

    Cache directory (when given) must stay ephemeral (outside committed git directories). A URL matching
    `NEVER_WRITTEN` or fetched with `keep=False` is never written to disk.
    """

    def __init__(
        self,
        cache: Path | None,
        *,
        max_age: timedelta = timedelta(hours=12),
        max_bytes: int = MAX_BYTES,
        opener: Opener | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self._cache = cache
        self._max_age = max_age
        self._max_bytes = max_bytes
        self._open = opener or _urlopen
        self._sleep = sleep or time.sleep
        self._hosts: dict[str, _Host] = {}

    def get(self, url: str, *, keep: bool = True) -> bytes:
        body, _ = self._fetch(url, keep=keep)
        return body

    def text(self, url: str, *, keep: bool = True) -> str:
        body, headers = self._fetch(url, keep=keep)
        return body.decode(_charset(headers), errors="replace")

    def json(self, url: str) -> Any:
        return json.loads(self.text(url))

    def prune_cache(self, max_age: timedelta = timedelta(days=7)) -> int:
        if self._cache is None or not self._cache.exists():
            return 0
        cutoff = time.time() - max_age.total_seconds()
        removed = 0
        for path in list(self._cache.rglob("*")):
            if path.is_file():
                try:
                    if path.stat().st_mtime < cutoff:
                        path.unlink()
                        removed += 1
                except FileNotFoundError:
                    continue
        for folder in sorted((p for p in self._cache.rglob("*") if p.is_dir()), reverse=True):
            with contextlib.suppress(OSError):
                folder.rmdir()
        return removed

    def _fetch(self, url: str, *, keep: bool = True) -> tuple[bytes, Mapping[str, str]]:
        keep = keep and not any(pattern.lower() in url.lower() for pattern in NEVER_WRITTEN)
        cached = self._cache_path(url) if keep else None
        if cached is not None and self._fresh(cached):
            return cached.read_bytes(), {}
        host = self._host(url)
        if host.robots is None or not host.robots.allows(url):
            raise Blocked(url)
        status, body, headers = self._request(url, host)
        if not 200 <= status < 300:
            raise FetchError(f"{url}: HTTP {status}")
        if len(body) > self._max_bytes:
            raise FetchError(f"{url}: response exceeds {self._max_bytes} bytes")
        if cached is not None:
            _write(cached, body)
        return body, headers

    def _host(self, url: str) -> _Host:
        parts = urllib.parse.urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc.lower()}"
        if origin not in self._hosts:
            host = self._hosts[origin] = _Host()
            try:
                status, body, _ = self._request(origin + "/robots.txt", host)
            except FetchError:
                return host
            host.robots = _parse_robots(body.decode("utf-8-sig", errors="replace")) if status < 300 else _Robots()
        return self._hosts[origin]

    def _request(self, url: str, host: _Host) -> tuple[int, bytes, Mapping[str, str]]:
        failure = ""
        retry_after = 0.0
        for attempt in range(RETRIES + 1):
            interval = max(PAUSE, host.robots.delay if host.robots else 0.0, RETRY_PAUSE * attempt, retry_after)
            wait = host.last + interval - time.monotonic()
            if wait > 0:
                self._sleep(wait)
            retry_after = 0.0
            try:
                response = self._open(url, dict(_HEADERS))
            except OSError as error:
                failure = f"{type(error).__name__}: {error}"
                continue
            finally:
                host.last = time.monotonic()
            status, body, headers = response if len(response) == 3 else (response[0], response[1], {})
            if status == 403:
                _log_forbidden(url, headers)
            if status < 500 and status != TOO_MANY_REQUESTS:
                return status, body, headers
            retry_after = _retry_after(headers)
            failure = f"HTTP {status}"
        raise FetchError(f"{url}: {failure} after {RETRIES + 1} tries")

    def _cache_path(self, url: str) -> Path | None:
        if self._cache is None:
            return None
        host = urllib.parse.urlsplit(url).netloc.lower() or "_"
        return self._cache / host / hashlib.sha256(url.encode()).hexdigest()

    def _fresh(self, path: Path) -> bool:
        try:
            return time.time() - path.stat().st_mtime < self._max_age.total_seconds()
        except FileNotFoundError:
            return False


def _write(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(handle, "wb") as out:
        out.write(body)
    os.replace(temporary, path)


def _urlopen(url: str, headers: dict[str, str]) -> tuple[int, bytes, Mapping[str, str]]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT) as response:
            return response.status, response.read(MAX_BYTES + 1), dict(response.headers.items())
    except urllib.error.HTTPError as error:
        with error:
            hdrs = dict(error.headers.items()) if error.headers else {}
            return error.code, error.read(MAX_BYTES), hdrs
    except http.client.HTTPException as error:
        raise ConnectionError(f"{type(error).__name__}: {error}") from error


_CHARSET = re.compile(r"charset\s*=\s*['\"]?([\w-]+)", re.I)


def _header(headers: Mapping[str, str], name: str) -> str:
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return ""


def _log_forbidden(url: str, headers: Mapping[str, str]) -> None:
    # Keep diagnostics out of persisted source errors and never dump cookies or response bodies.
    details = []
    for name in ("Server", "CF-Ray", "CF-Mitigated"):
        value = _header(headers, name)
        if re.fullmatch(r"[A-Za-z0-9._/-]{1,80}", value):
            details.append(f"{name}={value}")
    target = urllib.parse.urlsplit(url)
    log.warning("HTTP 403 %s%s (%s)", target.hostname, target.path, ", ".join(details) or "no diagnostic headers")


def _retry_after(headers: Mapping[str, str]) -> float:
    raw = _header(headers, "retry-after").strip()
    if not raw:
        return 0.0
    try:
        seconds = float(raw)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return 0.0
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - datetime.now(UTC)).total_seconds()
    return min(max(seconds, 0.0), MAX_RETRY_AFTER)


def _charset(headers: Mapping[str, str]) -> str:
    match = _CHARSET.search(_header(headers, "content-type"))
    if match:
        candidate = match[1].strip()
        try:
            codecs.lookup(candidate)
        except LookupError:
            return "utf-8-sig"
        return "utf-8-sig" if candidate.lower() in {"utf-8", "utf8"} else candidate
    return "utf-8-sig"


def extract_text(data: bytes, filetype: str) -> str:
    """Plain text of a PDF, DOCX or HTML document for AI summarization only."""
    reader = _READERS.get(filetype.lower())
    if reader is None:
        return ""
    try:
        return reader(data)
    except Exception:
        return ""


def _pdf_text(data: bytes) -> str:
    pages = (page.extract_text().strip() for page in pypdf.PdfReader(io.BytesIO(data)).pages)
    return "\n".join(text for text in pages if text)


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_W_BREAKS = {_W + "tab": "\t", _W + "br": "\n", _W + "cr": "\n"}


def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    paragraphs = ("".join(map(_docx_piece, p.iter())) for p in root.iter(_W + "p"))
    return "\n".join(text for text in paragraphs if text.strip())


def _docx_piece(node: ElementTree.Element) -> str:
    return (node.text or "") if node.tag == _W + "t" else _W_BREAKS.get(node.tag, "")


def _html_bytes(data: bytes) -> str:
    return html_text(data.decode("utf-8", errors="replace"))


_READERS: dict[str, Callable[[bytes], str]] = {
    "pdf": _pdf_text,
    "docx": _docx_text,
    "html": _html_bytes,
    "htm": _html_bytes,
}

_HIDDEN = re.compile(r"<(script|style|noscript|template)\b.*?</\1\s*>|<!--.*?-->", re.S | re.I)
_BLOCK = re.compile(
    r"<(?:br|/?(?:p|div|li|ul|ol|dl|dt|dd|tr|td|th|table|h[1-6]|section|article|header|footer|blockquote|pre))\b[^>]*>",
    re.I,
)
_TAG = re.compile(r"<[^>]*>")


def html_text(markup: str) -> str:
    """The visible text of an HTML page or fragment, one line per block, with entities decoded."""
    text = _TAG.sub(" ", _BLOCK.sub("\n", _HIDDEN.sub(" ", markup)))
    lines = (" ".join(line.split()) for line in html.unescape(text).splitlines())
    return "\n".join(line for line in lines if line)


def html_line(markup: str) -> str:
    return " ".join(html_text(markup).split())


_DIV = re.compile(r"<(/?)div\b[^>]*>", re.I)


def div_contents(page: str, attribute: str) -> list[str]:
    """The inner HTML of each div whose opening tag carries `attribute`, nested divs included."""
    found = []
    for opening in re.finditer(r"<div\b[^>]*?\s" + re.escape(attribute) + r"[^>]*>", page, re.I):
        depth = 1
        for tag in _DIV.finditer(page, opening.end()):
            depth += -1 if tag.group(1) else 1
            if depth == 0:
                found.append(page[opening.end() : tag.start()])
                break
    return found
