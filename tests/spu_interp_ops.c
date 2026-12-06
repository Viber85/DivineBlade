/* No title assets: run real patched interpreter with encoded instructions.
 * All vector lanes, immediate sign extension and RR accumulator destination. */
#include "spu_helpers.h"
#include "spu_interp.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

u128 spu_rdch(spu_context* c, uint32_t ch) { (void)c; (void)ch; abort(); }
void spu_wrch(spu_context* c, uint32_t ch, u128 v) { (void)c; (void)ch; (void)v; abort(); }
uint32_t spu_rchcnt(spu_context* c, uint32_t ch) { (void)c; (void)ch; abort(); }
int g_spu_ls_watch_n, g_spu_ls_probe, g_wws_read_probe, g_wws_code_probe, g_spu_smc_watch;
spu_lifted_fn spu_lifted_lookup(const spu_context* c, uint32_t a) { (void)c; (void)a; abort(); }
void spu_spurs_taskset_syscall(spu_context* c) { (void)c; abort(); }
void spu_ls_watch_slow(uint32_t l, int w, const uint8_t* p, uint32_t pc, uint32_t lr) {
    (void)l; (void)w; (void)p; (void)pc; (void)lr; abort();
}
int divineblade_hs_spu_policy(const spu_context* c) { (void)c; return 0; }

static spu_context ctx;
static void be32(uint8_t* p, uint32_t v) {
    p[0]=v>>24; p[1]=v>>16; p[2]=v>>8; p[3]=v;
}
static void run(const char* name, uint32_t op, unsigned rt, unsigned ra,
                unsigned rb, u128 a, u128 b, u128 acc, u128 expected) {
    memset(&ctx, 0, sizeof(ctx));
    spu_context_init(&ctx, 0);
    ctx.image_id = -1;
    ctx.gpr[ra] = a; ctx.gpr[rb] = b; ctx.gpr[rt] = acc;
    ctx.gpr[127] = spu_splat_u32(0x5A5A5A5Au);
    be32(ctx.ls+0x100, op);
    be32(ctx.ls+0x104, 0);
    spu_interp_run(&ctx, 0x100);
    if (ctx.status != SPU_STATUS_STOPPED_BY_STOP || ctx.pc != 0x108 ||
        memcmp(&ctx.gpr[rt], &expected, sizeof(u128)) ||
        memcmp(&ctx.gpr[ra], &a, sizeof(u128)) ||
        memcmp(&ctx.gpr[rb], &b, sizeof(u128)) ||
        ctx.gpr[127]._u32[0] != 0x5A5A5A5Au) {
        fprintf(stderr, "%s opcode=%08X FAIL pc=%05X status=%X got=%08X expected=%08X\n",
            name, op, ctx.pc, ctx.status, ctx.gpr[rt]._u32[0], expected._u32[0]);
        exit(1);
    }
    printf("%s opcode=%08X PASS\n", name, op);
}
#define RR(op) (((uint32_t)(op)<<21)|(3u<<14)|(2u<<7)|1u)
#define RI7(op,i) (((uint32_t)(op)<<21)|(((uint32_t)(i)&127u)<<14)|(2u<<7)|1u)
int main(void) {
    u128 a = {._u32={0x12340001u, 0xABCDFFFFu, 0x43218000u, 0x98760003u}};
    u128 b = {._u32={0x00010001u, 0x00020002u, 0x00030003u, 0x00040004u}};
    u128 acc = {._u32={1u, 2u, 3u, 4u}};
    u128 want = {._u32={48u, 3145680u, 1572864u, 144u}};
    /* Exact witness 0x750C0AB5 decodes as rt=53, ra=21, signed i10=48. */
    run("MPYUI witness", 0x750C0AB5u, 53, 21, 3, a, b, acc, want);
    want = (u128){._u32={65535u, 0xFFFE0001u, 0x7FFF8000u, 196605u}};
    run("MPYUI negative immediate", 0x75000000u|(1023u<<14)|(2u<<7)|1u,
        1, 2, 3, a, b, acc, want);
    run("BGX", RR(0x343), 1, 2, 3, a,b,acc,spu_bgx(a,b,acc));
    run("MPYHHA", RR(0x346), 1, 2, 3, a,b,acc,spu_mpyhha(a,b,acc));
    run("MPYHHAU", RR(0x34e), 1, 2, 3, a,b,acc,spu_mpyhhau(a,b,acc));
    run("ROTHMI", RI7(0x7d,-3), 1, 2, 3, a,b,acc,spu_rothmi(a,-3));
    run("ROTMAH", RR(0x5e), 1, 2, 3, a,b,acc,spu_rothma(a,b));
    run("ROTMAHI", RI7(0x7e,-3), 1, 2, 3, a,b,acc,spu_rotmahi(a,-3));
    puts("SPU interpreter opcode regression tests: PASS");
    return 0;
}
