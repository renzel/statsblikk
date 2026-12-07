from datetime import date, datetime
from pathlib import Path

from statsblikk.cli import run_build, run_update
from statsblikk.domain import Significance, SourceItem, Stage, Status, Summary, item_id
from statsblikk.sources import Collected
from statsblikk.summarize import SummaryResult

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
