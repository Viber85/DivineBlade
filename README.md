# DivineBlade

*Heavenly Sword (PS3) as a native Linux program, built by static recompilation on your own machine from your own copy of the game.*

DivineBlade je PC port igre **Heavenly Sword** (BCES00078, verzija 1.10), napravljen statičkom rekompilacijom. PS3 kod igre prevodi se u C++ i kompajlira u običan Linux program. To nije emulator. Repozitorij ne sadrži nijedan dio igre: sve što nastaje iz igre (lift, build) radi se na tvom računalu i tamo ostaje.

> **Stanje: rana faza.** Lanac lift → build → pokretanje radi i testiran je u CI-ju na sintetičkom PS3 programu, s novim Vulkan rendererom. Je li sama igra igriva još nije potvrđeno. Prvi koraci su boot i ispravljanje onoga gdje igra zapne.

## Što treba

- Linux x86-64 s glibc 2.35 ili novijim (Bazzite, SteamOS, Fedora 37+, Ubuntu 22.04+, Arch…)
- Vulkan 1.3 driver (Mesa RADV/ANV ili NVIDIA)
- 16 GB RAM-a (može i 12) i oko 25 GB slobodnog prostora
- Tvoja kopija igre: mapa `PS3_GAME` i **dekriptirani EBOOT.ELF iz update-a 1.10** (RPCS3: *Utilities > Decrypt PS3 Binaries*)

Kompajler, Python ni razvojni paketi nisu potrebni: sve je u AppImageu.

## Instalacija i prvo pokretanje

1. S [Releases](https://github.com/Viber85/DivineBlade/releases) preuzmi `DivineBlade-x86_64.AppImage`, označi ga izvršnim i pokreni.
2. Kartica **Igra**: odaberi mapu igre i dekriptirani `EBOOT.ELF`.
3. **Početna → Pripremi igru**. Lift i build se rade jednom; na MSI Clawu očekuj otprilike 20 do 60 minuta.
4. **Igraj**.

## Launcher

| Kartica | Što radi |
|---|---|
| Početna | Stanje svakog koraka, gumbi *Pripremi igru* i *Igraj*, fps uživo |
| Igra | Odabir i provjera datoteka igre (TITLE_ID, verzija, SHA-256 EBOOT-a) |
| Build | Lift PPU, Lift SPU i Build zasebno ili redom; broj poslova prema RAM-u, razina optimizacije, backtrace |
| Pokreni | Renderer (Vulkan / Legacy / Null), rezolucija, cijeli zaslon, dodatne varijable okruženja |
| Testovi | Provjera sustava, smoke testovi runtimea (null i Vulkan), boot test igre s fazama boota i fps-om, usporedba renderera, izvoz dijagnostike u zip |
| Ažuriranje | Provjera novih izdanja (stabilna ili testna), instalacija uz provjeru SHA-256, vraćanje na prethodnu verziju |

Svaki korak pamti s kojim je ulazima uspio: EBOOT, pinani runtime, opcije liftera i kod porta. Nakon ažuriranja ponavljaju se samo koraci čiji su se ulazi promijenili.

Sve radi i iz naredbenog retka:

```bash
./DivineBlade-x86_64.AppImage setup --game ~/Games/HeavenlySword --eboot ~/Games/EBOOT.ELF
```

```bash
./DivineBlade-x86_64.AppImage all
```

```bash
./DivineBlade-x86_64.AppImage test system smoke-vulkan boot --seconds 180
```

```bash
./DivineBlade-x86_64.AppImage update
```

Podaci su u `~/.local/share/DivineBlade`: `work/` (lift i build, iz tvoje igre, nikad ih ne dijeli), `runs/` (logovi pokretanja) i `diagnostics/` (zipovi za prijavu problema; sadrže samo logove).

## Kako je napravljeno

- **Runtime:** [ps3recomp](https://github.com/JonathanDC64/ps3recomp) (fork JonathanDC64, MIT), pinan na točan commit u [`ps3recomp.pin`](ps3recomp.pin). Ne mijenjamo ga patchevima. Kod specifičan za igru je u [`port/`](port/).
- **Renderer:** novi portabilni renderer ps3recompa, s Vulkan backendom kao zadanim. Stari renderer na vkd3d ostaje samo kao rezerva.
- **Model izgradnje** preuzet je iz [Soulbrandta](https://github.com/JonathanDC64/Soulbrandt) (Demon's Souls na istom runtimeu): CI gradi runtime pinanim LLVM-om na najstarijem podržanom glibc-u, a na tvom računalu isti kompajler prevodi samo kod igre.

Detalji: [docs/architecture.md](docs/architecture.md).

## Razvoj

```bash
git clone https://github.com/Viber85/DivineBlade && cd DivineBlade
```

```bash
PYTHONPATH=launcher python3 -m unittest discover -s tests
```

Za lokalni build bez AppImagea: `DIVINEBLADE_PS3RECOMP` neka pokazuje na ps3recomp checkout, a `DIVINEBLADE_RUNTIME` na izgrađeni runtime (ili ostavi prazno da se runtime gradi iz izvora). Zatim pokreni `PYTHONPATH=launcher python3 -m divineblade`.

## Pravno

DivineBlade nije povezan sa Sonyjem ni Ninja Theoryjem. Za igranje trebaš vlastitu, legalno nabavljenu kopiju igre. Ne dijeli lift ni build: sadrže kod preveden iz igre. Licence: [LICENSE](LICENSE) (MIT) i [NOTICE.md](NOTICE.md) za sve što AppImage nosi.

## Novo izdanje

1. Povećaj broj u `VERSION` i dodaj bilješke u `docs/releases/v<VERSION>.md`.
2. Na GitHubu: **Actions → Build → Run workflow**, grana `main`, označi **release** i pokreni.
   CI izgradi i testira AppImage, napravi tag `v<VERSION>` i objavi izdanje. Launcher ga vidi kao novu verziju.

(Gurnuti tag `v*` radi isto.)
