"""One simulated ARM O3 core, one process per functional context, static SE."""
import argparse
import json
import os
from pathlib import Path
import m5
from m5.objects import (System, SrcClockDomain, VoltageDomain, AddrRange,
                        ArmO3CPU, SystemXBar, L2XBar, Cache, SimpleMemory,
                        SEWorkload, Process, Root)

def args():
    p=argparse.ArgumentParser()
    p.add_argument("jobs",nargs="?",help="comma-separated manifest keys for campaign.py")
    p.add_argument("--batch",type=Path,help="ordered private processes prepared by run.sh")
    p.add_argument("--max-ticks",type=int,default=50000000000)
    p.add_argument("--roi-start",type=lambda word:int(word,0),default=0,
                   choices=(0,0xff410110,0xff400110))
    p.add_argument("--mode",choices=["smt","solo","fifo","vmt","rr","ideal"],default="smt")
    p.add_argument("--quantum",type=int,default=0)
    p.add_argument("--rms",choices=["fixed","lanes","cache"],default="fixed")
    p.add_argument("--lanes",type=int,default=2)
    p.add_argument("--miss",type=int,default=17)
    p.add_argument("--switch",type=int,default=8)
    p.add_argument("--asid",type=int,default=2)
    p.add_argument("--tlb",choices=["off","tagged","flush"],default="off")
    p.add_argument("--latency",type=int,default=50)
    p.add_argument("--l2",type=int,default=0,help="KiB, 0 for no L2")
    p.add_argument("--dtlb",type=int,default=64)
    p.add_argument("--walk",type=int,default=40)
    p.add_argument("--distinct-argv",action="store_true",help="vary each process initial stack via an unused command argument")
    return p.parse_args()

a=args()
if a.batch:
    records=json.loads(a.batch.read_text())
    jobs={f"p{i}":dict(task,pid=101+i) for i,task in enumerate(records)}
    keys=list(jobs)
else:
    keys=a.jobs.split(",")
    jobs=json.loads(Path("workloads/manifest.json").read_text())["jobs"]
    if Path("workloads/symbols.json").exists():
        jobs.update(json.loads(Path("workloads/symbols.json").read_text())["jobs"])
n=len(keys)
if not 1<=n<=8 or len({jobs[j]["pid"] for j in keys})!=n:
    raise ValueError("1-8 distinct PIDs required")
bins=[str(Path(jobs[j]["elf"]).resolve()) for j in keys]
s=System()
s.clk_domain=SrcClockDomain(clock="2GHz",voltage_domain=VoltageDomain())
s.mem_mode="timing"
s.mem_ranges=[AddrRange("512MiB")]
s.cache_line_size=64
s.multi_thread=n>1
# Extra registers back functional contexts, never add free rename capacity.
x=max(n-2,0)
s.cpu=ArmO3CPU(numThreads=n,numPhysIntRegs=320+42*x,numPhysFloatRegs=320,
               numPhysVecRegs=320+44*x,numPhysVecPredRegs=128+18*x,
               numPhysMatRegs=8+x,numPhysCCRegs=1600+6*x,
               smtNumFetchingThreads=1,smtFetchPolicy="RoundRobin",
               smtCommitPolicy="RoundRobin",smtLSQPolicy="Partitioned",
               smtROBPolicy="Partitioned")
if a.roi_start:
    if not a.batch or not hasattr(s.cpu,"vmtRoiStart"):
        raise RuntimeError("ROI requires --batch and the ROI-capable gem5 build. Rebuild custom images.")
    s.cpu.vmtRoiStart=a.roi_start
ksim=any("ksim" in jobs[key] for key in keys)
if ksim:
    if not a.batch or not all("ksim" in jobs[key] for key in keys) or a.roi_start!=0xff410110:
        raise ValueError("All ksim tasks need the dump START convention and a measurement window")
    if not hasattr(s.cpu,"vmtKsim") or not hasattr(Process,"ksimStartAtEntry"):
        raise RuntimeError("Old gem5 without ksim launcher support. Unset VMT_GEM5/VMT_NATIVE_IMAGE or rebuild with ./build.sh vmt")
    s.cpu.vmtKsim=True
if a.mode=="solo" and n!=1:
    raise ValueError("solo requires one process")
if (a.mode=="rr") != (a.quantum>0) or a.quantum<0:
    raise ValueError("use a positive --quantum only with --mode rr")
if a.mode in ("rr","ideal","solo") and not hasattr(s.cpu,"vmtQuantum"):
    raise RuntimeError("Sandbox requires the bundled gem5. Unset VMT_GEM5/VMT_NATIVE_IMAGE or rebuild.")
