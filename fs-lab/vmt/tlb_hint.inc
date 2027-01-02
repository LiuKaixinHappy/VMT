// SPDX-License-Identifier: BSD-3-Clause
// The single O3 DTLB has stable entries. Retain four last-hit way hints
// for each of two recently seen ASIDs. A hint only affects recency.
if (auto owner=gem5::o3::vmtTlbOwner(); owner && !lookup_data.functional &&
    name()=="system.o3.mmu.dtb" && !(lookup_data.va>>63)) {
    struct History {
        unsigned owner=0;
        uint16_t asid=0;
        TlbEntry *ways[4]{};
    };
    static History hot[2];
    static unsigned active=0;
    if (hot[active].owner!=owner || hot[active].asid!=lookup_data.asn) {
        active^=1;
        auto &h=hot[active];
        if (h.owner==owner && h.asid==lookup_data.asn) {
            unsigned touched=0;
            for (auto *e:h.ways) {
                if (e && e->valid && !e->global && e->asid==h.asid) {
                    table.accessEntry(e);
                    ++touched;
                }
            }
            if (touched)
                std::cout<<"VMT_TOUCH "<<touched<<" "<<curTick()<<std::endl;
        } else {
            h=History{};
            h.owner=owner;
            h.asid=lookup_data.asn;
        }
    }
    if (retval && retval->valid && !retval->global &&
        retval->asid==lookup_data.asn) {
        auto &a=hot[active].ways;
        unsigned i=0;
        while (i<3 && a[i]!=retval) ++i;
        for (;i;i--) a[i]=a[i-1];
        a[0]=retval;
    }
}
