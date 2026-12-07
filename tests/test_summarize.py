from datetime import date, datetime

from statsblikk.config import ClaudeConfig
from statsblikk.domain import Significance, SourceItem, Stage, Status, Summary, item_id
from statsblikk.summarize import AuthFailed, SummaryResult, prepare_prompt_text, update_items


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
