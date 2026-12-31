#!/usr/bin/env bash
# In the ARM64 Linux build environment, from the already patched v6.12 tree.
set -euo pipefail
export ARCH=arm64 KBUILD_BUILD_USER=fs-lab KBUILD_BUILD_HOST=arm64
export KBUILD_BUILD_TIMESTAMP="2026-01-01 00:00:00 UTC" KBUILD_BUILD_VERSION=1
if [[ ! -e .config || "${RECONFIGURE:-0}" == 1 ]]; then
    make tinyconfig
    for key in PRINTK PRINTK_TIME BUG FUTEX POSIX_TIMERS HIGH_RES_TIMERS MULTIUSER \
        SYSCTL PROC_FS PROC_SYSCTL SYSFS SHMEM TMPFS FILE_LOCKING \
        NET UNIX INET NET_CORE PACKET BINFMT_ELF BINFMT_SCRIPT \
        BLK_DEV_INITRD RD_GZIP TTY SERIAL_AMBA_PL011 SERIAL_AMBA_PL011_CONSOLE \
        ARCH_VEXPRESS ARM_AMBA ARM_GIC OF MMU KALLSYMS KERNEL_GZIP \
        DEVTMPFS AEABI ARM_ARCH_TIMER ARM64_4K_PAGES HZ_1000 \
        EPOLL EVENTFD SIGNALFD TIMERFD FUTEX_PI PREEMPT_NONE; do
        scripts/config -e "$key"
    done
    for key in HZ_100 HZ_250 HZ_300 NO_HZ_IDLE PREEMPT_DYNAMIC PREEMPT_VOLUNTARY \
        RANDOMIZE_BASE ARM64_PTR_AUTH ARM64_BTI_KERNEL ARM64_SVE COMPAT \
        DEBUG_INFO KERNEL_XZ KERNEL_LZMA MODULES DEBUG_KERNEL WERROR; do
        scripts/config -d "$key"
    done
    scripts/config --set-val NR_CPUS 2
    make olddefconfig
fi
for key in BINFMT_ELF PRINTK POSIX_TIMERS SYSFS PROC_FS TMPFS TTY SERIAL_AMBA_PL011_CONSOLE INET BLK_DEV_INITRD FUTEX HZ_1000; do
    grep -qx "CONFIG_$key=y" .config || { echo "Missing CONFIG_$key" >&2; exit 1; }
done
make -j"${JOBS:-5}" vmlinux
nm -n vmlinux | grep -E ' (cpu_switch_to|__udelay|__const_udelay|fs_vmt_request|unflatten_device_tree)$'
