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
KSIM_STOP = re.compile(r"\bVMT_KSIM STOP tid=(\d+) tick=(\d+) pc=(0x[0-9a-f]+) "
                       r"by=(insts|pc) hits=(\d+) insts=(\d+) path=(0x[0-9a-f]+|0)\s*$", re.M)
KSIM_PATH = re.compile(r"\bVMT_KSIM PATH tid=(\d+) path=(0x[0-9a-f]+|0)\s*$", re.M)
KSIM_FIRST = re.compile(r"\bVMT_KSIM FIRST tid=(\d+) tick=(\d+) pc=(0x[0-9a-f]+)\s*$", re.M)
KSIM_PRE = re.compile(r"\bVMT_KSIM PRE tid=(\d+) tick=(\d+) pc=(0x[0-9a-f]+)\s*$", re.M)
KSIM_ENTRY = re.compile(r"\bVMT_KSIM ENTRY tid=(\d+) tick=(\d+) pc=(0x[0-9a-f]+)\s*$", re.M)
KSIM_MAP = re.compile(r"\bVMT_KSIM MAP pid=(\d+) va=(0x[0-9a-f]+) offset=(0x[0-9a-f]+|0) "
                      r"bytes=(\d+)\s*$", re.M)


def roi_window(log, n, start, final_tick, ticks, period, windows=None, launches=None):
    """Validate actual retirements, not instruction bytes present in the ELF."""
    require(start in ROI_WORDS, "unsupported ROI start word")
    barriers = ROI_BARRIER.findall(log)
    require(len(barriers) == 1 and ROI_END.findall(log) == [str(final_tick)],
            "missing ROI barrier or abnormal ROI termination")
    barrier = int(barriers[0])
    require(barrier > 0 and barrier % period == 0 and final_tick == barrier + ticks,
            "ROI tick interval is inconsistent with the reset")
    require(not EXIT.search(log), "Linux process exit before ROI completion")
    events = [(m.start(), *m.groups(), None, None) for m in ROI_MARK.finditer(log)]
    if launches is not None:
        require(windows and len(launches) == n, "invalid ksim launch metadata")
    pre = {}
    for tid, tick, pc in KSIM_PRE.findall(log):
        require(launches and int(tid) not in pre, "unexpected or duplicate ksim prelude")
        pre[int(tid)] = int(tick), pc
    for match in KSIM_ENTRY.finditer(log):
        require(launches, "unexpected ksim markerless entry")
        events.append((match.start(), "ENTRY", *match.groups(), None, "0", None, None))
    paths = {}
    first = {}
    for tid, tick, pc in KSIM_FIRST.findall(log):
        require(windows and int(tid) not in first, "unexpected or duplicate ksim first instruction")
        first[int(tid)] = int(tick), pc
    if windows:
        require(len(windows) == n and set(first) == set(range(n)), "missing ksim first instruction")
    for tid, path in KSIM_PATH.findall(log):
        require(windows and int(tid) not in paths, "unexpected or duplicate ksim path")
        paths[int(tid)] = path
    for match in KSIM_STOP.finditer(log):
        tid, tick, pc, kind, hits, count, path = match.groups()
        require(windows, "unexpected ksim STOP in marker mode")
        events.append((match.start(), kind, tid, tick, pc, None, count, int(hits), path))
    events.sort()
    require(len(events) == 2*n, "expected one START and one verified boundary per process")
    require([e[1] in ("START", "ENTRY") for e in events] == [True] * n + [False] * n,
            "ROI boundaries do not bracket a common start barrier")
    stamps = [int(event[3]) for event in events]
    require(stamps == sorted(stamps), "out-of-order ROI marker ticks")
    data = [{} for _ in range(n)]
    for _, kind, tid, tick, pc, word, count, hits, path in events:
        tid, tick, count = int(tid), int(tick), int(count)
        require(0 <= tid < n and tick % period == 0 and int(pc, 16) % 4 == 0,
                f"invalid ROI marker T{tid}")
        proc = data[tid]
        if windows:
            entry, budget, stop, target, resume = windows[tid]
        if kind in ("START", "ENTRY"):
            markerless = kind == "ENTRY"
            require(not proc and tick < barrier and
                    (tick == 0 if markerless else int(word, 16) == start and tick > 0),
                    f"wrong or duplicate ROI START T{tid}")
            if windows:
                launch = launches[tid] if launches else {}
                entry_word = launch.get("entry_word", start)
                require(markerless == launch.get("start_at_entry", False), f"ksim start mode T{tid}")
                if markerless or entry_word == start:
                    require(int(pc, 16) == entry and count == 0, f"ksim T{tid} did not start at ELF entry")
                    require(not markerless or (not resume and entry_word not in ROI_WORDS),
                            f"invalid markerless ksim T{tid}")
                else:
                    require(tid in pre and count > 0 and int(pc, 16) != entry,
                            f"missing ksim launcher instructions T{tid}")
                    pre_tick, pre_pc = pre.pop(tid)
                    require(int(pre_pc, 16) == entry and 0 < pre_tick <= tick and pre_tick % period == 0,
                            f"wrong ksim launcher T{tid}")
                first_tick, first_pc = first[tid]
                expected = entry if markerless else (resume or int(pc, 16) + 4)
                require(int(first_pc, 16) == expected
                        and barrier < first_tick and first_tick % period == 0, f"wrong ksim resume T{tid}")
                proc["resume_pc"] = first_pc
                if "entry_word" in launch:
                    proc.update(elf_entry_pc=hex(entry), entry_word=f"{entry_word:#010x}",
                                start_kind="entry" if markerless else "marker")
            proc.update(roi_start_tick=tick, roi_start_pc=pc, pre_insts=count)
        else:
            require("roi_start_tick" in proc and "roi_end_tick" not in proc
                    and barrier < tick <= final_tick and count > 0,
                    f"wrong, empty or duplicate ROI boundary T{tid}")
            if kind == "END":
                require(int(word, 16) == ROI_WORDS[start], f"wrong ROI END word T{tid}")
                if windows:
                    require(not budget and not stop and tid in paths, f"unexpected ksim END T{tid}")
                    kind, path = "marker", paths.pop(tid)
            elif kind == "insts":
                require(budget == count and not stop and not hits, f"ksim instruction budget T{tid}")
            else:
                require(not budget and int(pc, 16) == stop and hits == target and target > 0,
                        f"ksim stop PC or hit count T{tid}")
            if windows:
                require(first[tid][0] <= tick, f"ksim T{tid} finished before its first instruction")
                proc.update(stop_kind=kind, stop_hits=hits, path=path)
            proc.update(roi_end_tick=tick, roi_end_pc=pc, insts=count)
    require(not paths, "unexpected ksim path records")
    require(not pre, "unexpected ksim launcher records")
    require(all("roi_end_tick" in p for p in data)
            and max(p["roi_end_tick"] for p in data) == final_tick,
            "incomplete process batch at final tick")
    paired = not windows or all(p["stop_kind"] == "marker" for p in data)
    marked = not any(p.get("start_kind") == "entry" for p in data)
    return dict(roi_start=hex(start) if marked else None, roi_end=hex(ROI_WORDS[start]) if paired else None,
                barrier_tick=barrier, final_tick=final_tick), data


