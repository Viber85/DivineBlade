"""Pinned, opt-in WWS policy interrupt/interpreter compatibility overlay."""
from pathlib import Path
import sys
from hs_memory_overlay import patched, write_if_changed

EDITS = {
    "spu_channels.c": [
  ["            ctx->gpr[3] = spu_make_preferred_u32(0);\n            ctx->pc = ctx->gpr[0]._u32[0] & SPU_LS_MASK;\n            return;","            ctx->gpr[3] = spu_make_preferred_u32(0);\n            ctx->pc = ctx->gpr[0]._u32[0] & SPU_LS_MASK;\n            /* HS WWS: an HLE poll is a return, not the end of the policy.\n             * Queue the guest continuation just as a lifted indirect branch.\n             * A nested drain consumes a matching return_pc itself. */\n            if (divineblade_hs_spu_policy(ctx) &&\n                !getenv(\"DIVINEBLADE_HS_NO_POLL_RESUME\") &&\n                ctx->pc != SPURS_PM_SELECT_WORKLOAD_LS) {\n                static unsigned n;\n                if (__atomic_fetch_add(&n, 1, __ATOMIC_RELAXED) < 16)\n                    fprintf(stderr, \"[hs-wws] poll continuation pc=%05X depth=%u\\n\",\n                            ctx->pc, (unsigned)ctx->host_depth);\n                g_spu_trampoline_fn = spu_indirect_branch;\n            }\n            return;"],
  ["void spu_wrch(spu_context* ctx, uint32_t channel, u128 value)\n{\n    const uint32_t v = value._u32[0];","/* Keep DMA validation unchanged. Capture the descriptor's producer before\n * the runtime rejects it, using a per-host-thread snapshot of EAL writes. */\nextern int divineblade_hs_spu_policy(const spu_context*);\nstatic void hs_wws_dma_probe(spu_context* ctx, uint32_t channel, u128 value)\n{\n    static SPU_THREAD_LOCAL spu_context* owner;\n    static SPU_THREAD_LOCAL u128 eal_vector;\n    static SPU_THREAD_LOCAL uint32_t eal_pc;\n    static unsigned long long rejected;\n    if (channel != MFC_EAL && channel != MFC_Cmd) return;\n    if (!divineblade_hs_spu_policy(ctx) || getenv(\"DIVINEBLADE_HS_NO_DMA_PROBE\")) return;\n    if (channel == MFC_EAL) {\n        owner = ctx; eal_vector = value; eal_pc = ctx->pc & SPU_LS_MASK;\n        return;\n    }\n    uint32_t cmd = value._u32[0], ea = ctx->mfc_eal, lsa = ctx->mfc_lsa, size = ctx->mfc_size;\n    if (!mfc_is_plain_xfer(cmd)) return;\n    if (size && size <= 0x4000 && (size < 16 || !(size & 15)) &&\n        !((lsa ^ ea) & 15) && !((cmd & 0xF0) == 0x20 && ea < 0x10000u)) return;\n    unsigned long long n = __atomic_add_fetch(&rejected, 1, __ATOMIC_RELAXED);\n    if (n > 32 && (n & (n-1))) return;\n    const uint8_t* b = ctx->ls + 0x12A0;\n    uint32_t state = ((uint32_t)b[0]<<24)|((uint32_t)b[1]<<16)|((uint32_t)b[2]<<8)|b[3];\n    fprintf(stderr, \"[hs-wws-dma] observed_bad=%llu spu=%u pc=%05X cmd=%02X lsa=%05X ea=%08X:%08X size=%u tag=%u eal_pc=%05X eal_vec=%08X/%08X/%08X/%08X valid=%d irq_saved=%d irq_resume=%05X load_state=%08X r0=%08X r3=%08X r4=%08X\\n\",\n            n, ctx->spu_id, ctx->pc & SPU_LS_MASK, cmd, lsa, ctx->mfc_eah, ea, size, ctx->mfc_tag,\n            eal_pc, eal_vector._u32[0], eal_vector._u32[1], eal_vector._u32[2], eal_vector._u32[3],\n            owner == ctx && eal_vector._u32[0] == ea, ctx->irq_saved, ctx->irq_resume_pc, state,\n            ctx->gpr[0]._u32[0], ctx->gpr[3]._u32[0], ctx->gpr[4]._u32[0]);\n}\nvoid spu_wrch(spu_context* ctx, uint32_t channel, u128 value)\n{\n    const uint32_t v = value._u32[0];\n    if (channel == MFC_EAL || channel == MFC_Cmd) hs_wws_dma_probe(ctx, channel, value);"],
  [
    "static int spu_smc_microstep(spu_context* ctx)\n{",
    "/* HS 1.10: opt-in policy-module compatibility, not a global image-ID rule. */\nint divineblade_hs_spu_policy(const spu_context* ctx)\n{\n    const char* e = getenv(\"DIVINEBLADE_HS_SPU\");\n    return ctx->policy_mode && ctx->image_id == 1 && e && e[0] == '1' && e[1] == 0;\n}\n\nstatic int spu_smc_microstep(spu_context* ctx)\n{"
  ],
  [
    "uint32_t a = (((w >> 7) & 0xFFFF) << 4) & SPU_LS_MASK & ~15u;",
    "/* RI16 absolute quadword addresses are word offsets, not quadword offsets.\n             * Match the full interpreter's decode (<< 2, then align to 16). */\n            uint32_t shift = divineblade_hs_spu_policy(ctx) ? 2u : 4u;\n            uint32_t a = (((w >> 7) & 0xFFFF) << shift) & SPU_LS_MASK & ~15u;"
  ],
  [
    "        return spu_interp_run_until(ctx, pc, ctx->drain_ret_pc) ? 1 : 0;",
    "        uint32_t next = spu_interp_run_until(ctx, pc, ctx->drain_ret_pc);\n        if (!divineblade_hs_spu_policy(ctx)) return next ? 1 : 0;\n        /* The interpreter returns at a lifted entry with RUNNING status.\n         * The driver only executes a queued trampoline: returning true\n         * without one ends a policy run in the middle of its interrupt.\n         * Preserve real STOP/HALT and the surrounding drain's return point. */\n        if (ctx->status != SPU_STATUS_RUNNING) {\n            spu_halt(ctx);\n            return 1;\n        }\n        uint32_t target = ctx->pc & SPU_LS_MASK & ~3u;\n        int irq_return = ctx->irq_saved && ctx->int_enable &&\n                         target == (ctx->irq_resume_pc & SPU_LS_MASK & ~3u);\n        if (irq_return) {\n            extern int spu_irq_regs_maybe_restore(spu_context*);\n            spu_irq_regs_maybe_restore(ctx);\n        }\n        if (ctx->drain_ret_pc && target == (ctx->drain_ret_pc & SPU_LS_MASK))\n            return 1;\n        if (irq_return || target == SPURS_PM_EXIT_TO_KERNEL_LS ||\n            target == SPURS_PM_SELECT_WORKLOAD_LS ||\n            (target != pc && spu_lifted_lookup(ctx, target))) {\n            static unsigned n;\n            if (__atomic_fetch_add(&n, 1, __ATOMIC_RELAXED) < 32)\n                fprintf(stderr, \"[hs-spu] interpreter handoff 0x%05X -> 0x%05X irq_return=%d\\n\",\n                        pc, target, irq_return);\n            g_spu_trampoline_fn = spu_indirect_branch;\n            return 1;\n        }\n        /* No recognized continuation: retain upstream failure path, never\n         * synthesize an MFC completion or skip a malformed transfer. */\n        return 0;"
  ]
],
    "spu_interp.c": [
  ["    case SPU_mpyi: DST = spu_mpyi(A,I); break;","    case SPU_mpyi: DST = spu_mpyi(A,I); break;\n    case SPU_mpyui: DST = spu_mpyui(A,I); break;"],
  ["    case SPU_cgx:  DST = spu_cgx(A,B,DST); break;","    case SPU_cgx:  DST = spu_cgx(A,B,DST); break;\n    case SPU_bgx:  DST = spu_bgx(A,B,DST); break;"],
  ["    case SPU_mpyhha:DSTC = spu_mpyhha(A,B,T); break;  /* RRR */","    /* Both are RR instructions: RT is the accumulator and destination. */\n    case SPU_mpyhha: DST = spu_mpyhha(A,B,DST); break;\n    case SPU_mpyhhau: DST = spu_mpyhhau(A,B,DST); break;"],
  ["    case SPU_rothm:    DST = spu_rothm(A,B); break;","    case SPU_rothm:    DST = spu_rothm(A,B); break;\n    case SPU_rothmi:   DST = spu_rothmi(A,I); break;\n    case SPU_rotmah:   DST = spu_rothma(A,B); break;\n    case SPU_rotmahi:  DST = spu_rotmahi(A,I); break;"],
  [
    "#include \"spu_helpers.h\"\n",
    "#include \"spu_helpers.h\"\nextern int divineblade_hs_spu_policy(const spu_context*);\n"
  ],
  [
    "    uint32_t next = pc + 4;\n\n    switch (d.op) {",
    "    uint32_t next = pc + 4;\n    int hs_indirect_taken = 0;\n\n    switch (d.op) {"
  ],
  [
    "    case SPU_bi:   next = PREF(A) & 0x3FFFC; break;\n    case SPU_bisl: DST = spu_link(pc + 4); next = PREF(A) & 0x3FFFC; break;\n    case SPU_iret: next = ctx->srr0 & 0x3FFFC; break;\n    case SPU_biz:  if (PREF(DST) == 0) next = PREF(A) & 0x3FFFC; break;\n    case SPU_binz: if (PREF(DST) != 0) next = PREF(A) & 0x3FFFC; break;\n    case SPU_bihz: if ((PREF(DST) & 0xFFFF) == 0) next = PREF(A) & 0x3FFFC; break;\n    case SPU_bihnz:if ((PREF(DST) & 0xFFFF) != 0) next = PREF(A) & 0x3FFFC; break;",
    "    case SPU_bi:   next = PREF(A) & 0x3FFFC; hs_indirect_taken = 1; break;\n    case SPU_bisl: {\n        /* Read the source before writing a potentially aliased link register. */\n        uint32_t target = PREF(A) & 0x3FFFC;\n        DST = spu_link(pc + 4);\n        next = divineblade_hs_spu_policy(ctx) ? target : PREF(A) & 0x3FFFC;\n        hs_indirect_taken = 1; break; }\n    case SPU_iret: next = ctx->srr0 & 0x3FFFC; hs_indirect_taken = 1; break;\n    case SPU_biz:  if (PREF(DST) == 0) { next = PREF(A) & 0x3FFFC; hs_indirect_taken = 1; } break;\n    case SPU_binz: if (PREF(DST) != 0) { next = PREF(A) & 0x3FFFC; hs_indirect_taken = 1; } break;\n    case SPU_bihz: if ((PREF(DST) & 0xFFFF) == 0) { next = PREF(A) & 0x3FFFC; hs_indirect_taken = 1; } break;\n    case SPU_bihnz:if ((PREF(DST) & 0xFFFF) != 0) { next = PREF(A) & 0x3FFFC; hs_indirect_taken = 1; } break;\n    case SPU_bisled:\n        if (!divineblade_hs_spu_policy(ctx)) {\n            fprintf(stderr, \"[spu_interp] unimplemented op 'bisled' at LS 0x%05X\\n\", pc);\n            ctx->status = SPU_STATUS_STOPPED_BY_HALT; return 1;\n        }\n        if (ctx->event_status & ctx->event_mask) {\n            next = PREF(A) & 0x3FFFC; DST = spu_link(pc + 4); hs_indirect_taken = 1;\n        }\n        break;"
  ],
  [
    "    ctx->pc = next;\n    return 0;\n}",
    "    /* E/D bits apply only on taken indirect branches, as in the lifted\n     * path and SMC microstep. Preserve the interrupt-return state. */\n    if (hs_indirect_taken && divineblade_hs_spu_policy(ctx)) {\n        if (insn & 0x40000u) ctx->int_enable = 1;\n        else if (insn & 0x80000u) ctx->int_enable = 0;\n    }\n    ctx->pc = next;\n    return 0;\n}"
  ],
  [
    "        if (ctx->image_id >= 0 && ((stop_lsa && ctx->pc == stop_lsa) || spu_lifted_lookup(ctx, ctx->pc))) { g_spu_interp_steps = steps; g_spu_interp_last_pc = ctx->pc; return ctx->pc; }  /* rejoin fast path */",
    "        if (divineblade_hs_spu_policy(ctx) && steps &&\n            ((ctx->irq_saved && ctx->int_enable && ctx->pc == ctx->irq_resume_pc) ||\n             ctx->pc == SPURS_PM_EXIT_TO_KERNEL_LS || ctx->pc == SPURS_PM_SELECT_WORKLOAD_LS)) {\n            g_spu_interp_steps = steps; g_spu_interp_last_pc = ctx->pc; return ctx->pc;\n        }\n        if (ctx->image_id >= 0 && ((stop_lsa && ctx->pc == stop_lsa) || spu_lifted_lookup(ctx, ctx->pc))) { g_spu_interp_steps = steps; g_spu_interp_last_pc = ctx->pc; return ctx->pc; }  /* rejoin fast path */"
  ]
],
}

def generate(sdk, out):
    replacements = {name: patched((sdk / "runtime/spu" / name).read_text(), edits)
                    for name, edits in EDITS.items()}
    for name, source in replacements.items():
        write_if_changed(out / name, source)

if __name__ == "__main__":
    generate(Path(sys.argv[1]), Path(sys.argv[2]))
