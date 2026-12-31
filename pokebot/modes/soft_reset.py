"""
Soft-reset mode (starters / gifts).

Save in front of the starter table with an EMPTY party, then per
attempt the bot:

  1. Holds Left and presses A, fast, until a Pokémon lands in the
     party.
  2. Detects the received Pokémon by CONTENT — observe.get_party()
     locates the player-owned party in RAM by scanning for
     checksum-valid PK6 whose OT is the trainer (the same
     relocation-proof method the shiny hunt uses). No party_base /
     offset hunting, no "run debug first".
  3. Evaluates: species must be the chosen starter, then the target
     filter (shiny / IVs / nature …).
  4. Hit → stop + alert (it's in your party, go save). Miss → soft
     reset (L+R+Start) and keep pressing A straight through the boot
     logos into the next attempt.

Left is HELD for the whole sequence rather than tapped. The old
sequence walked the cursor with individual DpadLeft/DpadRight presses
on a fixed one-second cadence, and a tap only moves the cursor if it
lands while the selection is actually up — so every step had to be
aimed at a moment in a cutscene whose timing the bot cannot see, and a
misfire meant receiving the wrong starter and burning the attempt.
A held direction needs no aim: it is already down whenever the game
gets round to reading it, and it survives the cursor being re-centred
partway through.

So the starter taken is the one at the held end of the row, and the
``starter`` setting is now only used to check what actually arrived.
Set ``soft_reset.hold_button`` to CircleLeft if the title acts on the
Circle Pad, DpadRight for the other end, or "" for no hold at all.

X/Y are the exception: their selection screen is read from RAM
(pokebot/xy_starter_screen.py). With ``starter`` set, the hold still
walks the player to the table, and when the screen comes up the bot
lets go, stops pressing A, and moves the cursor to that starter.

config.yaml soft_reset.trainer_name MUST match your in-game OT (it's
how the party is found). Defaults to games.DEFAULT_OT_NAME.
"""
from __future__ import annotations

import logging
import time

from ..citra_rpc import RPCError
from ..games import (DEFAULT_OT_NAME, starter_species, starter_spot,
                     starters_for)
from ..pk6_export import ensure_targets_dir, save_target_pk6
from ..platform_utils import focus_azahar
from ..xy_starter_screen import LOADING, STARTER_INDEX, focused_starter
from .observe import (get_party, broadcast_party, quick_get_party,
                       scan_nonparty, _first_party, _report_encounter)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Per-game starter input sequence
# ---------------------------------------------------------------------------

#: A presses, at the cadence the Celebi hunt settled on. The floor is
#: Azahar's: a key posted to its window is picked up when Qt next
#: drains its event queue, so a press held for less than one of those
#: can go down and come up inside a single polled frame and score no
#: press at all. 30 ms clears that and gives ~33 presses/second.
_PRESS_HOLD_S = 0.03
_PRESS_GAP_S = 0.0
_PRESS_HOLD_FLOOR = 0.01

#: Poll the party this often while spamming. The fast party check is a
#: 12 KB window — a dozen RPC round trips, against 30 ms for a press —
#: so checking every press would halve the press rate for nothing.
#: 0.15s bounds the overshoot to about five presses past the moment the
#: starter lands, which is what keeps the spam from running deep into
#: the nickname prompt.
_DETECT_EVERY_S = 0.15

#: Held down for the whole starter sequence, so the cursor sits on the
#: leftmost starter whenever the game gets round to reading the d-pad.
#: Set soft_reset.hold_button to "CircleLeft" if the title acts on the
#: Circle Pad instead, or to "" for no hold at all.
_HOLD_BUTTON = "DpadLeft"

#: X/Y: longest wait for the focus to move after a cursor tap. The wait
#: ends as soon as it moves, so it fits any emulator speed; re-reading
#: before the move lands would tap twice and overshoot.
_CURSOR_SETTLE_S = 1.0
#: X/Y: how long the selection screen may stay up with an unreadable
#: cursor before the bot gives up steering and presses A blind.
_SCREEN_READ_TIMEOUT_S = 5.0

#: Seconds of NO memory reads before the reset combo is sent.
#:
#: The mirror of the grace below, and the half that was still open.
#: Evaluating an attempt ends with a party scan, so reads were going out
#: right up to the instant L+R+Start landed — and Azahar services RPC on
#: its own thread, so a datagram sent a millisecond earlier can still be
#: mid-flight when the teardown begins. A grace AFTER the reset cannot
#: help with a read that already went out before it.
#:
#: Half a second is far longer than a loopback UDP queue needs to drain,
#: and it costs half a second per attempt.
_PRE_RESET_QUIET_S = 0.5

#: Seconds after a soft reset during which the bot reads NO memory.
#:
#: L+R+Start makes the game ask the 3DS to relaunch it, so Azahar spends
#: the next moment destroying the running process and building a new
#: one. Its RPC server holds a pointer to that process, and a ReadMemory
#: landing mid-teardown dereferences memory being freed. Windows
#: recorded four of those as 0xc0000005 access violations inside
#: azahar.exe, all in ONE fault bucket, at the same fault offset, on
#: both renderers — so it is this, not the graphics API.
#:
#: Pressing A through the boot logos is free and carries on throughout.
#: It is only the READING that waits.
_RELOAD_READ_GRACE_S = 4.0

#: Floor on how often the party is polled while waiting for the reload,
#: however fast the caller asks. The old loop read as fast as it could:
#: a twelve-read party scan every iteration, some 400 reads a second,
#: aimed at the emulator at the one moment it could least survive them.
_MIN_RELOAD_READ_GAP_S = 0.25

