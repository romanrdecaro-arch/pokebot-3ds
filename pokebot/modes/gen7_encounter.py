"""
Gen 7 (Sun / Moon, Ultra Sun / Ultra Moon) random encounters, in place.

The loop, as asked for:

    quick, equal Left / Right pushes so the player wiggles in the grass
      without leaving the starting spot
    a wild appears  -> shiny (or the target filter matches): catch it
                       (Y for the quick Poke Ball, A, A, then B out of the
                       battle) and go back to wiggling; with
                       on_target: stop, STOP every input instead
                    -> anything else: run, and go back to wiggling

What the game does, found by driving it live (Ultra Sun, 2026-10-18):

* Only the Circle Pad walks. Pushes of 0.08 s each way wiggled the
  player in tall grass; the first wild came after six.
* The wild sits at PKMN-NTR's WildOffset4 (USUM 0x3002F9A0), inside the
  windows the game declares (observe.foe_windows), with an empty OT.
* The loaded CRO modules say where the game is: FieldRo in the
  overworld, Battle during a battle, and Bag + WazaOshie join while the
  command menu is up. The static CRS has no known pointer in Gen 7, so
  it is found once by its "CRO0" page and re-checked on every read.
* From the command menu D-pad Down selects RUN, and A runs. The D-pad
  does nothing in the overworld, so a press that lands late is harmless
  there (a touch would open the Rotom Dex).
* Equal Left / Right pushes still drift (about 2 units south a cycle,
  measured live in Ultra Sun), so on Ultra Sun / Ultra Moon an Anchor
  reads the player's position and pushes back to the starting spot
  (random_encounters.gen7_tick: auto). Where the wiggle does not drift,
  gen7_tick: off sends no correction; up / down instead send a short
  blind push that way every gen7_tick_every pairs.
* One read of the module list can come back without Battle while the
  battle's intro loads modules (3 times in 8,274 battles, 2026-11-02:
  "ran from it in 0.0s"), so a battle only counts as over after three
  reads in a row agree.
"""
from __future__ import annotations

import logging
import math
import struct
import time
from dataclasses import dataclass

from ..azahar_recover import AzaharGone
from ..bag7 import BAG, BALLS, read_bag
from ..citra_rpc import RPCError
from ..pk6_export import ensure_targets_dir
from .observe import (NO_BATTLE_HINT, _report_encounter, foe_windows,
                      scan_windows)
from .soft_reset import _focus_if_needed

log = logging.getLogger(__name__)

#: Where RO maps modules; the static CRS page is the one with CRO0 at +0x80.
_RO_LO, _RO_HI = 0x00600000, 0x04000000
_MAX_MODULES = 64

#: Where the player stands, per game: (root, pointer offsets, vtable).
#: Ultra Sun / Ultra Moon, from code.bin (2026-11-03, not yet live): the
#: GameSys::GameManager singleton's constructor stores it at 0x006A3984;
#: its +0x24 is the field-resident object built at boot, whose +0xCC is
#: the Field::MoveModel::FieldMoveModelManager, whose model array starts
#: at +0x0C with the player (FieldMoveModelPlayer, vtable 0x0064A4F0) in
#: slot 0; +0x3B0 holds x, y, z (+x east, +z south, toward the camera;
#: the offset verified live 2026-10-30). The player model exists from
#: boot, so a position alone does not mean the field is up -- the
#: module list (FieldRo) says that.
#:
#: The first route, *(0x0062143C) +0x88, read a constant: 0x0062143C is
#: in code.bin's read-only segment (ASCII "xp\0" "0" there makes
#: 0x30007078), so it found the player through whatever that heap
#: address held in one session, and read nothing in every session after.
#:
#: Sun / Moon v1.0 (live on Sun 2026-11-24): the same chain from SM's
#: GameManager global 0x0067206C (its constructor 0x3EF6E0 is USUM's
#: 0x4019E8 byte for byte, literals masked); vtables from SM's RTTI
#: (manager 0x0061B7C4, player 0x0061B6D8). Same offsets throughout.
_PLAYER_ROUTE = {"SM-USA-1.2": (0x0067206C, (0x24, 0xCC, 0x0C), 0x0061B6D8),
                 "USUM-USA-1.2": (0x006A3984, (0x24, 0xCC, 0x0C), 0x0064A4F0)}
