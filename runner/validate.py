"""Validate a successful simulation before using its cycle counter."""
from __future__ import annotations
import json
from pathlib import Path
import re

from workloads import require, digest

# gem5 right-aligns short timestamps in the syscall trace.
EXIT = re.compile(r"^[ \t]*(\d+): system\.cpu: T(\d+) : syscall Calling (?:exit|exit_group|exitGroup)\((-?\d+)\)", re.M)
END = re.compile(r"^END (\d+) exiting with last active thread context 0$", re.M)
ROI_MARK = re.compile(r"\bVMT_ROI (START|END) tid=(\d+) tick=(\d+) pc=(0x[0-9a-f]+) "
                      r"word=(0x[0-9a-f]+) insts=(\d+)\s*$", re.M)
ROI_BARRIER = re.compile(r"^ROI_BARRIER (\d+)$", re.M)
ROI_END = re.compile(r"^END (\d+) VMT ROI complete 0$", re.M)
ROI_WORDS = {0xff410110: 0xff400110, 0xff400110: 0xff410110}


def roi_window(log, n, start, final_tick, ticks, period):
    """Validate actual retirements, not instruction bytes present in the ELF."""
    require(start in ROI_WORDS, "unsupported ROI start word")
    barriers = ROI_BARRIER.findall(log)
    require(len(barriers) == 1 and ROI_END.findall(log) == [str(final_tick)],
            "missing ROI barrier or abnormal ROI termination")
    barrier = int(barriers[0])
    require(barrier > 0 and barrier % period == 0 and final_tick == barrier + ticks,
            "ROI tick interval is inconsistent with the reset")
    require(not EXIT.search(log), "Linux process exit before ROI completion")
    events = ROI_MARK.findall(log)
    require(len(events) == 2*n, "expected one START and END per process")
    require([kind for kind, *_ in events] == ["START"] * n + ["END"] * n,
            "ROI markers do not bracket a common start barrier")
    stamps = [int(event[2]) for event in events]
    require(stamps == sorted(stamps), "out-of-order ROI marker ticks")
    data = [{} for _ in range(n)]
    for kind, tid, tick, pc, word, count in events:
        tid, tick = int(tid), int(tick)
        require(0 <= tid < n and tick % period == 0 and int(pc, 16) % 4 == 0,
                f"invalid ROI marker T{tid}")
        proc = data[tid]
        if kind == "START":
            require(not proc and int(word, 16) == start and 0 < tick < barrier,
                    f"wrong or duplicate ROI START T{tid}")
            proc.update(roi_start_tick=tick, roi_start_pc=pc, pre_insts=int(count))
        else:
            require("roi_start_tick" in proc and "roi_end_tick" not in proc
                    and int(word, 16) == ROI_WORDS[start] and barrier < tick <= final_tick
                    and int(count) > 0, f"wrong, empty or duplicate ROI END T{tid}")
            proc.update(roi_end_tick=tick, roi_end_pc=pc, insts=int(count))
    require(all("roi_end_tick" in p for p in data)
            and max(p["roi_end_tick"] for p in data) == final_tick,
            "not all processes finished at the last ROI END")
    return dict(roi_start=hex(start), roi_end=hex(ROI_WORDS[start]),
                barrier_tick=barrier, final_tick=final_tick), data


