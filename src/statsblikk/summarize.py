"""Automated Norwegian klarspråk summarization via Anthropic Claude structured outputs.

Key safeguards:
- Strictly neutral, third-person Bokmål grounded only in the provided regjeringen.no text.
- HTML-first extraction, falling back to the primary PDF only when HTML text is thin (< MIN_HTML_CHARS).
- Hard per-run USD cost cap (`max_run_usd`) and auth-failure circuit breaker.
"""

import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import anthropic
from anthropic.types.beta import BetaOutputConfigParam, BetaTextBlockParam

from .config import AppConfig, ClaudeConfig, usd
from .domain import ItemId, Significance, SourceItem, Summary, short_date
from .fetch import Blocked, FetchError, Http, extract_text
from .store import StoredItem, WeeklyBrief, merge_source_item, needs_summary

log = logging.getLogger(__name__)

MIN_HTML_CHARS = 400

INSTRUCTIONS = """\
Du lager korte, nøytrale og lettfattelige oppsummeringer på norsk (bokmål) av offisielle forslag og vedtak fra \
regjeringen.no for vanlige borgere (Statsblikk).

Regler for språk og nøytralitet:
- Skriv i klart, enkelt hverdagsspråk (klarspråk) i tredje person. Unngå byråkratsjargong og forkortelser uten \
forklaring.
- Hold deg strengt til fakta i kildeteksten. Ikke spekuler i politiske motiver, hvem som «vinner» eller «taper», \
eller konsekvenser som ikke står i teksten.
- Skille tydelig mellom forslag og vedtak: bruk «Regjeringen foreslår ...» eller «Departementet sender på høring ...» \
for høringer, proposisjoner og meldinger, og «Regjeringen har vedtatt ...» / «I statsråd er det fastsatt ...» for \
statsrådsvedtak.
- Skriv med egne ord — ikke kopier hele avsnitt ordrett fra kildeteksten.
- `plain_title`: én kort, nøytral overskrift (maks ca. 85 tegn) som forklarer kjernen uten dokumentnumre som \
«Prop. 33 L».
- `what`: 1–2 konkrete setninger om hva saken faktisk går ut på.
- `who`: kort og konkret om hvem som berøres (f.eks. «Kommuner, cruisehavner og turister» eller «Alle lønnstakere»).
- `topics`: velg 1 eller 2 emner fra den faste listen som passer best.
- `significance`:
  - `major`: nye lover, stortingsmeldinger eller forskrifter/høringer som merkbart påvirker mange borgere, skatt, \
helse, skole, bolig, arbeidsliv eller viktige nasjonale regler.
  - `normal`: reelle regelendringer eller reformer rettet mot bestemte næringer, regioner eller sektorer.
  - `minor`: rutinemessig forvaltning — utnevnelser av embetsfolk/ambassadører/dommere, tekniske EØS-innlemmelser \
uten stor hverdagseffekt, eller mindre avgrensede vernejusteringer.
- Sett `uncertain` til `true` bare hvis kildeteksten er for tynn til å oppsummere saken trygt.
"""


class AuthFailed(Exception):
    """Anthropic credentials were rejected or missing."""


class SummarizeFailed(Exception):
    """A single summarization call failed transiently or returned unusable output."""


@dataclass(frozen=True, slots=True)
class SummaryResult:
    summary: Summary
    input_tokens: int
    output_tokens: int


class Summarizer(Protocol):
    model: str
    prompt_version: str

    def summarize(self, item: SourceItem, prompt_text: str) -> SummaryResult: ...


def build_schema(topic_slugs: Sequence[str]) -> dict[str, object]:
    return {
        "type": "object",
        "properties": {
            "plain_title": {"type": "string"},
            "what": {"type": "string"},
            "who": {"type": "string"},
            "topics": {
                "type": "array",
                "items": {"type": "string", "enum": list(topic_slugs)},
            },
            "significance": {"type": "string", "enum": [s.value for s in Significance]},
            "significance_reason": {"type": "string"},
            "uncertain": {"type": "boolean"},
        },
        "required": ["plain_title", "what", "who", "topics", "significance", "significance_reason", "uncertain"],
        "additionalProperties": False,
    }


