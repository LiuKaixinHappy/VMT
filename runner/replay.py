"""Entry point inside the historical experiment container."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

from run import ROOT, binary, digest, write_json, RELEASE

sys.path.insert(0, str(ROOT))
import campaign

OUT = Path("/out")
SUITES = "full layout study capacity isolation translation mixedl2".split()


def run(script, *opts):
    subprocess.run([sys.executable, "-B", str(ROOT/script), *opts], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--gem5", type=Path)
    selector.add_argument("--runtime", type=Path)
    parser.add_argument("--suite", required=True)
    parser.add_argument("--selection", default="")
    parser.add_argument("--workers", type=int, required=True)
    args = parser.parse_args()
    suites = SUITES if args.suite == "all" else [args.suite]
    if not 1 <= args.workers <= 99:
        parser.error("VMT_WORKERS must be 1 to 99")
    if args.suite == "custom":
        os.environ["VMT_JOBS"] = args.selection
        args.selection = ""
    for suite in suites:
        selected = [r for r in campaign.plan(suite)
                    if not args.selection or re.search(args.selection, campaign.name(r))]
        if not selected:
            parser.error("unknown suite or no matching cases")
        if any(r["mode"] == "stock" for r in selected) and not campaign.BASE.is_file():
            parser.error("Stock controls require ./build.sh base or GEM5_BASE=/path/to/base.opt. "
                         "The main ./run.sh and the demo do not require it.")
    sources = []
    with binary(args) as gem5:
        os.environ["GEM5_VMT"] = str(gem5)
        records = {str(gem5): RELEASE if args.runtime else digest(gem5)}
        if campaign.BASE.is_file():
            records[str(campaign.BASE)] = digest(campaign.BASE)
        write_json(OUT/"binaries.json", records)
        for suite in suites:
            options = ["--only="+args.selection] if args.selection else []
            run("campaign.py", "--out", OUT, "--suite", suite, "--workers", str(args.workers), *options)
            sources.append(OUT / (suite + ("-subset" if args.selection else "") + ".csv"))
    options = ["--audit"] if args.suite == "all" else []
    run("scripts/compare.py", "--out", OUT/"comparison.csv", *options, *sources)
    run("scripts/processes.py", "--out", OUT/"processes.csv", "--root", OUT, *sources)
    if (OUT/"comparison.csv").is_file():
        run("scripts/render_results.py", "--out", OUT/"RESULTS.html", *sources)


if __name__ == "__main__":
    main()
