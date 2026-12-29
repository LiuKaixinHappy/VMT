"""Explicit replay boundaries for AArch64 SE slices with optional launch code."""
from __future__ import annotations
import mmap
from pathlib import Path
import struct

from workloads import check_elf, read_json, require, within

DUMP, RESET = 0xff410110, 0xff400110
LIMIT = 1 << 48
PAGE = 4096
REGS = [f"x{i}" for i in range(31)] + ["sp", "nzcv", "tpidr_el0"]


def number(value, name, *, zero=False, limit=1 << 64):
    if isinstance(value, str):
        try:
            value = int(value, 0)
        except ValueError:
            raise ValueError(f"{name}: expected an integer, got {value!r}") from None
    minimum = 0 if zero else 1
    require(type(value) is int and minimum <= value < limit,
            f"{name}: expected {'a nonnegative' if zero else 'a positive'} integer below {limit}")
    return value


def pc(value, name):
    value = number(value, name, limit=LIMIT)
    require(value % 4 == 0, f"{name}: unaligned A64 PC {value:#x}")
    return value


def entry_word(path, entry, loads):
    offsets = {p["offset"] + entry - p["vaddr"] for p in loads if p["executable"] and
               p["vaddr"] <= entry and entry + 4 <= p["vaddr"] + p["filesz"]}
    require(len(offsets) == 1 and entry % 4 == 0 and 0 < entry < LIMIT,
            f"{path}: entry {entry:#x} not in a unique executable file-backed PT_LOAD")
    offset = offsets.pop()
    with path.open("rb") as stream:
        stream.seek(offset)
        return struct.unpack("<I", stream.read(4))[0], offset


def pages(va, size):
    return va // PAGE, (va + size - 1) // PAGE


def prepare(path, spec):
    """Turn one user record into the exact process parameters copied into batch.json."""
    allowed = {"instructions", "end_pc", "end_hits", "end_marker", "resume_pc", "maps", "registers",
               "start_at_entry"}
    require(isinstance(spec, dict) and set(spec) <= allowed, f"{path}: invalid ksim.json fields")
    entry, loads = check_elf(path)
    word, _ = entry_word(path, entry, loads)
    # A normal instruction at e_entry may be part of a launcher. Never scan
    # forward and skip its effects. Wait for the first dump that retires.
    require(word != RESET, f"{path}: entry {entry:#x} contains END before START")
    flag = spec.get("start_at_entry", False)
    require(type(flag) is bool, f"{path}: start_at_entry must be true or false")
    # A real entry dump always uses the existing marker protocol, including
    # when a directory mixes entry-marked and explicitly markerless slices.
    from_entry = flag and word != DUMP
    require(sum(k in spec for k in ("instructions", "end_pc", "end_marker")) == 1,
            f"{path}: select exactly one of instructions, end_pc or end_marker in ksim.json "
            "or pass --ksim --insts N / --ksim --end-pc PC. File bytes alone are not an END.")
    require(spec.get("end_marker", True) is True, f"{path}: end_marker must be true")
    require("end_hits" not in spec or "end_pc" in spec, "end_hits requires end_pc")
    budget = number(spec["instructions"], "instructions") if "instructions" in spec else 0
    stop = pc(spec["end_pc"], "end_pc") if "end_pc" in spec else 0
    hits = number(spec.get("end_hits", 1), "end_hits") if stop else 0
    resume = pc(spec["resume_pc"], "resume_pc") if "resume_pc" in spec else 0
    require(word != DUMP or entry not in (stop, resume),
            f"{path}: START cannot also be end_pc or resume_pc")
    require(not (from_entry and resume), f"{path}: start_at_entry cannot redirect to resume_pc")

    # Do not infer mappings from section addresses. The raw bytes must be
    # described by the snapshot producer. Refuse to clobber any SE pages.
    maps, regs = [], []
    occupied = [pages(p["vaddr"], p["memsz"]) for p in loads if p["memsz"]]
    code = [(p["vaddr"], p["filesz"]) for p in loads if p["executable"]]
    require(isinstance(spec.get("maps", []), list), "maps must be an array")
    for item in spec.get("maps", []):
        require(isinstance(item, dict) and set(item) == {"offset", "vaddr", "size"},
                f"{path}: each raw map needs offset, vaddr, size")
        off = number(item["offset"], "offset", zero=True)
        va = number(item["vaddr"], "vaddr", limit=LIMIT)
        size = number(item["size"], "size", limit=LIMIT)
        require(off + size <= path.stat().st_size and va + size <= LIMIT,
                f"{path}: map at {va:#x} exceeds file or 48-bit VA range")
        lo, hi = pages(va, size)
        require(all(hi < a or b < lo for a, b in occupied),
                f"{path}: map at {va:#x} overlaps a PT_LOAD or another map at page granularity")
        occupied.append((lo, hi))
        code.append((va, size))
        maps.extend([off, va, size])
    for name, addr in (("resume_pc", resume), ("end_pc", stop)):
        if addr:
            require(any(va <= addr and addr + 4 <= va + size for va, size in code),
                    f"{path}: {name} {addr:#x} is outside executable PT_LOAD and explicit maps")
    registers = spec.get("registers", {})
    require(isinstance(registers, dict) and set(registers) <= set(REGS),
            f"{path}: allowed scalar registers are x0..x30, sp, nzcv and tpidr_el0")
    for name, val in sorted(registers.items(), key=lambda pair: REGS.index(pair[0])):
        value = number(val, name, zero=True)
        require(name != "nzcv" or not value & ~0xf0000000, "nzcv uses bits 31..28")
        regs.extend([REGS.index(name), value])
    return {"window":[entry, budget, stop, hits, resume], "maps":maps, "regs":regs,
            "entry_word":word, "start_at_entry":from_entry}


