"""Pure input handling. Never execute user programs on the host."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import struct


def require(condition, why):
    if not condition:
        raise ValueError(why)


def digest(file: Path) -> str:
    sha = hashlib.sha256()
    with file.open('rb') as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b''):
            sha.update(chunk)
    return sha.hexdigest()


def read_json(path):
    def no_duplicates(items):
        obj = {}
        for key, value in items:
            require(key not in obj, f"{path}: duplicate key {key!r}")
            obj[key] = value
        return obj
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=no_duplicates)


def within(root, value, *, directory=False):
    require(isinstance(value, str) and value and "\0" not in value and not Path(value).is_absolute(),
            f"need a relative workload path, got {value!r}")
    full = (root / value).resolve()
    require(full.is_relative_to(root), f"path escapes input directory: {value!r}")
    require(full.is_dir() if directory else full.is_file(), f"not found: {value!r}")
    return full


def check_elf(path):
    """Accept static ELF64 little-endian AArch64 executables (no loader)."""
    size = path.stat().st_size
    with path.open('rb') as f:
        header = f.read(64)
        require(len(header) == 64 and header[:6] == b"\x7fELF\x02\x01"
                and struct.unpack_from("<HH", header, 16) == (2, 183),
                f"{path}: expected a static little-endian AArch64 Linux ELF (ET_EXEC, non-PIE)")
        entry, offset = struct.unpack_from("<QQ", header, 24)
        stride, count = struct.unpack_from("<HH", header, 54)
        require(count and stride >= 56 and offset + stride * count <= size,
                f"{path}: malformed program header table")
        executable = False
        loads = []
        for i in range(count):
            f.seek(offset + i * stride)
            kind, flags, off, va, _, file_size, mem_size, _ = struct.unpack("<IIQQQQQQ", f.read(56))
            require(kind not in (2, 3), f"{path}: PT_DYNAMIC/PT_INTERP not supported, link -static -no-pie")
            if kind == 1:
                # A pure .bss segment can have a page-aligned offset past
                # EOF. Only file-backed bytes need to fit in the file.
                require(file_size <= mem_size and (not file_size or off + file_size <= size),
                        f"{path}: truncated ELF segment")
                executable |= bool(flags & 1 and file_size)
                loads.append(dict(offset=off, vaddr=va, filesz=file_size, memsz=mem_size,
                                  executable=bool(flags & 1)))
        require(executable, f"{path}: missing executable load segment")
        return entry, loads


def discover(root):
    """In directory mode one ELF is one test, copied into independent processes."""
    files = {}
    for path in sorted(root.rglob('*')):
        rel = path.relative_to(root)
        if any(item.startswith('.') for item in rel.parts) or not path.is_file():
            continue
        if path.is_symlink():
            raise ValueError(f"{rel}: symlinks are not supported in discovery mode")
        with path.open("rb") as f:
            magic = f.read(4)
        if magic == b'\x7fELF' or path.suffix.lower() in ('.elf', '.axf'):
            files[rel.as_posix()] = [rel.as_posix()]
    require(files, "No ELF workloads. Supply batches.json or static Linux AArch64 executables.")
    return files, {}


def load_suite(root: Path, maximum: int, *, order=False):
    """Return the process queues and optional report descriptions separately."""
    root = root.resolve()
    filename = "order.batches.json" if order else "batches.json"
    manifest = root / filename
    descriptions = {}
    require(not order or manifest.is_file(), f"missing {manifest}")
    if manifest.exists():
        cfg = read_json(within(root, filename))
        require(isinstance(cfg, dict) and set(cfg) <= {"workloads", "checks", "descriptions"},
                "invalid batches.json schema")
        workloads, checks = cfg.get("workloads"), cfg.get("checks", {})
        if order:
            standard = read_json(within(root, "batches.json"))
            checks = standard["checks"]
            reference = standard["workloads"]["bigmix"]
            require(isinstance(workloads, dict) and len(workloads) == 4 and all(
                isinstance(queue, list) and len(queue) == 8 and all(isinstance(p, str) for p in queue)
                and all(sorted(queue[:n]) == sorted(reference[:n]) for n in (4, 8))
                for queue in workloads.values()), "order suite must preserve the bigmix tasks at N=4 and 8")
        require(isinstance(workloads, dict) and workloads and isinstance(checks, dict),
                "batches.json needs a nonempty 'workloads' mapping")
        descriptions = cfg.get("descriptions", {})
        require(isinstance(descriptions, dict) and all(
            name in workloads and isinstance(note, str) and note.strip() and "\0" not in note
            for name, note in descriptions.items()),
            "descriptions must map existing workload names to nonempty text")
    else:
        workloads, checks = discover(root)
    hashes, result = {}, {}
    for name, entries in workloads.items():
        require(isinstance(name, str) and name.strip() and name[0] not in '=+-@\t\r\n'
                and not any(ord(c) < 32 for c in name), f"invalid workload label {name!r}")
        if isinstance(entries, str):
            entries = [entries]
        require(isinstance(entries, list) and 1 <= len(entries) <= 8,
                f"{name}: expected a pattern of 1 to 8 tasks")
        pattern = []
        for entry in entries:
            record = {"elf": entry} if isinstance(entry, str) else entry
            opts = {"elf", "args", "cwd", "stdin", "expected_stdout", "expected_insts", "sha256"}
            require(isinstance(record, dict) and "elf" in record and set(record) <= opts,
                    f"{name}: invalid process entry or unknown field: {entry!r}")
            rel = record["elf"]
            exe = within(root, rel)
            if exe not in hashes:
                check_elf(exe)
                hashes[exe] = digest(exe)
            check = checks.get(rel, {})
            require(isinstance(check, dict) and set(check) <= {"expected_stdout", "expected_insts", "sha256"},
                    f"{rel}: unknown check field")
            row = dict(check, **record)
            require(row.get("sha256", hashes[exe]) == hashes[exe], f"{rel}: ELF checksum mismatch")
            args = row.get("args", [])
            require(isinstance(args, list) and all(isinstance(s, str) and "\0" not in s for s in args),
                    f"{rel}: args must be an array of strings")
            require("expected_stdout" not in row or isinstance(row["expected_stdout"], str),
                    f"{rel}: expected_stdout must be a string")
            require("expected_insts" not in row or type(row["expected_insts"]) is int and row["expected_insts"] > 0,
                    f"{rel}: expected_insts must be a positive integer")
            cwd = within(root, row.get("cwd", "."), directory=True)
            row.update(elf=str(exe), cwd=str(cwd), args=args, sha256=hashes[exe], label=rel)
            if "stdin" in row:
                data = within(root, row["stdin"])
                row.update(stdin=str(data), stdin_sha256=digest(data))
            pattern.append(row)
        # The first two entries are also the un-gated SMT2 reference.
        result[name] = [pattern[i % len(pattern)] for i in range(maximum)]
    return result, descriptions


def resolve(root: Path, maximum: int):
    return load_suite(root, maximum)[0]
