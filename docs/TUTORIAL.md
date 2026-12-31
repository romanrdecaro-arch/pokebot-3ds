# Tutorial: your first shiny hunt

This page gets a **random-encounter hunt** running in X, Y, Sun, Moon,
Ultra Sun or Ultra Moon. The bot walks in tall grass, runs from every
Pokémon that isn't shiny, and catches the shiny or stops so you can.

**Already set up, but the bot just stands there?** Go to
[The bot does nothing](#the-bot-does-nothing).

Omega Ruby and Alpha Sapphire have no random-encounter hunt; see
[their section](#omega-ruby--alpha-sapphire).

Other hunts: [X/Y starters](#x--y-starters-soft-reset) ·
[Snorlax and Lapras](#snorlax-and-lapras-in-x--y) ·
[gift Pokémon](#gifts-mode-any-gift-pokémon-soft-reset) ·
[Sweet Scent hordes](#sweet-scent-mode-horde-shiny-hunting) ·
[fishing](#fishing-mode) · [Rock Smash](#rock-smash-mode) ·
[Noibat](#noibat-mode-shaking-spot-soft-reset) ·
[more for Sun/Moon and the Ultra games](#sun--moon--ultra-sun--ultra-moon)

> Shiny odds are 1 in 4096, or 3 in 4096 with the Shiny Charm. Expect a
> hunt to take hours.

## 1. Install

1. Install [Python](https://www.python.org/downloads/) 3.10 or newer.
2. Install [Azahar](https://github.com/azahar-emu/azahar/releases) and
   check that your game runs in it.
3. Download
   [pokebot-3ds.zip](https://github.com/romanrdecaro-arch/pokebot-3ds/releases/latest/download/pokebot-3ds.zip)
   and extract it to a folder it can stay in, such as `C:\pokebot-3ds`.
4. Open that folder and double-click `pokebot-3ds.bat`. The first start
   installs two small Python packages, so it needs the internet.

On macOS or Linux, run `python3 launcher.py` instead. Azahar has to stay
the focused window there, and X/Y hunts can't run from battles: their RUN
click only works on Windows.

## 2. Set up Azahar

Do this with no game running (*Emulation → Stop*).

| Where | What to set |
|---|---|
| *Emulation → Configure… → General → **Debug** tab* | Tick **Enable RPC server**. It's off on a fresh install, and greyed out while a game is running. |
| Same tab | Leave **Enable GDB Stub** unticked. |
| The **General** tab next to it | Leave **Pause emulation when in background** unticked. |
| *Emulation → Configure… → Controls → **Input** tab* | Choose a **Profile** that uses the keyboard (see below). |
| *View → Screen Layout* (X/Y only) | **Default**, **Large Screen** or **Side by Side**. In the other layouts the bot clicks the wrong spot. |
| How you start Azahar | Normally. With *Run as administrator*, Windows blocks the bot's key presses. |

**If you play with a controller**, make a keyboard profile for the bot.
It presses keyboard keys, and a controller profile ignores them.

1. On the **Input** tab, click **New** and name the profile, for example
   `bot`.
2. Click **Restore Defaults**. A new profile starts as a copy of the
   current one, so this is the step that puts the keyboard keys in.
3. Click **OK**.

Your controller profile stays in the list; switch back to it when you
want to play. A keyboard profile with your own keys works too, because
the bot reads the keys from Azahar each time you press Start.

Then load your game. Raising the speed (*Configure… → General → Emulation
Speed*) makes hunts much faster; they were tuned at about 600%.

> The bot has only been tested on games with **no update installed**.
> With an updated X or Y, watch the first battle: if the bot doesn't run
> from it, see [The bot does nothing](#the-bot-does-nothing).

## 3. X and Y: enter your trainer name

The bot finds your party by your trainer name, and `config.yaml` comes
with someone else's in it. Random encounters can work yours out from the
save, but set it anyway. Open `config.yaml` in the pokebot-3ds folder
with Notepad, search for `trainer_name:` and replace the name there with
yours, exactly as the game shows it:

```yaml
  trainer_name: "Red"
```

Keep the two spaces in front and the quotes; capital letters count. Save
the file. The bot reads it each time you press Start.

If you skip this, random encounters go by the name most Pokémon in your
save carry, which is wrong if most of them were traded to you.

## 4. Stand in the grass

Walk into **tall grass**, onto a tile with more grass on both sides: left
and right, or above and below if you'll use *Vertical*. Then check that:

- no menu, text box or battle is open;
- the first Pokémon in your party is healthy, in case running fails;
- no Repel is active;
- you have saved. The bot never saves for you;
- **X/Y:** nothing covers Azahar's lower screen. The bot runs from
  battles by clicking RUN with your real mouse pointer, so the pointer
  jumps there and back in every battle.

## 5. Set up the launcher

![The launcher, with the fields below numbered](launcher.png)

*Taken with Azahar closed. Yours should say "Azahar + game ready".*

| | Field | What to choose |
|---|---|---|
| 1 | **Status** | It must say **Azahar + game ready** and name your game. If it doesn't, see [The bot does nothing](#the-bot-does-nothing). |
| 2 | **Emulator window** | Leave it on *Auto* unless several Azahar windows are open. |
| 3 | **Method** | It starts on *Manual control*, which presses nothing. X/Y: **Random encounters**. Sun/Moon and the Ultra games: **Random encounters (wiggle in place)**, or **(wiggle Up/Down)** if the grass only runs that way. |
| 4 | **Movement** | X/Y: *Horizontal* or *Vertical*, to match the grass. The other games show **Drift fix** instead: leave it on *Auto (hold the spot)*. |
| 5 | **Target filter** | **Shiny only**. *Any (first match)* throws a ball at the first Pokémon it meets. |
| 6 | **Start Bot** | Azahar comes to the front and your character should start moving within a few seconds. |
| 7 | **Log** | Open this tab to see what the bot is doing. |

*Battle wait before flee* has no effect in X/Y: the bot reads from memory
when the battle menu is up.

## 6. Check the Log tab

In X/Y, a working hunt looks like this. The time and module name at the
start of each line are left out, and … stands for values that vary.

```
Starting mode: encounter
Mode: shiny hunt — random encounters (idle=walk, movement=horizontal, …)
  party located @ 0x08ce1cf8… (1 owned PK6, OT 'Red'); …
  baseline: 0 pre-existing non-party PK6 ignored. Walking…
  encounter: 1 new wild (single)
WILD (new-key) @… #659  ~Lv3 M …
  flee: command menu up -> touch RUN @ (0.500,0.920) … -> sent
  flee: battle over after …s
```

`party located` should name your trainer. If the next line says
`no Pokemon here belongs to …, so going by …`, go back to
[step 3](#3-x-and-y-enter-your-trainer-name).

In Sun/Moon and the Ultra games:

```
Starting mode: gen7_encounter
Mode: Gen 7 random encounters (wiggle in place)
  wiggling 80 ms Left / Right in place; … A shiny is caught.
  … Poke Ball(s) in the bag
  holding the spot at x=… z=… (+-30)
WILD (gen7 wiggle) @… #761 Bounsweet ~Lv16 F …
  ran from it in …s; wiggling again
```

Every Pokémon the bot meets also gets a row in **Recently seen**.

These look like problems but are normal:

- `offsets are NOT verified`, and the `[✗]` in front of the game's name;
- an empty **Party** strip in Sun/Moon and the Ultra games during this
  hunt.

## 7. When a shiny appears

By default the bot throws a ball at it and goes on hunting. Choose what
should happen **before** you leave it alone:

- **X/Y:** it throws **one** ball, the first in your Poké Balls pocket,
  and assumes that worked. Put a Master Ball there. If another ball
  fails, the bot **runs from the shiny** about a minute later.
- **Sun/Moon and the Ultra games:** it throws the ball on the **Y**
  button, up to 25 times, and stops with the battle open if none works.
- **Catch it yourself**, the safest choice without a Master Ball: in
  `config.yaml`, search for `What happens when the hunt finds its target`
  and change the `on_target: catch` below it to `on_target: stop`. The
  Log then ends with `Bot STOPPED` and the battle stays open.

X/Y grass can also hold a horde of five. No ball can be thrown until four
of them are beaten, so only `on_target: stop` keeps a shiny there.

The Pokémon's data file goes to the `targets` folder either way. Nothing
is kept in the game until you **save in the game yourself**.

## The bot does nothing

Look at the launcher's **Status** card first, then for these messages in
the **Log** tab.

| You see | Why | Fix |
|---|---|---|
| **Azahar not detected** | Azahar isn't open. | Start it and load your game. |
| **Azahar up, RPC server off**, or `Azahar RPC at 127.0.0.1:45987 did not respond` | The RPC server is off, or no game is loaded: it only runs while a game does. | [Step 2](#2-set-up-azahar), then load your game. Azahar doesn't need a restart. |
| **Azahar running**, *No game loaded* | The bot doesn't know the loaded game. Japanese copies aren't on its list. | Load a supported game. |
| `Mode: manual control` | **Method** was left on *Manual control*, which presses nothing. | Stop, pick *Random encounters*, start again. |
| `Azahar's active input profile '…' has no keyboard key the bot can press`, then `Not starting …` | Azahar is set to a controller. | [Step 2](#2-set-up-azahar): **New**, **Restore Defaults**, **OK**. |
| `Windows refused the bot's keypress: Azahar is running as administrator` | Windows blocks key presses sent to a program with higher rights. | Start Azahar normally. If it still happens, untick *Run this program as an administrator* in its Properties → Compatibility. |
| X/Y: a step now and then or none at all, and no `party located` line | Older versions of the bot search the game's memory before every step when the trainer name isn't yours. | [Update the bot](../README.md#updating), and see [step 3](#3-x-and-y-enter-your-trainer-name). |
| `Focusing Azahar window: … title='…'` names the wrong window | Several Azahar windows are open. | Pick your game under **Emulator window**. |
| `No Azahar window -- pressing NOTHING` | Azahar was closed or crashed. | Start it, load your game, start the bot again. |
| `no encounter for 60s (stall #1) - recovering` | You're not in tall grass, a Repel is active or a menu is open. In X/Y, the RUN click may have missed. | [Step 4](#4-stand-in-the-grass). X/Y: check the screen layout in [step 2](#2-set-up-azahar), and that nothing covers the lower screen. |
| X/Y: `flee: cannot read battles in this copy of the game` | Probably because a game update is installed. The bot falls back to a timed RUN click. | If it stays in the battle, [report it](#still-stuck) with your game's update version. |
| `flee: … -> FAILED (touch unavailable)` | The RUN click couldn't be sent: Azahar's window is gone, or you're on macOS or Linux. | Keep Azahar open. On macOS or Linux, X/Y's wild-encounter hunts don't work. |
| `pynput not available -- input driver in DRY-RUN mode` | A Python package is missing, so the bot only watches. | Run `py -3 -m pip install pynput`, then restart the launcher. |
| X/Y: the character turns from side to side but doesn't step | The key presses may be too short for your emulation speed. | Raise the speed ([step 2](#2-set-up-azahar)), or try `walk_hold: 0.25` instead of `0.10` in `config.yaml`. |

None of these? Click into Azahar and hold the key for Left: **F** in X/Y,
**←** in the other games, unless you changed them. (The Log's
`Active binds:` line lists the keys the bot uses.) If your character
doesn't walk, the input profile is the problem: go back to
[step 2](#2-set-up-azahar).

### Still stuck?

[Open an issue](https://github.com/romanrdecaro-arch/pokebot-3ds/issues)
with your game, its region and update version, your Azahar version, and
the Log from `Waiting for Azahar/Citra RPC...` down (it's also in
`logs/bot.log`). The log contains your Windows user name and your trainer
name, so take those out first.

## Other hunts

Steps 1 to 3 above apply to these too. The soft-reset and gift hunts also
show your trainer name in the launcher, under **Trainer name (OT)**; check
that it's right there.

## X / Y starters (soft reset)

1. In Aquacorde Town, before you choose a starter and with an **empty
   party**, stand where **walking left** starts the scene at the table.
   **Save there.** Every reset returns to that save.
2. In the launcher, set **Method** to *Soft reset*, **Soft-reset target**
   to *Starters* and **Target filter** to *Shiny only*, and check
   **Trainer name (OT)**.
3. Press **▶ Start Bot**.

Each attempt holds Left and presses A until a starter is in the party,
checks it, and soft-resets (L+R+Start) if it isn't a match. **Recently
seen** gets a row per attempt. When one matches, the Log says:

```
  TARGET — attempt #1437: SHINY | Adamant | IVs 112
  Bot STOPPED — it's in your party. Go SAVE!
```

The bot has stopped pressing by then. Finish the nickname screen
yourself, then save.

**Which starter?** The left one (Chespin), unless you choose: in
`config.yaml`, change `# starter: chespin` to `starter: froakie` (or
`fennekin`), without the `#`. The bot then moves the cursor to it. A shiny
of any of the three stops the hunt.

- `Your party already has a Pokemon`: the save isn't from before the
  choice.
- `nothing reached the party in 180s of A presses`: walking left from
  your save doesn't start the scene, **Trainer name (OT)** is wrong, or
  Azahar isn't getting the keys (see
  [The bot does nothing](#the-bot-does-nothing)). If the scene is in
  another direction, set `hold_button` under `soft_reset:` in
  `config.yaml`, for example to `DpadUp`.

## Omega Ruby / Alpha Sapphire

ORAS has **one** mode: **Static encounter (soft reset)**. It is for
the legendaries and other one-off Pokémon you walk up to and press A
on.

1. Stand **in front of the Pokémon, facing it**, with the encounter
   not yet started.
2. **SAVE there.**
3. Launcher: the only method on offer for ORAS. Check that **Trainer
   name (OT)** is your in-game name.

The loop:

1. **Spam A** until the battle starts.
2. **Shiny** → the bot **stops sending input entirely**. There is no
   catch sequence. The battle is left on screen for you to catch by
   hand.
3. **Not shiny** → L+R+Start, and **straight back to spamming A**:
   through the boot logos, the title, CONTINUE and the walk-up, into
   the next battle. No waiting.
4. Repeat.

The shiny's `.pk6` is still written to `targets/`. That is a memory
read, not an input, so it does not touch the battle.

For the first `reload_read_grace` seconds (4) after each reset the
bot presses A but reads nothing, because reading Azahar's memory while
it relaunches the game crashes it. The boot takes longer than that, so
those presses only ever land on the logos and the title. If the log
ever says the battle was **ALREADY UP** when reading resumed, the game
booted faster than the grace and blind presses may have reached the
battle menu: lower Azahar's speed limit.

Tuning, all under `soft_reset:` — `static_press_hold` (press length,
0.03 s), `static_timeout` (reset if no encounter after this long,
45 s), `static_full_every` (one-record checks between full memory
sweeps, 20).

## Sun / Moon / Ultra Sun / Ultra Moon

All four games have the random-encounter hunt from the top of this page,
and **Manual control**. Ultra Sun and Ultra Moon also have hunts for
starters (below), gifts, static Pokémon, Ultra Beasts, eggs, fishing and
wormholes. For most of them the launcher says where to stand and save
once you pick the method; see also [Modes](../README.md#modes).

In Manual control the bot sends no inputs. You play normally while it
watches memory:

- **Party strip:** your team, read from the save block.
- **Recently seen:** every wild Pokémon as its battle starts, **and
  every SOS ally** as it answers a call, with IVs, nature and whether
  it is shiny. A shiny's file goes to `targets/` as a `.pk7`.

The Log names the trainer it found: `trainer block @0x...: OT 'Red', ID
No. 123456`. If that matches your trainer card, the bot is reading the
game correctly. If it says `holds no readable name`, it can't read this
copy of the game: [report it](#still-stuck).

### Ultra Sun / Ultra Moon starters

1. **SAVE standing in Route 1's tall grass**, before the starters
   appear, with an **empty party**.
2. Launcher: **Starters (soft reset)**.

The loop:

1. **Spam A and tap Left** (A, Left, A, Left…). The Left step into the
   grass starts the scene; A goes through it and takes the starter.
2. The starter is **read at the nickname screen** — "Would you like to
   give Rowlet a nickname?" — before that question is answered.
3. **Shiny** → the bot **stops sending input entirely**, with the
   question still on screen. Answer it yourself, do not reset, and save
   as soon as the game lets you. Its `.pk7` is written to `targets/`.
4. **Not shiny** → L+R+Start, and **straight back to A and Left**
   through the boot, the title and the scene. No waiting.
5. Repeat — about 18 s per attempt at Azahar's 995% limit.

Left is the **Circle Pad**: in USUM the D-pad does not walk at all, even
held. Each Left is a 0.1 s tap, a little longer than an A, so it is a
step rather than a turn.

There is no species check: whichever starter arrives is judged, and a
shiny of any of the three stops the bot. A Pokémon already chosen when
you press Start is judged too, before anything is pressed.

As in every reset hunt, the bot reads no memory for the first
`reload_read_grace` seconds (4) after each reset, because reading while
Azahar relaunches the game crashes it. The presses carry on throughout.

Three attempts in a row with no starter stop the hunt: the save is not
just before the choice, or Azahar is not getting the presses.

**If Azahar crashes**, the hunt brings it back. Azahar 2125.1.1 dies
inside its own soft-reset relaunch about once every 650–900 resets — a
bug in its OpenGL renderer, not anything the bot sends. The hunt notices
within a press, sends **nothing** while Azahar is gone (it used to fall
back to typing into whatever window had focus), relaunches Azahar on the
same ROM, clicks **Ignore** on the "Update Available" dialog a fresh
Azahar opens, and carries on — about 35 seconds lost. It gives up after
5 crashes in an hour. Settings: the `azahar:` block in config.yaml.

Tuning, all under `soft_reset:` — `press_hold` (the launcher's Press
speed), `usum_left_every` (A presses per Left tap, 1), `usum_left_hold`
(0.1 s), `usum_receive_timeout` (180 s).

## Snorlax and Lapras in X / Y

The **Soft reset** method has a **Soft-reset target** dropdown with two
Pokémon besides the starters. Each needs a one-time setup in the game,
then runs unattended: L+R+Start until the target is shiny. (Korrina's
gift Lucario isn't offered because it is shiny-locked.)

### Target: Snorlax (Route 7 bridge)

Shiny rate 1/4096 (3/4096 with the Shiny Charm). Wild encounter — detection
is foe-window based.

**Setup (one-time):**

1. Pick up the **Poké Flute** from the Pokémon Café in Lumiose City.
   When the receptionist asks if you want to leave it with her, say
   **NO** so it stays in your bag.
2. Walk to the wooden bridge on **Route 7** where Snorlax is sleeping.
   Stand directly south of Snorlax, facing it.
3. **SAVE the game** here.

**Launcher:**

- **Method** → *Soft reset*
- **Soft-reset target** → *Snorlax*
- **Trainer name (OT)** → your in-game name
- **Target filter** → *Shiny only* (or one of the IV filters).
- Press **▶ Start Bot**.

The bot mashes A — the first press plays the Poké Flute, the rest
clear the wake-up dialog and start the wild battle. The moment a new
PK6 lands in the foe window it's evaluated; non-targets soft-reset.

### Target: Lapras (Route 12 Hiker)

Shiny rate 1/4096. **Gift** Pokémon — detection is party-slot based,
same model as starters.

**Setup (one-time):**

1. Make sure your party has at least one **OPEN slot** — without it
   the Hiker won't hand Lapras over and the bot will loop forever.
2. Walk to **Route 12** (Fourrage Road) and find the **Hiker NPC
   standing by the route sign** at the south end of the route. Stand
   directly in front of him, facing him.
3. **SAVE the game** here.

**Launcher:**

- **Method** → *Soft reset*
- **Soft-reset target** → *Lapras*
- **Trainer name (OT)** → your in-game name
- **Target filter** → *Shiny only* (or one of the IV filters).
- Press **▶ Start Bot**.

The bot runs a fixed 6 A → 6 B sequence at 1-second intervals: A's
talk to the Hiker, accept Lapras, and clear the "received" dialog;
B's decline the nickname prompt and dismiss the trailing text. After
a short settle the bot re-reads the party — any new encryption key
is the gift Lapras by construction (the Hiker is the only source of
new keys during the sequence) and gets target-evaluated. On a hit
the bot stops at the nickname prompt; press **B** to decline the
nickname and save.

## Gifts mode (any gift Pokémon, soft reset)

The **Soft reset** method above hunts specific targets that each needed
their own hand-verified button sequence. **Gifts** is the general
version: it does not care which gift, or what the dialog says. Reset,
mash A, and the moment a Pokémon that was not in your saved party
appears, stop and look at it.

That covers Lapras from the Route 12 Hiker, the bike-shop Eevee, fossil
revivals, the Lumiose Station Kanto starter — anything where talking to
something hands you a Pokémon.

> **In-game trades will not work.** The bot finds your party by
> scanning for Pokémon whose OT is *you*, and a traded Pokémon keeps
> the other trainer's OT — so it is invisible to every read this mode
> makes. It does not evaluate it wrongly; it never sees it, and times
> out saying nothing arrived.

### What you need in-game

1. **Leave at least one party slot open.** A gift given to a full party
   goes straight to a PC box, where no party read can see it. The bot
   checks this before pressing anything and refuses to start.
2. Stand in front of whoever gives the Pokémon, facing them, with the
   dialog **not yet started**.
3. **SAVE there.** Every attempt returns to that save.

### Launcher setup

1. **Method** — set to **Gift Pokémon (soft reset)**.
2. **Trainer name (OT)** — your in-game name, exactly.
3. **Target filter** — usually *Shiny only*. Any filter you set also
   works, and a shiny always stops it regardless of the filter.
4. Press **▶ Start Bot**.

### What it does

1. **Resets once before starting.** The baseline has to be your party
   *as saved*; the party on screen right now is only that if the bot
   happened to be started in a clean state. One reset makes the
   question go away.
2. Reads your party and remembers it. Anything else that turns up is
   the gift.
3. **Mashes A** at up to ~67 presses a second.

   Each press is *post key down → wait → post key up*, so the hold
   time **is** the rate. The shared soft-reset default is 30 ms
   (~33/s), and that number assumes 60 fps — one 3DS frame is 16.7 ms,
   so 30 ms guarantees the press cannot fall between two polls. But
   this hunt runs Azahar near 600%, where a frame is **2.78 ms** and
   30 ms spans nearly *eleven* of them: ten times the margin it needs,
   on every press. So this mode uses 15 ms (5.4 frames) and its own
   config key, `gift_press_hold`.

   | hold | rate | frames at 600% | frames at 100% |
   |------|------|----------------|----------------|
   | 30 ms | ~33/s | 10.8 | 1.8 |
   | **15 ms** | **~67/s** | **5.4** | 0.9 |
   | 10 ms | ~100/s | 3.6 | 0.6 |

   **Raise it if you run Azahar near 100%**, where 15 ms is less than
   one frame and presses can genuinely be missed.
4. **Stops the instant something new is in the party**, checks it, and
   either stops on a shiny / target or resets and goes again.

### How it tells the gift from your team

By encryption key. Every Pokémon the game generates gets a unique one,
and your saved team's keys come back unchanged on every reload — so
anything with a key that was not in the baseline is, by construction,
the gift. This is why the mode does not need to know which Pokémon it
is looking for.

### The nickname prompt

In X/Y the "give it a nickname?" prompt comes **after** the Pokémon is
added to your party, and A at that prompt opens the naming keyboard —
which the bot has no way out of. That is why the presses are stopped by
*detection* rather than by a count: they end within one poll of the
gift landing, before the prompt is reachable.

`gift_detect_every` (default 0.05 s) is what bounds the overshoot — to
about three presses, *once the bot knows where the gift lands*. It had
to come down when the press rate went up: overshoot is
`detect_every x press rate`, so doubling the rate without it would
double how far into the keyboard the mash gets. It is a
**correctness** setting here, not a performance one: raise it and you
widen the window in which the bot can press A into a keyboard.

On a real run the gift appeared **336 KB above** the memory window the
bot polls around your party, so nothing cheap could see it. The bot
therefore remembers the address the first time it finds one and
re-reads those 232 bytes on every later poll — one round trip. The
first attempt of a run has nothing remembered yet and will press
further than the rest; that is expected, and it is the only attempt
that does.

When it stops on a shiny, the game is sitting at or just before that
prompt. **Decline with B, then SAVE.** Until you save, a reset takes it
back.

### If it feels slow

The log says the achieved rate every attempt:

```
received after 147 A presses (25/s, 5.8s)
```

If that number is well under the ceiling (~67/s), the presses are not
the cost — **detection is**, because each poll blocks the press loop
while it runs. The first attempt of a run is always the slowest: no
gift address is known yet, so every poll is a memory scan rather than
a single record read.

If the rate is at the ceiling and it still feels slow, the limit is
the game, not the bot: the receive cutscene has animations that no
number of A presses will skip.

### Troubleshooting

- **"Your party is FULL".** Exactly what it says — box something, save
  again, restart.
- **"No party found".** **Trainer name (OT)** in the launcher does not
  match your in-game name exactly.
- **"nothing reached the party in 180s of A presses".** The log line
  under it now says what the scan actually saw — how many owned
  Pokémon, your party size, and how many had a key that was not in the
  baseline. If that number has not moved, nothing was added: the save
  is not in front of the giver, or Azahar is not receiving input (see
  [The bot does nothing](#the-bot-does-nothing)). If a Pokémon *did*
  appear on screen, it is not your OT — an in-game trade, or **Trainer
  name (OT)** does not match your in-game name exactly.
- **A gift appears but is never evaluated.** Lower `sweep_every`. The
  cheap poll only sees a cached window around where your party was
  before the gift existed; the sweep is what finds one written outside
  it.
- **"the gift never left the party".** The soft reset is not landing,
  so the bot stopped rather than evaluating the same Pokémon forever.
  See [The bot does nothing](#the-bot-does-nothing).
- **It timed out having declined the gift.** If you set
  `gift_hold_button`, unset it. A held direction moves the cursor onto
  "No" in the Yes/No prompt. (The starter hunt's `hold_button` is
  deliberately NOT read by this mode for that reason.)

## Sweet Scent mode (horde shiny hunting)

Horde battles put **5 wild Pokémon** on the field at once, each rolled
independently — so the effective shiny rate is **~5× a single
encounter**. This mode uses **Sweet Scent** to guarantee a horde every
time, checks all 5, and runs if none is shiny. One *Run* press ends the
whole battle.

> **Set `on_target: stop` first** ([step 7](#7-when-a-shiny-appears)).
> The game only lets you throw a ball once four of the five are beaten,
> so the automatic catch can't work here. The bot doesn't notice: with
> the shipped setting it keeps pressing buttons in the battle, then runs
> from the shiny.

> Previously called **Horde encounters**. The old `horde` mode name
> still works in `config.yaml` and on the command line.

### What you need in-game

1. **A party member that knows Sweet Scent.** The easiest pick in X/Y
   is **Bulbasaur**, which Professor Sycamore gives you for free in
   Lumiose City after the first gym — the whole line learns Sweet
   Scent natively, no evolution or TM hunting. Other options:
   - **Gloom** (Route 7, Y only) — already knows it in the wild.
   - **Roselia** (Route 7) — common, learns it by level-up.

   **Which slot?** The shipped menu walk moves the party cursor one
   place across before selecting, so it picks the **second** slot. If
   your Sweet Scent user is in slot 1, drop the `DpadRight` — see
   *Changing the menu walk* below. (The Log's "Slot 1 MUST hold a Sweet
   Scent user" is out of date.)
2. **Give the lead a Smoke Ball.** This held item guarantees escape
   from wild battles regardless of Speed. Without it, fast hordes can
   sometimes refuse the run; with it, every flee succeeds.
3. **Stand somewhere with hordes**, such as Route 5, in clear weather.
   [Serebii lists every place](https://serebii.net/xy/hordes.shtml);
   Routes 1 to 4 have none.

### Launcher setup

1. **Method** — set to **Sweet Scent (hordes)**.
2. **Target filter** — usually *Shiny only*; the bot acts on the
   FIRST shiny among the 5 in any horde.
3. Press **▶ Start Bot**.

### What it does each iteration

1. Presses **X → A → DpadRight → A → DpadDown → A → A** at
   `sweet_scent_gap` intervals (default 1.5 s) — opens the menu, picks
   the party slot, selects Sweet Scent.
2. Waits out the menu close and horde intro (`sweet_scent_settle`,
   default 4 s).
3. Scans the foe window. A 5-mon horde drops 5 fresh PK6 records with
   new encryption keys; each is reported as its own *Recently Seen*
   row, so one battle gives you five rows of data.
4. **Any of the 5 a shiny / target → stops** and leaves the battle on
   screen, if you set `on_target: stop` as above. Beat the other four,
   then catch it.
5. **None of them a target → flees**, using the same Run touch.
6. Loop.

### Changing the menu walk

This is the **one** idle action in the bot that is open-loop: the
presses go out on a timer and nothing reads back where the cursor
actually landed. Every other one — walking, fishing, Rock Smash —
watches the foe window and reacts to what it sees. So if a press gets
eaten by a transition here, the rest land on whatever happens to be on
screen, and the stall watchdog is the only thing that notices.

Which is why the sequence lives in `config.yaml` rather than in the
source: the slot it picks depends on your party, not on the game.

```yaml
random_encounters:
  # Sweet Scent user in slot 1? Drop the DpadRight:
  sweet_scent_sequence: [X, A, A, DpadDown, A, A]
  sweet_scent_gap: 1.5
```

### Troubleshooting

- **Sequence opens the wrong menu / picks the wrong slot.** Make sure
  you're standing still in the overworld when you start, not in a
  dialog or sub-menu — the sequence assumes a clean overworld state.
  If it is consistently one slot off, adjust
  `sweet_scent_sequence` above.
- **Presses seem to get eaten.** Raise `sweet_scent_gap`. Being
  open-loop, this sequence has no way to notice and retry.
- **`no encounter for 60s (stall #1) - recovering`, over and over.** The
  place has no hordes ([Serebii's list](https://serebii.net/xy/hordes.shtml)),
  the weather isn't clear, or the selected slot doesn't know Sweet Scent.

## Fishing mode

Hunts shiny / target Pokémon on water tiles by casting a fishing rod
and reading the foe window. A new wild Pokémon there means a bite, and
the bot hooks it with A at once.

### What you need in-game

1. **A fishing rod in your bag.** The Old Rod comes from a Fisherman
   on the lower floor of the Ambrette Town aquarium. Any rod works: the
   bot presses Y and uses whatever's registered.
2. **Register the rod to Y.** Open the **Bag** → **Key Items** → pick
   the rod → **Register**. Pressing Y in the overworld now casts it.
3. **Stand facing fishable water.** Any pier / beach / riverbank
   tile works (Couriway Town dock, Cyllage / Ambrette beach, Route
   8 / 16 / 22 banks, etc.).

### Launcher setup

1. **Method** — set to **Fishing**.
2. **Target filter** — pick the criteria for the hit (usually
   *Shiny only*).
3. Press **▶ Start Bot**.

### What it does each iteration

1. Presses **Y** to cast the registered rod.
2. Checks the foe window every 0.02 s (`fish_poll_gap`) for up to 4 s
   (`fish_cast_settle`). A new wild record there is the bite.
3. **Bite → presses A immediately** to hook it. The battle starts.
4. Reports the wild to Recently seen and checks it against the target. A
   shiny is handled as in [step 7](#7-when-a-shiny-appears); anything
   else is run from, and the bot casts again.
5. **No bite** → presses B to clear the text and casts again.

### Best setup for shiny hunting

For maximum hits-per-hour and to take advantage of **chain fishing**
(stacking shiny odds across consecutive hooks), set up
your party and location like this:

**1. Put a Suction Cups or Sticky Hold Pokémon in slot 1.**

Both abilities **double the fishing bite rate** when the holder is
your party lead. Easy choices in X/Y:

| Ability | Species | Where |
|---|---|---|
| Suction Cups | **Octillery** (Remoraid evolves at Lv 25) | Fish Remoraid on Route 8 / Ambrette / Cyllage with Old/Good Rod |
| Suction Cups | Cradily | Revive from Root Fossil → Ambrette Fossil Lab |
| Sticky Hold | **Muk** (Grimer evolves at Lv 38) | Grimer in some Friend Safaris |
| Sticky Hold | Gastrodon | Shellos on Route 8 / Ambrette / Sea Spirit's Den |

Octillery is the most accessible — fish a Remoraid on the same route
you intend to bot, level it once, done.

**2. Give the lead a Smoke Ball as a held item.**

Smoke Ball makes every flee 100% successful regardless of Speed —
the bot runs from every non-target wild.

**3. Pick a known shiny-hunt spot.**

Some of the best in X/Y:
- **Couriway Town dock** (Super Rod) — Dragalge, Skrelp, Bibarel
- **Ambrette Town shore** (Good/Super Rod) — Luvdisc, Horsea, Magikarp
- **Route 22** (any rod) — early-access; Goldeen, Magikarp, Poliwag
- **Sea Spirit's Den** (Super Rod) — Lapras spawns (after the gift one)

Save in front of the water tile. A crash ends the chain, but you start
again from the same spot.

**4. Chain fishing — the actual mechanic.**

Each consecutive **successful hook** at the **same spot** raises the
shiny rate; most guides say the species doesn't matter. The chain caps
around **chain 20**, where the rate is roughly **1/100** (≈ 41× base).
The chain breaks if you:

- **Miss a bite** — the "!" appeared but no A press landed in time.
  The bot's `"!"`-detect → instant A means this should be near-zero.
- **Move tiles** — don't walk during the hunt. The bot only presses
  Y / A, so it can't break this on its own.
- **"Not even a nibble"** — no fish bit at all. This is why the bite
  rate above matters.

Running from the battle keeps the chain, and the bot never moves
between casts.

### Troubleshooting

- **Bot casts but never hooks.** Your rod's bite delay is longer
  than the default 4 s timeout. Raise
  `random_encounters.fish_cast_settle` in `config.yaml` to 7-8
  (Super Rod sometimes needs that).
- **Y opens the bag instead of casting.** The rod isn't registered.
  Bag → Key Items → rod → Register.
- **`no encounter for 60s` over and over.** You're not facing water, so
  the cast animation never plays — Y just bounces. Walk to a tile
  that lets you cast (Couriway dock, any beach, river edge).

## Rock Smash mode

Hunts shiny / target Pokemon by smashing breakable rocks in caves.
Rock Smash is where X/Y hides several encounters you cannot get any
other way -- Binacle on Route 8/Ambrette, and the cave Geodude and
Dwebble lines.

**Read this first:** Rock Smash has **no guaranteed encounter**. Most
smashes give nothing at all. That is normal, it is not the bot being
broken, and it is the single biggest difference from every other mode
here -- a fishing cast that produces nothing means something is wrong,
a rock smash that produces nothing means you smashed a rock.

### What you need in-game

1. **A party Pokemon that knows Rock Smash.** TM94 in X/Y (Shalour
   City / Cyllage Gym area, and buyable later). Any party slot works.
2. **Stand facing a breakable rock.** The cracked grey boulders in
   Glittering Cave, Connecting Cave, Reflection Cave, Terminus Cave
   and Route 9.
3. **SAVE there.** This is not optional. Every attempt ends in a soft
   reset, so wherever you saved is where every attempt begins.

### Launcher setup

Method -> **Rock Smash**. There are no extra sliders; the timings
live under `random_encounters` in `config.yaml` as `smash_*`.

### What it does each iteration

1. **Checks the foe window BEFORE pressing anything.** If a battle is
   somehow already up, it presses nothing at all.
2. **Presses A** — opens the "use Rock Smash?" prompt, answers Yes,
   carries through the smash animation and its text. Up to
   `smash_taps` (6) presses per attempt.
3. **Watches the foe window between every press.** The instant a wild
   record the hunt has not seen appears, the A presses **stop**.
4. The encounter is reported and target-checked. A shiny is caught
   with the same sequence every other mode uses.
5. **Anything else -> soft reset.** No shiny, or no encounter at all
   within 15 seconds, and the game is relaunched.

### Why it resets instead of running away

A smashed rock is *gone*. Nothing brings it back but reloading the
area — so fleeing a bad encounter would leave the bot standing in
front of rubble, pressing A at nothing until the watchdog gave up.
The reset respawns every rock on the map and puts you back in front
of one. This is how Rock Smash is hunted by hand, too.

Two consequences follow from that, and both matter:

- **Your save is the starting line.** Not where you were standing
  when you hit Start — where you *saved*.
- **A catch is not safe until you save it.** Catching does not save
  the game, so the next reset would undo it. The bot therefore
  **stops the moment it catches something** and tells you to save.
  Save in-game, then start it again.

The bot is careful about the reset itself, for a reason that cost
real crashes to learn: L+R+Start makes the game ask the 3DS to
relaunch it, and Azahar spends the next moment tearing down the
running process while its RPC server still points at it. A memory
read landing in that window reads memory being freed — four recorded
`0xc0000005` access violations inside `azahar.exe` came from exactly
that. So the bot goes silent for half a second *before* the combo (a
read already in flight cannot be recalled) and four seconds after it.
It keeps pressing A the whole time; only the reading waits.

### Why A stops the instant a wild appears

This is the one mode where the button that *makes* the encounter is
also the button that *fights* it. In the overworld A means "use Rock
Smash"; one frame later, in a battle, the same A means "attack with
move 1" — aimed at the shiny you were hunting. So detection here
decides when to **stop** pressing, and it is checked before every
press as well as continuously between them.

The mirror of that is **B**, which answers *"No"* to the Rock Smash
prompt. The bot therefore never presses B while smashing — only in
the 15-second reset, where any prompt still on screen is stale
anyway.

### Troubleshooting

- **Long quiet stretches with nothing caught.** Expected. Rock Smash
  encounter rates are low by design. Check the log — if you're seeing
  `rock smash: nothing from 6 press(es)` repeatedly, it is working.
- **It resets over and over without ever finding anything.** Almost
  always the save is not facing a rock. Load your save by hand and
  look at what is in front of you — that exact spot is what every
  attempt gets.
- **"the save did not come back within 60s".** L+R+Start never
  landed (see [The bot does nothing](#the-bot-does-nothing)), the title
  is waiting on something A does not answer, or the bot has the wrong
  trainer name ([step 3](#3-x-and-y-enter-your-trainer-name)).
- **Azahar falls over during a reset.** Raise
  `random_encounters.reset_cooldown` (default 0) to put a gap between
  relaunches, and `reset_grace` (default 4.0) to give it longer
  before the bot starts reading again.
- **The prompt appears but never gets answered.** Raise
  `random_encounters.smash_settle` (default 0.4) — the emulator is
  drawing the prompt slower than the bot is pressing through it.
- **It attacked instead of catching.** Report this; it is the failure
  this mode is built to make impossible. Include the log around the
  encounter.

## Noibat mode (shaking spot, soft reset)

Soft-reset hunt for the Terminus Cave shaking spot. Every attempt:
reset, hold one direction to walk into the spot, read whatever comes
out, and reset unless it is a **shiny Noibat**.

> **This mode throws shinies away on purpose.** Every other hunt here
> treats a shiny as the win whatever else is set. This one only wants
> a shiny **Noibat** — a shiny of any other species in the cave is
> reset over like any other miss. That is irreversible, so the bot
> writes its `.pk6` to `targets/` first. The file is a pre-capture
> record (no OT, ball or met data, so PKHeX will not accept it as
> legal) but it is the only evidence the encounter happened.
>
> If that is not what you want, use **Random encounters** instead —
> it stops on any shiny.

### What you need in-game

1. Stand **beside the shaking spot, facing it**, close enough that
   holding one direction walks into it.
2. **SAVE there.** Every attempt returns to that save.

### Launcher setup

1. **Method** — **Noibat (shaking spot)**.
2. **Shaking spot direction** — which way the spot is from where you
   saved: Up, Right, Down or Left.
3. Press **▶ Start Bot**.

The direction is **held**, not tapped, because the spot can be more
than one tile away and a tap moves exactly one.

### What it does each attempt

1. Holds your direction **and presses A** while it walks.

   Both at once, deliberately. The reset mashes A through the boot and
   stops as soon as your party is readable — but the party comes back
   *before* the overworld does, so the walk can start with the welcome
   dialog still on screen. A held direction does nothing against a
   text box, and the attempt would burn its whole 20 s pressing a
   d-pad at a menu. A clears what is left; the hold walks once it is
   gone. (`a_gap`, default 0.2 s; set it to 0 to turn the presses off.)

   The foe window is checked **before every A press**: once a battle
   is up, that same A means *attack with move 1* — aimed at the shiny
   Noibat.
2. The instant a wild appears, stops walking and reads it.
3. **Shiny Noibat** → catches it with the same sequence every other
   mode uses, then **stops** and tells you to save. (A catch is not
   saved; the next reset would take it back.)
4. **Shiny anything else** → saves the `.pk6`, logs it loudly, resets.
5. **Anything else** → resets.
6. No encounter within `encounter_timeout` (20 s) → resets and
   retries. Usually means the save is not beside the spot, or the
   direction is wrong.

### A note on the species number

Noibat is **714**. That number is from memory — this repo has no Gen 6
species table to check it against — so it is a config value, not a
constant in the code:

```yaml
noibat:
  species: 714
```

If the log reports catching or passing over the wrong thing, fix it
there. The log prints every encounter's species number, so one attempt
tells you whether 714 is right.

### Troubleshooting

- **"no encounter in 20s of holding DpadUp".** Wrong direction, or the
  save is not beside the spot. The log says which direction it held.
- **It reset over a shiny.** That is the mode working as asked. Check
  `targets/` for the saved `.pk6`, and use Random encounters if you
  want any shiny.
- **It never finds Noibat.** Check the species number above against
  what the log reports for ordinary encounters in that cave.

## Tips for reliable hunts

- **Set in-game text speed to FAST.** *Options → Text Speed → Fast.*
  Every press timing in the bot assumes Fast text. On Medium or Slow,
  dialogue will still be scrolling when the bot moves to the next
  step and presses can be eaten or land in the wrong context.
- **Keep Azahar visible** (not minimised). The bot uses
  `PostMessage` so focus isn't strictly required, but Qt occasionally
  drops messages to fully hidden windows. A small visible window is
  fine. In X/Y, keep other windows off its lower screen: RUN and the
  balls are clicked with your real mouse pointer.
- **Disable in-game animations you don't need.** *Options → Battle
  Effects → Off* shaves a few seconds off battles in encounter mode.
  Doesn't affect starter sequence.
- **Plug in your laptop / disable sleep.** A multi-hour shiny hunt
  shouldn't be interrupted by power management.
- **Watch the Log tab for the first few encounters or attempts.** An
  `→ encounter` or `→ candidate` line for each one means the bot is
  reading the game.

## Resuming after a crash

Your phase, totals and best SV / IVs are kept in `.pokebot_stats.json`,
and what the bot did is in `logs/`. Attempt numbers and the **Recently
seen** table start again with each run.
