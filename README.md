<p align="center">
  <img src="assets/logo.svg" alt="pokebot-3ds logo" width="160"/>
</p>

<h1 align="center">pokebot-3ds</h1>

<p align="center">
  <em>Shiny-hunting automation for Gen 6/7 Pokémon games on the
  <a href="https://github.com/azahar-emu/azahar">Azahar</a> 3DS emulator.</em>
</p>

<p align="center">
  <a href="https://github.com/romanrdecaro-arch/pokebot-3ds/releases/latest/download/pokebot-3ds.zip"><img alt="Download latest" src="https://img.shields.io/badge/download-latest-DC3C3C?style=for-the-badge"></a>
  <a href="docs/TUTORIAL.md"><img alt="Tutorial" src="https://img.shields.io/badge/tutorial-step%20by%20step-1E1E28?style=for-the-badge"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-465070?style=for-the-badge"></a>
</p>

> **New here?** Follow the [step-by-step tutorial](docs/TUTORIAL.md),
> from installing to a running shiny hunt.
>
> **Bot just stands there?** Look up what your log says under
> [The bot does nothing](docs/TUTORIAL.md#the-bot-does-nothing).

pokebot-3ds reads game memory directly over Azahar's UDP RPC, decrypts
and parses PK6/PK7 records (shininess, IVs, nature, ability, moves),
and drives the game with simulated input. Shiny hits are saved as
PKHeX-compatible `.pk6` files automatically.

> **Disclaimer.** Fan project, not affiliated with or endorsed by
> Nintendo, Game Freak, or The Pokémon Company. Use only with games
> and emulator copies you legally own. No ROMs, saves, or game assets
> are distributed here.

## Requirements

pokebot-3ds is a thin client: it reads a few hundred bytes over
loopback UDP and posts keystrokes. **Azahar sets the hardware bar, not
the bot.** Measured footprint of the bot itself:

| | |
|---|---|
| Bot process | **21 MB** RSS |
| GUI launcher | **+30 MB** (Tk + Pillow) |
| Per encounter | ~6 reads, 302 bytes |
| Network | loopback UDP only — no internet needed |
| Disk | ~8 MB, plus Azahar and your own ROM |

### Software

- **OS** — Windows 10/11 (64-bit) is the fully supported target. Keys go
  through `PostMessage`, so Azahar does **not** need to be the focused
  window. X/Y hunts also click Azahar's touch screen (RUN, BAG, the ball)
  with your real mouse pointer: it jumps there and back in every battle,
  and no other window may cover that screen.
  macOS and Linux fall back to global key injection, which means Azahar
  must stay focused, and those touches don't work there.
- **Python 3.10 or newer.** CI tests 3.10 and 3.12.
- **Tk** for the GUI launcher — bundled with the python.org installers;
  on Debian/Ubuntu `sudo apt install python3-tk`.
- **Azahar**, with:
  - *Emulation → Configure… → General → **Debug** → Enable RPC server* —
    **on** (off by default; if the box is greyed out, close the running
    game first)
  - *Enable GDB Stub*, on the same tab — **off**
  - *Emulation → Configure… → Controls → **Input*** — a profile that uses
    the **keyboard**. The bot presses keyboard keys, which a controller
    profile ignores ([how to make one](docs/TUTORIAL.md#2-set-up-azahar))
  - started normally, not as administrator
- **Dependencies install themselves** on first launch: `pynput` (input)
  and `PyYAML` (config). `Pillow` is optional — without it the launcher
  falls back to a drawn logo.

### Hardware

Reference machine that runs a hunt comfortably at 705% emulation speed,
with Azahar sitting at ~2.0 GB resident:

> Ryzen 7 5800X (8C/16T) · 32 GB RAM · RTX 4070 Ti

That is comfortably above what is needed. As a practical floor, aim for
a 64-bit quad-core, 8 GB of RAM, and a GPU with OpenGL 4.3 or Vulkan
support. Single-thread speed matters more than core count — 3DS
emulation does not spread across many cores, so a fast 4-core beats a
slow 16-core. Reset-hunt throughput is bound by how quickly Azahar can
replay the game's boot and intro, so CPU clock is the one spec that
directly buys you more attempts per hour.

### One emulator per machine

Azahar's RPC server is hardcoded to UDP port **45987** with no setting
to change it, and the port cannot be shared. A second Azahar on the
same PC starts with **no RPC at all** — and a second bot pointed at it
will silently connect to the *first* instance instead, driving one
window while reading another's memory. To hunt in parallel, use a
second machine.

## Quick start

The [tutorial](docs/TUTORIAL.md) covers each step in detail.

1. **Install [Azahar](https://github.com/azahar-emu/azahar).** With no
   game running, tick *Emulation → Configure… → General → **Debug** →
   Enable RPC server* (it is **off by default**) and pick a keyboard
   profile under *Controls → Input*. Then load your Gen 6/7 game.

2. **Get pokebot-3ds.** Either grab the
   [latest build](https://github.com/romanrdecaro-arch/pokebot-3ds/releases/latest/download/pokebot-3ds.zip)
   (rebuilt on every push to `main`) or clone:
   ```
   git clone https://github.com/romanrdecaro-arch/pokebot-3ds.git
   ```

3. **Launch the GUI:**
   - **Windows:** double-click `pokebot-3ds.bat`
   - **macOS / Linux:** `python3 launcher.py`

   Python 3.10+ recommended; the launcher auto-installs missing deps.

4. **X/Y: enter your trainer name** in [config.yaml](config.yaml), after
   `trainer_name:`. The bot finds your party by it.

5. **Stand in tall grass, pick a Method and press Start.** *Method* starts
   on *Manual control*, which presses nothing. The memory addresses ship
   with the bot, so there is nothing to find.

## Updating

You should only ever download pokebot-3ds once. The launcher checks
for a newer build when it opens and, if there is one, shows a bar with
an **Update now** button.

```
python run.py --check-update     # is there a newer build?
python run.py --update           # install it
```

It works for both kinds of install: a `git clone` fast-forwards with
`git pull --ff-only`, and a zip install downloads the current zip,
verifies its published SHA-256, and copies it over.

**What an update will not touch:**

| Kept | Why |
|---|---|
| `config.yaml` | your trainer name, offsets, timings and target rules |
| `targets/` | every `.pk6` you have caught |
| `logs/` | encounter history |
| `.pokebot_stats*.json` | phase and lifetime counters |

Everything it *does* replace is copied to `.update-backup/<timestamp>/`
first, and the three most recent backups are kept. Nothing installs on
its own — the check is automatic, the install is a button press. To
stop it checking at all, set `updates.check_on_start: false` in
`config.yaml`.

A git checkout with uncommitted changes is left alone rather than
overwritten; commit or discard them and update again.

## Features

- **Bot modes** for wild encounters, hordes, fishing, Rock Smash,
  starters, gifts, static Pokémon, eggs and more (see [Modes](#modes))
- **Target system** — filter by shininess, IVs, nature, gender,
  species, or ability; combine rules with AND/OR
- **PKHeX-compatible export** — every shiny / target hit is saved as
  a `.pk6` file in `targets/`, ready to drop straight into PKHeX.
  A caught wild is re-exported *after* capture: a Pokémon in the foe
  slot has no OT, ball, version or met data until the game writes them
  at capture, so a pre-capture dump is one PKHeX rejects. Catches made
  with a full party go to a PC box, and those are found there too
- **GUI launcher** ([launcher.py](launcher.py)) — auto-installs deps,
  live-detects Azahar + your loaded game, animated party + Recently
  Seen tab, persistent stats: current phase with the chance of a shiny
  by now, average and last phase length, shinies, totals, best SV / IV
- **Stream overlays** — while the launcher runs, OBS can show
  `http://127.0.0.1:8765/bar` (a counter strip) or
  `http://127.0.0.1:8765/panel` (phase, odds, last encounter, recent
  shinies) as a Browser Source with a transparent background. Served to
  this machine only; change the port with `stream.port` in config.yaml
- **Discord** — paste a channel webhook (Channel settings →
  Integrations → Webhooks) into the launcher's *Stream & Discord* card
  and every shiny is posted there with its sprite, phase, nature and
  IVs. The URL is kept in `discord.local.yaml`, which git ignores
- **Shiny-lock awareness** — the launcher's method dropdown flags
  shiny-locked starters / legendaries before you waste hours on them
  (full list: [docs/SHINY_LOCKED.md](docs/SHINY_LOCKED.md))
- **No offset hunting (X/Y)** — addresses are content-located in the
  live opponent / party regions automatically, relocation-proof
- **LiveHeX bridge** — Gen 6 box / trainer-card editing via PKHeX

## Status

Detection is built on PKMN-NTR's published RAM map, but uses
content-based scanning (checksum-valid PK6 in the `WildOffset1` /
`PartyOffset` regions) rather than fixed pointer chains — so it's
robust to Azahar's address relocation. **Pokémon Y has been verified
end-to-end on Azahar**, and the random-encounter hunt has run for
thousands of battles on Sun and Ultra Sun. All of that was on games with
no update installed.

Legend: ✅ verified live · 🟡 wired, not yet user-tested · ⬜ planned

| Capability | X / Y | OR / AS | S / M | US / UM |
|---|:---:|:---:|:---:|:---:|
| Live wild detection (species · PID · IVs · nature · ability) | ✅ | ✅¹ | ✅ | ✅ |
| Shiny detection (PSV vs player TSV) | ✅ | 🟡 | ✅ | ✅ |
| Random-encounter shiny hunt (walk → flee → catch or stop on shiny) | ✅ | —¹ | ✅ | ✅ |
| Sweet Scent hordes (5× multi-mon eval per battle) | ✅ | —¹ | — | — |
| Rock Smash hunt (A at the rock → soft-reset per attempt) | 🟡 | —¹ | — | — |
| Manual / observe (read-only, no inputs) | ✅ | 🟡 | 🟡 | 🟡 |
| Live party read (Recently Seen + Party strip) | ✅ | ✅ | 🟡 | ✅ |
| Soft-reset (starters · gifts · legendaries) | ✅ | 🟡¹ | — | ✅² |
| `.pk6` / `.pk7` export of hit targets | ✅ | ✅ | ✅ | ✅ |
| Persistent Phase / Total / best SV / best IVs | ✅ | ✅ | ✅ | ✅ |
| PKHeX LiveHeX bridge (box / trainer editing) | ✅ | 🟡 | ⬜³ | ⬜³ |

¹ OR/AS shares X/Y's `WildOffset1 = 0x08800000`, confirmed on a
live Omega Ruby run (a wild Reshiram found at `0x08803F50`). By
request OR/AS offers one mode, the static-encounter soft reset: spam
A → shiny stops all input, anything else resets. ² Starters, Poipole and
the Ultra Beast grass hunt have run live; the other Ultra Sun / Ultra
Moon resets haven't been confirmed yet. ³ The NTR↔Azahar LiveHeX bridge
is implemented for Gen 6; Gen 7 untested.

**Good to run today:** random encounters in X/Y, Sun/Moon and Ultra
Sun/Ultra Moon; Sweet Scent hordes in X/Y, with
[`on_target: stop`](#auto-catching); and the starters in X/Y and Ultra
Sun/Ultra Moon.

## Modes

| Mode         | What it does                                                       |
|--------------|--------------------------------------------------------------------|
| `observe`    | Passive read-only; reports party + foe changes as you play         |
| `encounter`  | Walks in grass, evaluates each foe vs. target, flees on miss       |
| `sweet_scent`| Sweet Scent → guaranteed 5-mon horde; all 5 evaluated per battle   |
| `fishing`    | Casts a registered rod, hooks on detection, evaluates, recasts     |
| `rock_smash` | A at a breakable rock; soft-resets between attempts                |
| `soft_reset` | Starters / specific static targets — sequence, evaluate, reset     |
| `gifts`      | ANY gift Pokémon — reset, mash A, evaluate whatever joins the party|
| `noibat`     | Shaking-spot soft reset; stops ONLY on a shiny Noibat             |
| `livehex`    | Bridges Azahar to PKHeX for live box / trainer editing             |
| `gen7_encounter` | Sun/Moon/USUM: wiggles in place in grass, Left/Right or Up/Down (`movement: vertical`); catches a shiny (Y, A, A, B×15) or stops (`on_target: stop`), runs from the rest |
| `gen7_wormhole` | USUM: from the Altar's warp hole, rides the Ultra Warp Ride (a Circle Pad corner, then the first hole that pulls), finds the world's one Pokemon, catches a shiny of the 20 boosted species, runs from the rest and rides again. Not yet tried live |
| `wimpod` | USUM: saved in a Wimpod's path while it runs at you; never moves the player (A only through the title and Continue), soft-resets if not shiny, stops on any shiny |
| `static_step` | `static_encounter` for a battle that starts on a step (USUM Ultra Space Wilds legendaries / Ultra Beasts): saved one step short, pushes `static_step` once the field is back |
| `gen7_breed` | USUM: facing the Nursery lady, predicts each egg from the egg seed (Masuda and/or Shiny Charm), declines until the shiny one, accepts it and stops for you to save. Not yet tried live |

The launcher's **Method** list shows what your game supports, including a
few Ultra Sun / Ultra Moon hunts that aren't in this table.

## Auto-catching

When a hunt for wild Pokémon finds a shiny, it tries to catch it and then
carries on hunting. To catch it yourself instead, set
`random_encounters.on_target: stop`: the bot stops and leaves the battle
open. The Pokémon's `.pk6` / `.pk7` is saved to `targets/` before any ball
is thrown.

**X/Y.** The bot touches **BAG → POKÉ BALLS → the first ball in the
pocket**, presses `A` to throw it and `B` to clear the text. As shipped it
throws **one** ball, assumes that worked and goes back to walking
(`catch_confirm: false`). That is fine with a Master Ball in the first
slot. Any other ball can fail, and after 60 seconds without a new
encounter (`stuck_timeout`) the bot **runs from the shiny**. Without a
Master Ball, use `on_target: stop`, or set all of these:

- `catch_confirm: true` — look for the catch in your party after each
  throw, and try up to `catch_attempts` (5) balls;
- `on_catch_fail: stop` — leave the battle open if none worked. The
  default, `resume`, runs from it;
- and keep a party slot free: a catch that goes to a PC box can't be
  confirmed.

**Hordes.** The game only lets you throw a ball once four of the five are
beaten, so the automatic catch can't work there. Use `on_target: stop`
for Sweet Scent.

**Sun/Moon and Ultra Sun/Ultra Moon.** The bot throws the ball on the `Y`
button, up to 25 times, and stops with the battle open if none works.

**Running away.** In X/Y the bot reads from memory when the battle menu is
up, clicks RUN and waits for the battle to end, at any emulation speed. If
`stuck_timeout` passes with no new encounter it tries to run again, and
counts the stall in the log.

Touch points are fractions of the 3DS touch screen (`bag_local`,
`balls_local`, `ball_local`), so they stay correct at any window size.

## Targets

Build a target from any combination of these rules in `config.yaml`:

- `shiny: true / false`
- `nature: [Adamant, Jolly, ...]`
- `gender: [M, F, G]`
- `species: [25, 133, ...]` *(national-dex IDs)*
- `iv_min: {Atk: 31, Spe: 31}`
- `iv_exact: {HP: 31}`
- `iv_sum_min: 150`
- `perfect_iv_count_min: 5`
- `ability_num: [1, 2, 4]` *(4 = hidden)*

Combine with `mode: all` (AND) or `mode: any` (OR).

## CLI usage

If you'd rather skip the GUI:

```
pip install -r requirements.txt
# config.yaml ships X/Y offsets; just set mode + target
python run.py
```

Encounters print to stdout as they happen.

## Architecture

<details>
<summary>Data flow (click to expand)</summary>

```mermaid
flowchart LR
    AZ["🎮 Azahar<br/>(3DS game in RAM)"]

    subgraph BOT["pokebot.bot"]
        RPC["citra_rpc<br/>UDP :45987"]
        PAR["parser<br/>PK6/PK7 decrypt + shiny"]
        MOD["modes/<br/>observe · encounter · sweet_scent · fishing · rock_smash · soft_reset · gifts · noibat · livehex"]
        INP["input_driver<br/>keystrokes + touch"]
        DASH["dashboard_server<br/>terminal event sink"]
        EXP["pk6_export<br/>targets/*.pk6"]
    end

    LAUNCH["launcher.py<br/>Recently Seen · Party · stats"]

    AZ -- "read memory" --> RPC
    RPC --> PAR
    PAR --> MOD
    MOD -- "find wild / party<br/>(scan WildOffset1)" --> RPC
    MOD -- "walk / flee" --> INP
    INP -- "PostMessage / touch" --> AZ
    MOD --> DASH
    MOD -- "on hit" --> EXP
    DASH -- "EVENT JSON + log lines" --> LAUNCH
```

</details>

## Credits & references

Detection is built directly on prior reverse-engineering work — credit
to those authors:

- **[PKMN-NTR](https://github.com/drgoku282/PKMN-NTR)** by drgoku282
  (and the earlier
  **[fa-dx/PKMN-NTR](https://github.com/fa-dx/PKMN-NTR)**) —
  `Helpers/LookupTable.cs` (`WildOffset1`, `PartyOffset`,
  `TrainerCardOffset`, `BoxOffset` per game) and the
  `ReadOpponent` / `HandleOpponentData` strategy ARE the basis for
  this project's Gen 6/7 RAM detection.
- **[PKHeX-Plugins](https://github.com/architdate/PKHeX-Plugins)** by
  architdate & the Project Pokémon team — LiveHeX `RamOffsets`, the
  NTR protocol, and the X/Y save-block addresses.
- **[PKHeX](https://github.com/kwsch/PKHeX)** by Kurt (kwsch) — the
  PK6 format, the `G6PKM` shiny/validity rules (`Sanity == 0 &&
  checksum`, PSV/TSV), and the `Ability` enum.
- **[Project Pokémon](https://projectpokemon.org/)** — Gen 6/7 PKM
  structure docs and the X/Y RAM threads.

Project lineage & tooling:

- **[pokebot-nds](https://github.com/wyanido/pokebot-nds)** by
  wyanido — the architectural template this project follows.
- **[pokebot-gen3](https://github.com/40Cakes/pokebot-gen3)** by
  40Cakes — the inspiration for this project.
- **[Azahar](https://github.com/azahar-emu/azahar)** — the emulator
  and bundled `dist/scripting/citra.py` that the RPC client is
  modeled on.
- **[PokeAPI/sprites](https://github.com/PokeAPI/sprites)** and
  **[Pokémon Showdown](https://play.pokemonshowdown.com/)** — species
  sprites shown in the launcher.

## License

MIT — see [LICENSE](LICENSE).