def audit(out: Path, batch: list, mode: str, roi_start=0, *, sandbox=False, quantum=0):
    cfg = json.loads((out / "config.json").read_text())["system"]
    c = cfg["cpu"]
    n = len(batch)
    scheduled = mode in ("fifo", "vmt", "rr", "ideal")
    require((n in (4, 8) and scheduled) or (n == 2 and mode == "smt")
            or (n == 1 and mode == "solo"), "unexpected batch size or mode")
    require(sandbox or mode in ("smt", "fifo", "vmt"), "unexpected sandbox mode")
    require((quantum > 0) == (mode == "rr") and c.get("vmtQuantum", 0) == quantum
            and c.get("vmtNoTransfer", False) == (mode == "ideal"), "wrong RR/transfer configuration")
    require(c["type"] == "BaseO3CPU" and c["numThreads"] == n and len(c["isa"]) == n
            and len(c["workload"]) == n and all(x["type"] == "ArmISA" for x in c["isa"]),
            "not the requested ArmO3CPU")
    require(c["vmtSlots"] == (2 if scheduled else 0), "slot count")
    require(c.get("vmtRoiStart", 0) == roi_start, "unexpected ROI marker configuration")
    ksim = any("ksim" in p for p in batch)
    require(c.get("vmtKsim", False) == ksim, "incorrect ksim simulator mode")
    if ksim:
        require(roi_start == 0xff410110 and all("ksim" in p for p in batch), "invalid ksim batch")
        for i, (job, proc) in enumerate(zip(batch, c["workload"])):
            ks = job["ksim"]
            require(proc["ksimWindow"] == ks["window"] and proc["ksimMaps"] == ks["maps"]
                    and proc["ksimRegs"] == ks["regs"]
                    and proc.get("ksimStartAtEntry", False) == ks.get("start_at_entry", False),
                    f"wrong ksim window or state T{i}")
    extra = max(n - 2, 0)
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
        require(c["vmtMissCycles"] == (32 if mode in ("vmt", "ideal") else 0)
                and c["vmtAsidCycles"] == (0 if mode == "ideal" else 2) and c["vmtSwitchCycles"] == 0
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
    if ksim:
        actual_maps = [(int(pid), int(off,16), int(va,16), int(size))
                       for pid, va, off, size in KSIM_MAP.findall(log)]
        expected_maps = []
        for i, job in enumerate(batch):
            maps = job["ksim"]["maps"]
            expected_maps.extend((101+i, *maps[j:j+3]) for j in range(0, len(maps), 3))
        require(sorted(actual_maps) == sorted(expected_maps), "ksim mapping log mismatch")
    ticks, cycles = stat("simTicks"), stat("system.cpu.numCycles")
    require(cycles > 0 and stat("simFreq") == 10**12 and ticks > 0, "empty run or invalid clock")
    period = cfg["clk_domain"]["clock"][0]
    window = {}
    if roi_start:
        # The global reset occurs *after* the barrier cycle. In a whole
        # program run the first CPU tick at time zero is counted as well.
        require(ticks == cycles * period, "inconsistent ROI cycle count")
        windows = [p["ksim"]["window"] for p in batch] if ksim else None
        launches = [p["ksim"] for p in batch] if ksim else None
        window, marks = roi_window(log, n, roi_start, stat("finalTick"), ticks, period, windows, launches)
    else:
        require(ticks == (cycles - 1) * period, "inconsistent core cycle counter")
        require(END.findall(log) == [str(ticks)], "abnormal simulation end or tick budget reached")
        exits = EXIT.findall(log)
        require(len(exits) == n and {int(i) for _, i, _ in exits} == set(range(n)),
                "expected one exit or exit_group per independent process")
        require(all(int(code) == 0 for _, _, code in exits), f"nonzero process status: {exits}")
        times = {int(i): int(t) for t, i, _ in exits}
        require(max(times.values()) == ticks, "batch end does not match last exit")
    grants = {}
    if scheduled and sandbox:
        events = re.findall(r"\bVMT_GRANT tid=(\d+) tick=(\d+)\s*$", log, re.M)
        grants = {int(i):int(tick) for i, tick in events}
        require(len(events) == n and set(grants) == set(range(n)), "missing or duplicate first grant")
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
            require(v(f"wakeByThread::{i}") == (0 if quantum else swaps), f"unmatched wakeup T{i}")
        tasks.append(dict(index=i, pid=101+i, program=proc["label"], elf_sha256=proc["sha256"],
                          stdout_sha256=digest(output), stderr_sha256=digest(out / f"p{i}.stderr"),
                          insts=insts, exit_tick=None if roi_start else times[i], swaps=swaps,
                          running_slot_cycles=v(f"activeByThread::{i}") if scheduled else None))
        if roi_start:
            require(marks[i]["insts"] == insts, f"ROI commit counter mismatch T{i}")
            tasks[-1].update(marks[i])
        if grants:
            # The ROI barrier precedes the first measured CPU tick by one cycle.
            first = window.get("barrier_tick", 0) + (period if roi_start else 0)
            finish = marks[i]["roi_end_tick"] if roi_start else times[i]
            require(first <= grants[i] <= finish and grants[i] % period == 0
                    and (grants[i] == first) == (i < 2), f"invalid first slot grant T{i}")
            tasks[-1]["first_grant_tick"] = grants[i]

    switches = 0
    refills = None
    free_regs = None
    if scheduled:
        switches, refills = v("switches"), v("exitRefills")
        require(mode != "fifo" or switches == 0, "FIFO performed an active swap")
        require(refills == n - 2 and switches == v("switchIns") == sum(p["swaps"] for p in tasks)
                and v("wakeups") == (0 if quantum else switches), "switch or refill accounting")
        require(0 < v("maxRunning") <= 2 and 0 < v("maxResident") <= 2, "two-slot limit")
        for key, bound in [("maxROB",192),("maxIQ",64),("maxLQ",32),("maxSQ",32)]:
            require(v(key) <= bound, f"exceeded {key}")
        require(v("runningSlotCycles") == sum(p["running_slot_cycles"] for p in tasks),
                "per-process activity mismatch")
        slot_cycles = sum(v(k+"SlotCycles") for k in ("running","switch","drain","empty")) + rms("slotCycles")
        require(slot_cycles == 2 * cycles and v("switchSlotCycles") == c["vmtAsidCycles"] * switches,
                "slot cycle accounting")
        if sandbox:
            window.update(quantum=quantum, running_slots=v("runningSlotCycles"),
                          switch_slots=v("switchSlotCycles"), rms_slots=rms("slotCycles"),
                          drain_slots=v("drainSlotCycles"), empty_slots=v("emptySlotCycles"))
        require(rms("untrackedDests") == 0,
                "unsupported register class in workload. Use integer-only ARM code without SIMD/FP.")
        require(rms("packets") == rms("responses") and rms("checked") == rms("restores")
                and rms("packets") == rms("saves") + rms("restores")
                and rms("slotCycles") >= rms("nominalCycles")
                and rms("handoffChecks") == (0 if mode == "ideal" else switches)
                and rms("handoffWords") == 48 * rms("handoffChecks"), "RMS response/handoff accounting")
        if mode == "ideal":
            require(rms("slotCycles") == rms("packets") == 0, "transfer ablation charged RMS")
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


def matched(a, b, candidate="vmt"):
    require(a["mode"] == "fifo" and b["mode"] == candidate and a["n"] == b["n"]
            and len(a["processes"]) == len(b["processes"]) == a["n"]
            and a["free_regs"] == b["free_regs"], "incompatible runs")
    require(a.get("roi_start") == b.get("roi_start") and a.get("roi_end") == b.get("roi_end")
            and a.get("barrier_tick") == b.get("barrier_tick"), "different ROI setup")
    for left, right in zip(a["processes"], b["processes"]):
        same_work(left, right)


def same_work(left, right, *, solo=False):
    # A solo launch has PID 101 and its own warm-up timeline.
    fields = ("program","elf_sha256","stdout_sha256","stderr_sha256","insts")
    if not solo:
        fields += ("pid",)
    if "roi_start_pc" in left or "roi_start_pc" in right:
        fields += ("roi_start_pc","roi_end_pc","pre_insts")
        if not solo:
            fields += ("roi_start_tick",)
    if "stop_kind" in left or "stop_kind" in right:
        fields += ("resume_pc","stop_kind","stop_hits","path")
    if "start_kind" in left or "start_kind" in right:
        fields += ("elf_entry_pc","entry_word","start_kind")
    for k in fields:
        require(k in left and k in right and left[k] == right[k],
                f"T{left['index']} differs in {k} across runs. Check for nondeterminism.")
