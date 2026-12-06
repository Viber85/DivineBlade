/*
 * DivineBlade: what the Heavenly Sword port adds to ps3recomp's boot harness
 * (runtime/ppu/tests/boot_main.cpp, compiled into the executable unchanged).
 *
 * The harness does the boot: guest VM, ELF load, lifted function table, HLE
 * NIDs, lv2 syscalls, the frame clock and the renderer route (RSX_BACKEND).
 * Game-specific code goes here, one clearly named function per concern, so a
 * change to the pinned runtime never has to be re-applied as a text patch.
 */
#include <algorithm>
#include <atomic>
#include <chrono>
#include <map>
#include <string>
#include <vector>
#include <cmath>
#include <cstdint>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>
#include <thread>

#include <dirent.h>
#include <sys/syscall.h>
#include <unistd.h>
#include "ppu_context.h"
extern "C" PPU_THREAD_LOCAL ppu_context* g_active_ctx;

extern "C" unsigned ppu_boot_frames_presented(void); /* boot_main.cpp: frames shown at a guest flip */
extern "C" unsigned cellGcm_flip_request_count(void); /* cellGcmSys: flips the guest asked for */

/* The shadow call stack a --shadow-stack lift pushes every lifted function's
 * guest address onto (ppu_lift.h: DS_FRAME). ps3recomp leaves the storage to
 * the title. Defined even when DS_NO_SHADOW_STACK compiles the pushes out, so
 * either build of the lift links. */
extern "C" {
__thread unsigned g_ds_sp = 0;
__thread unsigned g_ds_stk[8192];

/* The guest backtrace of the calling thread, innermost call first. */
void ds_dump_shadow(void)
{
    const unsigned depth = g_ds_sp < 8192u ? g_ds_sp : 8192u;
    std::fprintf(stderr, "[divineblade] guest backtrace (%u frames%s):\n", g_ds_sp,
                 g_ds_sp > depth ? ", oldest dropped" : "");
    for (unsigned i = depth; i > 0 && depth - i < 64; --i)
        std::fprintf(stderr, "  #%u 0x%08X\n", depth - i, g_ds_stk[i - 1]);
}
}

/* The title loads no lifted system PRX of its own: every firmware import is
 * answered by the runtime's HLE modules. */
extern "C" void ps3_load_prx_modules(void)
{
}

