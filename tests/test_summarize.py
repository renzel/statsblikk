import json
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

from statsblikk.config import AppConfig, ClaudeConfig, load_config
from statsblikk.domain import ItemId, Significance, SourceItem, Stage, Status, Summary, item_id
from statsblikk.store import StoredItem
from statsblikk.summarize import (
    AuthFailed,
    ClaudeSummarizer,
    SummaryResult,
    brief_fingerprint,
    generate_weekly_brief,
    prepare_prompt_text,
    update_items,
)

REPO = Path(__file__).resolve().parents[1]


class _StubSummarizer:
    model = "stub-sonnet"
    prompt_version = "v1"

    def __init__(self, *, in_tokens: int = 1000, out_tokens: int = 200, fail_auth: bool = False) -> None:
        self.calls: list[str] = []
        self._in = in_tokens
        self._out = out_tokens
        self._fail_auth = fail_auth

    def summarize(self, item: SourceItem, prompt_text: str) -> SummaryResult:
        self.calls.append(item.id)
        if self._fail_auth:
            raise AuthFailed("bad key")
        return SummaryResult(
            summary=Summary(
                plain_title=f"Klarspråk: {item.title}",
                what="Regjeringen foreslår nye regler.",
                who="Alle innbyggere",
                topics=("forvaltning",),
                significance=Significance.NORMAL,
                significance_reason="Standard sak",
                uncertain=False,
                model=self.model,
                prompt_version=self.prompt_version,
            ),
            input_tokens=self._in,
            output_tokens=self._out,
        )


def _source(native: str, text: str = "Lenger tekst " * 40) -> SourceItem:
    return SourceItem(
        id=item_id("prop", native),
        stage=Stage.PROPOSISJON,
        title=f"Prop. {native} L",
        ministry="Finansdepartementet",
        url=f"https://www.regjeringen.no/no/dokumenter/p/id{native}/",
        published=date(2026, 12, 4),
        deadline=None,
        status=Status.PUBLISHED,
        source_text=text,
    )


def test_update_items_caches_unchanged_and_resummarizes_changed():
    cfg = ClaudeConfig("stub", "low", 25000, 1.0, 2.0, 10.0)
    stub = _StubSummarizer()
    now = datetime(2026, 12, 7, 14, 0)

    first = update_items({}, [_source("1"), _source("2")], claude_cfg=cfg, summarizer=stub, http=None, now=now)
    assert first.summarized == 2
    assert first.cached == 0
    assert stub.calls == ["prop:1", "prop:2"]

    second = update_items(
        first.items,
        [_source("1"), _source("2", text="Ny endret brødtekst " * 30)],
        claude_cfg=cfg,
        summarizer=stub,
        http=None,
        now=now,
    )
    assert second.cached == 1
    assert second.summarized == 1
    assert stub.calls == ["prop:1", "prop:2", "prop:2"]


def test_update_items_stops_when_run_usd_cap_is_reached():
    # Each call costs $0.20 (100_000 in @ $2/M). Cap is $0.25 -> should run 2 calls and stop before the 3rd.
    cfg = ClaudeConfig("stub", "low", 25000, 0.25, 2.0, 0.0)
    stub = _StubSummarizer(in_tokens=100_000, out_tokens=0)
    now = datetime(2026, 12, 7, 14, 0)

    res = update_items(
        {},
        [_source("1"), _source("2"), _source("3")],
        claude_cfg=cfg,
        summarizer=stub,
        http=None,
        now=now,
    )
    assert res.summarized == 2
    assert res.budget_stopped is True
    assert stub.calls == ["prop:1", "prop:2"]
    assert res.items[item_id("prop", "3")].summary is None


def test_auth_failure_halts_remaining_calls():
    cfg = ClaudeConfig("stub", "low", 25000, 1.0, 2.0, 10.0)
    stub = _StubSummarizer(fail_auth=True)
    res = update_items(
        {}, [_source("1"), _source("2")], claude_cfg=cfg, summarizer=stub, http=None, now=datetime(2026, 12, 7, 14, 0)
    )
    assert res.auth_failed is True
    assert stub.calls == ["prop:1"]