_POS_OFF = 0x3B0
#: Where a pointer on the route may point: the heaps, not code or zero.
_HEAP = (0x08000000, 0x40000000)
#: How far (world units) the wiggle may wander from home before a push
#: brings it back. One 0.08 s push at ~10x emulation is ~150 units.
_ANCHOR_TOL = 30.0
#: Wiggles with no battle before the log says what to check: about a
#: minute. In 7,217 battles at ~10x the longest wait was 4 s.
_QUIET_PAIRS = 300


@dataclass(frozen=True)
class WigglePlan:
    #: Seconds each Circle Pad push is held; the two are equal so they
    #: cancel out.
    hold: float = 0.08
    #: The pair pushed in turn: Left / Right, or Up / Down
    #: (random_encounters.movement: vertical) for grass that runs
    #: north-south, where a sideways step leaves it.
    pair: tuple = ("CircleLeft", "CircleRight")
    #: Seconds to keep looking for the wild once a battle has started.
    find_timeout: float = 8.0
    #: Seconds a flee (or a catch) may take before the hunt stops instead.
    flee_timeout: float = 60.0
    #: Catch a shiny / target (random_encounters.on_target: catch, the
    #: default) rather than stop with it on screen (on_target: stop).
    catch: bool = True
    #: Balls thrown before the hunt stops with the battle up. A full-HP
    #: Oricorio (catch rate 45) shrugs off 10 Poke Balls ~28% of the
    #: time and 25 ~4%; on 2026-11-01 one took about 10 and the next
    #: got away from 10.
    catch_tries: int = 25
    #: B taps (dismiss_gap apart, ~3 s) before each throw, so Y lands on
    #: the command menu and not on battle text.
    settle_taps: int = 8
    #: Seconds between Y, A, A (the quick-ball menu has to open), and
    #: between the 15 B presses that clear Gotcha!, the Pokedex and the
    #: nickname prompt.
    throw_gap: float = 0.5
    dismiss_gap: float = 0.4

    #: The drift fix (random_encounters.gen7_tick): "auto" holds the spot
    #: by the player's position when it can be read, "off" sends nothing,
    #: or a Circle Pad button pushed for half a wiggle every
    #: ``tick_every`` pairs, for a spot that drifts one known way.
    tick: str = "auto"
    tick_every: int = 15

    @classmethod
    def from_config(cls, cfg: dict | None) -> "WigglePlan":
        cfg, d = cfg or {}, cls()
        try:
            hold = float(cfg.get("gen7_wiggle_hold", d.hold))
        except (TypeError, ValueError):
            hold = d.hold
        try:
            every = int(cfg.get("gen7_tick_every", d.tick_every))
        except (TypeError, ValueError):
            every = d.tick_every
        vertical = str(cfg.get("movement", "")).lower() == "vertical"
        tick = _TICKS.get(str(cfg.get("gen7_tick", "auto")).lower(), "auto")
        return cls(hold=min(max(hold, 0.02), 0.5),
                   pair=("CircleUp", "CircleDown") if vertical else d.pair,
                   catch=str(cfg.get("on_target", "catch")).lower() != "stop",
                   tick=tick, tick_every=max(1, every))

    @property
    def axis(self) -> int:
        """0 when the wiggle runs along x (east-west), 1 along z."""
        return 1 if self.pair[0] == "CircleUp" else 0


_TICKS = {"auto": "auto", "off": "off", "none": "off", "up": "CircleUp",
          "down": "CircleDown", "left": "CircleLeft", "right": "CircleRight"}


