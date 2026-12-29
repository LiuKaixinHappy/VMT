#!/usr/bin/env python3
"""Read-only ELF triage. A matching file word is never proof of retirement."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runner"))
from ksim import DUMP, RESET, inspect
from validate import KSIM_ENTRY, KSIM_FIRST, KSIM_PRE, KSIM_STOP, ROI_BARRIER, ROI_END, ROI_MARK
from workloads import discover


def inspect_log(path):
    """Summarize partial/legacy launches without claiming a validated comparison."""
    log = path.read_text(errors="replace")
    config = path.with_name("config.json")
    cpu = json.loads(config.read_text())["system"]["cpu"] if config.is_file() else {}
    n = cpu.get("numThreads", 0)
    start_word = cpu.get("vmtRoiStart")
    marks = ROI_MARK.findall(log)
    starts = {int(i):pc for kind, i, _, pc, _, _ in marks if kind == "START"}
    pre_insts = {int(i):int(count) for kind, i, _, _, _, count in marks if kind == "START"}
    pre = {int(i):pc for i, _, pc in KSIM_PRE.findall(log)}
    entries = {int(i):pc for i, _, pc in KSIM_ENTRY.findall(log)}
    ends = {int(i):pc for kind, i, _, pc, _, _ in marks if kind == "END"}
    stops = {int(i):f"{kind}@{pc}" for i, _, pc, kind, _, _, _ in KSIM_STOP.findall(log)}
    first = {int(i):pc for i, _, pc in KSIM_FIRST.findall(log)}
    missing = sorted(set(range(n)) - (set(ends) | set(stops)))
    stats = path.with_name("stats.txt")
    blocks = None
    if stats.is_file():
        with stats.open(errors="replace") as stream:
            blocks = sum("Begin Simulation Statistics" in line for line in stream)
    if not cpu:
        message = "No config.json. Check the executable and startup errors."
    elif start_word != DUMP:
        message = "No dump START configured. Check --roi/--ksim, VMT_GEM5 and VMT_NATIVE_IMAGE."
    elif len(set(starts) | set(entries)) != n or not ROI_BARRIER.search(log):
        message = "Missing START or common barrier. Check launcher execution and the first failing TID."
    elif missing:
        label = "Entry selected" if entries else "START retired"
        message = label + ", missing END/STOP for TID " + ",".join(map(str, missing))
    elif not ROI_END.search(log) or blocks != 1:
        message = "Check final termination or multiple statistics dumps."
    else:
        message = "Boundary events present. Use scripts/check_run.py for full validation."
    failure = next((line for line in log.splitlines() if any(
        text in line for text in ("fatal:", "panic:", "RuntimeError:", "simulate() limit reached"))), "")
    return dict(file=str(path), threads=n, vmtKsim=cpu.get("vmtKsim"),
                vmtRoiStart=hex(start_word) if start_word is not None else None, stats_blocks=blocks,
                pre=pre, pre_insts=pre_insts, entries=entries, starts=starts, first=first, ends=ends,
                stops=stops, message=message, failure=failure[:500])


def logs(root, as_json):
    if root.is_file():
        paths = [root]
    elif (root / "gem5.log").is_file():
        paths = [root / "gem5.log"]
    else:
        paths = sorted(root.glob("raw/*/*/gem5.log"))
    if not paths:
        raise ValueError("Specify a run directory, raw job directory or gem5.log")
    rows = [inspect_log(path) for path in paths]
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    for row in rows:
        print(f"{row['file']}  vmtRoiStart={row['vmtRoiStart']}  vmtKsim={row['vmtKsim']}"
              f"  stats_blocks={row['stats_blocks']}")
        for key in ("pre", "pre_insts", "entries", "starts", "first", "ends", "stops"):
            if row[key]:
                print(f"  {key}  " + "  ".join(f"T{i}={pc}" for i, pc in sorted(row[key].items())))
        print("  " + row["message"])
        if row["failure"]:
            print("  " + row["failure"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="AArch64 static ELF, directory or --logs result path")
    parser.add_argument("--logs", action="store_true", help="inspect a run directory or gem5.log")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()
    if args.logs:
        return logs(args.input, args.json)
    paths = ([args.input / name for name in discover(args.input)[0]]
             if args.input.is_dir() else [args.input])
    rows = []
    failed = False
    for path in paths:
        try:
            info = inspect(path)
        except (OSError, ValueError) as exc:
            info = dict(file=str(path), error=str(exc))
            failed = True
        rows.append(info)
        if args.json:
            continue
        if "error" in info:
            print(f"{path}  ERROR  {info['error']}")
            continue
        print(f"{path}  entry={info['entry']}  file={info['entry_offset']}  word={info['entry_word']}")
        for word, matches in info["markers"].items():
            print(f"  {word}  bytes={matches['matches']}  aligned executable PT_LOAD={matches['executable_matches']}")
            for hit in matches["examples"]:
                where = ", ".join(hit["executable_vas"]) or (
                    "not aligned executable code" if hit["in_pt_load"] else "outside PT_LOAD")
                hint = f"  section={hit['section']} ({hit['section_va'] or 'no VA'})" if "section" in hit else ""
                print(f"    file={hit['file_offset']}  {where}{hint}")
            if matches["matches"] > len(matches["examples"]):
                print("    ... first 16 examples only")
        if info["entry_word"] == hex(RESET):
            print("  Entry is END. Check the marker order before using --ksim.")
        elif not info["entry_dump"]:
            print("  Ordinary entry. --ksim executes startup instructions until the first committed START.")
            if not info["markers"][hex(DUMP)]["executable_matches"]:
                print("  No executable START in PT_LOAD. Check restored mappings. Choose --start-at-entry"
                      " only if measurement includes the first instruction.")
        if not info["markers"][hex(RESET)]["executable_matches"]:
            print("  No file-backed executable END. Supply --ksim --insts N, --ksim --end-pc PC,"
                  " or explicit recovery metadata in ksim.json.")
        print("  Static inspection only. Check gem5.log for actual START and END/STOP retirements.")
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(str(exc))
