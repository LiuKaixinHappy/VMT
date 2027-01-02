/* SPDX-License-Identifier: GPL-2.0-only */
/* Linux v6.12 single fair runqueue. The existing next buddy mechanism
 * enforces eligibility, clears the hint on dequeue and charges full runtime. */
static int __init vmt_wake_setup(char *arg)
{
    unsigned int mode;

    if (kstrtouint(arg, 0, &mode) || mode > 2)
        return 0;
    vmt_wake_mode = mode;
    return 1;
}
__setup("vmt_wake=", vmt_wake_setup);

static bool vmt_wake_hint(struct task_struct *src, struct task_struct *dst)
{
    register u64 token asm("x0");

    if (!vmt_wake_mode || (!src->fs_vmt_registered && !dst->fs_vmt_registered) ||
        src->policy != SCHED_NORMAL || dst->policy != SCHED_NORMAL ||
        !src->mm || !dst->mm || src->mm == dst->mm)
        return false;
    if (vmt_wake_mode == 1)
        return true;
    token = (0x564eULL << 48) | ((u64)(src->pid & 0x3fffff) << 22) |
        (dst->pid & 0x3fffff);
    asm volatile("isb\n .inst 0xaa1fa000\n isb" : "+r"(token) : : "memory");
    return token == 1;
}
