"""Isolate an apparent trace-buffer/queue alias in HS's existing policy lift.

Do not modify the lifted source or the SDK. Only the known local raw policy
file is eligible; runtime also checks the policy context, live instruction
signature and exact observed queue EA. The original guest routine runs with
its normal null-buffer path, rather than inventing any DMA completion.
"""
from pathlib import Path
import re
import sys
import unittest
from hs_memory_overlay import write_if_changed

GUARD = r'''
#include <stdio.h>
#include <stdlib.h>
static void hs_wws_trace_arg(spu_context* ctx)
{
    const char* e = getenv("DIVINEBLADE_HS_SPU");
    if (!ctx->policy_mode || ctx->image_id != 1 || !e ||
        e[0] != '1' || e[1] || getenv("DIVINEBLADE_HS_KEEP_TRACE_ALIAS"))
        return;
    if (ctx->gpr[4]._u32[0] != 0x10339300u) return;
    /* Known function: ila r2,0xB00; lnop; il r5,256;
     * stqa r2,0xD80; il r6,8; biz r4,r0. */
    const uint32_t words[] = {0x42058002u, 0x00200000u, 0x40808005u,
                             0x2081B002u, 0x40800406u, 0x25000004u};
    for (unsigned i=0; i<sizeof words/sizeof words[0]; ++i) {
        const uint8_t* p=ctx->ls+0x2590+4*i;
        uint32_t w=((uint32_t)p[0]<<24)|((uint32_t)p[1]<<16)|((uint32_t)p[2]<<8)|p[3];
        if (w != words[i]) return;
    }
    static unsigned n;
    unsigned hit=__atomic_add_fetch(&n,1,__ATOMIC_RELAXED);
    if (hit <= 16 || !(hit & (hit-1)))
        fprintf(stderr,"[hs-wws-trace] queue alias at trace init 0x2590 hit=%u lane=%u ea=%08X; using null optional buffer path\n",
                hit,(unsigned)ctx->ls[0x1CB],ctx->gpr[4]._u32[0]);
    /* Do not skip the routine: its real stqa and null-argument branch run.
     * Leave other registers/lanes and all MFC validation untouched. */
    ctx->gpr[4]._u32[0]=0;
}
'''

def transform(source: str) -> tuple[str, bool]:
    # Default pinned workload builder uses standalone functions. A region
    # label is supported too, but never patch both or a forward declaration.
    pattern = re.compile(r"(?m)^(void jobmanager_policy_spu_func_00002590\(spu_context\* ctx\) \{)[ \t]*$")
    matches = list(pattern.finditer(source))
    if not matches:
        pattern = re.compile(r"(?m)^(loc_00002590:)[ \t]*$")
        matches = list(pattern.finditer(source))
    if len(matches) != 1:
        return source, False
    marker = re.search(r'(?m)^#include "spu_helpers\.h"[ \t]*$', source)
    if not marker:
        return source, False
    # Insert before executable instructions (including internal goto entry).
    at = matches[0].end()
    source = source[:at] + "\n    hs_wws_trace_arg(ctx);" + source[at:]
    at = marker.end()
    return source[:at] + "\n" + GUARD + source[at:], True


def generate(original: Path, out: Path) -> None:
    result, patched = transform(original.read_text())
    write_if_changed(out, result)
    print("HS WWS trace overlay: " + ("armed at LS 0x2590" if patched else
          "WARNING: exact lift entry not found; unchanged policy copied"))


class OverlayTests(unittest.TestCase):
    def test_function(self):
        src = ('#include "spu_helpers.h"\n'
               'void jobmanager_policy_spu_func_00002590(spu_context* ctx);\n'
               'void jobmanager_policy_spu_func_00002590(spu_context* ctx) {\n'
               '    ctx->gpr[2] = spu_ila(2816);\n}\n')
        new, ok = transform(src)
        self.assertTrue(ok)
        self.assertEqual(new.count("hs_wws_trace_arg(ctx);"), 1)
        self.assertIn("ctx->gpr[2] = spu_ila(2816);", new)
        self.assertIn("0x10339300u", new)
        self.assertIn("DIVINEBLADE_HS_KEEP_TRACE_ALIAS", new)

    def test_no_anchor(self):
        src = '#include "spu_helpers.h"\nvoid other(spu_context* ctx) {}\n'
        self.assertEqual(transform(src), (src, False))

    def test_region(self):
        src = '#include "spu_helpers.h"\nloc_00002590:\n    original();\n'
        self.assertIn("loc_00002590:\n    hs_wws_trace_arg(ctx);", transform(src)[0])


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        unittest.main(argv=[sys.argv[0]])
    else:
        generate(Path(sys.argv[1]), Path(sys.argv[2]))
