"""gem5 v25.1.0.1 single-core Arm FS. Atomic boot, O3 timed regions."""
import argparse
import json
import os
from pathlib import Path
import m5
from m5.objects import *

p = argparse.ArgumentParser()
p.add_argument('--kernel', required=True)
p.add_argument('--initrd')
p.add_argument('--bootloader')
p.add_argument('--save-offset',type=int,default=12)
p.add_argument('--require-registration',action='store_true')
p.add_argument('--variant', choices=('B0','V2','V4','V8','V16','K2','K4','K8','K16'),default='B0')
p.add_argument('--mode', choices=('probe','smoke','all','rpc','pipe','file','futex','cpu','chase','mixed','tool','slice'), default='all')
p.add_argument('--workers', type=int, default=16)
p.add_argument('--scale', type=int, default=1)
p.add_argument('--switch-pc',type=lambda s:int(s,0))
p.add_argument('--max-ticks',type=int,default=5000000000000)
p.add_argument('--kcc-latency',type=int,default=1)
a = p.parse_args()
out = Path(m5.options.outdir).resolve()
n = int(a.variant[1:])
assert a.workers > 0 and a.scale > 0
s = ArmSystem(mem_mode='atomic',highest_el_is_64=True,phys_addr_range_64=40,
              mem_ranges=[AddrRange(0x80000000, size='512MiB')], cache_line_size=64)
s.voltage_domain=VoltageDomain()
s.clk_domain = SrcClockDomain(clock="2GHz",voltage_domain=s.voltage_domain)
s.realview = VExpress_GEM5_V1()
s.vnc=VncServer()
s.terminal=Terminal()
s.gic_cpu_addr = s.realview.gic.cpu_addr
s.workload = ArmFsLinux(object_file=os.path.abspath(a.kernel),
    dtb_filename=str(out/'system.dtb'), dtb_addr=0x88000000,
    load_addr_mask=0x1fffffff, load_addr_offset=0x80000000,
    command_line='console=ttyAMA0 earlycon=pl011,0x1c090000 rdinit=/init nokaslr '
    'maxcpus=1 loglevel=5 panic=-1 random.trust_cpu=on '
    f'agent_workers={a.workers} agent_mode={a.mode} agent_scale={a.scale}')
if 'VMT_WAKE' in os.environ:
    mode=int(os.environ['VMT_WAKE'])
    assert mode in (0,1,2)
    s.workload.command_line = str(s.workload.command_line) + f' vmt_wake={mode}'
if os.getenv('VMT_FS_RMS'):
    s.workload.command_line = str(s.workload.command_line) + ' mem=511M'
if a.bootloader:
    s.realview.setupBootLoader(s, None, [os.path.abspath(a.bootloader)])
if a.require_registration:
    s.workload.command_line = str(s.workload.command_line) + ' agent_require_vmt=1'
if a.initrd:
    s.workload.initrd_filename = os.path.abspath(a.initrd)
    s.workload.initrd_addr = 0x90000000
s.membus = SystemXBar()
s.system_port = s.membus.cpu_side_ports
s.mem = SimpleMemory(range=s.mem_ranges[0],latency='50ns',bandwidth='25GiB/s')
s.mem.port = s.membus.mem_side_ports
s.iobus = IOXBar()
s.bridge = Bridge(delay='50ns')
s.bridge.cpu_side_port = s.membus.mem_side_ports
s.bridge.mem_side_port = s.iobus.cpu_side_ports
s.io_to_mem = Bridge(delay='50ns',ranges=s.mem_ranges)
s.io_to_mem.cpu_side_port = s.iobus.mem_side_ports
s.io_to_mem.mem_side_port = s.membus.cpu_side_ports
s.realview.attachOnChipIO(s.membus, s.bridge)
s.realview.attachIO(s.iobus)
s.cpu = ArmAtomicSimpleCPU(cpu_id=0,numThreads=1)
s.o3 = ArmO3CPU(cpu_id=0,numThreads=1,switched_out=True)
if a.variant.startswith('V'):
    s.o3.fsVmtContexts = n
for cpu in (s.cpu,s.o3):
    cpu.createThreads()
    cpu.createInterruptController()

