// SPDX-License-Identifier: BSD-3-Clause
#include "fs_vmt_table.hh"

using gem5::o3::FsVmtTable;

int main()
{
    assert(!FsVmtTable::valid(1) && !FsVmtTable::valid(3) &&
           !FsVmtTable::valid(32));
    FsVmtTable baseline(0);
    baseline.select(1, false);
    baseline.select(2, false);
    baseline.retireLoad();
    assert(!baseline.running() && !baseline.candidate());
    for (unsigned n : {2, 4, 8, 16}) {
        FsVmtTable t(n);
        for (unsigned pid = 1; pid <= n; ++pid)
            assert(!t.select(pid, false));
        assert(t.running() == n && !t.candidate());
        t.retireLoad();
        assert(t.candidate() == 1);
        assert(t.select(n + 1, false));
        t.wake(1);
        assert(!t.find(1));
        t.retireLoad();
        assert(t.candidate() == 2);
        t.request(100);
        t.complete(n + 1, 100);
        assert(!t.candidate()); // no new request until at least one retired load
        t.retireLoad();
        t.request(101);
        t.select(2, false);
        assert(t.find(n + 1)->waiting == 101);
        t.retireLoad();
        assert(t.candidate() != n + 1);
        t.revoke(n + 1);
        t.select(n + 1, false);
        t.retireLoad();
        t.request(102);
        t.complete(n + 1, 101); // recycled TID
        assert(t.find(n + 1)->waiting == 102);
        t.complete(n + 1, 102);
        t.revoke(n + 1);
        assert(!t.running() && !t.candidate());
    }
    FsVmtTable t(2);
    t.select(1, false);
    t.select(0, true); // unrelated kernel task
    t.select(2, false);
    t.retireLoad();
    assert(!t.candidate());
    t.wake(1);
    assert(t.candidate() == 1);
    t.request(99);
    t.select(1, false);
    t.retireLoad();
    assert(!t.candidate());
    t.complete(2, 99);
    assert(t.candidate() == 2);
}
