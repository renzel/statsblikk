"""Command-line entry point for Statsblikk."""

import argparse
import functools
import http.server
import logging
import os
import webbrowser
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

from .config import load_config, load_overrides, usd
from .domain import SourceItem
from .fetch import Http
from .site import DEFAULT_REPO_URL, build_site
from .sources import Collected, collected
from .store import DataStore, RunRecord, SourceStatus
from .summarize import Summarizer, claude_summarizer, generate_weekly_brief, update_items

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_DIR = REPO_ROOT / "config"
DEFAULT_DATA_DIR = REPO_ROOT / "data"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "dist"
DEFAULT_CACHE_DIR = REPO_ROOT / ".cache" / "http"
DEFAULT_LOOKBACK_DAYS = 14


def run_update(
    *,
    since: date,
    only: str | None,
    use_ai: bool,
    config_dir: Path,
    data_dir: Path,
    output_dir: Path,
    cache_dir: Path | None,
    today: date,
    now: datetime,
    repo_url: str,
    sources: Sequence[Collected] | None = None,
    http: Http | None = None,
    summarizer: Summarizer | None = None,
) -> int:
    cfg = load_config(config_dir / "topics.toml")
    overrides = load_overrides(config_dir / "overrides.toml", cfg.topic_by_slug.keys())
    store = DataStore(data_dir)
    client = http if http is not None else Http(cache_dir)
    active_sources = sources if sources is not None else collected()

    statuses: dict[str, SourceStatus] = {}
    fresh_items: list[SourceItem] = []
    any_source_failed = False

    for source in active_sources:
        if only and source.key != only:
            continue
        try:
            records = source.collect(client, since)
            statuses[source.key] = SourceStatus(ok=True, items=len(records))
            fresh_items.extend(records)
            print(f"{source.name}: {len(records)} saker hentet (siden {since.isoformat()})")
        except Exception as error:
            any_source_failed = True
            msg = f"{type(error).__name__}: {error}"
            statuses[source.key] = SourceStatus(ok=False, items=0, error=msg)
            print(f"{source.name}: feilet ({msg})")

    active_summarizer: Summarizer | None = summarizer
    if active_summarizer is None and use_ai:
        active_summarizer = claude_summarizer(cfg)
        if active_summarizer is None:
            print("Merk: fant ingen ANTHROPIC_API_KEY — hopper over KI-oppsummering.")

    existing = store.load_all()
    batch = update_items(
        existing,
        fresh_items,
        claude_cfg=cfg.claude,
        summarizer=active_summarizer,
        http=client,
        now=now,
    )
    store.save_all(batch.items)

    # The brief puts AI text on the front page, so it must see the same corrected, unhidden items as the site.
    visible_items = [
        resolved
        for item in batch.items.values()
        if (resolved := item.with_override(overrides.get(item.id))) is not None
    ]
    recent_cutoff = today - timedelta(days=14)
    recent_items = [i for i in visible_items if i.effective_date() >= recent_cutoff]
    brief, brief_in, brief_out = generate_weekly_brief(
        recent_items or visible_items,
        existing=store.load_brief(),
        config=cfg,
        summarizer=active_summarizer if not batch.budget_stopped and not batch.auth_failed else None,
        now=now,
        spent_usd=batch.estimated_usd,
    )
    if brief is not None:
        store.save_brief(brief)

    input_tokens = batch.input_tokens + brief_in
    output_tokens = batch.output_tokens + brief_out
    estimated_usd = usd(cfg.claude, input_tokens, output_tokens)
    run = RunRecord(
        ran_at=now,
        sources=statuses,
        summarized=batch.summarized,
        cached=batch.cached,
        failed=batch.failed,
        budget_stopped=batch.budget_stopped,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        estimated_usd=estimated_usd,
    )
    store.record_run(run)

    counts = build_site(
        batch.items,
        config=cfg,
        overrides=overrides,
        output_dir=output_dir,
        today=today,
        latest_run=run,
        brief=brief,
        repo_url=repo_url,
    )

    print(
        f"Oppsummering: {batch.summarized} nye, {batch.cached} fra cache, {batch.failed} feilet "
        f"(estimert kostnad ${estimated_usd:.4f})."
    )
    if batch.budget_stopped:
        print(
            f"Kostnadsgrensen (${cfg.claude.max_run_usd:.2f}/kjøring) ble nådd; "
            "resterende saker tas ved neste kjøring."
        )
    print(
        f"Nettsted bygget i {output_dir}: {counts['items']} saker, {counts['weeks']} uker, "
        f"{counts['open_horinger']} åpne høringer."
    )
    return 1 if any_source_failed else 0


