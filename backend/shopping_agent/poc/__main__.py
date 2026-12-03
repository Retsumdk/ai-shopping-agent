"""``python -m shopping_agent.poc run --source feed`` - the Phase A feasibility run."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from shopping_agent.connectors.base import Connector
from shopping_agent.connectors.fixture_api import ApiConnector
from shopping_agent.connectors.fixture_feed import FeedConnector
from shopping_agent.connectors.fixture_page import PageConnector

from .config import ConfigError, load_gates, load_queries
from .run import render_markdown, report_to_dict, run_poc

SOURCES: dict[str, type] = {
    "fixture-feed": FeedConnector,
    "fixture-api": ApiConnector,
    "fixture-page": PageConnector,
}
ALIASES = {"feed": "fixture-feed", "api": "fixture-api", "page": "fixture-page"}

FIXTURE_CAVEATS = (
    "These numbers come from a frozen capture replayed as if it were live: they test the contract, "
    "the funnel and the gate arithmetic, not a retailer's actual coverage.",
    "Cost is the source's own published request price; page, image and render fetches are not in it yet.",
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shopping_agent.poc", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="measure one source and write the feasibility report")
    run.add_argument("--source", required=True, help="source id, or feed/api/page")
    run.add_argument("--queries", type=Path, default=None, help="label: query list (default: shipped golden set)")
    run.add_argument("--gates", type=Path, default=None, help="thresholds file (default: shipped gates.yaml)")
    run.add_argument("--out", type=Path, default=None, help="write the markdown report here")
    run.add_argument("--json", action="store_true", help="print the report as JSON instead of a summary")
    run.add_argument("--caveat", action="append", default=[], help="a limit to print with the report")
    args = parser.parse_args(argv)

    source_id = ALIASES.get(args.source, args.source)
    factory = SOURCES.get(source_id)
    if factory is None:
        print(f"unknown source {args.source!r}; known: {', '.join(sorted(SOURCES))}", file=sys.stderr)
        return 2
    try:
        queries = load_queries(args.queries) if args.queries else load_queries()
        gates = load_gates(args.gates) if args.gates else load_gates()
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    connector: Connector = factory()
    report = run_poc(connector, queries=queries, gates=gates, caveats=(*FIXTURE_CAVEATS, *args.caveat))
    markdown = render_markdown(report)
    if args.out is not None:
        args.out.write_text(markdown, encoding="utf-8")
    if args.json:
        print(json.dumps(report_to_dict(report), indent=2))
    else:
        for verdict in report.verdicts:
            print(f"{verdict.gate} {verdict.name:<10} {'PASS' if verdict.passed else 'FAIL'}  {verdict.measured}")
        print(
            f"{report.offers} offers over {report.requests} request(s); "
            f"${report.cost_per_1k_offers_usd:.2f} per 1k offers"
        )
        if args.out is not None:
            print(f"report: {args.out}")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
