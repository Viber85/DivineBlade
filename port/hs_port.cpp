/*
 * DivineBlade: what the Heavenly Sword port adds to ps3recomp's boot harness
 * (runtime/ppu/tests/boot_main.cpp, compiled into the executable unchanged).
 *
 * The harness does the boot: guest VM, ELF load, lifted function table, HLE
 * NIDs, lv2 syscalls, the frame clock and the renderer route (RSX_BACKEND).
 * Game-specific code goes here, one clearly named function per concern, so a
 * change to the pinned runtime never has to be re-applied as a text patch.
 */
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>

#include <dirent.h>
#include <sys/syscall.h>
#include <unistd.h>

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
        if (env_on("DIVINEBLADE_FULLSCREEN") && rsx_out_set_borderless)
            std::thread(fullscreen_thread).detach();
    }
} startup;

} // namespace
