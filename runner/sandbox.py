"""Audited gem5 controls and an open-loop queue model for fixed batches."""
from __future__ import annotations

import random
from statistics import mean

from workloads import read_json, require, within
from validate import matched, same_work

CYCLES_PER_US = 2_000
CLOCK = 2_000_000_000
DEFAULTS = dict(rr_cycles=[512, 4096], arrival="burst", samples=10_000, warmup=1_000,
                seeds=[11, 29, 47],
                loads=[i/20 for i in range(1,21)] + [i/10 for i in range(11,21)])


def configuration(root, *, order=False):
    """Optional workload-local settings. Freeze all defaults and trace data for audit."""
    root = root.resolve()
    name = "order.sandbox.json" if order else "sandbox.json"
    cfg = read_json(within(root, name)) if order or (root / name).exists() else {}
    allowed = set(DEFAULTS) | {"slo_us", "rates_qps", "trace_us", "measurement"}
    require(isinstance(cfg, dict) and set(cfg) <= allowed, "unknown sandbox.json option")
    require(not {"rates_qps", "loads"} <= set(cfg), "choose rates_qps or loads, not both")
    cfg = {**DEFAULTS, **cfg}
    require(cfg.get("measurement", "auto") in ("auto", "exit", "ksim", "roi", "roi-reverse"),
            "measurement: auto, exit, ksim, roi or roi-reverse")
    if "rates_qps" in cfg:
        del cfg["loads"]

    def positive(v):
        return type(v) in (int, float) and 1e-9 <= v <= 1e15

    def series(key, limit, valid):
        values = cfg[key]
        require(isinstance(values, list) and 1 <= len(values) <= limit
                and all(valid(v) for v in values) and len(set(values)) == len(values),
                f"sandbox.json: invalid or duplicate {key} (1–{limit} entries)")
        cfg[key] = sorted(values)

    series("rr_cycles", 6, lambda v: type(v) is int and 1 <= v <= 0xffffffff)
    series("rates_qps" if "rates_qps" in cfg else "loads", 64, positive)
    series("seeds", 16, lambda v: type(v) is int and 0 <= v < 2**32)
    require("slo_us" not in cfg or positive(cfg["slo_us"]), "slo_us must be positive")
    for key, minimum in (("samples", 1000), ("warmup", 0)):
        value = cfg[key]
        require(type(value) is int and minimum <= value <= 1_000_000 and value % 8 == 0,
                f"{key} must be a multiple of 8 in [{minimum}, 1000000]")
    require(cfg["arrival"] in ("burst", "poisson", "trace"), "arrival: burst, poisson or trace")
    require(("trace_us" in cfg) == (cfg["arrival"] == "trace"), "trace requires a trace_us path")
    if cfg["arrival"] == "trace":
        file = within(root, cfg["trace_us"])
        times = read_json(file)
        count = cfg["samples"] + cfg["warmup"]
        require(isinstance(times, list) and len(times) >= count
                and all(type(x) in (float, int) and 0 <= x <= 1e15 for x in times)
                and all(a <= b for a, b in zip(times, times[1:]))
                and times[count - 1] - times[cfg["warmup"]] >= 1e-9,
                f"{file}: need at least {count} ordered request timestamps in µs with a positive span")
        cfg.update(timestamps_us=times[:count], seeds=[None])
    return cfg


def policies(n, cfg):
    yield f"fifo{n}", "fifo", 0
    yield f"vmt{n}", "vmt", 0
    if cfg:
        for quantum in cfg["rr_cycles"]:
            yield f"rr{quantum}_{n}", "rr", quantum
        yield f"ideal{n}", "ideal", 0


def experiments(tasks, sizes, cfg):
    """Keep historical run names. An identical job needs only one solo run."""
    yield "smt2", "smt", tasks[:2], 0
    for n in sizes:
        for tag, mode, quantum in policies(n, cfg):
            yield tag, mode, tasks[:n], quantum
    if cfg:
        for i, task in enumerate(tasks):
            if tasks.index(task) == i:
                yield f"solo{i}", "solo", [task], 0


def completion(run, proc):
    tick = proc["roi_end_tick"] if "barrier_tick" in run else proc["exit_tick"]
    return (tick - run.get("barrier_tick", 0)) / 500


