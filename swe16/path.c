// Keep one accumulator per independent Unicorn engine.
// Match the committed AArch64 PC digest used by fs-lab/vmt/ksim.inc.
#include <stdint.h>
void step(void *engine, uint64_t pc, uint32_t size, uint64_t *acc) {
    ++acc[0];
    acc[1] = (acc[1] ^ pc) * UINT64_C(1099511628211);
    acc[2] = pc;
}
