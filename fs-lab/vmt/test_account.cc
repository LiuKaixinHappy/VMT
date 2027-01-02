#include "account.hh"
using namespace gem5::o3;
int main() {
    ServiceLedger ledger;
    ledger.grant(1,20);
    ledger.start(1,1,500);
    assert(!ledger.stop(1000));
    ledger.start(1,2,1000);
    assert(ledger.stop(3500)==2500);
    assert(ledger.read(1)==(2ULL<<32|2));
    assert(!ledger.ack(1,3,1) && !ledger.ack(1,2,3));
    assert(ledger.ack(1,2,2));
    ledger.start(1,2,10000000);
    assert(!ledger.expired(10016999) && ledger.expired(10017000));
    ledger.stop(10017500);
    assert(ledger.read(1)==(2ULL<<32|18));
    assert(ledger.ack(1,2,18) && !ledger.read(1));
}