namespace {

bool env_on(const char* name)
{
    const char* v = std::getenv(name);
    return v && *v && std::strcmp(v, "0") != 0;
}

/* DIVINEBLADE_STATS=1: one line a second with the frames the guest finished
 * (its flip requests) and the frames presented. The launcher's tests read
 * these lines; they are the game's own frame rate, not the window's. */
void stats_thread()
{
    using clock = std::chrono::steady_clock;
    const auto start = clock::now();
    auto last_t = start;
    unsigned last_flips = cellGcm_flip_request_count();
    unsigned last_presented = ppu_boot_frames_presented();
    for (;;) {
        std::this_thread::sleep_for(std::chrono::seconds(1));
        const auto now = clock::now();
        const unsigned flips = cellGcm_flip_request_count();
        const unsigned presented = ppu_boot_frames_presented();
        const double dt = std::chrono::duration<double>(now - last_t).count();
        const double t = std::chrono::duration<double>(now - start).count();
        std::fprintf(stderr, "[divineblade-stats] t=%.1f flips=%u presented=%u fps=%.1f present_fps=%.1f\n", t,
                     flips, presented, dt > 0 ? (flips - last_flips) / dt : 0.0,
                     dt > 0 ? (presented - last_presented) / dt : 0.0);
        last_t = now;
        last_flips = flips;
        last_presented = presented;
    }
}

/* DIVINEBLADE_FULLSCREEN=1: borderless full screen once the renderer's window
 * exists (the route switch's rsx_out_set_borderless). Weak, so a runtime built
 * without the route switch (the null backend alone) still links. */
extern "C" void rsx_out_set_borderless(int on) __attribute__((weak));

void fullscreen_thread()
{
    for (int i = 0; i < 600; ++i) {
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
        if (ppu_boot_frames_presented() > 0 || i == 100) {
            rsx_out_set_borderless(1);
            std::fprintf(stderr, "[divineblade] borderless full screen on\n");
            return;
        }
    }
}

/* DIVINEBLADE_STACKS=<seconds>: every that many seconds (8 times), each thread
 * prints its guest call chain from the shadow stack: where the game's threads
 * are when it stops making progress. The dumper signals one thread at a time;
 * the handler runs on that thread, so it reads that thread's own stack.
 * SIGRTMIN+6: glibc owns the first real-time signals, and the runtime parks
 * threads with SIGRTMIN+4. */
int stacks_signal() { return SIGRTMIN + 6; }

void stacks_handler(int)
{
    const unsigned sp = g_ds_sp;
    if (!sp)
        return;  // a host thread that never entered guest code
    char buf[1024];
    int n = std::snprintf(buf, sizeof buf, "[stacks] tid=%ld depth=%u:", (long)syscall(SYS_gettid), sp);
    const unsigned depth = sp < 8192u ? sp : 8192u;
    for (unsigned i = depth; i > 0 && depth - i < 40 && n < (int)sizeof buf - 12; --i)
        n += std::snprintf(buf + n, sizeof buf - n, " %08X", g_ds_stk[i - 1]);
    if (n < (int)sizeof buf - 1)
        buf[n++] = '\n';
    (void)!write(2, buf, n);
    /* Only the interrupted thread's active guest context, no guest memory
     * dereference and no mutation. Optimized lifts may keep values in host
     * registers; CIA/GPR are a diagnostic snapshot, not an instruction trace. */
    if (depth && (g_ds_stk[depth-1] == 0x00CCDD80u || g_ds_stk[depth-1] == 0x00CCDD2Cu) &&
        g_active_ctx) {
        const ppu_context* c = g_active_ctx;
        int m = std::snprintf(buf, sizeof buf,
            "[hs-ppu-wait] fn=%08X cia=%08X lr=%08X ctr=%08X cr=%08X"
            " r0=%016llX r1=%016llX r3=%016llX r4=%016llX r5=%016llX r6=%016llX"
            " r7=%016llX r8=%016llX r9=%016llX r10=%016llX r11=%016llX r12=%016llX"
            " r28=%016llX r29=%016llX r30=%016llX r31=%016llX\n",
            g_ds_stk[depth-1], (unsigned)c->cia, (unsigned)c->lr, (unsigned)c->ctr,
            (unsigned)ppu_cr_pack(c), (unsigned long long)c->gpr[0],
            (unsigned long long)c->gpr[1], (unsigned long long)c->gpr[3],
            (unsigned long long)c->gpr[4], (unsigned long long)c->gpr[5],
            (unsigned long long)c->gpr[6], (unsigned long long)c->gpr[7],
            (unsigned long long)c->gpr[8], (unsigned long long)c->gpr[9],
            (unsigned long long)c->gpr[10], (unsigned long long)c->gpr[11],
            (unsigned long long)c->gpr[12], (unsigned long long)c->gpr[28],
            (unsigned long long)c->gpr[29], (unsigned long long)c->gpr[30],
            (unsigned long long)c->gpr[31]);
        if (m > 0 && m < (int)sizeof buf) (void)!write(2, buf, m);
    }
}

void stacks_thread(double period)
{
    struct sigaction sa = {};
    sa.sa_handler = stacks_handler;
    sa.sa_flags = SA_RESTART;
    sigaction(stacks_signal(), &sa, nullptr);
    const pid_t pid = getpid();
    for (int round = 1; round <= 8; ++round) {
        std::this_thread::sleep_for(std::chrono::duration<double>(period));
        std::fprintf(stderr, "[stacks] === round %d (innermost guest function first) ===\n", round);
        std::fflush(stderr);
        DIR* dir = opendir("/proc/self/task");
        if (!dir)
            return;
        while (dirent* entry = readdir(dir)) {
            const long tid = std::strtol(entry->d_name, nullptr, 10);
            if (tid <= 0 || tid == (long)syscall(SYS_gettid))
                continue;
            char path[64], name[32] = "?";
            std::snprintf(path, sizeof path, "/proc/self/task/%ld/comm", tid);
            if (FILE* f = std::fopen(path, "r")) {
                if (std::fgets(name, sizeof name, f))
                    name[std::strcspn(name, "\n")] = 0;
                std::fclose(f);
            }
            std::fprintf(stderr, "[stacks] thread %ld %s\n", tid, name);
            std::fflush(stderr);
            syscall(SYS_tgkill, pid, tid, stacks_signal());
            std::this_thread::sleep_for(std::chrono::milliseconds(3));
        }
        closedir(dir);
    }
}

/* DIVINEBLADE_PROFILE=<seconds>: that long after start, for 4 s, every guest thread's whole call chain about
 * every 2 ms, then the most frequent chains of each thread with their share of the samples. The stacks dump shows
 * where a thread waits; this shows what it does between the waits: the main loop's frame, the polls a thread
 * repeats while it waits for something that never comes. Same shadow stack, its own signal (SIGRTMIN+7). The
 * handler only copies the chain; the sampling thread counts. */
constexpr unsigned kProfileFrames = 28;

/* Call edges: while a thread's g_ds_cov is set, the lift's frame guard (port/CMakeLists.txt) calls ds_cov_hit for
 * every lifted call on it, and the edge (caller, callee) is counted in that thread's own table: no locks, one
 * writer. The profiler's signal turns it on and off on each thread. Unlike the samples, which land where a thread
 * spends its time (its waits), the edges show every call it makes, however short: the main loop's whole frame. */
struct EdgeTable {
    static constexpr unsigned kSize = 1u << 15;
    uint64_t key[kSize];
    uint32_t count[kSize];
    unsigned used, dropped;
    long tid;
};
constexpr int kEdgeTables = 24;
EdgeTable* g_edges = nullptr;
std::atomic<int> g_edge_next{0};
std::atomic<int> g_edge_phase{0};  // 0 off, 1 recording, 2 stopped
__thread int t_edge_slot = -1;
} // namespace