#: Shortest gap between soft resets.
#:
#: X/Y's L+R+Start is not a screen transition — the game asks the 3DS to
#: relaunch it, so Azahar tears the whole title down and rebuilds it:
#: ExHeader parse, Vulkan renderer re-init, pipeline and shader disk
#: caches reloaded, a 512 MB upload buffer allocated afresh. Measured 16
#: of those in 250 seconds once the attempt loop got fast, and Azahar
#: died partway through one of them — its log stops mid-line inside
#: vk_stream_buffer CreateBuffers.
#:
#: 0 keeps the reset rate uncapped. Raise it if Azahar keeps falling
#: over: it costs hunt speed and buys the emulator time to finish
#: rebuilding itself before being asked to do it again.
_RESET_COOLDOWN_S = 0.0


def _note_path(ctx, path) -> None:
    """Say so the FIRST time keypresses stop going where they should.

    ``tap`` has always returned which route it took — "postmessage",
    "pynput", "none" — and nothing ever looked. So when the route
    silently degraded, the mode simply pressed A into nowhere until its
    timeout, with no clue in the log as to why. "pynput" means the keys
    now go to whatever window is focused, which is how they end up
    typed into the launcher.
    """
    if path is None or path == getattr(ctx, "_last_input_path", None):
        return
    ctx._last_input_path = path
    if path == "postmessage":
        return
    if path == "none":
        log.error("  keypresses have NO route to Azahar — neither "
                  "PostMessage nor pynput is usable. Nothing is reaching "
                  "the game.")
    elif path == "refused":
        log.error("  keypresses are being REFUSED by Windows (Azahar is "
                  "running as administrator — see above). Nothing is "
                  "reaching the game.")
    elif path == "pynput":
        log.warning("  keypresses fell back to the global keyboard, which "
                    "goes to whatever window is FOCUSED rather than to "
                    "Azahar. If Azahar is not in front, they are landing "
                    "somewhere else — the launcher, most likely.")
    else:
        log.info(f"  input path: {path}")


def _focus_if_needed(ctx) -> None:
    """Bring Azahar forward ONLY when the keys would not land otherwise.

    This used to run unconditionally on every attempt and every reset,
    and it is not a cheap no-op. focus_azahar presses ALT globally,
    steals the foreground with AttachThreadInput, and synthesises a
    click into the MIDDLE of the Azahar window — which under mouse_mode
    "restore" physically moves the pointer, and which lands at or near
    the emulated touch screen. A call meant to make keypresses land
    could instead poke the game into a state the keypresses could not
    get it out of, once per reset, while yanking the cursor away from
    whatever the user was doing.

    PostMessage needs none of it, so when PostMessage is available this
    does nothing at all.
    """
    try:
        if not ctx.input.needs_focus():
            return
    except AttributeError:
        pass                      # older driver: keep the old behaviour
    log.info("  keypresses need Azahar focused — bringing it forward")
    try:
        focus_azahar()
    except Exception as exc:
        log.warning(f"  couldn't focus Azahar: {exc}")


def _warn_if_hotkey(button: str) -> None:
    """Say so when the button we are about to HOLD is an Azahar hotkey.

    Azahar binds Left and Right to Decrease/Increase Speed Limit out of
    the box, and CircleLeft IS the Left arrow. Holding it does not nudge
    a cursor — it walks the emulation speed down to nothing, silently,
    with nothing on screen looking wrong. Holding makes this far worse
    than tapping ever did, so it is worth a look at the real config
    rather than a guess.
    """
    try:
        from ..azahar_config import load_hotkeys, load_active_profile_binds
        from ..input_driver import KeyBinds
        binds = load_active_profile_binds() or {}
        # A button the profile has no keyboard key for is still pressed,
        # with the default key — and that key still fires its hotkey.
        key = binds.get(button) or getattr(KeyBinds(), button, None)
        if not key:
            return
        action = load_hotkeys().get(str(key).strip().lower())
        if action:
            log.warning(
                f"  {button} is bound to {key!r}, which Azahar also uses as "
                f"the hotkey for {action!r}. Holding it down will trigger "
                f"that, not move the cursor — rebind it in Azahar "
                f"(Emulation > Configure > Hotkeys) or use a different "
                f"soft_reset.hold_button.")
    except Exception as exc:
        log.debug(f"hotkey check skipped: {exc}")


def _wait_for_cursor_move(ctx, was: int) -> None:
    """Return once the X/Y focus is off ``was``, or after _CURSOR_SETTLE_S
    (a tap the screen did not take yet)."""
    until = time.monotonic() + _CURSOR_SETTLE_S
    while time.monotonic() < until and not ctx.should_stop():
        try:
            if focused_starter(ctx.rpc) != was:
                return
        except (RPCError, OSError):
            pass
        ctx._stop_evt.wait(0.01)