class Modules:
    """Names of the loaded CRO modules."""

    def __init__(self, rpc):
        self.rpc = rpc
        self.crs = 0

    def _find_crs(self) -> int:
        for page in range(_RO_LO, _RO_HI, 0x1000):
            if self.rpc.read(page + 0x80, 4) == b"CRO0":
                return page
        return 0

    def names(self) -> set:
        if not self.crs or self.rpc.read(self.crs + 0x80, 4) != b"CRO0":
            self.crs = self._find_crs()     # first call, or after a reload
            if not self.crs:
                return set()
        out = set()
        m = struct.unpack("<I", self.rpc.read(self.crs + 0x88, 4))[0]
        for _ in range(_MAX_MODULES):
            if not m:
                break
            name_ptr, nxt = struct.unpack("<II", self.rpc.read(m + 0x84, 8))
            out.add(self.rpc.read(name_ptr, 32).split(b"\0")[0]
                    .decode("ascii", "replace"))
            m = nxt
        return out


def read_xz(rpc, route) -> tuple[float, float] | None:
    """The player's (x, z), or None when the route does not lead to the
    player object. Every pointer is checked to point into a heap first,
    so a bad route reads nothing outside them. A dropped read is None
    too: Azahar can stall for ~45 s and then answer again."""
    root, offsets, vtable = route
    try:
        p = rpc.read_u32(root)
        for off in offsets:
            if not _HEAP[0] <= p < _HEAP[1]:
                return None
            p = rpc.read_u32(p + off)
        if not _HEAP[0] <= p < _HEAP[1] or rpc.read_u32(p) != vtable:
            return None
        x, _, z = struct.unpack("<3f", rpc.read(p + _POS_OFF, 12))
    except (RPCError, OSError):
        return None
    if not (math.isfinite(x) and math.isfinite(z)):
        return None
    return x, z


class Anchor:
    """Keeps the wiggle on its starting spot.

    Equal Left / Right pushes do not cancel in Gen 7: each reversal
    swings the player through facing the camera, and a measured run crept
    ~2 units south per cycle. After every pair, where the pair ended (the
    spot the player rests on between pairs) is compared with home; an
    axis off by more than ``tol`` gets one push back, sized from the push
    speed learned live (it scales with emulator speed, so it cannot be a
    constant). The pair's end, not the sway's midpoint, is the reference:
    the two pushes do not travel equally far, and live the midpoint sat
    ~250 units off while the corrections fought it."""

    def __init__(self, rpc, route, home, tol: float = _ANCHOR_TOL,
                 axis: int = 0):
        self.rpc, self.route, self.home, self.tol = rpc, route, home, tol
        self.axis = axis                # the one the wiggle runs along
        self.samples: list = []         # positions after this pair's pushes
        self.speed: dict = {}           # axis -> units per second of push

    def sample(self) -> None:
        xz = read_xz(self.rpc, self.route)
        if xz is not None:
            self.samples.append(xz)

    def _learn(self, axis: int, moved: float, held: float) -> None:
        if moved > 1e-3 and held > 0:
            v = moved / held
            old = self.speed.get(axis)
            self.speed[axis] = v if old is None else 0.7 * old + 0.3 * v

    def correct(self, ctx, hold: float) -> None:
        """Called after a wiggle pair in the overworld."""
        samples, self.samples = self.samples, []
        if len(samples) < 2:
            return
        first, end = samples[-2], samples[-1]
        self._learn(self.axis, abs(end[self.axis] - first[self.axis]), hold)
        for axis, err, toward_minus, toward_plus in (
                (0, end[0] - self.home[0], "CircleRight", "CircleLeft"),
                (1, end[1] - self.home[1], "CircleDown", "CircleUp")):
            speed = self.speed.get(axis) or self.speed.get(self.axis)
            if abs(err) <= self.tol or not speed:
                continue
            held = min(max(abs(err) / speed, 0.02), 0.25)
            before = read_xz(self.rpc, self.route)
            _tap(ctx, toward_plus if err > 0 else toward_minus, hold_s=held)
            after = read_xz(self.rpc, self.route)
            if before and after:
                self._learn(axis, abs(after[axis] - before[axis]), held)