def configure(root, plan, insts=None, end_pc=None, end_hits=None, start_at_entry=False):
    """Attach one validated rule per input ELF. CLI options never override a manifest silently."""
    common = {key: val for key, val in (("instructions", insts), ("end_pc", end_pc),
              ("end_hits", end_hits)) if val is not None}
    require("end_hits" not in common or "end_pc" in common, "--end-hits requires --end-pc")
    specs = {}
    if (root / "ksim.json").exists():
        manifest = read_json(within(root, "ksim.json"))
        require(isinstance(manifest, dict) and set(manifest) == {"slices"}
                and isinstance(manifest["slices"], dict), "ksim.json needs a slices object")
        specs = manifest["slices"]
    cache = {}
    for tasks in plan.values():
        for row in tasks:
            rel = row["label"]
            if rel not in cache:
                spec = specs.get(rel, {})
                require(isinstance(spec, dict), f"{rel}: ksim.json entry must be an object")
                require(not common or not {"instructions", "end_pc", "end_hits", "end_marker"} & set(spec),
                        f"{rel}: choose a boundary in either ksim.json or the CLI, not both")
                cache[rel] = prepare(Path(row["elf"]), {"start_at_entry":start_at_entry, **spec, **common})
            row["ksim"] = cache[rel]
            budget = row["ksim"]["window"][1]
            require(not budget or row.get("expected_insts", budget) == budget,
                    f"{rel}: expected_insts conflicts with instructions")


def sections(image):
    """Optional section information, never used for loading or for measurement."""
    off, = struct.unpack_from("<Q", image, 40)
    stride, count, names = struct.unpack_from("<HHH", image, 58)
    if not off or stride < 64 or names >= count or off + stride * count > len(image):
        return []
    base, size = struct.unpack_from("<QQ", image, off + names * stride + 24)
    if base + size > len(image):
        return []
    result = []
    for i in range(count):
        idx, kind, _, addr, offset, length = struct.unpack_from("<IIQQQQ", image, off + i * stride)
        if kind in (0, 8) or not length or offset + length > len(image) or idx >= size:
            continue
        end = image.find(b"\0", base + idx, min(base + idx + 256, base + size))
        name = image[base + idx:end].decode(errors="replace") if end >= 0 else "?"
        result.append((name, offset, length, addr))
    return result


def inspect(path, max_examples=16):
    entry, loads = check_elf(path)
    word, offset = entry_word(path, entry, loads)
    report = dict(file=str(path), entry=hex(entry), entry_offset=hex(offset),
                  entry_word=hex(word), entry_dump=word == DUMP, markers={})
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as image:
        table = sections(image)
        for opcode in (DUMP, RESET):
            needle = struct.pack("<I", opcode)
            pos, count, executable, details = -1, 0, 0, []
            while (pos := image.find(needle, pos + 1)) >= 0:
                count += 1
                candidates = [(p["vaddr"] + pos - p["offset"], p["executable"]) for p in loads
                              if p["offset"] <= pos and pos + 4 <= p["offset"] + p["filesz"]]
                code = [hex(va) for va, x in candidates if x and not va % 4]
                executable += bool(code)
                if len(details) < max_examples:
                    detail = dict(file_offset=hex(pos), in_pt_load=bool(candidates), executable_vas=code)
                    for name, off, size, addr in table:
                        if off <= pos and pos + 4 <= off + size:
                            detail.update(section=name, section_va=hex(addr + pos - off) if addr else None)
                            break
                    details.append(detail)
            report["markers"][hex(opcode)] = dict(matches=count, executable_matches=executable, examples=details)
    return report