def _spam_a_until_received(ctx, hold: float, gap: float, timeout: float,
                           detect_cb, detect_every: float = _DETECT_EVERY_S,
                           hold_button: str = _HOLD_BUTTON,
                           starter_index=None) -> bool:
    """Hold Left and press A until something lands in the party.

    Replaces the old fixed, hand-timed sequence — 1x DpadLeft, 25x A,
    two cursor presses, then up to 30x B on one-second gaps, about a
    minute of pressing whose every step assumed the cutscene was where
    the timings said it would be.

    Left is HELD for the whole sequence rather than tapped. A tap only
    moves the cursor if it lands while the selection is actually up, so
    it has to be aimed at a moment in a cutscene whose timing the bot
    cannot see; holding needs no such aim, because the direction is
    already down whenever the game gets round to reading it. It also
    survives the cursor being re-centred partway through, which a tap
    fired earlier does not.

    Driven by the party rather than by a clock, exactly like the Celebi
    hunt: press, check, stop the moment a Pokemon appears. That is also
    what keeps the spam out of the nickname prompt, which comes AFTER
    the mon is added to the party — so detecting it promptly means the
    presses stop before the prompt matters.

    ``starter_index`` (X/Y) steers the selection screen from RAM instead:
    the hold is let go when the screen comes up, no A while it loads,
    then Left/Right until the focused starter is the wanted one, then A
    as before.
    """
    deadline = time.monotonic() + timeout
    started = time.monotonic()
    next_check = 0.0
    presses = 0
    steered = False             # the cursor has been read this attempt
    blind_after = None
    if hold_button:
        if ctx.input.hold(hold_button):
            log.info(f"  holding {hold_button} for the whole sequence")
        else:
            log.warning(f"  could not hold {hold_button} — the cursor may "
                        f"not reach the intended starter.")
    try:
        while not ctx.should_stop() and time.monotonic() < deadline:
            now = time.monotonic()
            if now >= next_check:
                next_check = now + detect_every
                if detect_cb():
                    elapsed = now - started
                    log.info(f"  received after {presses} A presses "
                             f"({presses / max(elapsed, 1e-9):.0f}/s, "
                             f"{elapsed:.1f}s)")
                    return True
            button = "A"
            if starter_index is not None:
                try:
                    at = focused_starter(ctx.rpc)
                except (RPCError, OSError):
                    at = None           # one dropped read; the next press re-reads
                if at is not None and hold_button:
                    # the hold walked us to the table; now it would push the cursor
                    ctx.input.release(hold_button)
                    hold_button = ""
                if at == LOADING and not steered:
                    blind_after = blind_after or now + _SCREEN_READ_TIMEOUT_S
                    if now < blind_after:
                        # an A now would take whichever starter is focused
                        ctx._stop_evt.wait(0.03)
                        continue
                    log.error("  the starter screen is up but its cursor "
                              "cannot be read; pressing A blind")
                    steered = True
                elif at is not None and at != LOADING:
                    if not steered:
                        log.info(f"  starter screen up, focus {at}, "
                                 f"steering to {starter_index}")
                        steered = True
                    if at != starter_index:
                        button = "DpadRight" if at < starter_index else "DpadLeft"
            _note_path(ctx, ctx.input.tap(button, hold_s=hold))
            if button != "A":
                _wait_for_cursor_move(ctx, at)
                continue
            presses += 1
            if gap:
                ctx._stop_evt.wait(gap)
        return False
    finally:
        # Always, on every path. A direction left latched in Azahar
        # outlives the bot process: the player takes back a game that
        # is still walking, and the next attempt starts with a key down
        # that nothing will ever release.
        if hold_button:
            ctx.input.release(hold_button)


# ---------------------------------------------------------------------------
# Reset
# ---------------------------------------------------------------------------

def _do_reset(ctx, post_wait: float, post_taps: int, post_gap: float):
    """L+R+Start to the title, wait out the boot logos, then mash A
    (title → Continue → save-data confirm → welcome dialog)."""
    ctx.input.soft_reset()
    ctx._stop_evt.wait(post_wait)
    try:
        focus_azahar()
    except Exception:
        pass
    for _ in range(post_taps):
        if ctx.should_stop():
            return
        ctx.input.tap("A", hold_s=0.05)
        ctx._stop_evt.wait(post_gap)


#: X/Y starters are ALWAYS received at Lv5. The byte at 0xEC of the
#: live party slot right after the cutscene is not yet the level field
#: (transitional state), so this is hardcoded rather than read — it
#: otherwise displays something like 84 or 48.
STARTER_LEVEL = 5


def _broadcast_candidate(ctx, attempt: int, pkm) -> None:
    """Put one received starter in the Recently Seen table."""
    ctx.dashboard.broadcast(
        "candidate", attempt=attempt,
        species=pkm.species, nickname=pkm.nickname,
        shiny=pkm.shiny, nature=pkm.nature, gender=pkm.gender,
        ivs=pkm.ivs, pid=pkm.pid, tsv=pkm.tsv, psv=pkm.psv,
        ability_id=pkm.ability_id, ability_num=pkm.ability_num,
        level=STARTER_LEVEL, moves=pkm.moves)


def _reset_until_party_empty(ctx, detect_cb, timeout: float,
                             hold: float = _PRESS_HOLD_S,
                             gap: float = _PRESS_GAP_S,
                             cooldown: float = _RESET_COOLDOWN_S,
                             last_reset: list | None = None,
                             grace: float = _RELOAD_READ_GRACE_S,
                             read_every: float = _DETECT_EVERY_S,
                             quiet: float = _PRE_RESET_QUIET_S) -> bool:
    """Soft-reset and start pressing A straight away.

    There is no wait for the boot logos. The old one was 12 seconds of
    doing nothing on the theory that a press during the Nintendo/Game
    Freak splash is wasted — but a wasted press costs 30ms and the wait
    cost 12 seconds of every single attempt. Pressing through the logos,
    the title and CONTINUE is the same A spam that then walks the
    cutscene, so the reset and the next attempt are one continuous
    stream of presses.

    The party emptying is still the proof that L+R+Start actually
    landed: if it never does, the reset did nothing and the caller
    stops rather than pressing on forever.
    """
    if cooldown and last_reset and last_reset[0]:
        waited = time.monotonic() - last_reset[0]
        if waited < cooldown:
            log.info(f"  waiting {cooldown - waited:.1f}s before the next "
                     f"reset (reset_cooldown)")
            ctx._stop_evt.wait(cooldown - waited)
            if ctx.should_stop():
                return False
    # Let the last reads drain before asking for the relaunch. The
    # caller has just finished evaluating an attempt, which ends in a
    # party scan; Azahar services RPC on its own thread, so a read sent
    # a moment ago can still be in flight when the teardown starts, and
    # no amount of grace afterwards helps with one already sent.
    if quiet:
        ctx._stop_evt.wait(quiet)
        if ctx.should_stop():
            return False
    if last_reset is not None:
        last_reset[:] = [time.monotonic()]
    ctx.input.soft_reset()
    _focus_if_needed(ctx)

    # Press straight away, but do NOT read memory yet — see
    # _RELOAD_READ_GRACE_S. Reading Azahar's memory while it tears the
    # title down is what has been crashing it.
    started = time.monotonic()
    deadline = started + timeout
    next_read = started + grace
    while not ctx.should_stop() and time.monotonic() < deadline:
        now = time.monotonic()
        if now >= next_read:
            next_read = now + max(read_every, _MIN_RELOAD_READ_GAP_S)
            if not detect_cb():
                return True
        _note_path(ctx, ctx.input.tap("A", hold_s=hold))
        if gap:
            ctx._stop_evt.wait(gap)
    return False


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def run(ctx):
    """Soft-reset entry point.

    Dispatches on ``config.soft_reset.target`` (set by the launcher's
    Target sub-dropdown or ``--soft-reset-target``):

      ``starters`` (default) — the full starter sequence below.
      ``snorlax``  — Route 7 sleeping Snorlax (foe-window detect).
      ``lapras``   — Route 12 Hiker gift Lapras (party-slot detect).

    Korrina's Lucario at the Tower of Mastery is SHINY-LOCKED in
    X/Y (its PID is set by the cutscene script, not rolled), so
    there's no point soft-resetting it — that target has been
    removed from the dropdown.
    """
    ensure_targets_dir()
    # Wipe any cached party signature so the FIRST broadcast_party
    # call inside the chosen sub-mode pushes the current in-game
    # party to the launcher's strip. Without this, the strip can
    # stay frozen on whatever party the previous run last broadcast
    # (broadcast_party suppresses identical-sig writes).
    if hasattr(ctx, "_party_sig"):
        ctx._party_sig = None
    cfg = ctx.config.get("soft_reset", {}) or {}
    target = str(cfg.get("target", "starters")).lower()
    if target == "starters":
        return _run_starters(ctx, cfg)
    if target == "snorlax":
        return _run_snorlax(ctx, cfg)
    if target == "lapras":
        return _run_lapras(ctx, cfg)
    return _run_stub(ctx, target)