def battle_over(ctx, mods: Modules, reads: int = 3, gap: float = 0.15) -> bool:
    """Battle gone from the module list in ``reads`` reads in a row. One
    read can miss it while the battle loads modules; a dropped read
    counts as still in it."""
    for i in range(reads):
        try:
            if "Battle" in mods.names():
                return False
        except (RPCError, OSError):
            return False
        if i < reads - 1:
            ctx._stop_evt.wait(gap)
    return True


def find_wild(ctx, windows, seen: set, timeout: float) -> list:
    """New un-owned PK7s, waiting for the record to be written."""
    end = time.monotonic() + timeout
    while not ctx.should_stop():
        new = [(a, p) for a, p in scan_windows(ctx, windows, set())
               if p.encryption_key not in seen and not p.ot_name]
        if new or time.monotonic() > end:
            return new
        ctx._stop_evt.wait(0.1)
    return []


def _tap(ctx, button: str, hold_s: float) -> None:
    """One press. With no Azahar window to press into (it crashed), the
    tap returns at once and every read fails: carrying on would spin on
    that, silently, until someone noticed."""
    if ctx.input.tap(button, hold_s=hold_s) == "none":
        raise AzaharGone("no Azahar window to press into: it crashed")


def flee(ctx, mods: Modules, timeout: float) -> bool:
    """Run from the battle: B backs out of anything, Down puts the cursor
    on RUN and A takes it, each time the command menu is up. True once
    the overworld is back."""
    end = time.monotonic() + timeout
    while not ctx.should_stop() and time.monotonic() < end:
        try:
            names = mods.names()
        except (RPCError, OSError):
            names = {"Battle"}              # one dropped read: still in it
        if "Battle" not in names and battle_over(ctx, mods):
            return True
        if "Bag" in names:                  # the command menu is up
            for button in ("B", "DpadDown", "A"):
                _tap(ctx, button, hold_s=0.06)
                ctx._stop_evt.wait(0.15)
            ctx._stop_evt.wait(0.6)
        else:
            _tap(ctx, "B", hold_s=0.06)  # move the text along
            ctx._stop_evt.wait(0.2)
    return False


def catch(ctx, mods: Modules, plan: WigglePlan) -> bool:
    """Y (the quick Poke Ball), A, A to throw, then 15 B out of the
    battle. A ball that breaks hands the command menu back, so it is
    thrown again, up to ``plan.catch_tries`` balls. True once the
    overworld is back.

    Bag stays loaded through the ball panel and the throw (seen live), so
    it does not prove the menu is up. A Y lost to battle text would let
    A, A pick FIGHT and a move, so each throw waits behind a run of B
    taps, which clear text and do nothing on the menu.

    shortcut: "the battle ended" is taken as "caught"; a wild that
    teleports away (Abra) would read the same. Confirm from the party /
    PC box if that ever matters."""
    def names():
        try:
            return mods.names()
        except (RPCError, OSError):
            return {"Battle"}               # one dropped read: still in it

    throws = 0
    end = time.monotonic() + plan.flee_timeout
    while not ctx.should_stop() and time.monotonic() < end:
        now = names()
        if "Battle" not in now and battle_over(ctx, mods):
            return True
        if "Bag" not in now:                # text still running
            _tap(ctx, "B", hold_s=0.06)
            ctx._stop_evt.wait(0.2)
            continue
        if throws == plan.catch_tries:
            return False
        for _ in range(plan.settle_taps):
            _tap(ctx, "B", hold_s=0.06)
            ctx._stop_evt.wait(plan.dismiss_gap)
        if "Battle" not in names() and battle_over(ctx, mods):
            return True                     # a slow Gotcha! just finished
        if _balls_left(ctx) == 0:
            log.error("  no Poke Balls left in the bag: not throwing (Y "
                      "would do nothing and A, A would pick FIGHT)")
            return False
        throws += 1
        log.info(f"  throwing ball {throws} of {plan.catch_tries}")
        for button in ("Y", "A", "A"):
            _tap(ctx, button, hold_s=0.06)
            ctx._stop_evt.wait(plan.throw_gap)
        for _ in range(15):
            _tap(ctx, "B", hold_s=0.06)
            ctx._stop_evt.wait(plan.dismiss_gap)
        end = time.monotonic() + plan.flee_timeout   # per ball, not per catch
    return False


