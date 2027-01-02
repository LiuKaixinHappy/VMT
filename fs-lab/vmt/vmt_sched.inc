/* SPDX-License-Identifier: GPL-2.0-only */
/* Linux v6.12, single CPU arm64 experiment. Statement markers have no
 * architectural output, never expose kernel pointers or saved registers.
 * A committed EL1 instruction conveys the event to the timing model.
 */
enum fs_vmt_event {
	FSV_REGISTER = 1, FSV_REVOKE, FSV_WAKE, FSV_SWITCH,
	FSV_ACCEPT, FSV_REJECT, FSV_RETAIN, FSV_GRANT,
};

static __always_inline void fs_vmt_emit(unsigned int event, u32 tid, u64 flags)
{
	register u64 payload asm("x0") =
		(0xf50cULL << 48) | ((u64)event << 32) | flags | tid;

	asm volatile("orr xzr, xzr, %0, lsl #47" : : "r"(payload) : "memory");
}

long fs_vmt_control(unsigned long enable)
{
	if (enable > 1)
		return -EINVAL;
	if (enable && (num_online_cpus() != 1 || !current->mm ||
		       current->policy != SCHED_NORMAL ||
		       current->sched_class != &fair_sched_class ||
		       current->pid <= 0 || current->pid > 0x3fffff))
		return -EOPNOTSUPP;

	preempt_disable();
	if (current->fs_vmt_registered != enable) {
		current->fs_vmt_registered = enable;
		fs_vmt_emit(enable ? FSV_REGISTER : FSV_REVOKE, current->pid, 0);
	}
	preempt_enable();
	return 0;
}

/* The nominated guest TID is a hint, never a scheduler command. Entered
 * through el0t_64_sync_handler() with IRQs masked, prior to returning to EL0.
 * Kernel code always runs with the interrupted task's real current and mm.
 */
void fs_vmt_request(unsigned int tid)
{
	struct task_struct *p;
	struct rq *rq;

	lockdep_assert_irqs_disabled();
	preempt_disable();
	rcu_read_lock();
	rq = this_rq();
	raw_spin_rq_lock(rq);
	p = find_task_by_pid_ns(tid, &init_pid_ns);
	if (!p || p == current || !p->fs_vmt_registered ||
	    !current->fs_vmt_registered || current->fs_vmt_pending ||
	    current->policy != SCHED_NORMAL || p->policy != SCHED_NORMAL ||
	    current->sched_class != &fair_sched_class ||
	    p->sched_class != &fair_sched_class ||
	    !p->mm || !current->mm || p->mm == current->mm ||
	    (p->flags & PF_EXITING) || (current->flags & PF_EXITING) ||
	    task_cpu(p) != cpu_of(rq) || rq->curr != current ||
	    READ_ONCE(p->__state) != TASK_RUNNING ||
	    !task_on_rq_queued(p) || p->se.sched_delayed ||
	    rq->nr_running < 2 || need_resched() || signal_pending(current)) {
		fs_vmt_emit(FSV_REJECT, tid, 0);
	} else {
		struct sched_entity *se = &current->se;

		/* Allow one ordinary EEVDF re-evaluation, as for a shorter
		 * wakeup. Do not add virtual runtime, move the deadline or
		 * force the nominated task to win. Linux charges all elapsed
		 * CPU time and can legally retain the same current.
		 */
		if (se->vlag == se->deadline)
			se->vlag = se->deadline + 1;
		current->fs_vmt_pending = true;
		fs_vmt_emit(FSV_ACCEPT, tid, 0);
		resched_curr(rq);
	}
	raw_spin_rq_unlock(rq);
	rcu_read_unlock();
	preempt_enable_no_resched();
}

static __always_inline void fs_vmt_pick(struct task_struct *prev,
				       struct task_struct *next, bool block,
				       bool preempt)
{
	u64 flags = ((u64)block << 40) | ((u64)preempt << 41) |
		    ((u64)prev->fs_vmt_pending << 42) |
		    ((u64)(prev->fs_vmt_tick && !block) << 43);

	if (prev != next)
		fs_vmt_emit(FSV_SWITCH, next->fs_vmt_registered ? next->pid : 0,
			    flags);
	else if (prev->fs_vmt_pending)
		fs_vmt_emit(FSV_RETAIN, prev->pid, 0);
	if (prev != next && next->fs_vmt_registered)
        fs_vmt_emit(FSV_GRANT, min_t(u64, next->se.slice, 0x3fffff), 0);
    prev->fs_vmt_pending = false;
	prev->fs_vmt_tick = false;
}
