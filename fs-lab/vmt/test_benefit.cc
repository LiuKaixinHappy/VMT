// SPDX-License-Identifier: BSD-3-Clause
#include <cassert>
#include "benefit.hh"
using namespace gem5::o3;
int main()
{
    Benefit b;
    auto s=b.decide(0x4004,20,60,false);
    assert(s.admit && s.estimate==92 && s.cost==91);
    assert(!b.decide(0x4004,21,60,false).admit);
    assert(b.decide(0x4004,21,60,true).admit);
    b.response(s.index,50);
    assert(!b.decide(0x4004,20,60,true).admit);
    assert(b.decide(0x4004,120,31,true).admit);
    b.response(s.index,1000);
    assert(b.delay[s.index]==101);
    b.finish(64);
    assert(b.service==40);
    b.finish(255);
    assert(!b.decide(0x4004,20,60,true).admit);
    b.bounded=true;
    assert(b.decide(0x4004,20,60,true).admit);
    RegisterCopies c;
    uint64_t value=0;
    assert(!c.read(4096,0,value));
    c.write(4096,0,7);
    c.write(4096,31,17);
    c.write(8192,30,10);
    assert(c.read(4096,0,value) && value==7);
    assert(!c.read(4096,31,value));
    c.write(12288,1,13);
    assert(!c.read(4096,0,value) && !c.read(12288,0,value));
    assert(c.read(8192,30,value) && value==10);
    c.discard(8192);
    assert(!c.read(8192,30,value));
}