def _balls_left(ctx) -> int | None:
    """Poke Balls in the bag, or None when the bag cannot be read."""
    spot = BAG.get(getattr(ctx.game, "key", ""))
    try:
        bag = read_bag(ctx.rpc, *spot) if spot else None
    except (RPCError, OSError):
        return None
    return None if bag is None else sum(n for i, n in bag.items() if i in BALLS)


def _make_anchor(rpc, game, axis: int = 0):
    route = _PLAYER_ROUTE.get(getattr(game, "key", ""))
    home = read_xz(rpc, route) if route else None
    if home is None:
        log.info("  the player's position could not be read: the wiggle "
                 "runs uncorrected and can drift slowly (gen7_tick: up / "
                 "down sends a blind correcting push instead).")
        return None
    log.info(f"  holding the spot at x={home[0]:.0f} z={home[1]:.0f} "
             f"(+-{_ANCHOR_TOL:.0f})")
    return Anchor(rpc, route, home, axis=axis)


def _is_hit(ctx, pkm) -> bool:
    return bool(pkm.shiny or (ctx.target and ctx.target.rules
                              and ctx.target.matches(pkm)))


def _leave_leftover_battle(ctx, mods, windows, plan,
                           where: str = "started inside a battle") -> bool:
    """A battle whose wild is not known: a restart that landed in one, or
    one whose record never turned up. Run from it only when no un-owned
    record in the windows is a shiny / target: any of them could be this
    battle's wild, so then it is left on screen. True once the overworld
    is back."""
    wilds = [p for _, p in scan_windows(ctx, windows, set()) if not p.ot_name]
    if not wilds or any(_is_hit(ctx, p) for p in wilds):
        log.error(f"  {where}, and it may be a shiny / target (or no wild "
                  f"record could be read); Bot STOPPED with it on screen.")
        ctx.request_stop("started in a battle")
        return False
    log.info(f"  {where}; none of the {len(wilds)} wild record(s) is a "
             f"shiny / target, so running from it")
    if flee(ctx, mods, plan.flee_timeout):
        return True
    if not ctx.should_stop():
        log.error("  could not run from it; stopping with the battle on screen.")
        ctx.request_stop("flee failed")
    return False


def run(ctx) -> None:
    try:
        _run(ctx)
    except AzaharGone:
        log.error("  Azahar is GONE -- it crashed. Nothing more is being "
                  "pressed. Start Azahar, load the save and start the hunt "
                  "again.")
        ctx.request_stop("Azahar crashed")


