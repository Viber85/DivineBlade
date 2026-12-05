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
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>

extern "C" unsigned ppu_boot_frames_presented(void); /* boot_main.cpp: frames shown at a guest flip */
extern "C" unsigned cellGcm_flip_request_count(void); /* cellGcmSys: flips the guest asked for */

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
        if (env_on("DIVINEBLADE_FULLSCREEN") && rsx_out_set_borderless)
            std::thread(fullscreen_thread).detach();
    }
} startup;

} // namespace