def _run_stub(ctx, name: str) -> None:
    """Placeholder for the X/Y legendary / gift soft-resets. The button
    sequence will be filled in per target as it's user-verified; for
    now we just stop cleanly with a clear log line so the launcher
    doesn't sit there appearing to run."""
    log.info(f"Mode: soft_reset → {name}")
    log.warning(f"  Soft-reset sequence for {name.title()} is not "
                f"implemented yet.")
    log.info("  Add the per-target sequence in pokebot/modes/"
             "soft_reset.py to enable. Stopping.")
    ctx.request_stop(f"{name} stub")


def _run_snorlax(ctx, cfg):
    """Snorlax soft-reset (X/Y, Route 7 bridge).

    Player setup (one-time, before starting the bot):
      1. Retrieve the Poké Flute from the Pokémon Café in Lumiose,
         say NO when the woman offers the choice (so the flute is
         in your bag).
      2. Stand directly south of the sleeping Snorlax on the wooden
         bridge of Route 7, facing it. SAVE the game here — each
         soft-reset returns the player to the save spot.

    Per attempt the bot:
      1. Mashes A — playing the Poké Flute wakes Snorlax and starts
         the wild battle.
      2. Polls the foe window between A presses; the moment a new
         (never-baseline) PK6 appears it's the wild Snorlax.
      3. Target hit (shiny / matches target rules) → stop + alert +
         save .pk6. Miss → L+R+Start and repeat.
    """
    log.info("Mode: soft_reset → Snorlax (Route 7 bridge)")
    log.info("  Setup: Poké Flute in bag · standing on bridge facing "
             "the sleeping Snorlax · game saved here.")

    o = ctx.game.offsets
    foe_base = o.foe_base
    foe_len = getattr(o, "foe_scan_len", 0) or 0x20000
    party_base = o.party_base
    party_stride = o.party_stride or 484
    player_ot = cfg.get("trainer_name", DEFAULT_OT_NAME)
    post_reset = float(cfg.get("post_reset_wait", 3.5))
    post_reset_taps = int(cfg.get("post_reset_taps", 4))
    post_reset_gap = float(cfg.get("post_reset_gap", 0.6))
    a_gap = float(cfg.get("snorlax_a_gap", 0.4))
    a_max = int(cfg.get("snorlax_a_max", 60))
    if not foe_base:
        log.error("foe_base not configured (X/Y: 0x08800000); aborting.")
        return

    try:
        focus_azahar()
    except Exception:
        pass

    player_ot = _first_party(ctx, party_base, party_stride, player_ot)[1]
    attempt = 0
    while not ctx.should_stop():
        attempt += 1
        log.info(f"Snorlax attempt #{attempt}")
        ctx.dashboard.broadcast("soft_reset_attempt", count=attempt)
        try:
            focus_azahar()
        except Exception:
            pass

        # Refresh party so the baseline scan excludes the player's
        # own mons from "new wild" detection.
        party = get_party(ctx, party_base, party_stride, player_ot)
        party_keys = broadcast_party(ctx, party)

        # Baseline non-party PK6 — a wild left over from the last
        # attempt (or a stale battle copy) lives here; only a KEY not
        # in this set counts as the newly-woken Snorlax.
        baseline = {p.encryption_key for _, p in
                    scan_nonparty(ctx, foe_base, foe_len, party_keys)}

        # Mash A, poll the foe window between each press.
        wild = None
        for i in range(a_max):
            if ctx.should_stop():
                return
            ctx.input.tap("A", hold_s=0.05)
            ctx._stop_evt.wait(a_gap)
            cands = scan_nonparty(ctx, foe_base, foe_len, party_keys)
            new = sorted(
                ((a, p) for a, p in cands
                 if p.encryption_key not in baseline),
                key=lambda ap: ap[0])
            if new:
                wild = new[0]
                log.info(f"  Snorlax detected after {i + 1} A "
                         f"press(es).")
                break

        if wild is None:
            log.warning(f"  attempt {attempt}: no encounter after "
                        f"{a_max} A presses. Check you're on the "
                        f"bridge facing Snorlax. Resetting.")
            ctx.dashboard.broadcast(
                "read_failure", attempt=attempt,
                reason="no foe after A-mash")
            _do_reset(ctx, post_reset, post_reset_taps, post_reset_gap)
            continue

        addr, pkm = wild
        _report_encounter(ctx, pkm, addr, attempt, "snorlax-A")

        is_target = bool(
            pkm.shiny or (ctx.target and ctx.target.matches(pkm)))
        if is_target:
            save_target_pk6(ctx, addr, pkm,
                            "shiny" if pkm.shiny else "snorlax")
            reason = (ctx.target.describe(pkm) if (ctx.target
                      and ctx.target.matches(pkm)) else "shiny Snorlax")
            bar = "*" * 30
            for line in (
                bar, f"  TARGET — attempt #{attempt}: {reason}",
                "  Bot STOPPED — battle left on screen. Catch it!",
                bar):
                log.info(line)
            ctx.dashboard.broadcast(
                "target_hit", attempt=attempt, count=attempt,
                reason=reason, species=pkm.species, shiny=pkm.shiny,
                nature=pkm.nature, ivs=pkm.ivs)
            ctx.request_stop("target hit")
            return

        _do_reset(ctx, post_reset, post_reset_taps, post_reset_gap)

    log.info(f"Snorlax soft-reset stopped after {attempt} attempt(s).")


