#include <cassert>
#include "switch_policy.hh"

using gem5::o3::SwitchPolicy;

int main()
{
    SwitchPolicy p;
    p.complete(11,12,64,100,false);
    assert(!p.preferred(12) && !p.held(12,101));
    p.pace=p.reuse=true;
    p.complete(11,12,31,100,false);
    assert(!p.preferred(12) && !p.held(12,101));
    p.complete(11,12,32,100,false);
    assert(p.held(12,611) && !p.held(12,612) && !p.held(11,101));
    assert(p.preferred(12)==11 && !p.preferred(15));
    unsigned a=12,b=11;
    for (unsigned i=0; i<7; ++i) {
        assert(p.preferred(a)==b);
        p.complete(a,b,56,700+i*600,true);
        auto t=a; a=b; b=t;
    }
    assert(!p.preferred(a));
    p.complete(a,13,46,5200,false);
    assert(p.preferred(13)==a);
    p.clear();
    assert(!p.preferred(13) && !p.held(13,5201));
    p.complete(0,13,69,6000,false);
    assert(!p.held(13,6001));
}
