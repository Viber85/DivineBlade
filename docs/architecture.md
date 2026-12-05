# Arhitektura

## Tri dijela

```
ps3recomp (pinan, ne mijenja se)      port/ (naš C++ kod)              launcher/ (Python)
  tools/  lifteri  ──────────────┐      CMakeLists.txt                   pipeline: lift → build
  runtime/, libs/  HLE, LV2, RSX │      hs_port.cpp (kod za igru)        run: pokretanje + log
                                 │                                       checks: testovi
                                 ▼                                       updater: AppImage
                 work/recomp, work/spu (iz tvog EBOOT-a)
                                 │
                                 ▼
                 work/build/divineblade  ← lift + port + prebuilt runtime
```

- **ps3recomp** daje liftere (PPU i SPU), runtime (LV2 syscalli, HLE firmware modula, SPURS, cellGcm), renderer i boot harness (`runtime/ppu/tests/boot_main.cpp`). Pinan je na jedan commit. Promjena pina je zaseban commit, a CI provjerava da AppImage nosi točno taj commit.
- **port/** je sve što je specifično za Heavenly Sword. Pravilo: kod igre ide ovdje kao normalan C++ (override funkcija preko `--override-funcs`, hookovi instrukcija preko `--insn-hooks`, vlastiti HLE), nikad kao tekstualni patch tuđeg koda. Ako popravak vrijedi za sve igre, ide kao pull request u ps3recomp, a pin se pomakne.
- **launcher/** orkestrira korake i testove. Nema vlastitog znanja o PS3; sve što zna o igri je u `game.py` (hash, ulazna točka, opcije liftera).

## Renderer

`RSX_BACKEND` bira put u ps3recompovom `rsx_out` prekidaču:

| Vrijednost | Što je |
|---|---|
| `vulkan` | novi portabilni renderer (rsxcore) na Vulkanu: frames in flight, asinkroni rad. **Zadano.** |
| `legacy` | stari renderer preko vkd3d (D3D12 na Vulkanu). Rezerva; njegovi autori ga više ne razvijaju. |
| `null` | bez prozora i GPU-a; svaka naredba se provjerava. Za testove. |

Ako se Vulkan ne pokrene, prekidač sam prelazi na legacy i to ispiše u log.

## Gdje se što gradi

| | Gdje | Čime |
|---|---|---|
| runtime (`libps3recomp_runtime.a` + SDL3, glslang, SPIRV-Tools), vkd3d | CI, ubuntu-22.04 | LLVM 22.1.8, libc++ statički |
| smoke port (test) | CI | isto |
| lift (PPU, SPU) | tvoje računalo | Python iz AppImagea, ps3recompovi lifteri |
| igra (lift + port + link) | tvoje računalo | isti LLVM iz AppImagea, sysroot glibc 2.35 iz AppImagea |

Isti kompajler s obje strane znači isti ABI. Sysroot znači da računalu ne trebaju `glibc-devel` ni `libstdc++`. Igra se linka protiv glibc 2.35, pa radi na svakoj novijoj distribuciji.

## Testovi

- **CI:** unit testovi launchera; runtime; port na ps3recompovom sintetičkom smoke programu (loader, NID most, LV2, guest nit, frame clock, 3 framea kroz FIFO), pokrenut na null i na Vulkan rendereru (lavapipe); AppImage; zatim u čistim kontejnerima (Fedora 41, Arch, Ubuntu 24.04, bez kompajlera) AppImage sam gradi port i pokreće ga.
- **Na uređaju (kartica Testovi):** provjera sustava; isti smoke program s null i Vulkan rendererom na tvom GPU-u; boot test igre s fazama boota (runner, EBOOT, renderer, glavna nit, cellGame BootCheck, prvi frame, 10 s stabilnog crtanja) i fps-om iz broja flipova igre; usporedba renderera.

## Fps

`DIVINEBLADE_STATS=1` (launcher ga postavlja) ispisuje svake sekunde `[divineblade-stats] ... fps=` iz broja flipova koje je igra zatražila. To je stvarni fps igre, a ne osvježavanje prozora.