def _run_lapras(ctx, cfg):
    """Lapras soft-reset (X/Y, Route 12 Hiker gift).

    Player setup (one-time, before starting the bot):
      1. Make sure your party has at least one OPEN slot.
      2. Walk up to the Hiker NPC on Route 12 (the one standing by
         the route sign — see the screenshot in the tutorial). Stand
         directly in front of him, facing him.
      3. SAVE the game here. Every reset returns the player to this
         spot with the Hiker still waiting to offer Lapras.

    Per attempt the bot:
      1. Logs the party AT START (baseline) — raw scan with
         addresses so any off-grid records show up too.
      2. Runs the full 6 A → 6 B sequence (1-second intervals) end
         to end without mid-sequence polling. A's accept Lapras and
         clear "received" text; B's decline the nickname prompt and
         dismiss the trailing dialog.
      3. Waits a short settle so the final dialog frame resolves
         and the new PK6 finishes writing to RAM.
      4. Logs the party AFTER (raw scan with addresses).
      5. Finds the new-key record (the gift mon by construction)
         and evaluates: target hit → stop + save .pk6; miss → reset.
    """
    LAPRAS_SPECIES = 131
    log.info("Mode: soft_reset → Lapras (Route 12 Hiker)")
    log.info("  Setup: party has open slot · standing in front of "
             "the Route 12 Hiker · game saved here.")

    player_ot = cfg.get("trainer_name", DEFAULT_OT_NAME)
    post_reset = float(cfg.get("post_reset_wait", 3.5))
    post_reset_taps = int(cfg.get("post_reset_taps", 4))
    post_reset_gap = float(cfg.get("post_reset_gap", 0.6))
    press_gap = float(cfg.get("lapras_press_gap", 1.0))
    settle = float(cfg.get("lapras_settle", 1.5))
    PATTERN = ["A"] * 6 + ["B"] * 6
    party_base = ctx.game.offsets.party_base
    party_stride = ctx.game.offsets.party_stride or 484

    try:
        focus_azahar()
    except Exception:
        pass

    attempt = 0
    while not ctx.should_stop():
        attempt += 1
        log.info(f"Lapras attempt #{attempt}")
        ctx.dashboard.broadcast("soft_reset_attempt", count=attempt)
        try:
            focus_azahar()
        except Exception:
            pass

        # 1. BASELINE — snapshot + log the party BEFORE the sequence.
        # Invalidate the cached party window first so the scan
        # re-locates the party from scratch each attempt. A gift mon
        # can land in a live-party buffer that doesn't overlap the
        # save-block cluster the cache was anchored on; the END scan
        # below needs the broader view to spot it, and starting from
        # a fresh cache here keeps START and END comparable.
        if hasattr(ctx, "_party_win"):
            ctx._party_win = None
        baseline_disp = get_party(ctx, party_base, party_stride,
                                  player_ot)
        if baseline_disp:
            broadcast_party(ctx, baseline_disp)
        if hasattr(ctx, "_party_win"):
            ctx._party_win = None
        baseline = get_party(ctx, party_base, party_stride, player_ot,
                             contiguous=False)
        if baseline:
            log.info(
                f"  party at sequence START ({len(baseline)} PK6): "
                + ", ".join(
                    f"#{p.species}@"
                    f"{getattr(p, 'source_address', 0):#010x}"
                    for p in baseline))
        else:
            log.warning("  baseline scan returned 0 PK6 — "
                        "trainer_name mismatch or party_base "
                        "unlocated.")
        baseline_keys = {p.encryption_key for p in baseline}

        # 2. SEQUENCE — full 6 A + 6 B at press_gap intervals, end to
        # end. No mid-sequence polling: we want the dialog to finish
        # cleanly, then read the result once.
        for btn in PATTERN:
            if ctx.should_stop():
                return
            ctx.input.tap(btn, hold_s=0.05)
            ctx._stop_evt.wait(press_gap)

        # 3. SETTLE — let the final B-clear text finish and any
        # remaining PK6 writes flush before we read.
        ctx._stop_evt.wait(settle)

        # 4. FINAL — snapshot + log the party AFTER the sequence.
        # Invalidate the cached window AGAIN before re-scanning so a
        # broad scan runs (gift mons can land outside the baseline
        # cache).
        if hasattr(ctx, "_party_win"):
            ctx._party_win = None
        final = get_party(ctx, party_base, party_stride, player_ot,
                          contiguous=False)
        log.info(
            f"  party at sequence END ({len(final)} PK6): "
            + (", ".join(
                f"#{p.species}@"
                f"{getattr(p, 'source_address', 0):#010x}"
                for p in final) if final else "(empty)"))
        # New mons = anything in the final scan whose key wasn't in
        # the baseline. By construction that's just the gift Lapras.
        new_mons = [p for p in final
                    if p.encryption_key not in baseline_keys]

        # Gift Lapras is fixed at Lv30 — override unconditionally
        # so the strip + candidate broadcast both show 30 regardless
        # of whether the live record we found has party stats yet
        # (the box-format scan finds the gift before the party-stats
        # block is initialized, leaving p.party=None and the UI
        # displaying "?"). Synthesize a minimal party dict in that
        # case; the other party fields (HP/Atk/etc.) don't matter
        # for soft-reset reporting.
        LAPRAS_GIFT_LEVEL = 30
        for p in new_mons:
            if p.species != LAPRAS_SPECIES:
                continue
            base = p.party or {}
            p.party = {**base, "level": LAPRAS_GIFT_LEVEL}

        # Strip = filtered save-block party (clean, no box ghosts)
        # PLUS any new-key record (the gift mon, wherever it lives
        # in RAM).
        if hasattr(ctx, "_party_win"):
            ctx._party_win = None
        clean_party = get_party(ctx, party_base, party_stride,
                                player_ot)
        strip = (list(clean_party) + new_mons)[:6]
        if strip:
            broadcast_party(ctx, strip)

        # 5. EVALUATE — first new-key record is the gift mon. By
        # construction (the Hiker's dialog is the only source of a
        # new key during the sequence), this is the Lapras.
        new_pkm = new_mons[0] if new_mons else None

        if new_pkm is None:
            log.warning(f"  attempt {attempt}: no new Pokémon in "
                        f"party after sequence. Check that you're "
                        f"in front of the Hiker with an open slot. "
                        f"Resetting.")
            ctx.dashboard.broadcast(
                "read_failure", attempt=attempt,
                reason="no new mon in party after sequence")
            _do_reset(ctx, post_reset, post_reset_taps, post_reset_gap)
            continue
        if new_pkm.species != LAPRAS_SPECIES:
            log.info(f"  new Pokémon is #{new_pkm.species}, not "
                     f"Lapras (#131) — evaluating anyway.")

        pkm = new_pkm
        ctx.dashboard.broadcast(
            "candidate", attempt=attempt,
            species=pkm.species, nickname=pkm.nickname,
            shiny=pkm.shiny, nature=pkm.nature, gender=pkm.gender,
            ivs=pkm.ivs, pid=pkm.pid, tsv=pkm.tsv, psv=pkm.psv,
            ability_id=pkm.ability_id, ability_num=pkm.ability_num,
            level=(pkm.party or {}).get("level"),
            moves=pkm.moves)
        log.info(f"  new mon: #{pkm.species} {pkm.nickname or ''} "
                 f"{'★SHINY★ ' if pkm.shiny else ''}"
                 f"nature={pkm.nature} IVs={pkm.ivs} "
                 f"PID={pkm.pid:08X} PSV={pkm.psv} TSV={pkm.tsv}")
        # Diagnostic — if two consecutive attempts log the SAME
        # source_address + SAME enc_key, the bot's reading the
        # exact same RAM bytes both times and the game's gift
        # generator is reusing the buffer (so the IV pattern
        # really is fixed). If addresses differ but IVs match,
        # the game has a fixed IV spread for this gift. If
        # addresses match but PIDs/IVs differ, the buffer is being
        # rewritten between reads.
        addr_log = getattr(pkm, "source_address", 0)
        log.info(f"  diag: addr={addr_log:#010x} "
                 f"enc_key={pkm.encryption_key:08X} "
                 f"nature_id={pkm.nature_id} "
                 f"ivs_word={(pkm.ivs['HP'] | pkm.ivs['Atk']<<5 | pkm.ivs['Def']<<10 | pkm.ivs['Spe']<<15 | pkm.ivs['SpA']<<20 | pkm.ivs['SpD']<<25):08X}")

        is_target = bool(
            pkm.shiny or (ctx.target and ctx.target.matches(pkm)))
        if is_target:
            addr = getattr(pkm, "source_address", None)
            if addr is not None:
                save_target_pk6(ctx, addr, pkm,
                                "shiny" if pkm.shiny else "lapras")
            reason = (ctx.target.describe(pkm) if (ctx.target
                      and ctx.target.matches(pkm))
                      else "shiny Lapras")
            bar = "*" * 30
            for line in (
                bar, f"  TARGET — attempt #{attempt}: {reason}",
                "  Bot STOPPED — it's in your party. Decline the "
                "nickname (B) and go SAVE!",
                bar):
                log.info(line)
            ctx.dashboard.broadcast(
                "target_hit", attempt=attempt, count=attempt,
                reason=reason, species=pkm.species, shiny=pkm.shiny,
                nature=pkm.nature, ivs=pkm.ivs)
            ctx.request_stop("target hit")
            return

        _do_reset(ctx, post_reset, post_reset_taps, post_reset_gap)

    log.info(f"Lapras soft-reset stopped after {attempt} attempt(s).")


