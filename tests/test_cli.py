import json
import shutil
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from statsblikk.cli import run_build, run_update
from statsblikk.config import load_config, usd
from statsblikk.domain import Significance, SourceItem, Stage, Status, Summary, item_id
from statsblikk.sources import Collected
from statsblikk.summarize import ClaudeSummarizer, SummaryResult

REPO = Path(__file__).resolve().parents[1]


class _StubSummarizer:
    model = "stub-sonnet"
    prompt_version = "test-v1"

    def summarize(self, item: SourceItem, prompt_text: str) -> SummaryResult:
        return SummaryResult(
            summary=Summary(
                plain_title=f"Enkel tittel: {item.title}",
                what="Regjeringen foreslår nye regler som angår mange.",
                who="Innbyggere og kommuner",
                topics=("bolig-samferdsel",),
                significance=Significance.MAJOR,
                significance_reason="Bred effekt",
                uncertain=False,
                model=self.model,
                prompt_version=self.prompt_version,
            ),
            input_tokens=500,
            output_tokens=120,
        )


def test_end_to_end_update_and_offline_build(tmp_path: Path):
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "dist"

    def fake_collect(http, since):
        return [
            SourceItem(
                id=item_id("prop", "3195440"),
                stage=Stage.PROPOSISJON,
                title="Prop. 33 L (2026–2027) - Lov om forsvarsteknologi",
                ministry="Forsvarsdepartementet",
                url="https://www.regjeringen.no/no/dokumenter/prop.-33-l-20262027/id3195440/",
                published=date(2026, 12, 4),
                deadline=None,
                status=Status.PUBLISHED,
                source_text="Kildetekst som aldri skal lagres i data/ " * 20,
            )
        ]

    code = run_update(
        since=date(2026, 11, 20),
        only=None,
        use_ai=True,
        config_dir=REPO / "config",
        data_dir=data_dir,
        output_dir=out_dir,
        cache_dir=None,
        today=date(2026, 12, 7),
        now=datetime(2026, 12, 7, 14, 0),
        repo_url="https://github.com/example/statsblikk",
        sources=(Collected("proposisjoner", "Proposisjoner", fake_collect),),
        summarizer=_StubSummarizer(),
    )
    assert code == 0
    assert (data_dir / "items" / "2026-12.json").exists()
    assert (data_dir / "runs.json").exists()
    assert "Kildetekst som aldri skal lagres" not in (data_dir / "items" / "2026-12.json").read_text(encoding="utf-8")

    html = (out_dir / "index.html").read_text(encoding="utf-8")
    assert "Enkel tittel: Prop. 33 L (2026–2027)" in html
    assert "sak/prop-3195440/" in html
    # Teasers on list pages carry the AI label too, not only the story page.
    assert '<span class="badge badge--ai">AI-oppsummert</span>' in html

    story_html = (out_dir / "sak" / "prop-3195440" / "index.html").read_text(encoding="utf-8")
    assert "AI-oppsummert" in story_html
    assert "https://github.com/example/statsblikk/issues/new" in story_html

    # Offline rebuild should produce the exact same site without touching the network.
    out_dir_2 = tmp_path / "dist2"
    code2 = run_build(
        config_dir=REPO / "config",
        data_dir=data_dir,
        output_dir=out_dir_2,
        today=date(2026, 12, 7),
        repo_url="https://github.com/example/statsblikk",
    )
    assert code2 == 0
    assert (out_dir_2 / "index.html").read_text(encoding="utf-8") == html


class _FakeClaude:
    """Stands in for anthropic.Anthropic: answers item summaries and the weekly brief, and records each request."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    @staticmethod
    def _is_brief(request: dict[str, Any]) -> bool:
        return "headline" in request["output_config"]["format"]["schema"]["properties"]

    def _create(self, **request: Any) -> SimpleNamespace:
        self.requests.append(request)
        if self._is_brief(request):
            answer: dict[str, Any] = {
                "headline": "Ukens viktigste fra regjeringen",
                "bullets": [{"text": "Regjeringen vil endre reglene.", "item_id": "prop:1"}],
            }
            in_tokens, out_tokens = 300, 40
        else:
            answer = {
                "plain_title": "AI-tittel",
                "what": "Regjeringen foreslår nye regler.",
                "who": "Alle innbyggere",
                "topics": ["forvaltning"],
                "significance": "major",
                "significance_reason": "Bred effekt",
                "uncertain": False,
            }
            in_tokens, out_tokens = 1000, 100
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(answer))],
            usage=SimpleNamespace(input_tokens=in_tokens, output_tokens=out_tokens),
            stop_reason="end_turn",
            model="claude-test",
        )

    def brief_prompt(self) -> str:
        (request,) = [r for r in self.requests if self._is_brief(r)]
        return request["messages"][0]["content"]


def test_weekly_brief_respects_overrides_and_counts_toward_the_run_cost(tmp_path: Path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    shutil.copy(REPO / "config" / "topics.toml", config_dir / "topics.toml")
    (config_dir / "overrides.toml").write_text(
        '["prop:1"]\nplain_title = "Rettet tittel fra redaksjonen"\n\n["prop:2"]\nhidden = true\n', encoding="utf-8"
    )
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "dist"

    def fake_collect(http, since):
        return [
            SourceItem(
                id=item_id("prop", native),
                stage=Stage.PROPOSISJON,
                title=f"Prop. {native} L (2026–2027)",
                ministry="Finansdepartementet",
                url=f"https://www.regjeringen.no/no/dokumenter/prop/id{native}/",
                published=date(2026, 12, 4),
                deadline=None,
                status=Status.PUBLISHED,
                source_text="Kildetekst om forslaget. " * 40,
            )
            for native in ("1", "2")
        ]

    cfg = load_config(config_dir / "topics.toml")
    fake = _FakeClaude()
    code = run_update(
        since=date(2026, 11, 20),
        only=None,
        use_ai=True,
        config_dir=config_dir,
        data_dir=data_dir,
        output_dir=out_dir,
        cache_dir=None,
        today=date(2026, 12, 7),
        now=datetime(2026, 12, 7, 14, 0),
        repo_url="https://github.com/example/statsblikk",
        sources=(Collected("proposisjoner", "Proposisjoner", fake_collect),),
        summarizer=ClaudeSummarizer(cfg, client=fake),  # type: ignore[arg-type]
    )
    assert code == 0

    # The brief sees the editor's title instead of the AI title it replaced, and nothing about the hidden item.
    prompt = fake.brief_prompt()
    assert "Rettet tittel fra redaksjonen" in prompt
    assert "AI-tittel" not in prompt
    assert "prop:2" not in prompt
    assert "Ukens viktigste fra regjeringen" in (out_dir / "index.html").read_text(encoding="utf-8")

    # Two item summaries (1000 in, 100 out each) and the brief (300 in, 40 out) are all billed to this run.
    run = json.loads((data_dir / "runs.json").read_text(encoding="utf-8"))[0]
    assert (run["input_tokens"], run["output_tokens"]) == (2300, 240)
    assert run["estimated_usd"] == pytest.approx(usd(cfg.claude, 2300, 240))