def profiles(row, tasks, n, cfg):
    """Refuse the whole N-way comparison on any missing or incompatible control."""
    runs = row["runs"]
    fifo = runs[f"fifo{n}"]
    baseline = []
    for i, task in enumerate(tasks[:n]):
        tag = f"solo{tasks.index(task)}"
        solo = runs[tag]
        same_work(fifo["processes"][i], solo["processes"][0], solo=True)
        duration = completion(solo, solo["processes"][0])
        require(duration > 0, f"{tag}: empty solo measurement")
        baseline.append((tag, duration))
    metrics, requests = [], []
    for tag, mode, quantum in policies(n, cfg):
        run = runs[tag]
        if mode != "fifo":
            matched(fifo, run, mode)
        policy = f"RR {quantum}" if quantum else mode.upper()
        per_job = []
        for i, proc in enumerate(run["processes"]):
            solo_tag, alone = baseline[i]
            finish = completion(run, proc)
            wait = (proc["first_grant_tick"] - run.get("barrier_tick", 0)) / 500
            if "barrier_tick" in run:
                wait -= 1
            require(0 <= wait < finish <= run["cycles"], f"{tag}: invalid latency T{i}")
            ref = completion(fifo, fifo["processes"][i])
            per_job.append(dict(policy=policy, index=i, program=proc["program"], solo_tag=solo_tag,
                                solo_cycles=alone, wait_cycles=wait, latency_cycles=finish,
                                slowdown=finish / alone, delta_vs_fifo_cycles=finish - ref))
        requests.extend(per_job)
        cycles = run["cycles"]
        running = run["running_slots"]
        transfer = run["rms_slots"] + run["switch_slots"]
        metrics.append(dict(policy=policy, tag=tag, cycles=cycles, speedup=fifo["cycles"] / cycles,
                            service_qps=n * CLOCK / cycles, ipc=run["insts"] / cycles,
                            l2_mpki=1000 * run["l2_misses"] / run["insts"],
                            running_pct=50 * running / cycles, transfer_pct=50 * transfer / cycles,
                            drain_pct=50 * run["drain_slots"] / cycles, switches=run["switches"],
                            mean_wait_us=mean(p["wait_cycles"] for p in per_job) / CYCLES_PER_US,
                            mean_us=mean(p["latency_cycles"] for p in per_job) / CYCLES_PER_US,
                            max_us=max(p["latency_cycles"] for p in per_job) / CYCLES_PER_US,
                            mean_slowdown=mean(p["slowdown"] for p in per_job),
                            max_slowdown=max(p["slowdown"] for p in per_job),
                            earlier=sum(p["delta_vs_fifo_cycles"] < 0 for p in per_job),
                            later=sum(p["delta_vs_fifo_cycles"] > 0 for p in per_job)))
    return metrics, requests


def arrivals(cfg, n, seed):
    """Open-loop times at one request per unit. Scale the SAME path for every rate and policy."""
    count = cfg["samples"] + cfg["warmup"]
    if cfg["arrival"] == "trace":
        t = cfg["timestamps_us"]
        scale = (count - 1) / (t[-1] - t[0])
        return [(x - t[0]) * scale for x in t]
    rng = random.Random(seed)
    group = n if cfg["arrival"] == "burst" else 1
    now, path = 0., []
    for _ in range(count // group):
        path.extend([now] * group)
        now += rng.expovariate(1 / group)
    return path


def percentile(ordered, p):
    """Nearest rank, with no interpolation."""
    return ordered[(len(ordered) * p + 99) // 100 - 1]


def trial(times, warmup, jobs, service, slo_us):
    """One core admits the next full batch after the previous batch releases it.

    All quantities here are in simulated cycles. No arrivals depend on completions.
    Include warm-up backlog, then fully drain the measured cohort (no censoring).
    """
    n = len(jobs)
    ready = 0.
    latencies, waits, slowdowns = [], [], []
    offsets = [(p["latency_cycles"], p["wait_cycles"], p["solo_cycles"]) for p in jobs]
    for start in range(0, len(times), n):
        admit = max(ready, times[start + n - 1])
        ready = admit + service
        if start < warmup:
            continue
        for i, (finish, wait, alone) in enumerate(offsets):
            queued = admit - times[start + i]
            latency = queued + finish
            latencies.append(latency)
            waits.append(queued + wait)
            slowdowns.append(latency / alone)
    latencies.sort()
    waits.sort()
    slowdowns.sort()
    return dict(completed_qps=len(latencies) * CLOCK / (ready - times[warmup]),
                p50_us=percentile(latencies, 50) / CYCLES_PER_US,
                p95_us=percentile(latencies, 95) / CYCLES_PER_US,
                p99_us=percentile(latencies, 99) / CYCLES_PER_US,
                p99_wait_us=percentile(waits, 99) / CYCLES_PER_US,
                p99_slowdown=percentile(slowdowns, 99),
                met_pct=100 * sum(t <= slo_us * CYCLES_PER_US for t in latencies) / len(latencies))


def evaluate(row, tasks, n, cfg):
    metrics, requests = profiles(row, tasks, n, cfg)
    fifo = metrics[0]
    slo = cfg.get("slo_us", 4 * fifo["cycles"] / CYCLES_PER_US)
    rates = cfg.get("rates_qps") or [x * fifo["service_qps"] for x in cfg["loads"]]
    trials, sweep = [], []
    for seed in cfg["seeds"]:
        normalized = arrivals(cfg, n, seed)
        for rate in rates:
            scale = CLOCK / rate
            times = [t * scale for t in normalized]
            for i, metric in enumerate(metrics):
                jobs = requests[i*n:(i+1)*n]
                result = trial(times, cfg["warmup"], jobs, metric["cycles"], slo)
                trials.append(dict(policy=metric["policy"], offered_qps=rate, seed=seed, **result))
    for m in metrics:
        m["slo_qps"] = None
        for rate in rates:
            runs = [t for t in trials if t["policy"] == m["policy"] and t["offered_qps"] == rate]
            # Do not label an overloaded finite queue sustainable, even with a lax SLO.
            stable = rate < m["service_qps"]
            tails = {key:max(t[key] for t in runs) for key in
                     ("p50_us", "p95_us", "p99_us", "p99_wait_us", "p99_slowdown")}
            passed = stable and tails["p99_us"] <= slo
            if passed:
                m["slo_qps"] = rate
            sweep.append(dict(policy=m["policy"], offered_qps=rate, stable=stable, passed=passed,
                              completed_qps=mean(t["completed_qps"] for t in runs),
                              met_pct=min(t["met_pct"] for t in runs), **tails))
    return dict(slo_us=slo, metrics=metrics, requests=requests, sweep=sweep, trials=trials)