def l1():
    return Cache(size='32KiB',assoc=8,tag_latency=2,data_latency=2,
                 response_latency=1,mshrs=16,tgts_per_mshr=12,write_buffers=16)
s.icache = l1()
s.dcache = l1()
if 'VMT_FETCH_SLOTS' in os.environ:
    slots=int(os.environ['VMT_FETCH_SLOTS'])
    assert slots in (0,1,8,16)
    print('FETCH_SLOTS',slots,flush=True)
    # History emits only physical RAM lines already observed by the I-cache.
    # Page extent here only controls the physical prefetch queue filter.
    s.icache.prefetcher=TaggedPrefetcher(on_data=False,degree=2,
        latency=2,cache_snoop=True,prefetch_on_access=True,
        prefetch_on_pf_hit=False,page_bytes='512MiB' if slots else '4KiB')
if a.variant.startswith('K'):
    if not a.switch_pc:
        raise ValueError('KCC needs the linked cpu_switch_to PC')
    s.dcache.kccEntries = n
    s.dcache.kccSwitchPc = a.switch_pc
    s.dcache.kccLatency = a.kcc_latency
    s.dcache.kccFirstSaveOffset = a.save_offset
s.l2bus = L2XBar()
s.l2 = Cache(size='256KiB',assoc=8,tag_latency=8,data_latency=8,
             response_latency=2,mshrs=32,tgts_per_mshr=16,write_buffers=16)
s.cpu.icache_port = s.icache.cpu_side
s.cpu.dcache_port = s.dcache.cpu_side
s.cpu.mmu.connectWalkerPorts(s.l2bus.cpu_side_ports,s.l2bus.cpu_side_ports)
s.icache.mem_side = s.l2bus.cpu_side_ports
s.dcache.mem_side = s.l2bus.cpu_side_ports
s.l2.cpu_side = s.l2bus.mem_side_ports
s.l2.mem_side = s.membus.cpu_side_ports
root = Root(full_system=True,system=s)
# tinyconfig does not include the VExpress oscillator driver.
from m5.util.fdthelper import Fdt, FdtNode, FdtState, FdtPropertyWords
tree = s.generateDeviceTree(FdtState(addr_cells=2, size_cells=2, cpu_cells=1))
clk = FdtNode('uart-clock')
clk.appendCompatible('fixed-clock')
for key,value in [('phandle',256),('#clock-cells',0),('clock-frequency',24000000)]:
    clk.append(FdtPropertyWords(key,[value]))
tree.append(clk)
for node in list(tree):
    if node.name.startswith('uart@'):
        node.remove('clocks')
        node.append(FdtPropertyWords('clocks',[256,256]))
    if node.name.startswith(('watchdog@','kmi@','rtc@','timer@2a810000')):
        tree.remove(node.name)
dtb = Fdt()
dtb.add_rootnode(tree)
dtb.writeDtbFile(str(out/'system.dtb'))
m5.instantiate()
def until_exit(stage):
    print('FS_WAIT',stage,m5.curTick(),flush=True)
    limit = int(os.environ.get('SLICE_MAX_TICKS',a.max_ticks)) if a.mode=='slice' and stage!='boot' else a.max_ticks
    e = m5.simulate(limit)
    print('FS_STOP',stage,m5.curTick(),e.getCause(),e.getCode(),flush=True)
    if 'm5_exit' not in e.getCause() or e.getCode() != 0:
        raise RuntimeError('Unexpected stop at '+stage)
    return int(m5.curTick())
until_exit('boot')
m5.switchCpus(s,[(s.cpu,s.o3)])
cases = 'rpc pipe file futex cpu chase mixed tool'.split() if a.mode=='all' else [a.mode]
with open(out/'times.jsonl','w') as log:
    for name in cases:
        begin = until_exit('begin-'+name)
        m5.stats.reset()
        end = until_exit('end-'+name)
        m5.stats.dump()
        if end <= begin or (end-begin)%500:
            raise RuntimeError('Expected positive integer number of 2 GHz cycles')
        print(json.dumps(dict(name=name,variant=a.variant,begin=begin,end=end,
                              cycles=(end-begin)//500)),file=log,flush=True)
until_exit('done')
print('FS_COMPLETE',flush=True)
