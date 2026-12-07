from pathlib import Path

import pytest

from statsblikk.config import load_config, load_overrides, usd
from statsblikk.domain import ItemId, Significance

REPO = Path(__file__).resolve().parents[1]


def test_checked_in_topics_and_overrides_are_valid():
    cfg = load_config(REPO / "config" / "topics.toml")
    assert len(cfg.topics) >= 10
    assert "skatt-okonomi" in cfg.topic_by_slug
    assert cfg.claude.max_run_usd > 0
    assert usd(cfg.claude, 1_000_000, 0) == cfg.claude.usd_per_million_input

    overrides = load_overrides(REPO / "config" / "overrides.toml", cfg.topic_by_slug.keys())
    assert overrides == {}


def test_overrides_validate_topic_slugs_and_significance(tmp_path: Path):
    good = tmp_path / "good.toml"
    good.write_text(
        '["prop:123"]\nplain_title = "Ny lov"\ntopics = ["skatt-okonomi"]\nsignificance = "major"\n',
        encoding="utf-8",
    )
    loaded = load_overrides(good, {"skatt-okonomi"})
    assert loaded[ItemId("prop:123")].significance is Significance.MAJOR
    assert loaded[ItemId("prop:123")].plain_title == "Ny lov"

    bad = tmp_path / "bad.toml"
    bad.write_text('["prop:123"]\ntopics = ["ukjent"]\n', encoding="utf-8")
    with pytest.raises(ValueError, match="unknown slugs"):
        load_overrides(bad, {"skatt-okonomi"})