extern "C" {
__thread unsigned char g_ds_cov = 0;

void ds_cov_hit(unsigned callee)
{
    const int slot = t_edge_slot;
    if (slot < 0 || g_edge_phase.load(std::memory_order_relaxed) != 1)
        return;
    EdgeTable& t = g_edges[slot];
    const unsigned depth = g_ds_sp < 8192u ? g_ds_sp : 8192u;
    const uint64_t key = (uint64_t)(depth ? g_ds_stk[depth - 1] : 0u) << 32 | callee;
    for (uint32_t h = (uint32_t)((key * 0x9E3779B97F4A7C15ull) >> 49), n = 0; n < 64; h = (h + 1) & (EdgeTable::kSize - 1), ++n) {
        if (t.key[h] == key) {
            ++t.count[h];
            return;
        }
        if (!t.count[h]) {
            t.key[h] = key;
            t.count[h] = 1;
            ++t.used;
            return;
        }
    }
    ++t.dropped;
}
}

namespace {
std::atomic<unsigned> g_prof_depth{0};
std::atomic<int> g_prof_ready{0};
unsigned g_prof_chain[kProfileFrames];

void profile_handler(int)
{
    const int phase = g_edge_phase.load(std::memory_order_relaxed);
    if (phase == 1 && t_edge_slot < 0 && g_ds_sp) {
        const int slot = g_edge_next.fetch_add(1);
        if (slot < kEdgeTables) {
            g_edges[slot].tid = (long)syscall(SYS_gettid);
            t_edge_slot = slot;
            g_ds_cov = 1;
        }
    } else if (phase == 2) {
        g_ds_cov = 0;
    }
    const unsigned sp = g_ds_sp, depth = sp < 8192u ? sp : 8192u;
    unsigned n = 0;
    for (unsigned i = depth; i > 0 && n < kProfileFrames; --i)
        g_prof_chain[n++] = g_ds_stk[i - 1];
    g_prof_depth.store(sp, std::memory_order_relaxed);
    g_prof_ready.store(1 + (int)n, std::memory_order_release);
}

void profile_thread(double start)
{
    struct sigaction sa = {};
    sa.sa_handler = profile_handler;
    sa.sa_flags = SA_RESTART;
    const int sig = SIGRTMIN + 7;
    sigaction(sig, &sa, nullptr);
    std::this_thread::sleep_for(std::chrono::duration<double>(start));
    g_edges = static_cast<EdgeTable*>(std::calloc(kEdgeTables, sizeof(EdgeTable)));
    const unsigned flips_before = cellGcm_flip_request_count();
    if (g_edges)
        g_edge_phase.store(1);
    const pid_t pid = getpid();
    const long self = (long)syscall(SYS_gettid);
    struct Thread { std::string name; unsigned samples = 0; std::map<std::vector<unsigned>, unsigned> chains; };
    std::map<long, Thread> threads;
    std::map<long, int> silent;  // threads that did not answer: host threads that block the signal, or no guest code
    const auto until = std::chrono::steady_clock::now() + std::chrono::seconds(4);
    while (std::chrono::steady_clock::now() < until) {
        DIR* dir = opendir("/proc/self/task");
        if (!dir)
            return;
        while (dirent* entry = readdir(dir)) {
            const long tid = std::strtol(entry->d_name, nullptr, 10);
            if (tid <= 0 || tid == self || silent[tid] >= 3)
                continue;
            g_prof_ready.store(0, std::memory_order_relaxed);
            if (syscall(SYS_tgkill, pid, tid, sig) != 0)
                continue;
            int ready = 0;
            for (int spin = 0; spin < 200 && !(ready = g_prof_ready.load(std::memory_order_acquire)); ++spin)
                std::this_thread::sleep_for(std::chrono::microseconds(10));
            if (ready <= 1) {
                ++silent[tid];  // no guest frames on this thread, or it did not answer in time
                continue;
            }
            silent[tid] = 0;
            Thread& t = threads[tid];
            if (t.name.empty()) {
                char path[64], name[32] = "?";
                std::snprintf(path, sizeof path, "/proc/self/task/%ld/comm", tid);
                if (FILE* f = std::fopen(path, "r")) {
                    if (std::fgets(name, sizeof name, f))
                        name[std::strcspn(name, "\n")] = 0;
                    std::fclose(f);
                }
                t.name = name;
            }
            ++t.samples;
            ++t.chains[std::vector<unsigned>(g_prof_chain, g_prof_chain + (ready - 1))];
        }
        closedir(dir);
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
    g_edge_phase.store(2);
    const unsigned frames = cellGcm_flip_request_count() - flips_before;
    std::fprintf(stderr, "[profile] === guest call chains, 4 s from %.0f s (innermost first) ===\n", start);
    for (auto& [tid, t] : threads) {
        std::fprintf(stderr, "[profile] thread %ld %s: %u samples, %zu distinct chains\n", tid, t.name.c_str(),
                     t.samples, t.chains.size());
        std::vector<std::pair<unsigned, const std::vector<unsigned>*>> top;
        for (auto& [chain, count] : t.chains)
            top.emplace_back(count, &chain);
        std::sort(top.begin(), top.end(), [](auto& a, auto& b) { return a.first > b.first; });
        for (size_t i = 0; i < top.size() && i < 25; ++i) {
            std::string line;
            char word[12];
            for (unsigned addr : *top[i].second) {
                std::snprintf(word, sizeof word, " %08X", addr);
                line += word;
            }
            std::fprintf(stderr, "[profile]   %5.1f%% %5u:%s\n", 100.0 * top[i].first / t.samples, top[i].first,
                         line.c_str());
        }
    }
    const int tables = std::min(g_edge_next.load(), kEdgeTables);
    std::fprintf(stderr, "[edges] === lifted calls in the same 4 s, %u frames (caller -> callee: calls) ===\n", frames);
    for (int i = 0; g_edges && i < tables; ++i) {
        EdgeTable& t = g_edges[i];
        auto named = threads.find(t.tid);
        std::fprintf(stderr, "[edges] thread %ld %s: %u distinct edges%s\n", t.tid,
                     named != threads.end() ? named->second.name.c_str() : "?", t.used,
                     t.dropped ? " (table full, some dropped)" : "");
        std::vector<std::pair<uint32_t, uint64_t>> top;
        for (unsigned h = 0; h < EdgeTable::kSize; ++h)
            if (t.count[h])
                top.emplace_back(t.count[h], t.key[h]);
        std::sort(top.begin(), top.end(),
                  [](auto& a, auto& b) { return a.first > b.first || (a.first == b.first && a.second < b.second); });
        for (size_t k = 0; k < top.size() && k < 400; ++k)
            std::fprintf(stderr, "[edges]   %08X -> %08X: %u\n", (unsigned)(top[k].second >> 32),
                         (unsigned)top[k].second, top[k].first);
    }
    std::fflush(stderr);
}

/* DIVINEBLADE_PROBE=<seconds>: once, that long after start, what the guest's first screen is made of. The
 * 0.1.6 boot logs show the game drawing one textured full-screen quad into an offscreen target and that target to
 * the display buffer, every frame, and the window staying black. This says which of the steps is empty: the
 * source texture, the vertex colours, the offscreen target or the display buffers. The addresses are the ones
 * those logs show; a frame drawn elsewhere reads as zeros here, which says so too. */
extern "C" uint8_t* vm_base;
extern "C" uint32_t vm_rsx_local_base(void);

struct Region { const char* name; bool local; uint32_t offset; uint32_t size; };

void probe_region(const Region& r)
{
    const uint32_t ea = r.local ? vm_rsx_local_base() + r.offset : 0x40500000u + r.offset; /* io: ioAddr + offset */
    const uint8_t* p = vm_base + ea;
    uint64_t nonzero = 0, sum[4] = {0, 0, 0, 0}, h = 1469598103934665603ull;
    for (uint32_t i = 0; i < r.size; ++i) {
        nonzero += p[i] != 0;
        sum[i & 3] += p[i];
        h = (h ^ p[i]) * 0x100000001B3ull;
    }
    const double n = r.size / 4.0;
    std::fprintf(stderr, "[probe] %-22s ea=0x%08X size=%u nonzero=%.1f%% mean bytes %.1f %.1f %.1f %.1f fnv=%016llX\n",
                 r.name, ea, r.size, 100.0 * nonzero / r.size, sum[0] / n, sum[1] / n, sum[2] / n, sum[3] / n,
                 (unsigned long long)h);
}

float be_f32(const uint8_t* p)
{
    uint32_t u = (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
    float f;
    std::memcpy(&f, &u, 4);
    return f;
}

float be_f16(const uint8_t* p)
{
    const unsigned u = (unsigned)p[0] << 8 | p[1], e = (u >> 10) & 31, m = u & 1023;
    const float v = e == 0 ? std::ldexp((float)m, -24) : e == 31 ? INFINITY : std::ldexp((float)(m | 1024), (int)e - 25);
    return (u & 0x8000) ? -v : v;
}

void probe_quad(const char* name, uint32_t io_offset, bool half_colour)
{
    const uint8_t* p = vm_base + 0x40500000u + io_offset;
    for (int v = 0; v < 4; ++v, p += 48) {
        const float c[4] = {half_colour ? be_f16(p + 24) : be_f32(p + 24), half_colour ? be_f16(p + 26) : be_f32(p + 28),
                            half_colour ? be_f16(p + 28) : be_f32(p + 32), half_colour ? be_f16(p + 30) : be_f32(p + 36)};
        std::fprintf(stderr, "[probe] %s v%d pos %.3f %.3f  a1 %.3f %.3f  a2 %.3f %.3f  colour %.3f %.3f %.3f %.3f\n",
                     name, v, be_f32(p), be_f32(p + 4), be_f32(p + 8), be_f32(p + 12), be_f32(p + 16), be_f32(p + 20),
                     c[0], c[1], c[2], c[3]);
    }
}

/* Guest memory as hex, 32 bytes a line: the WWS job manager's shared block (the policy module reads it every
 * pass; a job queued by the game shows there) and any range in DIVINEBLADE_PROBE_DUMP=<hex addr>:<size>,... */
void probe_dump(const char* tag)
{
    std::vector<std::pair<uint32_t, uint32_t>> ranges = {{0x10339300u, 0x100u}};
    if (const char* e = std::getenv("DIVINEBLADE_PROBE_DUMP")) {
        for (const char* p = e; *p;) {
            char* end;
            const uint32_t addr = (uint32_t)std::strtoul(p, &end, 16);
            uint32_t size = 0x40;
            if (*end == ':')
                size = (uint32_t)std::strtoul(end + 1, &end, 0);
            if (addr && size)
                ranges.emplace_back(addr, std::min<uint32_t>(size, 0x1000));
            p = *end ? end + 1 : end;
        }
    }
    for (auto [addr, size] : ranges) {
        for (uint32_t o = 0; o < size; o += 32) {
            char line[160];
            int n = std::snprintf(line, sizeof line, "[probe] %s %08X:", tag, addr + o);
            for (uint32_t i = o; i < o + 32 && i < size; i += 4)
                n += std::snprintf(line + n, sizeof line - n, " %02X%02X%02X%02X", vm_base[addr + i],
                                   vm_base[addr + i + 1], vm_base[addr + i + 2], vm_base[addr + i + 3]);
            std::fprintf(stderr, "%s\n", line);
        }
    }
}

void probe_thread(double seconds)
{
    std::this_thread::sleep_for(std::chrono::duration<double>(seconds));
    probe_dump("dump@t");
    std::fprintf(stderr, "[probe] after %.0f s, local memory at 0x%08X\n", seconds, vm_rsx_local_base());
    static const Region regions[] = {
        {"texture dxt5 0x1DC3700", true, 0x1DC3700, 1280 * 720},
        {"offscreen rt 0xC50000", true, 0xC50000, 1280 * 720 * 4},
        {"display buffer 0", true, 0x10000, 1280 * 720 * 4},
        {"display buffer 1", true, 0x394000, 1280 * 720 * 4},
        {"fragment program", true, 0x740040, 256},
    };
    for (const Region& r : regions)
        probe_region(r);
    for (uint32_t base : {0x01318100u, 0x00E18100u}) {
        char name[32];
        std::snprintf(name, sizeof name, "quad1@%07X", base);
        probe_quad(name, base, true);
        std::snprintf(name, sizeof name, "quad2@%07X", base + 0x100);
        probe_quad(name, base + 0x100, false);
    }
    std::this_thread::sleep_for(std::chrono::seconds(5));
    probe_dump("dump@t+5s");
    /* Follow the known WWS header into the gameplay wait; avoid adding
     * arbitrary new guest addresses to the diagnostic. */
    for (unsigned k = 1; k <= 12; ++k) {
        std::this_thread::sleep_for(std::chrono::seconds(5));
        char tag[32];
        std::snprintf(tag, sizeof tag, "wws@t+%us", 5u + k * 5u);
        probe_dump(tag);
    }
}

/* One banner line, first in every log, so a diagnostic bundle always says
 * which build produced it. */
struct Startup {
    Startup()
    {
        const char* route = std::getenv("RSX_BACKEND");
        std::fprintf(stderr, "[divineblade] version %s, renderer route %s\n", DIVINEBLADE_VERSION,
                     route && *route ? route : "default");
        if (env_on("DIVINEBLADE_STATS"))
            std::thread(stats_thread).detach();
        if (const char* e = std::getenv("DIVINEBLADE_STACKS")) {
            const double period = std::atof(e);
            if (period > 0)
                std::thread(stacks_thread, period).detach();
        }
        if (const char* e = std::getenv("DIVINEBLADE_PROFILE")) {
            const double start = std::atof(e);
            if (start > 0)
                std::thread(profile_thread, start).detach();
        }
        if (const char* e = std::getenv("DIVINEBLADE_PROBE")) {
            const double seconds = std::atof(e);
            if (seconds > 0)
                std::thread(probe_thread, seconds).detach();
        }
        if (env_on("DIVINEBLADE_FULLSCREEN") && rsx_out_set_borderless)
            std::thread(fullscreen_thread).detach();
    }
} startup;

} // namespace