def _run(ctx) -> None:
    log.info("Mode: Gen 7 random encounters (wiggle in place)")
    game = ctx.game
    if getattr(game, "generation", None) != 7:
        log.error("  this mode is for Sun / Moon / Ultra Sun / Ultra Moon.")
        ctx.request_stop("not a Gen 7 game")
        return
    plan = WigglePlan.from_config(ctx.config.get("random_encounters"))
    ensure_targets_dir()
    _focus_if_needed(ctx)
    windows = foe_windows(game.offsets)
    mods = Modules(ctx.rpc)
    if "Battle" in mods.names() and not _leave_leftover_battle(
            ctx, mods, windows, plan):
        return
    seen = {p.encryption_key for _, p in scan_windows(ctx, windows, set())}
    log.info(f"  wiggling {plan.hold * 1000:.0f} ms "
             f"{' / '.join(b[6:] for b in plan.pair)} in place; "
             f"{len(seen)} old record(s) ignored. A shiny is "
             f"{'caught' if plan.catch else 'left on screen, all input stopped'}.")
    if plan.catch:
        balls = _balls_left(ctx)
        log.info(f"  {balls} Poke Ball(s) in the bag" if balls is not None
                 else "  the bag could not be read: balls are not counted")
    anchor = _make_anchor(ctx.rpc, game, plan.axis) if plan.tick == "auto" else None
    if plan.tick == "off":
        log.info("  drift fix off (gen7_tick: off): no correcting pushes")
    elif plan.tick != "auto":
        log.info(f"  drift fix: {plan.tick[6:]} for {plan.hold * 500:.0f} ms "
                 f"every {plan.tick_every} pairs (gen7_tick)")
    tally, pairs, quiet = Tally(), 0, 0
    while not ctx.should_stop():
        pairs += 1
        if plan.tick not in ("auto", "off") and pairs % plan.tick_every == 0:
            _tap(ctx, plan.tick, hold_s=plan.hold / 2)
        for button in plan.pair:
            _tap(ctx, button, hold_s=plan.hold)
            if anchor:
                anchor.sample()
        try:
            in_battle = "Battle" in mods.names()
        except (RPCError, OSError):
            continue
        if not in_battle:
            quiet += 1
            if quiet % _QUIET_PAIRS == 0:
                log.warning(f"  no battle in {quiet} wiggles. "
                            f"{NO_BATTLE_HINT}")
            if anchor:
                anchor.correct(ctx, plan.hold)
            continue
        quiet = 0
        if anchor:
            anchor.samples.clear()

        wilds = find_wild(ctx, windows, seen, plan.find_timeout)
        seen.update(p.encryption_key for _, p in wilds)
        if not wilds:
            # Seen live as a false "battle over" right after a wild: the
            # same battle, its wild already judged -- but a shiny caught
            # that way would be too, so every record is checked again.
            if not _leave_leftover_battle(ctx, mods, windows, plan,
                                          "a battle with no new wild record"):
                return
            continue
        if not settle(ctx, mods, plan, wilds, tally, "gen7 wiggle", "wiggling"):
            return
    log.info(f"Gen 7 hunt stopped after {tally.encounters} encounter(s).")


@dataclass
class Tally:
    encounters: int = 0
    caught: int = 0


def settle(ctx, mods: Modules, plan: WigglePlan, wilds: list, tally: Tally,
           via: str, resume: str) -> bool:
    """Report the battle's wilds; catch a shiny / target (or stop with it
    on screen, on_target: stop), run from anything else. True when the
    hunt goes on (``resume`` names what it goes back to)."""
    hit = None
    for addr, pkm in wilds:
        tally.encounters += 1
        _report_encounter(ctx, pkm, addr, tally.encounters, via)
        if _is_hit(ctx, pkm) and hit is None:
            hit = pkm
    if hit is not None and plan.catch:
        what = "SHINY" if hit.shiny else "TARGET"
        log.info(f"  {what} #{hit.species}: catching it")
        if not catch(ctx, mods, plan):
            if ctx.should_stop():
                return False
            log.error(f"  {what} still in battle after "
                      f"{plan.catch_tries} ball(s); Bot STOPPED with the "
                      f"battle on screen. Catch it yourself.")
            ctx.request_stop("catch failed")
            return False
        tally.caught += 1
        log.info(f"  CAUGHT #{tally.caught}: {what} #{hit.species} after "
                 f"{tally.encounters} encounter(s); {resume} again")
        ctx.dashboard.broadcast("target_caught", species=hit.species,
                                shiny=bool(hit.shiny),
                                count=tally.encounters, caught=tally.caught)
        return True
    if hit is not None:
        ctx.request_stop("shiny" if hit.shiny else "target")
        bar = "*" * 30
        for line in (bar,
                     f"  {'SHINY' if hit.shiny else 'TARGET'} #{hit.species} "
                     f"after {tally.encounters} encounter(s)",
                     "  Bot STOPPED: no further input. The battle is on "
                     "screen; catch it yourself.",
                     bar):
            log.info(line)
        return False
    fled_at = time.monotonic()
    if not flee(ctx, mods, plan.flee_timeout):
        if ctx.should_stop():
            return False
        log.error(f"  could not run within {plan.flee_timeout:.0f}s; "
                  f"stopping with the battle on screen.")
        ctx.request_stop("flee failed")
        return False
    log.info(f"  ran from it in {time.monotonic() - fled_at:.1f}s; "
             f"{resume} again")
    return True