def test_prepare_prompt_text_truncates_to_max_chars():
    item = _source("99", text="ord " * 5000)
    prompt = prepare_prompt_text(item, http=None, max_chars=800)
    assert "[... avkortet ...]" in prompt
    assert len(prompt) <= 860


class _FakeClaude:
    """Stands in for anthropic.Anthropic: records each request and answers with the queued texts in order."""

    def __init__(self, *answers: str, in_tokens: int = 400, out_tokens: int = 60) -> None:
        self.requests: list[dict[str, object]] = []
        self._answers = list(answers)
        self._usage = SimpleNamespace(input_tokens=in_tokens, output_tokens=out_tokens)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **request: object) -> SimpleNamespace:
        self.requests.append(request)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self._answers.pop(0))],
            usage=self._usage,
            stop_reason="end_turn",
            model="claude-test",
        )


def _app_config(*, max_run_usd: float = 1.0) -> AppConfig:
    cfg = load_config(REPO / "config" / "topics.toml")
    return replace(cfg, claude=replace(cfg.claude, max_run_usd=max_run_usd))


def _stored_item(native: str, *, what: str = "Regjeringen foreslår nye regler.") -> StoredItem:
    return StoredItem(
        id=ItemId(f"prop:{native}"),
        stage=Stage.PROPOSISJON,
        title=f"Prop. {native} L",
        ministry="Finansdepartementet",
        url=f"https://www.regjeringen.no/no/dokumenter/p/id{native}/",
        published=date(2026, 12, 4),
        deadline=None,
        status=Status.PUBLISHED,
        section="",
        source_hash=f"hash-{native}",
        related=(),
        first_seen=date(2026, 12, 4),
        updated_at=datetime(2026, 12, 7, 14, 0),
        summary=Summary(
            plain_title=f"Klarspråk {native}",
            what=what,
            who="Alle innbyggere",
            topics=("forvaltning",),
            significance=Significance.MAJOR,
            significance_reason="Bred effekt",
            uncertain=False,
            model="stub-sonnet",
        ),
    )


def _brief(fake: _FakeClaude, cfg: AppConfig, *, spent_usd: float = 0.0):
    return generate_weekly_brief(
        [_stored_item("1")],
        existing=None,
        config=cfg,
        summarizer=ClaudeSummarizer(cfg, client=fake),  # type: ignore[arg-type]
        now=datetime(2026, 12, 7, 14, 0),
        spent_usd=spent_usd,
    )


def test_weekly_brief_is_skipped_once_the_run_has_spent_its_cap():
    fake = _FakeClaude('{"headline": "Ukens viktigste", "bullets": []}')
    assert _brief(fake, _app_config(max_run_usd=0.5), spent_usd=0.5) == (None, 0, 0)
    assert fake.requests == []


def test_weekly_brief_reports_billed_tokens_when_the_answer_is_unusable():
    fake = _FakeClaude("dette er ikke JSON", in_tokens=400, out_tokens=60)
    assert _brief(fake, _app_config()) == (None, 400, 60)


def test_weekly_brief_keeps_only_bullets_about_items_it_was_given():
    answer = {
        "headline": "Ukens viktigste",
        "bullets": [
            {"text": "Om sak 1.", "item_id": "prop:1"},
            {"text": "Om en sak modellen fant på.", "item_id": "prop:999"},
        ],
    }
    brief, in_tokens, out_tokens = _brief(_FakeClaude(json.dumps(answer)), _app_config())
    assert brief is not None
    assert brief.bullets == (("Om sak 1.", "prop:1"),)
    assert (in_tokens, out_tokens) == (400, 60)


def test_brief_fingerprint_changes_when_an_items_text_is_corrected():
    original = brief_fingerprint([_stored_item("1")])
    assert brief_fingerprint([_stored_item("1", what="Rettet tekst fra redaksjonen.")]) != original
