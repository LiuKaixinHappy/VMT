"""Optional wake-up experiment. Apply after the normal v6.12 VMT patch."""
import sys
from pathlib import Path
from apply import Edits


def install(ed,tree):
    fair=tree/'kernel/sched/fair.c'
    ed.before(fair,'static void set_next_buddy(struct sched_entity *se);\n',
              (Path(__file__).parent/'wake.inc').read_text()+'\n')
    ed.before(fair,'static struct sched_entity *\npick_next_entity(struct rq *rq, struct cfs_rq *cfs_rq)\n',
              'static unsigned int vmt_wake_mode;\n')
    ed.replace(fair,'if (sched_feat(NEXT_BUDDY) &&\n',
               'if ((sched_feat(NEXT_BUDDY) || vmt_wake_mode) &&\n')
    ed.replace(fair,'if (sched_feat(NEXT_BUDDY) && !(wake_flags & WF_FORK)) {',
               '''if (!(wake_flags & WF_FORK) &&
        (sched_feat(NEXT_BUDDY) || vmt_wake_hint(curr,p))) {''')


if __name__=='__main__':
    ed=Edits()
    install(ed,Path(sys.argv[1]))
    ed.save(False)
