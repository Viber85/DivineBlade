"""Generate the Heavenly Sword memory overlay from the exact pinned SDK.
No upstream checkout is edited. All source anchors must match exactly.
The generated C/C++ sources are ordinary port objects; the static runtime
archive is left unchanged. Only the known HS profile changes syscall behavior.
"""
from pathlib import Path
import sys

MEM_EDITS = [
  [
    "#include <string.h>",
    "#include <string.h>\n#include <stdlib.h>\n\n/* Heavenly Sword 01.10's observed PS3 memory profile. Only enabled by the\n * launcher for the known EBOOT, or explicitly via DIVINEBLADE_HS_MEMORY=1. */\nstatic int s_hs_memory;\nint divineblade_hs_memory_enabled(void) { return s_hs_memory; }\n#define HS_MEM_TOTAL 0x0D100000u\n#define HS_MEM_INITIAL_USED 0x013E0000u"
  ],
  [
    "        uint32_t total = SYS_MEM_USER_TOTAL;\n        uint32_t avail = total - s_total_allocated;",
    "        bump_lock();\n        uint32_t total = s_hs_memory ? HS_MEM_TOTAL : SYS_MEM_USER_TOTAL;\n        uint64_t used = s_total_allocated;\n        if (s_hs_memory) {\n            for (int i = 0; i < SYS_MEMORY_CONTAINER_MAX; ++i) {\n                if (g_sys_mem_containers[i].active) {\n                    uint32_t n = g_sys_mem_containers[i].total_size;\n                    total = n > total ? 0 : total - n;\n                    used += n;\n                }\n            }\n        }\n        uint32_t pool = s_hs_memory ? HS_MEM_TOTAL : SYS_MEM_USER_TOTAL;\n        uint32_t avail = used >= pool ? 0 : (uint32_t)(pool - used);\n        static unsigned queries;\n        if (s_hs_memory && queries++ < 32)\n            fprintf(stderr, \"[hs-memory] query total=0x%08X available=0x%08X allocated=0x%08X\\n\",\n                    total, avail, s_total_allocated);\n        bump_unlock();"
  ],
  [
    "    int slot = -1;\n    for (int i = 0; i < SYS_MEMORY_CONTAINER_MAX; i++) {",
    "    bump_lock();\n    int slot = -1;\n    for (int i = 0; i < SYS_MEMORY_CONTAINER_MAX; i++) {"
  ],
  [
    "    if (slot < 0)\n        return (int64_t)(int32_t)CELL_EAGAIN;\n\n    sys_mem_container_info* c",
    "    if (slot < 0) {\n        bump_unlock();\n        return (int64_t)(int32_t)CELL_EAGAIN;\n    }\n\n    sys_mem_container_info* c"
  ],
  [
    "    uint32_t container_id = (uint32_t)(slot + 1);\n    if (id_out_addr != 0)",
    "    uint32_t container_id = (uint32_t)(slot + 1);\n    bump_unlock();\n    if (s_hs_memory)\n        fprintf(stderr, \"[hs-memory] container create id=%u size=0x%X\\n\", container_id, size);\n    if (id_out_addr != 0)"
  ],
  [
    "    sys_mem_container_info* c = &g_sys_mem_containers[container_id - 1];\n    if (!c->active)\n        return (int64_t)(int32_t)CELL_ESRCH;\n\n    c->active = 0;\n    return CELL_OK;",
    "    bump_lock();\n    sys_mem_container_info* c = &g_sys_mem_containers[container_id - 1];\n    if (!c->active) {\n        bump_unlock();\n        return (int64_t)(int32_t)CELL_ESRCH;\n    }\n    c->active = 0;\n    bump_unlock();\n    if (s_hs_memory)\n        fprintf(stderr, \"[hs-memory] container destroy id=%u\\n\", container_id);\n    return CELL_OK;"
  ],
  [
    "    s_total_allocated  = 0;",
    "    const char* profile = getenv(\"DIVINEBLADE_HS_MEMORY\");\n    s_hs_memory = profile && strcmp(profile, \"1\") == 0;\n    s_total_allocated = s_hs_memory ? HS_MEM_INITIAL_USED : 0;\n    if (s_hs_memory)\n        fprintf(stderr, \"[hs-memory] profile active total=0x%08X initial_used=0x%08X\\n\",\n                HS_MEM_TOTAL, HS_MEM_INITIAL_USED);"
  ],
  [
    "    lv2_syscall_register(tbl, 341, sys_mmapper_allocate_memory);\n    lv2_syscall_register(tbl, 342, sys_mmapper_allocate_memory_from_container);",
    "    lv2_syscall_register(tbl, 341, s_hs_memory ? sys_memory_container_create : sys_mmapper_allocate_memory);\n    lv2_syscall_register(tbl, 342, s_hs_memory ? sys_memory_container_destroy : sys_mmapper_allocate_memory_from_container);"
  ]
]

LOADER_EDITS = [
  [
    "extern \"C\" int lv2_try_syscall(ppu_context* ctx);",
    "extern \"C\" int lv2_try_syscall(ppu_context* ctx);\nextern \"C\" int64_t sys_memory_get_user_memory_size(ppu_context* ctx);\nextern \"C\" int divineblade_hs_memory_enabled(void);"
  ],
  [
    "        uint32_t info = (uint32_t)ctx->gpr[3];\n        /* 256 MB total, 192 MB available;",
    "        if (divineblade_hs_memory_enabled()) {\n            ctx->gpr[3] = (uint64_t)sys_memory_get_user_memory_size(ctx);\n            return;\n        }\n        uint32_t info = (uint32_t)ctx->gpr[3];\n        /* 256 MB total, 192 MB available;"
  ]
]

def patched(source, edits):
    for old, new in edits:
        if source.count(old) != 1:
            raise ValueError(f"HS memory overlay anchor mismatch: {old[:100]!r}")
        source = source.replace(old, new, 1)
    return source

def write_if_changed(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_text() != content:
        path.write_text(content)

def generate(sdk, out):
    memory = patched((sdk / "runtime/syscalls/sys_memory.c").read_text(), MEM_EDITS)
    loader = patched((sdk / "runtime/ppu/ppu_loader.cpp").read_text(), LOADER_EDITS)
    write_if_changed(out / "sys_memory.c", memory)
    write_if_changed(out / "ppu_loader.cpp", loader)

if __name__ == "__main__":
    generate(Path(sys.argv[1]), Path(sys.argv[2]))
