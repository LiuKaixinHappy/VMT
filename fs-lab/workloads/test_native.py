#!/usr/bin/env python3
"""Functional tests only. Native timing and host /proc/stat are not gem5 results."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from validate import NATIVE_MODES, parse_log, require

HERE = Path(__file__).resolve().parent
IMAGE = 'python@sha256:57cd7c3a7a273101a6485ba99423ee568157882804b1124b4dd04266317710de'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local', action='store_true', help='execute under a native Linux host')
    parser.add_argument('--image', default=IMAGE, help='local ARM64 Linux Docker image')
    parser.add_argument('--binary', type=Path, default=HERE / 'build/agent-lab')
    parser.add_argument('--busybox', type=Path, help='static AArch64 BusyBox for tool and failure tests')
    args = parser.parse_args()
    if args.busybox and args.local:
        parser.error('--busybox requires Docker to mount the fixture at an isolated /repo')
    binary = args.binary.resolve(strict=True)
    data = binary.read_bytes()
    require(data.startswith(b'\x7fELF\x02\x01'), 'expected little-endian 64-bit ELF')
    require(int.from_bytes(data[18:20], 'little') == 183, 'expected AArch64 payload')
    require(b'\x10\x01\x21\xff' in data, 'missing m5_exit instruction')
    if args.local:
        require(sys.platform.startswith('linux'), '--local requires Linux')
        prefix = [str(binary)]
    else:
        prefix = [
            'docker', 'run', '--rm', '--network=none', '--pull=never',
            '--platform=linux/arm64', '--read-only', '--cap-drop=ALL',
            '--security-opt=no-new-privileges', '--ulimit', 'core=0',
            '--user', f'{os.getuid()}:{os.getgid()}',
            '--tmpfs', '/tmp:size=4m,nosuid,nodev,mode=1777',
            '-v', f'{binary}:/agent-lab:ro', args.image, 'timeout', '45', '/agent-lab',
        ]

    def execute(*params, success=True, fixture=None):
        run = prefix
        if fixture is not None:
            mount_at = prefix.index(args.image)
            run = prefix[:mount_at] + [
                '-v', f'{args.busybox.resolve(strict=True)}:/bin/busybox:ro',
                '-v', f'{fixture}:/repo/agent.c:ro',
            ] + prefix[mount_at:]
        res = subprocess.run(run + ['--native', *map(str, params)], capture_output=True,
                             encoding='utf-8', timeout=65, cwd=HERE)
        require(res.returncode == (0 if success else 2), str((params, res.returncode,
                res.stdout[-500:], res.stderr[-500:])))
        if not success:
            require('AGENT_ERROR' in res.stdout and 'AGENT_DONE' not in res.stdout,
                    f'{params}: invalid failure response')
        return res.stdout if success else res.stdout + res.stderr

    count = 0
    for mode, workers, scale in [('smoke',2,1), ('all',2,1), ('all',4,2), ('all',8,1),
                                 ('all',16,1), ('all',16,1), ('all',32,1)]:
        body = execute(mode, workers, scale)
        rows = parse_log(body, mode=mode, workers=workers, scale=scale, guest=False)
        count += len(rows)
        print('PASS native', mode, workers, scale, 'checksums:', *(r['checksum'] for r in rows))
    for mode in NATIVE_MODES:
        parse_log(execute(mode, 2, 1), mode=mode, workers=2, scale=1, guest=False)
        count += 1

    for args_bad in [('unknown',2,1),('rpc',3,1),('cpu',34,1),('futex',2,0)]:
        execute(*args_bad, success=False)
    for broken in (body.replace('AGENT_DONE',''),body.replace('AGENT_BEGIN rpc','AGENT_BEGIN file'),
                   body.replace('"checksum":"','"checksum":"bad',1),
                   body.replace('"worker_checksums":["','"worker_checksums":["bad',1),
                   body.replace('"units":','"units":99',1),body + '\nAGENT_ERROR\n'):
        try:
            parse_log(broken)
        except ValueError:
            continue
        raise AssertionError('corrupt result accepted')
    try:
        parse_log(body, guest=True)
    except ValueError:
        pass
    else:
        raise AssertionError('native reference mislabeled as an FS result')
    if args.busybox:
        tool = execute('tool',16,1,fixture=HERE/'agent.c')
        parse_log(tool, mode='tool', workers=16, scale=1, guest=False)
        count += 1
        with TemporaryDirectory(dir=HERE / 'build') as temp:
            source = Path(temp) / 'test.c'
            for text in ('no match', '#include <stdio.h>'):
                source.write_text(text)
                rejected = execute('tool',2,1,success=False,fixture=source)
                require('AGENT_CHILD_ERROR' in rejected, 'expected grep rejection')
        print('PASS BusyBox grep, no match rejected, wrong nonzero count rejected')
    print(f'PASS {count} scenarios plus 4 invalid CLI and 7 malformed/context checks.')


if __name__ == '__main__':
    main()