def _run_starters(ctx, cfg):
    log.info("Mode: soft_reset (starter)")
    _focus_if_needed(ctx)

    player_ot = cfg.get("trainer_name", DEFAULT_OT_NAME)
    press_hold = float(cfg.get("press_hold", _PRESS_HOLD_S))
    press_gap = float(cfg.get("press_interval", _PRESS_GAP_S))
    detect_every = float(cfg.get("detect_every", _DETECT_EVERY_S))
    reset_cooldown = float(cfg.get("reset_cooldown", _RESET_COOLDOWN_S))
    reload_grace = float(cfg.get("reload_read_grace", _RELOAD_READ_GRACE_S))
    pre_reset_quiet = float(cfg.get("pre_reset_quiet", _PRE_RESET_QUIET_S))
    hold_button = str(cfg.get("hold_button", _HOLD_BUTTON) or "")
    # X/Y steer their selection screen from RAM. The hold still walks the
    # player to the table and is let go when the screen comes up.
    starter_index = (STARTER_INDEX.get(str(cfg.get("starter") or "").lower())
                     if ctx.game.key in ("X-USA", "Y-USA") else None)
    if starter_index is not None:
        for button in ("DpadLeft", "DpadRight"):
            _warn_if_hotkey(button)
    if hold_button:
        from ..input_driver import BUTTON_NAMES
        if hold_button not in BUTTON_NAMES:
            log.error(f"  soft_reset.hold_button {hold_button!r} is not a "
                      f"button name; known: {', '.join(sorted(BUTTON_NAMES))}")
            ctx.request_stop(f"unknown hold_button {hold_button!r}")
            return
        _warn_if_hotkey(hold_button)
    if reset_cooldown:
        log.info(f"  reset_cooldown {reset_cooldown:.1f}s — each soft reset "
                 f"makes Azahar relaunch the whole title, so this caps how "
                 f"often it has to.")
    # The cutscene has its own unskippable animations, so this bounds
    # a stuck attempt rather than pacing a working one.
    receive_timeout = float(cfg.get("receive_timeout", 180.0))
    reset_timeout = float(cfg.get("reset_timeout", 30.0))
    starter_name = cfg.get("starter")
    # How long to wait for the starter to show up in the party after
    # the input sequence before declaring the attempt a miss.
    detect_tries = int(cfg.get("detect_tries", 12))
    detect_gap = float(cfg.get("detect_gap", 1.5))

    if press_hold < _PRESS_HOLD_FLOOR:
        log.warning(f"  press_hold {press_hold:.3f}s is below "
                    f"{_PRESS_HOLD_FLOOR:.3f}s — Azahar may see the key go "
                    f"down and up inside one polled frame and score no "
                    f"press at all. Raise it if attempts start timing out.")
    log.info(f"  A presses: {press_hold * 1000:.0f}ms hold"
             + (f" + {press_gap * 1000:.0f}ms gap" if press_gap else "")
             + f"  (~{1 / max(press_hold + press_gap, 1e-9):.0f}/s)")
    party_base = ctx.game.offsets.party_base
    party_stride = ctx.game.offsets.party_stride or 484

    # Map ALL three starters for the chosen game — used for the
    # species gate, and logged so it's clear the script handles
    # Chespin / Fennekin / Froakie (not just Fennekin).
    all_starters = starters_for(ctx.game.key) or {}
    log.info(f"  {ctx.game.key} starters: " + ", ".join(
        f"{n.title()}=#{i}" for n, i in all_starters.items()) or "(none)")

    starter_id = None
    if starter_name:
        starter_id = starter_species(ctx.game.key, str(starter_name))
        if starter_id:
            log.info(f"  hunting {starter_name.title()} "
                     f"(species #{starter_id}); OT {player_ot!r}")
        else:
            log.warning(f"  unknown starter {starter_name!r} for "
                        f"{ctx.game.key}; known: "
                        f"{list(all_starters)}")
    if hold_button and starter_index is not None:
        log.info(f"  {hold_button} is held until the selection screen comes "
                 f"up, then let go.")
    elif hold_button:
        log.info(f"  {hold_button} is HELD for the whole sequence, so the "
                 f"starter taken is the one at that end of the row.")
    if starter_index is not None:
        log.info("  The starter is picked on the selection screen, read "
                 "from RAM.")
    elif starter_id is None:
        log.info("  No starter configured — whatever arrives is evaluated, "
                 "and the species can be changed in PKHeX afterwards.")
    elif not hold_button:
        log.info("  No directional hold: whichever starter is under the "
                 "default cursor is the one taken.")
    log.info("  Stopping on: " + ("the configured target filter"
                                  if (ctx.target and ctx.target.rules)
                                  else "SHINY"))

    # An attempt is "party empty -> press A -> party has one". Starting
    # with a mon already there means the save is not where the hunt
    # expects, and the bot would call it a fresh catch every attempt
    # without pressing anything.
    def _party_has_mon() -> bool:
        return bool(quick_get_party(ctx, player_ot))

    if _party_has_mon():
        log.error("Your party already has a Pokemon. This mode expects a "
                  f"save made at {starter_spot(ctx.game.key)} with an EMPTY "
                  "party — otherwise it cannot tell a new starter from "
                  "the one already there. Stopping.")
        ctx.dashboard.broadcast("read_failure",
                                reason="party not empty at start")
        ctx.request_stop("party not empty at start")
        return

    _last_reset: list = [0.0]

    def _reset_or_stop() -> bool:
        """Reset and confirm it took, or stop the hunt saying so."""
        if _reset_until_party_empty(ctx, _party_has_mon, reset_timeout,
                                    press_hold, press_gap,
                                    reset_cooldown, _last_reset,
                                    reload_grace, detect_every,
                                    pre_reset_quiet):
            return True
        if ctx.should_stop():
            return False
        log.error(f"  the starter never left the party, so L+R+Start did "
                  f"not register within {reset_timeout:.0f}s. Stopping "
                  f"rather than pressing on forever waiting for a starter "
                  f"that is already there.")
        ctx.dashboard.broadcast("read_failure",
                                reason="soft reset did not register")
        ctx.request_stop("soft reset did not register")
        return False

    attempt = 0
    while not ctx.should_stop():
        attempt += 1
        log.info(f"Soft reset attempt #{attempt}")
        ctx.dashboard.broadcast("soft_reset_attempt", count=attempt)
        _focus_if_needed(ctx)

        # 1. Press A until something lands in the party.
        #
        # Deliberately NOT gated on species: the wrong starter still
        # ends the pressing, and the species check below reports it
        # properly. Waiting for the right one instead would keep
        # mashing A deep into the nickname keyboard.
        if not _spam_a_until_received(ctx, press_hold, press_gap,
                                      receive_timeout, _party_has_mon,
                                      detect_every, hold_button,
                                      starter_index):
            if ctx.should_stop():
                return
            log.error(f"  nothing reached the party in "
                      f"{receive_timeout:.0f}s of A presses. Either the "
                      f"save is not at {starter_spot(ctx.game.key)}, your "
                      f"in-game name is not {player_ot!r} (Trainer name in "
                      f"the launcher), or Azahar is not receiving input — "
                      f"run scripts/test_input.py to check that.")
            ctx.dashboard.broadcast(
                "read_failure", attempt=attempt,
                reason="no starter received from A presses")
            ctx.request_stop("no starter received — check input and save")
            return

        # 2. Detect the received starter by content (relocation-proof;
        #    no offsets needed). Exit as soon as ANY mon lands in the
        #    party — the species check happens next so a wrong-cursor
        #    pickup is logged clearly instead of timing out.
        pkm = None
        for _ in range(detect_tries):
            if ctx.should_stop():
                return
            party = get_party(ctx, party_base, party_stride, player_ot)
            if party:
                broadcast_party(ctx, party)
                pkm = party[0]
                break
            ctx._stop_evt.wait(detect_gap)

        if pkm is None:
            log.warning(f"  attempt {attempt}: nothing in the party "
                        f"after the sequence (cursor likely missed or "
                        f"save isn't in front of the table). Resetting.")
            ctx.dashboard.broadcast(
                "read_failure", attempt=attempt,
                reason="no party member after sequence")
            if not _reset_or_stop():
                return
            continue

        # Species gate — resets when the cursor landed on the wrong
        # starter (e.g. Fennekin when Chespin was requested).
        #
        # It NEVER discards a target. The gate used to run before the
        # target check, so a hunt configured for Chespin would have
        # soft-reset a shiny Fennekin — thrown away the one outcome the
        # whole hunt exists to find, on a species mismatch that PKHeX
        # fixes in ten seconds. Species is a preference; a shiny is the
        # point. So the target check comes first now, and a wrong-
        # species target stops the bot with the mismatch called out.
        #
        # The row goes to the table FIRST either way. A rejected starter
        # is still a Pokémon that was seen, and hiding it made Recently
        # Seen sit empty through a whole run of attempts that were each
        # finding a real Fennekin — which reads as "the table is broken"
        # rather than "the cursor is not moving".
        if pkm.party:
            pkm.party = {**pkm.party, "level": STARTER_LEVEL}
        _broadcast_candidate(ctx, attempt, pkm)

        wrong_species = (starter_id is not None
                         and pkm.species != starter_id)
        has_rules = bool(ctx.target and ctx.target.rules)
        # With no filter configured, SHINY is the criterion.
        #
        # It used to be "the species you picked", which was fine while a
        # dropdown always supplied one. That dropdown is gone — the bot
        # holds a direction and takes whatever is at that end of the row
        # — so the old fallback would now be false on every attempt and
        # the hunt would reset for ever without recognising a win.
        is_target = (ctx.target.matches(pkm) if has_rules
                     else bool(pkm.shiny))

        if wrong_species and not is_target:
            got = next((n for n, i in all_starters.items()
                        if i == pkm.species), f"#{pkm.species}")
            log.warning(f"  attempt {attempt}: WRONG starter — got "
                        f"{got.title()} (#{pkm.species}), wanted "
                        f"{starter_name.title()} (#{starter_id}). "
                        f"The cursor is not reaching it; resetting.")
            ctx.dashboard.broadcast(
                "read_failure", attempt=attempt,
                reason=f"wrong starter (got #{pkm.species}, "
                       f"wanted #{starter_id})")
            if not _reset_or_stop():
                return
            continue

        # 3. Report + evaluate. X/Y starters are ALWAYS received at
        # Lv5 — the byte at 0xEC of the live party slot right after
        # the cutscene isn't yet the level field (transitional state),
        # so STARTER_LEVEL is used rather than the read value, which
        # displays as something like 84 or 48.
        try:
            broadcast_party(ctx, [pkm])
        except Exception:
            pass
        log.info(f"  starter: #{pkm.species} {pkm.nickname or ''} "
                 f"Lv{STARTER_LEVEL} "
                 f"{'★SHINY★ ' if pkm.shiny else ''}"
                 f"nature={pkm.nature} IVs={pkm.ivs} "
                 f"PID={pkm.pid:08X} PSV={pkm.psv} TSV={pkm.tsv}")

        if is_target:
            # Without a filter the criterion is shininess, so say that.
            # "starter #653" was accurate back when the criterion was the
            # species from the dropdown; it now labels the one event the
            # whole hunt exists for as though it were routine.
            reason = (ctx.target.describe(pkm) if has_rules
                      else ("SHINY" if pkm.shiny
                            else f"starter #{pkm.species}"))
            addr = getattr(pkm, "source_address", None)
            if addr is not None:
                save_target_pk6(ctx, addr, pkm,
                                "shiny" if pkm.shiny else "starter")
            bar = "*" * 30
            lines = [bar, f"  TARGET — attempt #{attempt}: {reason}"]
            if wrong_species:
                got = next((n for n, i in all_starters.items()
                            if i == pkm.species), f"#{pkm.species}")
                lines += [
                    f"  It is {got.title()} (#{pkm.species}), not the "
                    f"{starter_name.title()} you picked —",
                    "  kept anyway rather than reset away. Change the "
                    "species in PKHeX.",
                ]
            lines += ["  Bot STOPPED — it's in your party. Go SAVE!", bar]
            for line in lines:
                log.info(line)
            ctx.dashboard.broadcast(
                "target_hit", attempt=attempt, count=attempt,
                reason=reason, species=pkm.species, shiny=pkm.shiny,
                nature=pkm.nature, ivs=pkm.ivs)
            ctx.request_stop("target hit")
            return

        if not _reset_or_stop():
                return