def prompt_version_for(config: AppConfig) -> str:
    schema = build_schema([t.slug for t in config.topics])
    return hashlib.sha256(json.dumps([INSTRUCTIONS, schema], ensure_ascii=False).encode()).hexdigest()[:12]


class ClaudeSummarizer:
    def __init__(self, config: AppConfig, *, client: anthropic.Anthropic | None = None) -> None:
        self._config = config
        self.model = config.claude.model
        self._effort = config.claude.effort
        self._schema = build_schema([t.slug for t in config.topics])
        self.prompt_version = prompt_version_for(config)
        self._client = client if client is not None else anthropic.Anthropic()
        topic_lines = "\n".join(f"- `{t.slug}`: {t.label}" for t in config.topics)
        system_text = f"{INSTRUCTIONS}\nTillatte emner (`topics`):\n{topic_lines}"
        self._system: list[BetaTextBlockParam] = [
            {"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}
        ]

    def summarize(self, item: SourceItem, prompt_text: str) -> SummaryResult:
        output_config: BetaOutputConfigParam = {
            "effort": self._effort,
            "format": {"type": "json_schema", "schema": self._schema},
        }
        try:
            response = self._client.beta.messages.create(
                model=self.model,
                max_tokens=1600,
                system=self._system,
                messages=[{"role": "user", "content": prompt_text}],
                output_config=output_config,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as error:
            raise AuthFailed(f"{item.id}: {error}") from error
        except anthropic.APIError as error:
            raise SummarizeFailed(f"{item.id}: {error}") from error

        in_tokens = response.usage.input_tokens
        out_tokens = response.usage.output_tokens
        if response.stop_reason == "refusal":
            raise SummarizeFailed(f"{item.id}: model refused response")
        try:
            text_block = next(block.text for block in response.content if block.type == "text")
            answer = json.loads(text_block)
        except (StopIteration, ValueError) as error:
            raise SummarizeFailed(f"{item.id}: invalid JSON answer (stop_reason={response.stop_reason})") from error

        valid_slugs = self._config.topic_by_slug
        topics = tuple(dict.fromkeys(slug for slug in answer["topics"] if slug in valid_slugs))[:2]
        if not topics:
            topics = ("forvaltning",) if "forvaltning" in valid_slugs else (self._config.topics[-1].slug,)
        summary = Summary(
            plain_title=" ".join(str(answer["plain_title"]).split()),
            what=" ".join(str(answer["what"]).split()),
            who=" ".join(str(answer["who"]).split()),
            topics=topics,
            significance=Significance(answer["significance"]),
            significance_reason=" ".join(str(answer["significance_reason"]).split()),
            uncertain=bool(answer["uncertain"]),
            model=response.model,
            prompt_version=self.prompt_version,
            manual=False,
        )
        return SummaryResult(summary=summary, input_tokens=in_tokens, output_tokens=out_tokens)


def claude_summarizer(config: AppConfig) -> ClaudeSummarizer | None:
    """Return a ClaudeSummarizer when Anthropic credentials are available, else None."""
    client = anthropic.Anthropic()
    if client.api_key is None and client.auth_token is None and getattr(client, "credentials", None) is None:
        return None
    return ClaudeSummarizer(config, client=client)


def prepare_prompt_text(item: SourceItem, http: Http | None, *, max_chars: int) -> str:
    """Build the user message for Claude. HTML-first, falling back to primary PDF only when HTML is thin."""
    body = item.source_text.strip()
    if len(body) < MIN_HTML_CHARS and item.pdf_url and http is not None:
        try:
            pdf_bytes = http.get(item.pdf_url, keep=False)
            extracted = extract_text(pdf_bytes, "pdf").strip()
            if extracted:
                body = f"{body}\n\n[Utdrag fra hoveddokument PDF]\n{extracted}".strip()
        except (Blocked, FetchError) as error:
            log.warning("%s: PDF fallback skipped (%s)", item.id, error)

    lines = [
        f"Stadium: {item.stage.label}",
        f"Departement: {item.ministry}",
        f"Offisiell tittel: {item.title}",
    ]
    if item.section:
        lines.append(f"Statsråd-seksjon: {item.section}")
    if item.published:
        lines.append(f"Publisert: {short_date(item.published)}")
    if item.deadline:
        lines.append(f"Høringsfrist: {short_date(item.deadline)}")
    if item.related_urls:
        lines.append("Relaterte lenker: " + "; ".join(title for title, _ in item.related_urls))
    lines.append("")
    lines.append("Kildetekst:")
    header = "\n".join(lines) + "\n"
    budget = max(200, max_chars - len(header))
    if len(body) > budget:
        body = body[:budget].rsplit(" ", 1)[0] + "\n[... avkortet ...]"
    return header + (body or "(Ingen brødtekst tilgjengelig.)")


@dataclass(frozen=True, slots=True)
class BatchResult:
    items: dict[ItemId, StoredItem]
    summarized: int
    cached: int
    failed: int
    budget_stopped: bool
    auth_failed: bool
    input_tokens: int
    output_tokens: int
    estimated_usd: float


def update_items(
    existing: Mapping[ItemId, StoredItem],
    collected_items: Sequence[SourceItem],
    *,
    claude_cfg: ClaudeConfig,
    summarizer: Summarizer | None,
    http: Http | None,
    now: datetime,
) -> BatchResult:
    """Merge freshly collected items into the store, summarizing only new or changed items within budget."""
    merged = dict(existing)
    summarized = cached = failed = 0
    budget_stopped = auth_failed = False
    input_tokens = output_tokens = 0

    for source in collected_items:
        prev = merged.get(source.id)
        if not needs_summary(prev, source):
            merged[source.id] = merge_source_item(prev, source, now=now)
            cached += 1
            continue

        if summarizer is None or auth_failed or budget_stopped:
            merged[source.id] = merge_source_item(prev, source, now=now)
            if summarizer is not None:
                failed += 1
            continue

        spent = usd(claude_cfg, input_tokens, output_tokens)
        if claude_cfg.max_run_usd > 0 and spent >= claude_cfg.max_run_usd:
            budget_stopped = True
            log.warning(
                "Stopping summarization: per-run USD cap ($%.2f) reached at $%.4f",
                claude_cfg.max_run_usd,
                spent,
            )
            merged[source.id] = merge_source_item(prev, source, now=now)
            continue

        prompt_text = prepare_prompt_text(source, http, max_chars=claude_cfg.max_chars)
        try:
            result = summarizer.summarize(source, prompt_text)
        except AuthFailed as error:
            auth_failed = True
            failed += 1
            log.warning("Anthropic auth failed (%s); skipping remaining summaries", error)
            merged[source.id] = merge_source_item(prev, source, now=now)
            continue
        except SummarizeFailed as error:
            failed += 1
            log.warning("Summary failed for %s: %s", source.id, error)
            merged[source.id] = merge_source_item(prev, source, now=now)
            continue

        input_tokens += result.input_tokens
        output_tokens += result.output_tokens
        summarized += 1
        merged[source.id] = merge_source_item(prev, source, now=now, summary=result.summary)

    return BatchResult(
        items=merged,
        summarized=summarized,
        cached=cached,
        failed=failed,
        budget_stopped=budget_stopped,
        auth_failed=auth_failed,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        estimated_usd=usd(claude_cfg, input_tokens, output_tokens),
    )


_BRIEF_INSTRUCTIONS = """\
Du skriver «Uken på 30 sekunder» for forsiden av Statsblikk — en nøytral, lettfattelig oppsummering på bokmål \
av de 3–4 viktigste sakene fra regjeringen den siste tiden.

Regler:
- Skriv én kort, samlende overskrift (maks 75 tegn) og 3 til 4 korte kulepunkter (1 stram setning per punkt).
- Hvert kulepunkt må peke til én eksakt `item_id` fra listen du får.
- Hold deg strengt til fakta. Skille tydelig mellom vedtak og forslag.
"""

_BRIEF_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "bullets": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "item_id": {"type": "string"},
                },
                "required": ["text", "item_id"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["headline", "bullets"],
    "additionalProperties": False,
}


def _brief_prompt_lines(items: Sequence[StoredItem]) -> list[str]:
    lines = []
    for item in items:
        title = item.summary.plain_title if item.summary else item.title
        what = item.summary.what if item.summary else ""
        lines.append(f"- {item.id} [{item.stage.label}, {short_date(item.effective_date())}]: {title} — {what}")
    return lines


def brief_fingerprint(items: Sequence[StoredItem]) -> str:
    """Changes whenever the brief prompt would change: the instructions, the schema or any item line."""
    payload = [_BRIEF_INSTRUCTIONS, _BRIEF_SCHEMA, _brief_prompt_lines(items)]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()[:16]


def generate_weekly_brief(
    recent_items: Sequence[StoredItem],
    *,
    existing: WeeklyBrief | None,
    config: AppConfig,
    summarizer: Summarizer | None,
    now: datetime,
    spent_usd: float = 0.0,
) -> tuple[WeeklyBrief | None, int, int]:
    """Generate or reuse the front-page 30-second brief from the top recent items.

    Pass items with manual overrides applied and hidden items removed: the brief is AI text on the front page and
    must not repeat anything an editor corrected or hid. `spent_usd` is what this run has already spent; the call is
    skipped once that reaches `max_run_usd`. Returns the brief plus the input and output tokens actually billed.
    """
    candidates = [i for i in recent_items if i.summary is not None and i.summary.significance is not Significance.MINOR]
    candidates.sort(
        key=lambda i: (
            0 if i.summary and i.summary.significance is Significance.MAJOR else 1,
            -i.effective_date().toordinal(),
            i.id,
        )
    )
    top = candidates[:8]
    if not top:
        return existing, 0, 0
    fp = brief_fingerprint(top)
    if existing is not None and existing.fingerprint == fp:
        return existing, 0, 0
    if not isinstance(summarizer, ClaudeSummarizer):
        return existing, 0, 0
    cap = config.claude.max_run_usd
    if cap > 0 and spent_usd >= cap:
        log.warning("Skipping weekly brief: per-run USD cap ($%.2f) reached at $%.4f", cap, spent_usd)
        return existing, 0, 0

    user_text = "Her er de viktigste sakene fra regjeringen den siste tiden:\n" + "\n".join(_brief_prompt_lines(top))
    output_config: BetaOutputConfigParam = {
        "effort": config.claude.effort,
        "format": {"type": "json_schema", "schema": _BRIEF_SCHEMA},
    }
    try:
        response = summarizer._client.beta.messages.create(
            model=summarizer.model,
            max_tokens=800,
            system=[{"type": "text", "text": _BRIEF_INSTRUCTIONS}],
            messages=[{"role": "user", "content": user_text}],
            output_config=output_config,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.APIError as error:
        log.warning("Weekly brief generation skipped: %s", error)
        return existing, 0, 0

    # The call was billed from here on, so every return reports its tokens.
    in_tokens = response.usage.input_tokens
    out_tokens = response.usage.output_tokens
    if response.stop_reason == "refusal":
        log.warning("Weekly brief generation skipped: model refused")
        return existing, in_tokens, out_tokens
    valid_ids = {i.id for i in top}
    try:
        raw = json.loads(next(block.text for block in response.content if block.type == "text"))
        headline = " ".join(str(raw["headline"]).split())
        # Keep only bullets that point at an item we sent, so every bullet links to a story page.
        bullets = tuple(
            (" ".join(str(b["text"]).split()), str(b["item_id"]))
            for b in raw["bullets"]
            if str(b["item_id"]) in valid_ids and str(b["text"]).strip()
        )[:4]
    except (StopIteration, ValueError, KeyError, TypeError, AttributeError) as error:
        log.warning("Weekly brief generation skipped: unusable answer (%s)", error)
        return existing, in_tokens, out_tokens
    if not headline or not bullets:
        return existing, in_tokens, out_tokens
    brief = WeeklyBrief(headline=headline, bullets=bullets, fingerprint=fp, generated_at=now, model=response.model)
    return brief, in_tokens, out_tokens
