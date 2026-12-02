"""Command-line entry point: ``alphalytica <command>``."""

from __future__ import annotations

import argparse
import json
import runpy
import sys

from .paths import ROOT


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="alphalytica")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("verify", help="check raw-data hashes and the forecast ledger chain")
    sub.add_parser("audit-sources", help="probe primary data endpoints")
    sub.add_parser("tournament", help="run the rolling-origin validation tournament")
    sub.add_parser("ukraine", help="run the Russia-Ukraine forecast pipeline")
    sub.add_parser("dashboard", help="build dashboard/index.html from results/")
    sub.add_parser("latest", help="print the latest ledger forecast")
    a = ap.parse_args(argv)

    if a.cmd == "verify":
        from .forecast import ledger
        from .provenance.store import verify
        probs = {"raw_store": verify(), "ledger": ledger.verify()}
        print(json.dumps(probs, indent=2))
        return 1 if any(probs.values()) else 0
    if a.cmd == "audit-sources":
        from .ingest.live import audit
        print(json.dumps(audit(), indent=2, default=str))
        return 0
    if a.cmd in ("tournament", "ukraine"):
        script = {"tournament": "run_tournament.py", "ukraine": "run_ukraine.py"}[a.cmd]
        runpy.run_path(str(ROOT / "experiments" / script), run_name="__main__")
        return 0
    if a.cmd == "dashboard":
        from .dashboard.build import build
        print(build())
        return 0
    if a.cmd == "latest":
        from .forecast import ledger
        print(json.dumps(ledger.latest(series="russia_ukraine_2022"), indent=2, default=str))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