def audit(out: Path, batch: list, mode: str, roi_start=0):
    cfg = json.loads((out / "config.json").read_text())["system"]
    c = cfg["cpu"]
    n = len(batch)
    scheduled = mode in ("fifo", "vmt")
    require((n in (4, 8) and scheduled) or (n == 2 and mode == "smt"), "unexpected batch size or mode")
    require(c["type"] == "BaseO3CPU" and c["numThreads"] == n and len(c["isa"]) == n
            and len(c["workload"]) == n and all(x["type"] == "ArmISA" for x in c["isa"]),
            "not the requested ArmO3CPU")
    require(c["vmtSlots"] == (2 if scheduled else 0), "slot count")
    require(c.get("vmtRoiStart", 0) == roi_start, "unexpected ROI marker configuration")
    extra = n - 2
    registers = {"Int":320 + 42*extra, "Float":320, "Vec":320 + 44*extra,
                 "VecPred":128 + 18*extra, "Mat":8 + extra, "CC":1600 + 6*extra}
    require(all(c[f"numPhys{k}Regs"] == v for k, v in registers.items()),
            "unexpected physical register budget")
    require(c["numROBEntries"] == 192 and c["LQEntries"] == c["SQEntries"] == 32
            and c["instQueues"][0]["numEntries"] == 64, "O3 capacity")
    require(all(c[k+"Width"] == 8 for k in ("fetch","decode","rename","dispatch","issue","commit"))
            and c["smtNumFetchingThreads"] == 1 and c["smtFetchPolicy"] == c["smtCommitPolicy"] == "RoundRobin"
            and c["smtLSQPolicy"] == c["smtROBPolicy"] == c["instQueues"][0]["smtIQPolicy"] == "Partitioned",
            "O3 scheduling")
    require(cfg["clk_domain"]["clock"] == [500] and cfg["cache_line_size"] == 64 and
            all(cfg[k]["size"] == size and cfg[k]["assoc"] == 8
                for k, size in [("icache",32768),("dcache",32768),("l2",262144)])
            and cfg["mem"]["type"] == "SimpleMemory" and cfg["mem"]["latency"] == 50000
            and cfg["mem"]["range"] == "0:536870912" and float(cfg["mem"]["bandwidth"]) == 37,
            "memory timing")
    cache_fields = ("tag_latency", "data_latency", "response_latency", "mshrs",
                    "tgts_per_mshr", "write_buffers")
    for k in ("icache", "dcache", "l2"):
        reference = (8,8,2,32,16,16) if k == "l2" else (2,2,1,16,12,16)
        require(tuple(cfg[k][field] for field in cache_fields) == reference, f"{k} timing")
    require(c["mmu"]["seAsidTiming"] and not c["mmu"]["seFlushOnSwap"]
            and c["mmu"]["seITlbSize"] == 32 and c["mmu"]["seDTlbSize"] == 64
            and c["mmu"]["seWalkCycles"] == 40,
            "translation timing")
    if scheduled:
        require(c["vmtMissCycles"] == (32 if mode == "vmt" else 0)
                and c["vmtAsidCycles"] == 2 and c["vmtSwitchCycles"] == 0
                and c["vmtRmsTiming"] and c["vmtRmsLanes"] == 2, "swap cost/trigger")
    stats = {}
    for line in (out / "stats.txt").read_text().splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0].startswith(("system.", "sim", "finalTick")):
            require(fields[0] not in stats, f"unexpected second statistics block: {fields[0]}")
            stats[fields[0]] = fields[1]

    def stat(k):
        require(k in stats, f"missing counter {k}")
        return int(stats[k])

    def v(k):
        return stat("system.cpu.vmt."+k)

    def rms(k):
        return stat("system.cpu.vmtRms."+k)

    log = (out / "gem5.log").read_text(errors="replace")
    ticks, cycles = stat("simTicks"), stat("system.cpu.numCycles")
    require(cycles > 0 and stat("simFreq") == 10**12 and ticks > 0, "empty run or invalid clock")
    period = cfg["clk_domain"]["clock"][0]
    window = {}
    if roi_start:
        # The global reset occurs *after* the barrier cycle. In a whole
        # program run the first CPU tick at time zero is counted as well.
        require(ticks == cycles * period, "inconsistent ROI cycle count")
        window, marks = roi_window(log, n, roi_start, stat("finalTick"), ticks, period)
    else:
        require(ticks == (cycles - 1) * period, "inconsistent core cycle counter")
        require(END.findall(log) == [str(ticks)], "abnormal simulation end or tick budget reached")
        exits = EXIT.findall(log)
        require(len(exits) == n and {int(i) for _, i, _ in exits} == set(range(n)),
                "expected one exit or exit_group per independent process")
        require(all(int(code) == 0 for _, _, code in exits), f"nonzero process status: {exits}")
        times = {int(i): int(t) for t, i, _ in exits}
        require(max(times.values()) == ticks, "batch end does not match last exit")
    tasks = []
    for i, proc in enumerate(batch):
        observed = c["workload"][i]
        require(observed["pid"] == 101+i and observed["executable"] == proc["elf"]
                and observed["cmd"] == [proc["elf"], *proc["args"]]
                and observed["cwd"] == proc["cwd"] and observed["input"] == proc.get("stdin","/dev/null")
                and Path(observed["output"]).name == f"p{i}.txt"
                and Path(observed["errout"]).name == f"p{i}.stderr", f"process configuration mismatch T{i}")
        output = out / f"p{i}.txt"
        if "expected_stdout" in proc:
            require(output.read_bytes() == proc["expected_stdout"].encode(), f"wrong stdout T{i}")
        insts = stat(f"system.cpu.commitStats{i}.numInsts")
        require(insts > 0 and proc.get("expected_insts",insts) == insts,
                f"wrong instruction count T{i}: observed {insts}, expected {proc.get('expected_insts')}")
        swaps = v(f"swapsByThread::{i}") if scheduled else 0
        if scheduled:
            require(swaps == v(f"wakeByThread::{i}"), f"unmatched wakeup T{i}")
        tasks.append(dict(index=i, pid=101+i, program=proc["label"], elf_sha256=proc["sha256"],
                          stdout_sha256=digest(output), stderr_sha256=digest(out / f"p{i}.stderr"),
                          insts=insts, exit_tick=None if roi_start else times[i], swaps=swaps,
                          running_slot_cycles=v(f"activeByThread::{i}") if scheduled else None))
        if roi_start:
            require(marks[i]["insts"] == insts, f"ROI commit counter mismatch T{i}")
            tasks[-1].update(marks[i])

    switches = 0
    refills = None
    free_regs = None
    if scheduled:
        switches, refills = v("switches"), v("exitRefills")
        require(mode != "fifo" or switches == 0, "FIFO performed an active swap")
        require(refills == n - 2 and switches == v("wakeups") == v("switchIns")
                == sum(p["swaps"] for p in tasks), "switch or refill accounting")
        require(0 < v("maxRunning") <= 2 and 0 < v("maxResident") <= 2, "two-slot limit")
        for key, bound in [("maxROB",192),("maxIQ",64),("maxLQ",32),("maxSQ",32)]:
            require(v(key) <= bound, f"exceeded {key}")
        require(v("runningSlotCycles") == sum(p["running_slot_cycles"] for p in tasks),
                "per-process activity mismatch")
        slot_cycles = sum(v(k+"SlotCycles") for k in ("running","switch","drain","empty")) + rms("slotCycles")
        require(slot_cycles == 2 * cycles and v("switchSlotCycles") == 2 * switches, "slot cycle accounting")
        require(rms("untrackedDests") == 0,
                "unsupported register class in workload. Use integer-only ARM code without SIMD/FP.")
        require(rms("packets") == rms("responses") and rms("checked") == rms("restores")
                and rms("packets") == rms("saves") + rms("restores")
                and rms("slotCycles") >= rms("nominalCycles")
                and rms("handoffChecks") == switches and rms("handoffWords") == 48 * switches,
                "RMS response/handoff accounting")
        matches = set(re.findall(r"VMT_REG_FREE (.+)",log))
        require(len(matches) == 1, "register budget diagnostic")
        free_regs = matches.pop()
        frames = re.findall(r"VMT_RMS tid=(\d+) pa=(0x[\da-f]+) scalarWords=48 page=(0x[\da-f]+) "
                            r"strideLines=7 lineBytes=64 offset=(\d+)",log)
        require(len(frames) == n and {int(i) for i,_,_,_ in frames} == set(range(n)) and
                len({p for _,_,p,_ in frames}) == n and
                all(int(off) == 7*64*int(i) and int(pa,16) == int(page,16) + int(off)
                    for i,pa,page,off in frames), "private RMS layout")
    # LAB_MAP is only logged for programs that actually write to the synthetic arena.
    mappings = set(re.findall(r"LAB_MAP tid=(\d+) pid=(\d+) va=0x40000000 pa=(0x[\da-f]+)",log))
    if mappings:
        require(all(int(pid) == 101+int(tid) for tid,pid,_ in mappings) and
                len({pa for _,_,pa in mappings}) == len(mappings), "private page mismatch")
    return dict(mode=mode, n=n, cycles=cycles, ticks=ticks, insts=sum(p["insts"] for p in tasks),
                switches=switches, exit_refills=refills, free_regs=free_regs,
                l2_misses=stat("system.l2.overallMisses::total"), processes=tasks, **window)


def matched(a, b):
    require(a["mode"] == "fifo" and b["mode"] == "vmt" and a["n"] == b["n"]
            and len(a["processes"]) == len(b["processes"]) == a["n"]
            and a["free_regs"] == b["free_regs"], "incompatible FIFO/VMT runs")
    require(a.get("roi_start") == b.get("roi_start") and a.get("roi_end") == b.get("roi_end")
            and a.get("barrier_tick") == b.get("barrier_tick"), "different FIFO/VMT ROI setup")
    fields = ("pid","program","elf_sha256","stdout_sha256","stderr_sha256","insts")
    if a.get("roi_start"):
        fields += ("roi_start_pc","roi_end_pc","roi_start_tick","pre_insts")
    for left, right in zip(a["processes"],b["processes"]):
        for k in fields:
            require(left[k] == right[k],
                    f"T{left['index']} differs in {k} across FIFO/VMT. Check for nondeterminism.")