def run_build(
    *,
    config_dir: Path,
    data_dir: Path,
    output_dir: Path,
    today: date,
    repo_url: str,
) -> int:
    cfg = load_config(config_dir / "topics.toml")
    overrides = load_overrides(config_dir / "overrides.toml", cfg.topic_by_slug.keys())
    store = DataStore(data_dir)
    items = store.load_all()
    counts = build_site(
        items,
        config=cfg,
        overrides=overrides,
        output_dir=output_dir,
        today=today,
        latest_run=store.latest_run(),
        brief=store.load_brief(),
        repo_url=repo_url,
    )
    print(
        f"Nettsted bygget i {output_dir}: {counts['items']} saker, {counts['weeks']} uker, "
        f"{counts['open_horinger']} åpne høringer."
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(prog="statsblikk", description="Statsblikk pipeline CLI")
    parser.add_argument("--config-dir", type=Path, default=DEFAULT_CONFIG_DIR)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--repo-url", default=os.environ.get("STATSBLIKK_REPO_URL", DEFAULT_REPO_URL))

    sub = parser.add_subparsers(dest="command", required=True)

    upd = sub.add_parser(
        "update",
        help="Collect from regjeringen.no, summarize with Claude, save data/, and build dist/",
    )
    upd.add_argument("--since", type=date.fromisoformat, default=date.today() - timedelta(days=DEFAULT_LOOKBACK_DAYS))
    upd.add_argument("--only", choices=[s.key for s in collected()], default=None)
    upd.add_argument("--no-ai", action="store_true", help="Skip Claude API calls and update metadata only")
    upd.add_argument("--cache", type=Path, default=DEFAULT_CACHE_DIR)

    bld = sub.add_parser("build", help="Rebuild static HTML site from data/ and config/ without network calls")
    bld.add_argument("--today", type=date.fromisoformat, default=date.today())

    prv = sub.add_parser("preview", help="Serve dist/ locally for browser preview")
    prv.add_argument("--port", type=int, default=8000)
    prv.add_argument("--open", action="store_true", help="Open the preview URL in your default browser")

    col = sub.add_parser("collect", help="Dry-run collectors and print item counts")
    col.add_argument("--since", type=date.fromisoformat, default=date.today() - timedelta(days=DEFAULT_LOOKBACK_DAYS))
    col.add_argument("--only", choices=[s.key for s in collected()], default=None)
    col.add_argument("--cache", type=Path, default=DEFAULT_CACHE_DIR)

    args = parser.parse_args(argv)

    if args.command == "update":
        return run_update(
            since=args.since,
            only=args.only,
            use_ai=not args.no_ai,
            config_dir=args.config_dir,
            data_dir=args.data_dir,
            output_dir=args.output_dir,
            cache_dir=args.cache,
            today=date.today(),
            now=datetime.now(),
            repo_url=args.repo_url,
        )

    if args.command == "build":
        return run_build(
            config_dir=args.config_dir,
            data_dir=args.data_dir,
            output_dir=args.output_dir,
            today=args.today,
            repo_url=args.repo_url,
        )

    if args.command == "preview":
        if not (args.output_dir / "index.html").exists():
            run_build(
                config_dir=args.config_dir,
                data_dir=args.data_dir,
                output_dir=args.output_dir,
                today=date.today(),
                repo_url=args.repo_url,
            )
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(args.output_dir))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler)
        url = f"http://127.0.0.1:{args.port}/"
        print(f"Forhåndsvisning på {url} (Ctrl+C for å avslutte)")
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return 0

    if args.command == "collect":
        client = Http(args.cache)
        for source in collected():
            if args.only and source.key != args.only:
                continue
            items = source.collect(client, args.since)
            print(f"{source.name}: {len(items)} saker siden {args.since.isoformat()}")
        return 0

    return 2
