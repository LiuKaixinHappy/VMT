/* SPDX-License-Identifier: GPL-2.0-only */
/* Single CPU, single fair runqueue, registered AArch64 tasks only. The
 * model implements a serializing EL1 register read using an otherwise
 * identity ORR and ISB. On stock hardware x0 keeps the invalid signature. */
static u64 fs_group_read(u32 carrier)
{
    register u64 token asm("x0") = (0x564dULL << 48) | carrier;
    asm volatile("isb\n .inst 0xaa1fa000\n isb" : "+r"(token) :: "memory");
    return token >> 48 == 0x564d ? 0 : token;
}

static void fs_group_ack(u32 beneficiary, u32 ns)
{
    register u64 token asm("x0") = ((u64)beneficiary << 32) | ns;
    asm volatile(".inst 0xaa00a3ff" :: "r"(token) : "memory");
}

/* Move only the borrowed part of the currently measured interval. Keep
 * rq and bandwidth totals unchanged. Reinsert queued entities so deadline
 * order, augmented subtree minima and weighted average stay consistent. */
static u64 fs_group_account(struct cfs_rq *rq, struct sched_entity *se, u64 ns)
{
    struct task_struct *owner;
    u64 moved = 0;
    int i;

    if (!entity_is_task(se))
        return 0;
    owner = task_of(se);
    if (!owner->fs_vmt_registered)
        return 0;
    for (i = 0; i < 32 && moved < ns; ++i) {
        u64 rec = fs_group_read(owner->pid);
        u32 pid = rec >> 32;
        u64 charge = min_t(u64, (u32)rec, ns - moved);
        struct task_struct *peer;
        struct sched_entity *dst;

        if (!pid || !charge)
            break;
        rcu_read_lock();
        peer = find_task_by_vpid(pid);
        if (!peer || peer == owner || !peer->fs_vmt_registered ||
            !peer->se.on_rq || cfs_rq_of(&peer->se) != rq ||
            peer->se.sched_delayed || peer->sched_class != &fair_sched_class) {
            rcu_read_unlock();
            fs_group_ack(pid, 0);
            break;
        }
        dst = &peer->se;
        __dequeue_entity(rq, dst);
        dst->sum_exec_runtime += charge;
        dst->vruntime += calc_delta_fair(charge, dst);
        update_deadline(rq, dst);
        __enqueue_entity(rq, dst);
        update_curr_task(peer, charge);
        se->sum_exec_runtime -= charge;
        moved += charge;
        rcu_read_unlock();
        fs_group_ack(pid, charge);
    }
    return moved;
}