if a.mode not in ("smt","solo"):
    s.cpu.vmtSlots=2
    s.cpu.vmtMissCycles=0 if a.mode in ("fifo","rr") else a.miss
    if a.mode=="rr":
        s.cpu.vmtQuantum=a.quantum
    if a.mode=="ideal":
        s.cpu.vmtNoTransfer=True
    s.cpu.vmtSwitchCycles=a.switch
    s.cpu.vmtAsidCycles=0 if a.mode=="ideal" else a.asid
    if a.rms!="fixed":
        s.cpu.vmtRmsLanes=a.lanes
        s.cpu.vmtRmsTiming=a.rms=="cache"
if a.tlb!="off":
    s.cpu.mmu.seAsidTiming=True
    s.cpu.mmu.seFlushOnSwap=a.tlb=="flush"
    s.cpu.mmu.seDTlbSize=a.dtlb
    s.cpu.mmu.seWalkCycles=a.walk
def l1():
    return Cache(size="32KiB",assoc=8,tag_latency=2,data_latency=2,
                 response_latency=1,mshrs=16,tgts_per_mshr=12,write_buffers=16)
s.icache=l1()
s.dcache=l1()
s.cpu.icache_port=s.icache.cpu_side
s.cpu.dcache_port=s.dcache.cpu_side
s.bus=SystemXBar()
if a.l2:
    s.l2bus=L2XBar()
    s.l2=Cache(size=f"{a.l2}KiB",assoc=8,tag_latency=8,data_latency=8,
               response_latency=2,mshrs=32,tgts_per_mshr=16,write_buffers=16)
    s.icache.mem_side=s.l2bus.cpu_side_ports
    s.dcache.mem_side=s.l2bus.cpu_side_ports
    s.l2.cpu_side=s.l2bus.mem_side_ports
    s.l2.mem_side=s.bus.cpu_side_ports
else:
    s.icache.mem_side=s.bus.cpu_side_ports
    s.dcache.mem_side=s.bus.cpu_side_ports
s.system_port=s.bus.cpu_side_ports
s.mem=SimpleMemory(range=s.mem_ranges[0],latency=f"{a.latency}ns",bandwidth="25GiB/s")
s.mem.port=s.bus.mem_side_ports
s.workload=SEWorkload.init_compatible(bins[0])
def make_process(i,j,b):
    cfg=jobs[j]
    out=Path(m5.options.outdir).resolve()
    args=cfg.get("args",[])
    if a.distinct_argv:
        args=["x"*(48*(i+1))]
    kwargs={}
    if ksim:
        state=cfg["ksim"]
        kwargs.update(ksimWindow=state["window"], ksimMaps=state["maps"], ksimRegs=state["regs"],
                      ksimStartAtEntry=state.get("start_at_entry", False))
    if a.batch:
        kwargs["errout"]=str(out/(j+".stderr"))
        kwargs["cwd"]=cfg["cwd"]
        kwargs["input"]=cfg.get("stdin","/dev/null")
    return Process(pid=cfg["pid"],executable=b,cmd=[b]+args,
                   output=str(out/(j+".txt")),**kwargs)
s.cpu.workload=[make_process(i,j,b) for i,(j,b) in enumerate(zip(keys,bins))]
s.cpu.createInterruptController()
s.cpu.createThreads()
root=Root(full_system=False,system=s)
m5.instantiate()
event=m5.simulate(a.max_ticks)
if a.roi_start:
    # One global reset at the common barrier. No process can execute its
    # measured code while another one is still warming up.
    if event.getCause()!="VMT ROI ready" or event.getCode():
        if ksim:
            raise RuntimeError(f"Missing ksim START before {event.getCause()} at tick {m5.curTick()}. "
                               "Check startup state and actual dump execution. Use --start-at-entry "
                               "only when the first ELF instruction belongs to the measured window.")
        raise RuntimeError(f"Missing ROI START before {event.getCause()} at tick {m5.curTick()}")
    barrier=m5.curTick()
    remaining=a.max_ticks-barrier
    if remaining<=0:
        raise RuntimeError("Tick budget reached at ROI start barrier")
    print("ROI_BARRIER",barrier,flush=True)
    m5.stats.reset()
    event=m5.simulate(remaining)
print("END",m5.curTick(),event.getCause(),event.getCode(),flush=True)
if a.roi_start:
    if event.getCause()!="VMT ROI complete" or event.getCode():
        if ksim:
            raise RuntimeError(f"Missing ksim STOP/END before {event.getCause()} at tick {m5.curTick()}. "
                               "Check the declared instruction budget, PC/hit count or snapshot state.")
        raise RuntimeError(f"Missing ROI END before {event.getCause()} at tick {m5.curTick()}")
elif "last active thread context" not in event.getCause() or event.getCode():
    raise RuntimeError("unexpected simulation termination")
