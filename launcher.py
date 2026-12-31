"""
pokebot-3ds launcher.

Run this single file to get started:
    python launcher.py

It will:
  1. Check Python version (3.8+ required).
  2. Auto-install any missing packages from requirements.txt.
  3. Open a GUI to configure and start the bot.
  4. Stream bot output into the log panel.
  5. Let you open the dashboard in your browser.
"""
from __future__ import annotations

import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).parent

# Encounter stats persisted between sessions:
#   total = every wild ever seen by this install
#   phase = encounters since the last shiny/target (a "phase" in
#           shiny-hunting parlance); resets to 0 on a target hit.
_STATS_FILE = ROOT / ".pokebot_stats.json"

#: Label for "don't pin a window", and the scope of the stats file.
#: Two launchers driving two emulators are two separate processes
#: writing this file, so an unscoped path means each one's totals
#: clobber the other's. Scoping by the chosen window keeps them apart
#: while leaving the single-instance path on the original file.
_AUTO_WINDOW = "Auto — first Azahar found"
_stats_scope: str = ""


def _slug(text: str) -> str:
    keep = [c if (c.isalnum() or c in "-_") else "_" for c in (text or "")]
    return "".join(keep).strip("_")[:48]


def set_stats_scope(name: str) -> None:
    """Point the stats file at a per-instance path (or back to shared)."""
    global _stats_scope
    _stats_scope = _slug(name)


def _stats_path() -> Path:
    if not _stats_scope:
        return _STATS_FILE
    return ROOT / f".pokebot_stats_{_stats_scope}.json"


#: Bumped when a stored field changes meaning, so the old value can be
#: discarded rather than silently compared against a different metric.
_STATS_VERSION = 2

_STATS_DEFAULT = {
    "version": _STATS_VERSION,
    "total": 0,
    "phase": 0,
    "shinies": 0,            # lifetime shiny-encounter count
    # Closest this phase has come to a shiny: min(psv ^ tsv), where
    # anything under 16 IS shiny. Version 1 stored the lowest bare PSV,
    # which says nothing about closeness — a Pokemon is shiny when its
    # PSV is near YOUR TSV, not when it is near zero.
    "phase_best_sv": None,
    "phase_best_iv": None,   # highest IV-sum seen this phase
    "last_phase": None,      # length of the most recently closed phase
    "shiny_log": [],         # newest first: {species, phase, at}
}

#: Recent shinies kept for the stream overlay.
_SHINY_LOG_LEN = 6

#: Full odds, the rate for a starter. shortcut: the Shiny Charm, Masuda
#: and chaining raise it; take it from the hunt once the launcher knows.
_SHINY_ODDS = 1 / 4096
#: Encounters at which a phase passes even odds of having found a shiny.
_HALF_ODDS_AT = math.ceil(math.log(0.5) / math.log(1 - _SHINY_ODDS))


def _phase_metrics(stats: dict) -> dict:
    """Average phase and the chance of a shiny by now.

    Every encounter outside the open phase belongs to a finished one, so
    the average phase is (total - phase) / shinies."""
    phase = int(stats.get("phase", 0))
    shinies = int(stats.get("shinies", 0))
    finished = int(stats.get("total", 0)) - phase
    return {"avg_phase": round(finished / shinies) if shinies else None,
            "chance": 1 - (1 - _SHINY_ODDS) ** phase}


def _species_name(species_id: int) -> str:
    """Name from the sprite cache (filled as sprites load), never the
    network; '#653' until the species has been seen once."""
    try:
        from pokebot.sprites import _load_name_cache
        slug = _load_name_cache().get(str(species_id))
    except Exception:
        slug = None
    return slug.title() if slug else f"#{species_id}"


def _sprite_urls(species_id: int, shiny: bool) -> tuple[str, str]:
    """(animated Showdown sprite, static PokeAPI fallback)."""
    still = ("https://raw.githubusercontent.com/PokeAPI/sprites/master/"
             "sprites/pokemon/versions/generation-vi/x-y/"
             f"{'shiny/' if shiny else ''}{species_id}.png")
    name = _species_name(species_id)
    if name.startswith("#"):
        return still, still
    folder = "ani-shiny" if shiny else "ani"
    return (f"https://play.pokemonshowdown.com/sprites/{folder}/"
            f"{name.lower()}.gif", still)


def _overlay_state(stats: dict, last: dict | None) -> dict:
    """What the stream overlay shows; ``last`` is the latest encounter
    with the launcher's receive time in ``_at``."""
    def mon(species: int, shiny: bool) -> dict:
        sprite, fallback = _sprite_urls(species, shiny)
        return {"species": species, "name": _species_name(species),
                "shiny": shiny, "sprite": sprite, "fallback": fallback}

    m = _phase_metrics(stats)
    state = {"phase": stats["phase"], "chance": m["chance"],
             "half_odds_at": _HALF_ODDS_AT, "avg_phase": m["avg_phase"],
             "last_phase": stats.get("last_phase"),
             "shinies": stats.get("shinies", 0), "total": stats["total"],
             "recent": [dict(mon(e["species"], True), phase=e["phase"])
                        for e in stats.get("shiny_log", [])],
             "last": None}
    if last and last.get("species"):
        ivs = last.get("ivs") or {}
        state["last"] = dict(
            mon(int(last["species"]), bool(last.get("shiny"))),
            nature=last.get("nature") or "", at=last.get("_at", 0),
            ivs=[ivs.get(k) for k in _RecentlySeen._IV_ORDER] if ivs else None)
    return state


def _load_stats() -> dict:
    s = dict(_STATS_DEFAULT)
    try:
        import json as _j
        d = _j.loads(_stats_path().read_text())
        s["total"] = int(d.get("total", 0))
        s["phase"] = int(d.get("phase", 0))
        s["shinies"] = int(d.get("shinies", 0))
        biv = d.get("phase_best_iv")
        s["phase_best_iv"] = int(biv) if biv is not None else None
        last = d.get("last_phase")
        s["last_phase"] = int(last) if last is not None else None
        try:            # a bad entry must not cost the counters above
            s["shiny_log"] = [
                {"species": int(e["species"]), "phase": int(e["phase"]),
                 "at": float(e.get("at", 0))}
                for e in (d.get("shiny_log") or [])[:_SHINY_LOG_LEN]]
        except (TypeError, KeyError, ValueError):
            s["shiny_log"] = []

        # phase_best_sv changed meaning in v2 (bare PSV -> psv ^ tsv).
        # The two are not comparable, and an old small PSV would sit
        # there unbeatable forever, so drop it and start measuring
        # again from this phase.
        if int(d.get("version", 1)) >= 2:
            bsv = d.get("phase_best_sv")
            s["phase_best_sv"] = int(bsv) if bsv is not None else None
        else:
            s["phase_best_sv"] = None
    except Exception:
        return dict(_STATS_DEFAULT)
    return s


#: Set POKEBOT_STATS_RO=1 to make stats read-only for this process.
#:
#: add_pokemon() persists on every call, so ANY script that builds an
#: _App — a screenshot harness, a benchmark — silently rewrites the
#: user's real lifetime counters, and a synthetic shiny row even resets
#: their phase. Tests redirect the path; this is the blunt switch for
#: everything else.
def _stats_read_only() -> bool:
    import os
    return os.environ.get("POKEBOT_STATS_RO", "") not in ("", "0")


def _save_stats(stats: dict) -> None:
    if _stats_read_only():
        return
    try:
        import json as _j
        _stats_path().write_text(
            _j.dumps({**stats, "version": _STATS_VERSION}))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Step 1 — Python version gate (before anything else)
# ---------------------------------------------------------------------------

if sys.version_info < (3, 8):
    print(f"Python 3.8+ is required. You have {sys.version}. "
          "Download the latest Python from https://python.org")
    sys.exit(1)


# ---------------------------------------------------------------------------
# Step 2 — Auto-install missing packages
# ---------------------------------------------------------------------------

def _pip_install(*pkgs: str) -> None:
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "--quiet", *pkgs],
    )


def _ensure_deps() -> list[str]:
    """Read requirements.txt and pip-install anything not importable."""
    req = ROOT / "requirements.txt"
    if not req.exists():
        return []
    installed: list[str] = []
    import_map = {"PyYAML": "yaml", "pynput": "pynput"}
    for line in req.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        pkg = line.split(">=")[0].split("==")[0].split("[")[0].strip()
        imp = import_map.get(pkg, pkg.lower().replace("-", "_"))
        try:
            __import__(imp)
        except ImportError:
            print(f"[setup] Installing {pkg} ...")
            try:
                _pip_install(line)
                installed.append(pkg)
                print(f"[setup] {pkg} installed.")
            except Exception as exc:
                print(f"[setup] WARNING: could not install {pkg}: {exc}")
    return installed


_AUTO_INSTALLED = _ensure_deps()


# ---------------------------------------------------------------------------
# Step 3 — Load YAML config helper (safe after deps are in place)
# ---------------------------------------------------------------------------

def _load_config() -> dict:
    """Read config.yaml, tolerating a broken file so the GUI still opens.

    A parse failure used to return ``{}`` in total silence, which looks
    exactly like a config with no offsets set — the user sees their
    pasted offsets "disappear" with nothing explaining why. Keep the
    empty-dict fallback (the launcher must still start so the file can
    be fixed) but say loudly what went wrong.
    """
    cfg_path = ROOT / "config.yaml"
    if not cfg_path.exists():
        return {}
    try:
        from pokebot.config_io import load_config
        return load_config(cfg_path)
    except Exception as exc:
        print(f"[config] WARNING: could not parse {cfg_path}: "
              f"{type(exc).__name__}: {exc}")
        print("[config] Starting with empty settings. Fix the file above "
              "to restore your saved offsets.")
        return {}


# ---------------------------------------------------------------------------
# Bot subprocess manager
# ---------------------------------------------------------------------------


def _press_rate_label(hold_s: float) -> str:
    """Show the slider as a RATE as well as a hold time.

    "0.03 s" means nothing on its own; "0.03 s (33/s)" is the number
    the user actually cares about.
    """
    return f"{hold_s:.2f} s ({1 / max(hold_s, 1e-9):.0f}/s)"


class _BotProcess:
    def __init__(self, on_line, on_exit):
        self._proc: subprocess.Popen | None = None
        self.on_line = on_line
        self.on_exit = on_exit

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, extra_args: list[str]) -> None:
        if self.running:
            return
        # -u forces unbuffered stdout/stderr in the bot subprocess.
        # Without it, Python block-buffers when stdout is a pipe, and
        # the EVENT lines we use for the Recently Seen tab get stuck
        # in the buffer instead of flowing line-by-line. PYTHONUNBUFFERED
        # is set on the env too as belt-and-suspenders.
        cmd = [sys.executable, "-u", str(ROOT / "run.py")] + extra_args
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["POKEBOT_STDIN_CONTROL"] = "1"      # Stop arrives on stdin
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            bufsize=1,
            cwd=str(ROOT),
            env=env,
        )
        threading.Thread(target=self._drain, daemon=True).start()

    #: Seconds a bot gets to stop by itself before it is killed.
    STOP_GRACE = 5.0

    def stop(self) -> None:
        """Ask the bot to stop, and kill it only if it has not within
        STOP_GRACE. A kill skips its cleanup: no session_end saying why
        it ended, and a key it holds (the wormhole ride's corner) stays
        down in Azahar."""
        proc = self._proc
        if not proc or proc.poll() is not None:
            return
        try:
            proc.stdin.write("stop\n")
            proc.stdin.flush()
        except (OSError, ValueError, AttributeError):
            proc.terminate()
            return

        def kill_if_stuck():
            try:
                proc.wait(timeout=self.STOP_GRACE)
            except subprocess.TimeoutExpired:
                proc.terminate()
        threading.Thread(target=kill_if_stuck, daemon=True).start()

    def _drain(self) -> None:
        assert self._proc and self._proc.stdout
        for line in self._proc.stdout:
            self.on_line(line.rstrip())
        code = self._proc.wait()
        self.on_exit(code)


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------

import queue
import tkinter as tk
from tkinter import scrolledtext, messagebox, ttk

# Brand palette: Raven Black #080402, Poppy Red #E0091F, Powder Blue
# #B6DFF5. Surfaces step up from Raven Black in even, warm increments.
# Poppy Red marks the primary action and the active tab only; Powder
# Blue marks live readouts and focus. Green/amber/red are status
# colours, never decoration.
_BG     = "#080402"   # window background (Raven Black)
_PANEL  = "#110c0a"   # sidebar and right pane
_PANEL2 = "#1a1412"   # cards and table
_PANEL3 = "#251e1b"   # inputs, disabled buttons, hover
_BORDER = "#362d29"
_TEXT   = "#ecedef"
_MUTED  = "#958e8b"   # secondary text, ~5.8:1 on _PANEL2
_ACCENT = "#e0091f"   # primary action (Poppy Red), white text 5:1
_ACCENT2 = "#b6dff5"  # readouts and focus (Powder Blue)
_GOOD   = "#3dd68c"
_WARN   = "#f5c451"
_DANGER = "#ff6369"
_SHINY  = "#ffd86b"   # shiny text, rows and the chance meter
_SHINY_BG = "#2a230a"
_SHINY_TRACK = "#3b3421"

#: Segoe UI ships with Windows; the Semibold face gives headings and
#: numbers weight without the heaviness of Bold.
_FONT = "Segoe UI"
_FONT_SEMI = "Segoe UI Semibold"


_LOGO_PNG = Path(__file__).resolve().parent / "assets" / "logo.png"
_LOGO_ICO = Path(__file__).resolve().parent / "assets" / "logo.ico"


def _pokeball_photo(size: int, bg: str):
    """Header logo as a PhotoImage. Prefers the bundled Pokéball +
    circuit-board PNG at ``assets/logo.png``; falls back to a Pillow-
    drawn monoline Pokéball if the asset is missing, and returns None
    if Pillow itself isn't available (caller draws on a Tk Canvas)."""
    try:
        from PIL import Image, ImageDraw, ImageTk
    except Exception:
        return None
    try:
        if _LOGO_PNG.exists():
            im = Image.open(_LOGO_PNG).convert("RGBA").resize(
                (size, size), Image.LANCZOS)
            return ImageTk.PhotoImage(im)
    except Exception:
        pass
    try:
        S = size * 4
        lw = max(6, S // 16)
        rgb = _hex_to_rgb(bg)
        ac = _hex_to_rgb(_ACCENT)
        im = Image.new("RGB", (S, S), rgb)
        d = ImageDraw.Draw(im)
        a, b = lw, S - lw
        c = S / 2
        r = S * 0.17
        d.ellipse([a, a, b, b], outline=ac, width=lw)
        d.line([a, c, c - r, c], fill=ac, width=lw)
        d.line([c + r, c, b, c], fill=ac, width=lw)
        d.ellipse([c - r, c - r, c + r, c + r], outline=ac, width=lw)
        im = im.resize((size, size), Image.LANCZOS)
        return ImageTk.PhotoImage(im)
    except Exception:
        return None


def _draw_pokeball(canvas: tk.Canvas, size: int = 32) -> None:
    """Clean monoline Pokéball mark — flat, two-tone, no skeuomorphism.

    A single accent-coloured ring, an equator line, and a hollow
    centre dot. Reads instantly at any size and matches the dark UI.
    """
    bg = canvas.cget("bg")
    lw = max(2, size // 16)
    pad = lw
    a, b = pad, size - pad
    cx = cy = size / 2
    r_in = size * 0.17
    # Outer ring.
    canvas.create_oval(a, a, b, b, outline=_ACCENT, width=lw, fill=bg)
    # Equator (stop short of the centre dot on each side).
    canvas.create_line(a, cy, cx - r_in, cy, fill=_ACCENT, width=lw)
    canvas.create_line(cx + r_in, cy, b, cy, fill=_ACCENT, width=lw)
    # Hollow centre button.
    canvas.create_oval(cx - r_in, cy - r_in, cx + r_in, cy + r_in,
                       outline=_ACCENT, width=lw, fill=bg)


_TYPE_COLORS = {
    "Normal":   "#a8a878", "Fire":     "#f08030", "Water":    "#6890f0",
    "Electric": "#f8d030", "Grass":    "#78c850", "Ice":      "#98d8d8",
    "Fighting": "#c03028", "Poison":   "#a040a0", "Ground":   "#e0c068",
    "Flying":   "#a890f0", "Psychic":  "#f85888", "Bug":      "#a8b820",
    "Rock":     "#b8a038", "Ghost":    "#705898", "Dragon":   "#7038f8",
    "Dark":     "#705848", "Steel":    "#b8b8d0", "Fairy":    "#ee99ac",
}

_NATURE_NAMES = (
    "Hardy",  "Lonely", "Brave",   "Adamant", "Naughty",
    "Bold",   "Docile", "Relaxed", "Impish",  "Lax",
    "Timid",  "Hasty",  "Serious", "Jolly",   "Naive",
    "Modest", "Mild",   "Quiet",   "Bashful", "Rash",
    "Calm",   "Gentle", "Sassy",   "Careful", "Quirky",
)


def _hidden_power(ivs: dict):
    try:
        from pokebot.sprites import hidden_power
        return hidden_power(ivs or {})
    except Exception:
        return ("Normal", 30)


# ---------------------------------------------------------------------------
# Shared sprite loader — prefers Pokémon Showdown animated GIFs, falls
# back to the static Gen 6 PNG. Used by both _PartyStrip and
# _RecentlySeen so animation logic lives in exactly one place.
# ---------------------------------------------------------------------------

def _prep_icon(path, max_w: int, max_h: int):
    """Menu icons are 68x56 RGBA with the creature sitting at a
    DIFFERENT spot in the mostly-transparent canvas per species — so
    centring the raw canvas looks random and they're tiny. With
    Pillow: crop to the actual art (alpha bbox), then scale UP crisply
    (nearest-neighbour) to fill the cell. Result: every sprite is the
    same visual size and properly centred. Returns an ImageTk image
    or None (caller falls back to a raw tk.PhotoImage).
    """
    try:
        from PIL import Image, ImageTk
    except Exception:
        return None
    try:
        im = Image.open(path).convert("RGBA")
        box = im.getbbox()
        if box:
            im = im.crop(box)
        w, h = im.size
        if not w or not h:
            return None
        scale = min(max_w / w, max_h / h)
        im = im.resize((max(1, round(w * scale)),
                        max(1, round(h * scale))), Image.NEAREST)
        return ImageTk.PhotoImage(im)
    except Exception:
        return None


def _hex_to_rgb(c: str):
    c = (c or "#1c1c1e").lstrip("#")
    if len(c) != 6:
        return (28, 28, 30)
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _lighten(c: str, amount: float = 0.12) -> str:
    """``c`` mixed ``amount`` of the way toward white."""
    return "#%02x%02x%02x" % tuple(
        round(v + (255 - v) * amount) for v in _hex_to_rgb(c))


def _hover(btn: tk.Button) -> None:
    """Lighten a flat button under the pointer.

    Tk on Windows only recolours a button while it is pressed. The
    colour is read on entry, so it stays right when a button changes
    colour with the run state."""
    def enter(_):
        if str(btn["state"]) != "disabled":
            btn._rest_bg = btn["bg"]
            btn.config(bg=_lighten(btn["bg"]))

    def leave(_):
        rest = getattr(btn, "_rest_bg", None)
        if rest and btn["bg"] == _lighten(rest):
            btn.config(bg=rest)
    btn.bind("<Enter>", enter, add="+")
    btn.bind("<Leave>", leave, add="+")


def _prep_gif(path, max_w: int, max_h: int, bg: str = "#1c1c1e"):
    """Animated GIF → list of ImageTk frames, scaled to fit and fully
    OPAQUE on ``bg``.

    The flicker (e.g. Pidgey) was wrong GIF compositing. Showdown
    'ani' GIFs MIX disposal methods: some frames are full, others are
    partial deltas. Reading each frame standalone mangles the partial
    ones (you see only the changed sliver → flicker); compositing all
    cumulatively ghosts the full ones. The correct general fix is the
    GIF disposal algorithm: keep a running canvas, composite each
    frame, emit it, then dispose per that frame's method (2 = clear
    to background, 3 = restore previous, else keep). This renders
    Pidgey — and every other sprite — correctly. Then flatten opaque
    on ``bg`` (no transparency flash) and crop to one union bbox (no
    bob). None on failure.
    """
    try:
        from PIL import Image, ImageTk
    except Exception:
        return None
    try:
        im = Image.open(path)
        n = getattr(im, "n_frames", 1)
        size0 = im.size
        canvas = Image.new("RGBA", size0, (0, 0, 0, 0))
        frames = []
        for i in range(n):
            im.seek(i)
            disp = getattr(im, "disposal_method",
                           im.info.get("disposal", 0))
            fr = im.convert("RGBA")
            if fr.size != size0:              # pad odd-sized frames
                pad = Image.new("RGBA", size0, (0, 0, 0, 0))
                pad.paste(fr, (0, 0))
                fr = pad
            backup = canvas.copy()
            canvas.alpha_composite(fr)
            frames.append(canvas.copy())
            if disp == 2:                     # restore to background
                canvas = Image.new("RGBA", size0, (0, 0, 0, 0))
            elif disp == 3:                   # restore to previous
                canvas = backup
            # disp 0/1: leave canvas as-is (do not dispose)
        if not frames:
            return None
        union = None
        for f in frames:
            bb = f.getbbox()
            if bb is None:
                continue
            union = bb if union is None else (
                min(union[0], bb[0]), min(union[1], bb[1]),
                max(union[2], bb[2]), max(union[3], bb[3]))
        if union:
            frames = [f.crop(union) for f in frames]
        w, h = frames[0].size
        if not w or not h:
            return None
        scale = min(max_w / w, max_h / h)
        size = (max(1, round(w * scale)), max(1, round(h * scale)))
        rgb = _hex_to_rgb(bg)
        out = []
        for f in frames:
            f = f.resize(size, Image.NEAREST)
            flat = Image.new("RGB", size, rgb)
            flat.paste(f, (0, 0), f)          # opaque, on cell bg
            out.append(ImageTk.PhotoImage(flat))
        return out
    except Exception:
        return None


def _apply_sprite(widget: tk.Label, sprite) -> None:
    """Show a sprite on ``widget``. ``sprite`` is either a single
    PhotoImage (static PNG) or a list of PhotoImages (GIF frames). Any
    animation already running on the widget is cancelled first.
    """
    prev = getattr(widget, "_anim_after", None)
    if prev:
        try:
            widget.after_cancel(prev)
        except Exception:
            pass
        widget._anim_after = None
    if isinstance(sprite, list):
        _animate(widget, sprite, 0)
    else:
        # width/height MUST be reset to 0: the "…" placeholder set
        # them to 4/2 (text units), and on an image Label those are
        # PIXELS — leaving them clips the sprite to a ~4x2 px dash.
        widget.config(image=sprite, text="", width=0, height=0)


def _animate(widget: tk.Label, frames: list, idx: int) -> None:
    try:
        if not widget.winfo_exists():
            return
    except Exception:
        return
    widget.config(image=frames[idx], text="", width=0, height=0)
    widget._anim_after = widget.after(
        90, _animate, widget, frames, (idx + 1) % len(frames))


class _SpritePool:
    """A tiny fixed pool of DAEMON workers for sprite fetches.

    Sprite fetches used to spawn one OS thread per call — a 30-row
    table meant 30 threads doing network I/O and then piling their
    results onto the Tk thread at once.

    This is hand-rolled rather than a ``ThreadPoolExecutor`` for one
    specific reason: the executor's workers are non-daemon and it
    registers an atexit hook that joins them, so closing the launcher
    while a sprite fetch was still waiting on the network hung the
    process instead of exiting. Daemon threads let the interpreter
    exit whenever the user closes the window.

    Results come back through a queue that the Tk thread drains on a
    timer, NOT by having the worker call ``widget.after``. Tk is not
    thread-safe: touching a widget from a worker raises "main thread is
    not in main loop" (or silently corrupts the interpreter), and the
    per-sprite threads this replaces did exactly that.
    """

    #: How often the Tk thread drains finished fetches, and how many it
    #: takes per tick — enough to keep up, small enough not to stall a
    #: frame when 30 rows finish at once.
    PUMP_MS = 60
    PUMP_BATCH = 6

    def __init__(self, workers: int = 4):
        self._jobs: "queue.Queue" = queue.Queue()
        self._results: "queue.Queue" = queue.Queue()
        self._started = False
        self._pumping = False
        self._workers = workers
        self._lock = threading.Lock()

    def _ensure_started(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            for i in range(self._workers):
                threading.Thread(target=self._run, daemon=True,
                                 name=f"sprite-{i}").start()

    def _run(self) -> None:
        while True:
            fetch, on_done = self._jobs.get()
            try:
                value = fetch()
            except Exception:
                value = None          # one bad sprite must not kill a worker
            finally:
                self._jobs.task_done()
            self._results.put((on_done, value))

    def submit(self, fetch, on_done) -> None:
        """``fetch()`` runs on a worker; ``on_done(value)`` on the Tk thread."""
        self._ensure_started()
        self._jobs.put((fetch, on_done))

    def ensure_pump(self, widget) -> None:
        """Start the Tk-side drain loop. Call from the Tk thread only."""
        if self._pumping:
            return
        self._pumping = True
        self._schedule(widget)

    def _schedule(self, widget) -> None:
        try:
            widget.after(self.PUMP_MS, self._pump, widget)
        except Exception:
            self._pumping = False     # window went away; allow a restart

    def _pump(self, widget) -> None:
        for _ in range(self.PUMP_BATCH):
            try:
                on_done, value = self._results.get_nowait()
            except queue.Empty:
                break
            try:
                on_done(value)
            except Exception:
                pass
        self._schedule(widget)


_SPRITE_POOL = _SpritePool(workers=4)


def _sprite_sources(species_id: int, shiny: bool,
                    generation: int = 6) -> list:
    """Resolve every sprite source we can, in priority order.

    Safe to call off the Tk thread: this only does network/disk work
    and returns paths. Decoding into a PhotoImage must happen on the
    Tk thread, because Tk image objects belong to an interpreter and
    are not thread-safe.
    """
    sources = []
    try:
        from pokebot.sprites import (get_animated_sprite_path,
                                     get_sprite_path,
                                     get_menu_sprite_path)
        # Gen 2 uses the Game Boy Color art. Showdown's animated set
        # and the menu icons are Gen 5+ styling, so for a Gen 2 game
        # only the era-correct still is used.
        if generation == 2:
            candidates = [(get_sprite_path, "static")]
        else:
            candidates = [(get_animated_sprite_path, "gif"),
                          (get_sprite_path, "static"),
                          (get_menu_sprite_path, "static")]
        for fn, kind in candidates:
            try:
                if fn is get_sprite_path:
                    p = fn(species_id, shiny=shiny, generation=generation)
                else:
                    p = fn(species_id, shiny=shiny)
            except Exception:
                p = None
            if p:
                sources.append((kind, str(p)))
    except Exception:
        return []
    return sources


def _submit_sprite_job(widget, species_id: int, shiny: bool,
                       max_w: int, max_h: int, on_done,
                       generation: int = 6) -> None:
    """Fetch a sprite off-thread, then hand ``on_done`` a PhotoImage.

    ``on_done(img_or_None)`` is always invoked on the Tk thread.

    Only the path lookup happens on a worker. Decoding builds a Tk
    image object, which must happen on the Tk thread — that is why the
    worker returns paths and the install step runs from the pump.
    """
    def _install(sources) -> None:
        for kind, path in sources or []:
            try:
                if kind == "gif":
                    frames = _prep_gif(path, max_w, max_h, _PANEL2)
                    img = frames[0] if frames else None
                    if img is None:
                        img = tk.PhotoImage(file=path,
                                            format="gif -index 0")
                else:
                    img = _prep_icon(path, max_w, max_h)
                    if img is None:
                        img = tk.PhotoImage(file=path)
                on_done(img)
                return
            except Exception:
                continue
        on_done(None)

    _SPRITE_POOL.ensure_pump(widget)
    _SPRITE_POOL.submit(
        lambda: _sprite_sources(species_id, shiny, generation),
        _install)


def _load_sprite_into(widget: tk.Label, species_id: int, shiny: bool,
                      cache: dict, empty_text: str = "—") -> None:
    """Fetch + display a species sprite on ``widget``.

    The path lookup runs on a pooled worker; everything that touches
    Tk — including building the PhotoImage — runs on the Tk thread via
    the pool's pump. Animated GIF preferred; static PNG fallback;
    ``#id`` text if neither resolves. ``cache`` maps a
    per-(species,shiny) key to a PhotoImage so we never re-decode.
    """
    if not species_id:
        widget.config(text=empty_text, fg=_MUTED, width=4, height=2,
                      font=("Segoe UI", 12))
        return
    key = species_id * 2 + (1 if shiny else 0)
    cached = cache.get(key)
    if cached is False:                       # negative cache: gave up
        widget.config(text=f"#{species_id}", fg=_MUTED,
                      font=("Consolas", 8))
        return
    if cached is not None:
        _apply_sprite(widget, cached)
        return
    widget.config(text="…", fg=_MUTED, width=4, height=2,
                  font=("Segoe UI", 11))

    def _fail():
        # Show the dex number, but DON'T negative-cache: a transient
        # network blip shouldn't permanently disable a species for
        # the session — a later row retries (disk cache makes any
        # eventual success sticky).
        try:
            widget.config(text=f"#{species_id}", fg=_MUTED,
                          font=("Consolas", 8))
        except Exception:
            pass

    def _install(sources) -> None:
        if not sources:
            _fail()
            return
        try:
            bg = widget.cget("bg")
        except Exception:
            bg = "#1c1c1e"
        for kind, path in sources:
            try:
                if kind == "gif":
                    # Static mode — animating 6 + N Recently Seen
                    # sprites at 11 FPS each (widget.after(90,…)) was a
                    # source of UI frame drops. Keep Showdown's GIF for
                    # its higher-quality art (vs PokeAPI's static set)
                    # but render only frame 0 and cache it.
                    frames = _prep_gif(path, 76, 66, bg)
                    img = frames[0] if frames else tk.PhotoImage(
                        file=path, format="gif -index 0")
                else:
                    img = _prep_icon(path, 76, 66)
                    if img is None:
                        img = tk.PhotoImage(file=path)
                cache[key] = img
                _apply_sprite(widget, img)
                return
            except Exception:
                continue
        _fail()

    _SPRITE_POOL.ensure_pump(widget)
    _SPRITE_POOL.submit(lambda: _sprite_sources(species_id, shiny),
                        _install)

class _PartyStrip(tk.Frame):
    """A horizontal row of six slot tiles showing the player's party.

    Updates when the bot broadcasts a 'party' event (full slot list) or
    a 'candidate' event (single Pokémon — treated as slot 0).
    """

    SLOTS = 6

    def __init__(self, parent):
        super().__init__(parent, bg=_PANEL)
        self.pack(side="top", fill="x", padx=8, pady=(8, 0))

        title_bar = tk.Frame(self, bg=_PANEL)
        title_bar.pack(fill="x", padx=6, pady=(0, 6))
        tk.Label(title_bar, text="Party", bg=_PANEL, fg=_MUTED,
                 font=(_FONT_SEMI, 10)).pack(side="left")

        row = tk.Frame(self, bg=_PANEL2)
        row.pack(fill="x", padx=4, pady=(0, 6), ipady=4)
        # Six equal-width slot cells.
        for i in range(self.SLOTS):
            row.grid_columnconfigure(i, weight=1, uniform="party")
        self._slot_frames: list[tk.Frame] = []
        self._slot_sprites: dict[int, tk.PhotoImage] = {}
        for i in range(self.SLOTS):
            cell = tk.Frame(row, bg=_PANEL2, padx=6, pady=6)
            cell.grid(row=0, column=i, sticky="nsew")
            self._slot_frames.append(cell)
            self._render_empty(cell, i)

    # ---- public API --------------------------------------------------------

    def update_from_party(self, slots_data: list):
        """Update from a 'party' broadcast — list of slot dicts."""
        # Sort by slot index (party broadcasts are usually sorted, but
        # observe.py only includes non-empty entries, so a slot may be
        # missing from the list).
        by_index = {int(s.get("slot", -1)): s for s in slots_data
                    if isinstance(s, dict)}
        for i in range(self.SLOTS):
            cell = self._slot_frames[i]
            for child in cell.winfo_children():
                child.destroy()
            slot = by_index.get(i)
            if slot is None:
                self._render_empty(cell, i)
            else:
                self._render_slot(cell, i, slot)

    def update_from_candidate(self, evt: dict):
        """Update slot 0 from a 'candidate' broadcast."""
        cell = self._slot_frames[0]
        for child in cell.winfo_children():
            child.destroy()
        self._render_slot(cell, 0, evt)

    # ---- rendering ---------------------------------------------------------

    # Every slot — filled OR empty — uses this identical 3-zone
    # layout (fixed sprite box · level line · name line) so all six
    # tiles are the same size and the strip lines up as clean rows.
    # Sized to fit the largest Showdown 'ani' sprites (Snorlax,
    # Wailord, Steelix etc. land ~76×66 after the union-bbox crop),
    # plus 4 px breathing room on each axis so nothing gets clipped.
    _SPR_W, _SPR_H = 80, 70

    def _slot_widgets(self, cell: tk.Frame, bg: str):
        box = tk.Frame(cell, bg=bg, width=self._SPR_W,
                       height=self._SPR_H)
        box.pack(pady=(2, 1))
        box.pack_propagate(False)
        spr = tk.Label(box, bg=bg, bd=0, highlightthickness=0)
        spr.place(relx=0.5, rely=0.5, anchor="center")
        lvl = tk.Label(cell, bg=bg, font=(_FONT_SEMI, 9))
        lvl.pack()
        name = tk.Label(cell, bg=bg, fg=_MUTED,
                        font=("Segoe UI", 8))
        name.pack(pady=(0, 2))
        return spr, lvl, name

    def _render_empty(self, cell: tk.Frame, idx: int):
        cell.configure(bg=_PANEL2, highlightthickness=0)
        spr, lvl, name = self._slot_widgets(cell, _PANEL2)
        spr.config(text="—", fg=_MUTED, font=("Segoe UI", 14))
        lvl.config(text="", bg=_PANEL2)
        name.config(text=f"Slot {idx + 1}", bg=_PANEL2, fg=_MUTED,
                    font=("Segoe UI", 8, "italic"))

    def _render_slot(self, cell: tk.Frame, idx: int, evt: dict):
        species_id = int(evt.get("species") or 0)
        shiny = bool(evt.get("shiny"))
        level = evt.get("level")
        nick = evt.get("nickname") or ""
        if shiny:
            cell.configure(bg=_SHINY_BG, highlightthickness=1,
                           highlightbackground=_SHINY)
        else:
            cell.configure(bg=_PANEL2, highlightthickness=0)
        bg = cell.cget("bg")
        spr, lvl, name = self._slot_widgets(cell, bg)
        self._load_sprite_async(species_id, shiny, spr)
        lvl_text = f"Lv {level}" if level is not None else "Lv —"
        if shiny:
            lvl_text += "  ★"
        lvl.config(text=lvl_text, bg=bg,
                   fg=_SHINY if shiny else _TEXT)
        name.config(text=nick if nick else f"#{species_id}", bg=bg,
                    fg=_MUTED, font=("Segoe UI", 8))

    def _load_sprite_async(self, species_id: int, shiny: bool,
                           target: tk.Label):
        _load_sprite_into(target, species_id, shiny,
                          self._slot_sprites, empty_text="—")


class _RecentlySeen(tk.Frame):
    """Encounter table backed by a single ``ttk.Treeview``.

    This used to build ~19 Tk widgets per row (a Frame, a sprite box, a
    label per column, plus nested frames for the IV and Hidden-Power
    cells). At the 30-row cap that is ~570 widgets, and Tk lays out and
    repaints every one of them whenever the window geometry changes —
    measured at ~420 ms per resize step versus ~150 ms with the table
    hidden, i.e. the table was roughly two thirds of the UI's cost.

    A Treeview is ONE native widget that draws its own rows, so the
    widget count no longer grows with the number of encounters. The
    trade-offs versus the old hand-built rows, both deliberate:

      * per-cell colour is gone — a Treeview colours a whole row, so
        the shiny tint is a row tag and the per-stat IV colouring
        became plain text.
      * the sprite is a small row icon rather than a 76x66 cell.
    """

    MAX_ROWS = 30       # how many recent encounters to keep on screen
    SPRITE_W = 46       # row icon box; keep in step with ROW_HEIGHT
    SPRITE_H = 36
    ROW_HEIGHT = 40

    #: (column id, heading, width px, anchor)
    _COLUMNS = (
        ("gender",  "Gender",        58, "center"),
        ("level",   "Level",         54, "center"),
        ("pid",     "PID",           86, "center"),
        ("sv",      "Shiny value",   90, "center"),
        ("ability", "Ability",      124, "w"),
        ("nature",  "Nature",        80, "center"),
        ("ivs",     "IVs",          168, "center"),
        ("hp",      "Hidden power", 104, "center"),
    )

    _IV_ORDER = ("HP", "Atk", "Def", "Spe", "SpA", "SpD")

    def __init__(self, parent):
        super().__init__(parent, bg=_PANEL)
        self.pack(fill="both", expand=True)

        self._stats = _load_stats()
        self._sess_start = time.time()   # this run only (rate)
        self._sess_n = 0
        self._build_stats_panel()
        self._refresh_stats()

        self._install_style()

        holder = tk.Frame(self, bg=_PANEL)
        holder.pack(fill="both", expand=True, padx=8, pady=(2, 8))

        self._tree = ttk.Treeview(
            holder,
            columns=[c[0] for c in self._COLUMNS],
            show="tree headings",
            selectmode="browse",
            style="Seen.Treeview",
        )
        # "#0" is the built-in tree column; it carries the sprite.
        self._tree.heading("#0", text="Species", anchor="center")
        self._tree.column("#0", width=self.SPRITE_W + 24,
                          minwidth=self.SPRITE_W + 24,
                          stretch=False, anchor="center")
        for cid, text, width, anchor in self._COLUMNS:
            self._tree.heading(cid, text=text, anchor="center")
            self._tree.column(cid, width=width, minwidth=width,
                              anchor=anchor, stretch=True)

        sb = ttk.Scrollbar(holder, orient="vertical",
                           command=self._tree.yview)
        self._tree.configure(yscrollcommand=sb.set)
        self._tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        # Whole-row tints. A shiny row is the one thing worth spotting
        # from across the room, so it keeps its warm gold treatment.
        self._tree.tag_configure("shiny", background=_SHINY_BG,
                                 foreground=_SHINY)
        self._tree.tag_configure("normal", background=_PANEL2,
                                 foreground=_TEXT)

        # Treeview does NOT keep a reference to row images, so every
        # PhotoImage must stay alive here or it is garbage-collected
        # and the row silently renders blank.
        self._sprites: dict = {}
        #: species key -> rows waiting on that species' fetch
        self._pending: dict = {}
        self._iids: list = []
        # Empty state laid over the table: as a row, the message was
        # squeezed into one narrow column and cut off.
        self._placeholder = tk.Label(
            holder, bg=_PANEL2, fg=_MUTED, font=(_FONT, 10),
            justify="center",
            text="No encounters yet.\nStart a hunt and every Pokémon "
                 "the bot sees is listed here.")
        self._placeholder.place(relx=0.5, rely=0.4, anchor="center")

    # ---- ttk styling -------------------------------------------------------

    def _install_style(self) -> None:
        """Dark-theme the Treeview to match the rest of the launcher.

        ttk widgets ignore the tk bg/fg options the rest of this file
        uses, so the palette has to be reapplied through a named style.
        """
        style = ttk.Style()
        style.configure(
            "Seen.Treeview",
            background=_PANEL2,
            fieldbackground=_PANEL2,
            foreground=_TEXT,
            rowheight=self.ROW_HEIGHT,
            borderwidth=0,
            bordercolor=_PANEL2, lightcolor=_PANEL2, darkcolor=_PANEL2,
            font=(_FONT, 10),
        )
        style.configure(
            "Seen.Treeview.Heading",
            background=_PANEL2,
            foreground=_MUTED,
            font=(_FONT_SEMI, 9),
            borderwidth=0,
            bordercolor=_BORDER, lightcolor=_PANEL2, darkcolor=_BORDER,
            padding=(0, 6),
            relief="flat",
        )
        style.map("Seen.Treeview.Heading", background=[("active", _PANEL3)])
        # Keep a selected row readable instead of the default blue.
        style.map("Seen.Treeview",
                  background=[("selected", "#1f2c35")],
                  foreground=[("selected", _TEXT)])

    # ---- counters ----------------------------------------------------------

    #: (key, caption) for the small stat tiles, four per row.
    _METRICS = (("avg", "Avg phase"), ("last", "Last phase"),
                ("shinies", "Shinies"), ("total", "Total seen"),
                ("rate", "Per hour"), ("session", "This session"),
                ("closest", "Closest SV"), ("best_iv", "Best IV sum"))
    METER_W = 200

    def _build_stats_panel(self) -> None:
        """The current phase large, with its shiny-chance meter, beside a
        grid of the smaller numbers."""
        panel = tk.Frame(self, bg=_PANEL)
        panel.pack(fill="x", padx=10, pady=(10, 8))

        hero = tk.Frame(panel, bg=_PANEL2, padx=16, pady=10)
        hero.pack(side="left", fill="y")
        tk.Label(hero, text="Current phase", bg=_PANEL2, fg=_MUTED,
                 font=(_FONT, 9), anchor="w").pack(fill="x")
        self._phase_lbl = tk.Label(hero, bg=_PANEL2, fg=_TEXT,
                                   font=(_FONT_SEMI, 28), anchor="w")
        self._phase_lbl.pack(fill="x")
        # track is a dark step of the fill's own hue, so the bar reads whole
        self._meter = tk.Canvas(hero, width=self.METER_W, height=6,
                                bg=_SHINY_TRACK, highlightthickness=0, bd=0)
        self._meter.pack(anchor="w", pady=(4, 5))
        self._meter_fill = self._meter.create_rectangle(
            0, 0, 0, 6, fill=_SHINY, width=0)
        self._chance_lbl = tk.Label(hero, bg=_PANEL2, fg=_MUTED,
                                    font=(_FONT, 9), anchor="w")
        self._chance_lbl.pack(fill="x")

        grid = tk.Frame(panel, bg=_PANEL)
        grid.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self._metric_lbls: dict = {}
        for i, (key, caption) in enumerate(self._METRICS):
            row, col = divmod(i, 4)
            cell = tk.Frame(grid, bg=_PANEL2, padx=12, pady=7)
            cell.grid(row=row, column=col, sticky="nsew",
                      padx=(0 if col == 0 else 6, 0),
                      pady=(0 if row == 0 else 6, 0))
            tk.Label(cell, text=caption, bg=_PANEL2, fg=_MUTED,
                     font=(_FONT, 9), anchor="w").pack(fill="x")
            lbl = tk.Label(cell, bg=_PANEL2, fg=_TEXT,
                           font=(_FONT_SEMI, 14), anchor="w")
            lbl.pack(fill="x")
            self._metric_lbls[key] = lbl
        for col in range(4):
            grid.grid_columnconfigure(col, weight=1, uniform="metric")
        for row in range(2):
            grid.grid_rowconfigure(row, weight=1)

    def _refresh_stats(self) -> None:
        s = self._stats
        m = _phase_metrics(s)
        self._phase_lbl.config(text=f"{s['phase']:,}")
        self._meter.coords(self._meter_fill, 0, 0,
                           round(self.METER_W * m["chance"]), 6)
        self._chance_lbl.config(
            text=f"{m['chance']:.1%} chance of a shiny by now  ·  "
                 f"50% at {_HALF_ODDS_AT:,}")
        el = time.time() - self._sess_start
        values = {"avg": m["avg_phase"], "last": s.get("last_phase"),
                  "shinies": s.get("shinies", 0), "total": s["total"],
                  "closest": s["phase_best_sv"], "best_iv": s["phase_best_iv"],
                  "session": self._sess_n,
                  # no rate until 45 s in: early numbers swing wildly
                  "rate": (round(self._sess_n / (el / 3600.0))
                           if el >= 45 and self._sess_n else None)}
        for key, value in values.items():
            self._metric_lbls[key].config(
                text="—" if value is None else f"{value:,}")

    def reload_stats(self) -> None:
        """Re-read the counters after the stats scope changed.

        Selecting a different emulator switches to that instance's own
        totals; without this the header would keep showing the previous
        instance's phase and shiny counts.
        """
        self._stats = _load_stats()
        self._sess_start = time.time()
        self._sess_n = 0
        self._refresh_stats()

    @staticmethod
    def _evt_psv(evt: dict):
        """The Pokemon's own shiny value (shown per row)."""
        psv = evt.get("psv")
        if psv is None:
            pid = int(evt.get("pid") or 0)
            psv = ((pid >> 16) ^ (pid & 0xFFFF)) if pid else None
        return int(psv) if psv is not None else None

    @classmethod
    def _evt_shiny_distance(cls, evt: dict):
        """How close this encounter came: ``psv ^ tsv``, shiny under 16.

        This — not the bare PSV — is the meaningful "best of the phase"
        number. A Pokemon is shiny when its PSV lands near YOUR TSV, so
        a low PSV on its own says nothing; tracking it just reported
        whichever encounter happened to roll a small value.
        """
        psv = cls._evt_psv(evt)
        tsv = evt.get("tsv")
        if psv is None or tsv is None:
            return None
        return int(psv) ^ int(tsv)

    @classmethod
    def _evt_ivsum(cls, evt: dict):
        ivs = evt.get("ivs") or {}
        if not ivs:
            return None
        return sum(int(ivs.get(s, 0)) for s in cls._IV_ORDER)

    # ---- public API --------------------------------------------------------

    def add_pokemon(self, evt: dict):
        # A shiny/target emits a separate 'target_hit' after its
        # 'encounter' — that encounter already bumped the counters, so
        # target_hit only CLOSES the phase (reset phase + per-phase
        # bests), no double count.
        if evt.get("type") == "target_hit":
            self._stats["last_phase"] = self._stats["phase"]
            self._stats["phase"] = 0
            self._stats["phase_best_sv"] = None
            self._stats["phase_best_iv"] = None
        else:
            self._stats["total"] += 1
            self._stats["phase"] += 1
            self._sess_n += 1                 # this run → encounters/hr
            if evt.get("shiny"):
                self._stats["shinies"] = (
                    int(self._stats.get("shinies", 0)) + 1)
                entry = {"species": int(evt.get("species") or 0),
                         "phase": self._stats["phase"], "at": time.time()}
                self._stats["shiny_log"] = (
                    [entry] + list(self._stats.get("shiny_log", [])))[:_SHINY_LOG_LEN]
            dist = self._evt_shiny_distance(evt)
            if dist is not None:
                cur = self._stats["phase_best_sv"]
                self._stats["phase_best_sv"] = (
                    dist if cur is None else min(cur, dist))
            ivs = self._evt_ivsum(evt)
            if ivs is not None:
                cur = self._stats["phase_best_iv"]
                self._stats["phase_best_iv"] = (
                    ivs if cur is None else max(cur, ivs))
        _save_stats(self._stats)
        self._refresh_stats()

        if self._placeholder is not None:
            self._placeholder.destroy()
            self._placeholder = None

        generation = int(evt.get("generation") or 6)
        self._apply_generation(generation)
        shiny = bool(evt.get("shiny"))
        species_id = int(evt.get("species") or 0)
        iid = self._tree.insert(
            "", 0,
            values=self._row_values(evt),
            tags=("shiny" if shiny else "normal",),
        )
        self._iids.insert(0, iid)
        self._load_sprite_async(species_id, shiny, iid, generation)

        # Trim the overflow tail. Deleting the row is enough — the
        # Treeview owns its own drawing, so there are no child widgets
        # to destroy, and the sprite cache is keyed by species and
        # shared across rows rather than owned by one.
        while len(self._iids) > self.MAX_ROWS:
            try:
                self._tree.delete(self._iids.pop())
            except tk.TclError:
                pass
        self._tree.yview_moveto(0.0)

    # ---- row rendering -----------------------------------------------------

    #: Column headings when showing a Generation II game. Abilities and
    #: Natures did not exist until Gen 3, and Gen 2 has no PID, so
    #: those columns would be blank or fabricated. They are retitled to
    #: carry data Gen 2 actually has: the DV word that stands in for a
    #: PID, held item, and OT ID.
    _GEN2_HEADINGS = {
        "pid": "DVs (hex)",
        "sv": "Shiny",
        "ability": "Held item",
        "nature": "OT ID",
        "ivs": "DVs",
    }

    def _apply_generation(self, generation) -> None:
        """Retitle the columns when the generation on screen changes."""
        gen = 2 if generation == 2 else 6
        if gen == getattr(self, "_shown_generation", None):
            return
        self._shown_generation = gen
        for cid, default, _w, _a in self._COLUMNS:
            text = (self._GEN2_HEADINGS.get(cid, default) if gen == 2
                    else default)
            try:
                self._tree.heading(cid, text=text, anchor="center")
            except tk.TclError:
                pass

    @classmethod
    def _row_values_gen2(cls, evt: dict) -> tuple:
        """A Gen 2 row.

        Nothing here is invented: Gen 2 has no PID, no ability and no
        nature, so those columns carry the DV word, held item and OT ID
        instead of blanks or fabricated Gen 6 values.
        """
        dvs = evt.get("dvs") or {}
        order = ("HP", "Atk", "Def", "Spe", "Spc")
        dv_vals = [int(dvs.get(k, 0)) for k in order]
        dv_word = ((dv_vals[1] << 12) | (dv_vals[2] << 8)
                   | (dv_vals[3] << 4) | dv_vals[4])

        level = evt.get("level")
        # Gen 2 gender is derived from the Attack DV against the
        # species ratio and computed upstream; "N" is genderless, which
        # a great many Gen 2 species are.
        sex_glyph = {"M": "♂", "F": "♀", "N": "⚲"}.get(
            evt.get("gender"), "—")

        held = evt.get("held_item")
        held_text = "—" if not held else f"#{int(held)}"
        ot = evt.get("ot_id")
        ot_text = "—" if ot is None else str(int(ot))

        hp_type = evt.get("hp_type")
        hp_power = evt.get("hp_power")
        hp_text = (f"{str(hp_type).upper()} · {hp_power}"
                   if hp_type else "—")

        return (
            sex_glyph,
            f"Lv {level}" if level is not None else "Lv ?",
            f"{dv_word:04X}",
            "★ YES" if evt.get("shiny") else "—",
            held_text,
            ot_text,
            f"{'/'.join(str(v) for v in dv_vals)} ({sum(dv_vals)})",
            hp_text,
        )

    @classmethod
    def _row_values(cls, evt: dict) -> tuple:
        if int(evt.get("generation") or 6) == 2:
            return cls._row_values_gen2(evt)
        shiny = bool(evt.get("shiny"))
        gender = evt.get("gender") or "G"
        level = evt.get("level")
        pid = int(evt.get("pid") or 0)
        psv = cls._evt_psv(evt)
        nature = evt.get("nature") or ""
        ivs = evt.get("ivs") or {}
        hp_type, hp_power = _hidden_power(ivs)

        sex_glyph = {"M": "♂", "F": "♀", "G": "—"}.get(
            gender, "—")
        lvl = f"Lv {level}" if level is not None else "Lv ?"
        psv_text = f"{psv:05d}" if psv is not None else "—"
        sv = f"★ {psv_text}" if shiny else f"— {psv_text}"
        nat_text = nature if isinstance(nature, str) and nature else (
            _NATURE_NAMES[int(nature)]
            if isinstance(nature, int) and 0 <= int(nature) < 25 else "?")
        iv_vals = [int(ivs.get(s, 0)) for s in cls._IV_ORDER]
        iv_text = f"{'/'.join(str(v) for v in iv_vals)} ({sum(iv_vals)})"
        hp_text = f"{hp_type.upper()} · {hp_power}"

        return (sex_glyph, lvl, f"{pid:08X}", sv,
                cls._ability_text(evt.get("ability_id"),
                                  evt.get("ability_num")),
                nat_text, iv_text, hp_text)

    # ---- async sprite loading ----------------------------------------------

    def _load_sprite_async(self, species_id: int, shiny: bool,
                           iid: str, generation: int = 6) -> None:
        """Put this species' icon on row ``iid``, fetching if needed.

        Requests are de-duplicated per species while one is in flight.
        That is not just an efficiency nicety: a Tk image lives only as
        long as a Python reference to it, and ``_sprites`` holds one
        entry per species. Letting several rows of the same species
        each build their own PhotoImage meant every one but the last
        was garbage-collected, and those rows silently went blank.
        """
        if not species_id:
            return
        key = (generation, species_id, bool(shiny))
        cached = self._sprites.get(key)
        if cached is not None:
            if cached is not False:
                self._set_row_image(iid, cached)
            return

        waiting = self._pending.get(key)
        if waiting is not None:          # already being fetched
            waiting.append(iid)
            return
        self._pending[key] = [iid]

        def _done(img) -> None:
            # Back on the Tk thread. Rows may have been trimmed off the
            # bottom by now, which _set_row_image tolerates.
            rows = self._pending.pop(key, [])
            if img is None:
                return
            self._sprites[key] = img
            for row in rows:
                self._set_row_image(row, img)

        _submit_sprite_job(self._tree, species_id, shiny,
                           self.SPRITE_W, self.SPRITE_H, _done,
                           generation)

    def _set_row_image(self, iid: str, img) -> None:
        try:
            if self._tree.exists(iid):
                self._tree.item(iid, image=img)
        except tk.TclError:
            pass

    # ---- small helpers -----------------------------------------------------

    @staticmethod
    def _ability_text(ability_id, ability_num) -> str:
        if ability_id is None:
            return "?"
        try:
            from pokebot.abilities import ability_name
        except Exception:
            ability_name = lambda i: f"#{i}"   # noqa: E731
        suffix = ""
        if ability_num == 4:
            suffix = " (HA)"
        elif ability_num == 1:
            suffix = " (1)"
        elif ability_num == 2:
            suffix = " (2)"
        return f"{ability_name(ability_id)}{suffix}"


def _starter_spot(game_key: str) -> str:
    """Where this game's starter is chosen. Lazy, like every other
    pokebot import in this file, so the launcher still opens with a
    stale or broken package on disk."""
    try:
        from pokebot.games import starter_spot
        return starter_spot(game_key)
    except Exception:
        return "where the starter is chosen"


class _App(tk.Tk):

    #: How often the Tk thread drains queued bot output.
    _PUMP_MS = 60

    def __init__(self):
        super().__init__()
        self.title("pokebot-3ds")
        self.geometry("1180x720")
        self.minsize(900, 520)
        self.configure(bg=_BG)
        # Window/taskbar icon — .ico for Windows (multi-resolution),
        # iconphoto from the PNG everywhere else / as a fallback.
        try:
            if _LOGO_ICO.exists():
                self.iconbitmap(default=str(_LOGO_ICO))
        except Exception:
            pass
        try:
            if _LOGO_PNG.exists():
                from PIL import Image, ImageTk
                self._titlebar_icon = ImageTk.PhotoImage(
                    Image.open(_LOGO_PNG).convert("RGBA")
                    .resize((64, 64), Image.LANCZOS))
                self.iconphoto(True, self._titlebar_icon)
        except Exception:
            pass
        try:
            ttk.Style().theme_use("clam")
        except Exception:
            pass
        self._tweak_ttk_theme()

        # Bot output crosses a thread boundary: the reader thread only
        # queues, and the Tk thread drains. See _on_bot_line.
        self._line_q: "queue.Queue" = queue.Queue()
        self._exit_q: "queue.Queue" = queue.Queue()
        self._cfg = _load_config()
        self._bot = _BotProcess(self._on_bot_line, self._on_bot_exit)
        self._poll_alive = True
        self._last_detected_game: str | None = None
        self._last_evt: dict | None = None
        self._discord_path = ROOT / "discord.local.yaml"
        self._overlay = self._start_overlay()

        self._build()
        self._dark_title_bar()
        self._publish_overlay()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._pump_bot_lines()
        self._pump_bot_exit()

        if _AUTO_INSTALLED:
            self._log(f"Auto-installed: {', '.join(_AUTO_INSTALLED)}", "good")
        self._log("Ready. Configure offsets in config.yaml, then press Start.")

        threading.Thread(target=self._status_poll_loop,
                         daemon=True, name="StatusPoll").start()
        self._start_update_check()

    # ---- Layout -----------------------------------------------------------

    def _tweak_ttk_theme(self):
        """Dark ttk widgets. clam draws every widget edge with light
        border/light/dark colours, which showed as white frames."""
        s = ttk.Style()
        edges = dict(bordercolor=_BORDER, lightcolor=_PANEL3, darkcolor=_PANEL3)
        s.configure("Dark.TCombobox",
                    fieldbackground=_PANEL3, background=_PANEL3,
                    foreground=_TEXT, arrowcolor=_MUTED,
                    selectbackground=_PANEL3, selectforeground=_TEXT,
                    padding=(8, 5), **edges)
        s.map("Dark.TCombobox",
              fieldbackground=[("readonly", _PANEL3)],
              foreground=[("readonly", _TEXT)],
              selectbackground=[("readonly", _PANEL3)],
              selectforeground=[("readonly", _TEXT)],
              arrowcolor=[("active", _TEXT)],
              bordercolor=[("focus", _MUTED)])
        # Combobox dropdown listbox uses option-db, not Style.
        self.option_add("*TCombobox*Listbox.background", _PANEL3)
        self.option_add("*TCombobox*Listbox.foreground", _TEXT)
        self.option_add("*TCombobox*Listbox.selectBackground", _ACCENT)
        self.option_add("*TCombobox*Listbox.selectForeground", "white")
        self.option_add("*TCombobox*Listbox.borderWidth", 0)

        flat = dict(bordercolor=_PANEL, lightcolor=_PANEL, darkcolor=_PANEL)
        s.configure("Dark.TNotebook", background=_PANEL, borderwidth=0,
                    tabmargins=(8, 6, 8, 0), **flat)
        s.configure("Dark.TNotebook.Tab", background=_PANEL,
                    foreground=_MUTED, padding=(16, 7), borderwidth=0,
                    font=(_FONT_SEMI, 10), **flat)
        s.map("Dark.TNotebook.Tab",
              background=[("selected", _PANEL2), ("active", _PANEL3)],
              foreground=[("selected", _TEXT), ("active", _TEXT)],
              bordercolor=[("selected", _PANEL2), ("!selected", _PANEL)],
              lightcolor=[("selected", _PANEL2), ("!selected", _PANEL)])
        # clam's tab layout includes a focus ring, drawn as a light outline
        s.layout("Dark.TNotebook.Tab", [("Notebook.tab", {
            "sticky": "nswe", "children": [("Notebook.padding", {
                "side": "top", "sticky": "nswe", "children": [
                    ("Notebook.label", {"side": "top", "sticky": ""})]})]})])
        s.configure("Vertical.TScrollbar", background=_PANEL3,
                    troughcolor=_PANEL2, arrowcolor=_MUTED,
                    gripcount=0, **edges)
        s.map("Vertical.TScrollbar", background=[("active", _BORDER)])

    def _dark_title_bar(self) -> None:
        """Windows draws a light title bar unless asked (Win10 1809+);
        Win11 also takes a caption colour, matched to the header."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
            on = ctypes.c_int(1)
            for attr in (20, 19):          # USE_IMMERSIVE_DARK_MODE, pre-20H1 id
                if dwm(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                    break
            r, g, b = _hex_to_rgb(_PANEL)
            caption = ctypes.c_int(r | g << 8 | b << 16)   # COLORREF
            dwm(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
        except Exception:
            pass

    def _build(self):
        # ── Header ──────────────────────────────────────────────────────────
        hdr = tk.Frame(self, bg=_PANEL, padx=18, pady=12)
        hdr.pack(fill="x")
        # Clean monoline mark. Prefer the anti-aliased Pillow render
        # (smooth edges); fall back to the Tk-canvas drawing.
        self._logo_img = _pokeball_photo(40, _PANEL)
        if self._logo_img is not None:
            tk.Label(hdr, image=self._logo_img, bg=_PANEL,
                     bd=0).pack(side="left", padx=(0, 14))
        else:
            logo = tk.Canvas(hdr, width=40, height=40,
                             bg=_PANEL, highlightthickness=0)
            logo.pack(side="left", padx=(0, 14))
            _draw_pokeball(logo, 40)
        # Wordmark
        tk.Label(hdr, text="pokebot-3ds", bg=_PANEL, fg=_TEXT,
                 font=(_FONT_SEMI, 16)).pack(side="left")
        tk.Label(hdr, text="3DS Gen 6/7 automation",
                 bg=_PANEL, fg=_MUTED,
                 font=(_FONT, 9)).pack(side="left", padx=(10, 0), pady=(6, 0))
        # Right-aligned: bot run status pill
        tk.Frame(hdr, bg=_PANEL).pack(side="left", fill="x", expand=True)
        pill = tk.Frame(hdr, bg=_PANEL2, padx=10, pady=4)
        pill.pack(side="right", padx=(8, 0))
        self._dot = tk.Label(pill, text="●", bg=_PANEL2, fg=_MUTED,
                             font=("Segoe UI", 11))
        self._dot.pack(side="left", padx=(0, 4))
        self._status_lbl = tk.Label(pill, text="stopped",
                                    bg=_PANEL2, fg=_MUTED,
                                    font=(_FONT_SEMI, 10))
        self._status_lbl.pack(side="left")
        tk.Label(hdr,
                 text=f"Python {sys.version.split()[0]}",
                 bg=_PANEL, fg=_MUTED, font=("Segoe UI", 9)).pack(side="right",
                                                                  padx=(0, 12))

        # Hairline, not a red stripe: the accent is kept for the one
        # action that matters, so it still stands out there.
        self._stripe = tk.Frame(self, bg=_BORDER, height=1)
        self._stripe.pack(fill="x")

        # Update notice. Built now, shown only if a newer build exists,
        # so an up-to-date install never sees a bar it cannot act on.
        self._build_update_bar()

        # ── Body: sidebar + log ─────────────────────────────────────────────
        body = tk.Frame(self, bg=_BG)
        body.pack(fill="both", expand=True, padx=10, pady=10)

        # Scrollable sidebar with a STICKY action bar at the top.
        # Start/Stop live above the scroll so they're always visible
        # regardless of how far down the user has scrolled.
        side_outer = tk.Frame(body, bg=_PANEL, width=280)
        side_outer.pack(side="left", fill="y", padx=(0, 10))
        side_outer.pack_propagate(False)
        self._build_sticky_actions(side_outer)
        side_canvas = tk.Canvas(side_outer, bg=_PANEL,
                                highlightthickness=0, bd=0)
        side_canvas.pack(side="top", fill="both", expand=True)
        side_inner = tk.Frame(side_canvas, bg=_PANEL)
        side_window = side_canvas.create_window(
            (0, 0), window=side_inner, anchor="nw")
        def _on_inner_configure(_):
            side_canvas.configure(scrollregion=side_canvas.bbox("all"))
        def _on_canvas_configure(e):
            side_canvas.itemconfigure(side_window, width=e.width)
        side_inner.bind("<Configure>", _on_inner_configure)
        side_canvas.bind("<Configure>", _on_canvas_configure)
        # Mousewheel scrolling when the cursor is anywhere over the
        # sidebar. We use bind (not bind_all) so the encounter table's
        # own mousewheel binding still works on the right pane.
        def _wheel(e):
            side_canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")
        for w in (side_canvas, side_inner):
            w.bind("<Enter>", lambda e: side_canvas.bind_all("<MouseWheel>", _wheel))
            w.bind("<Leave>", lambda e: side_canvas.unbind_all("<MouseWheel>"))
        self._build_sidebar(side_inner)

        right = tk.Frame(body, bg=_PANEL)
        right.pack(side="left", fill="both", expand=True)
        # Party strip on top, then the Recently Seen / Log notebook.
        self._party = _PartyStrip(right)
        self._build_log(right)

    def _lbl(self, parent, text):
        tk.Label(parent, text=text, bg=parent.cget("bg"), fg=_MUTED,
                 font=(_FONT_SEMI, 9),
                 anchor="w").pack(fill="x", padx=4, pady=(0, 6))

    def _sep(self, parent):
        tk.Frame(parent, bg=_BORDER, height=1).pack(fill="x", padx=8, pady=4)

    def _card(self, parent, title: str | None = None) -> tk.Frame:
        """An iOS-style grouped card. Returns the inner content frame."""
        wrap = tk.Frame(parent, bg=_PANEL)
        wrap.pack(fill="x", padx=12, pady=(0, 14))
        if title:
            title_row = tk.Frame(wrap, bg=_PANEL)
            title_row.pack(fill="x", padx=4, pady=(0, 6))
            tk.Label(title_row, text=title, bg=_PANEL, fg=_MUTED,
                     font=(_FONT_SEMI, 10),
                     anchor="w").pack(side="left")
        card = tk.Frame(wrap, bg=_PANEL2, padx=14, pady=12)
        card.pack(fill="x")
        return card

    def _build_sidebar(self, p):
        # Wrap sidebar contents in a top-padded frame so cards float.
        tk.Frame(p, bg=_PANEL, height=14).pack(fill="x")

        # ── Card: Azahar / detected game ────────────────────────────────────
        status_card = self._card(p, "Status")
        self._azahar_lbl = tk.Label(status_card, text="● checking…",
                                    bg=_PANEL2, fg=_MUTED,
                                    font=("Segoe UI", 11), anchor="w")
        self._azahar_lbl.pack(fill="x", pady=(0, 4))
        self._game_var = tk.StringVar(value="")
        self._game_display_lbl = tk.Label(
            status_card, text="Waiting for Azahar…",
            bg=_PANEL2, fg=_MUTED,
            font=(_FONT_SEMI, 14), anchor="w",
            wraplength=235, justify="left")
        self._game_display_lbl.pack(fill="x", pady=(0, 2))
        self._game_detect_lbl = tk.Label(
            status_card, text="",
            bg=_PANEL2, fg=_MUTED,
            font=("Segoe UI", 9), anchor="w",
            wraplength=235, justify="left")
        self._game_detect_lbl.pack(fill="x")
        self._game_var.trace_add("write", self._on_game_change)

        # ── Which emulator does THIS launcher drive? ────────────────
        # With one Azahar open this stays on "Auto" and behaves exactly
        # as before. With several open, every instance MUST be pinned:
        # otherwise each bot targets whichever window it enumerated
        # first, and two of them end up driving the same game while the
        # other runs unattended.
        tk.Frame(status_card, bg=_BORDER, height=1).pack(
            fill="x", pady=(8, 6))
        hdr = tk.Frame(status_card, bg=_PANEL2)
        hdr.pack(fill="x")
        tk.Label(hdr, text="Emulator window", bg=_PANEL2, fg=_MUTED,
                 font=(_FONT_SEMI, 9), anchor="w").pack(side="left")
        tk.Button(hdr, text="⟳", command=self._refresh_windows,
                  bg=_PANEL2, fg=_MUTED, bd=0, relief="flat",
                  activebackground=_PANEL2, activeforeground=_TEXT,
                  font=("Segoe UI", 9), cursor="hand2",
                  padx=4, pady=0).pack(side="right")
        self._window_var = tk.StringVar(value=_AUTO_WINDOW)
        self._window_menu = ttk.Combobox(
            status_card, textvariable=self._window_var,
            state="readonly", values=[_AUTO_WINDOW],
            font=(_FONT, 9), style="Dark.TCombobox")
        self._window_menu.pack(fill="x", pady=(3, 0))
        self._window_choices: dict = {}
        self._window_hint = tk.Label(
            status_card, text="", bg=_PANEL2, fg=_MUTED,
            font=("Segoe UI", 8), anchor="w",
            wraplength=235, justify="left")
        self._window_hint.pack(fill="x", pady=(2, 0))
        self._window_menu.bind("<<ComboboxSelected>>",
                               self._on_window_change)
        self._refresh_windows()

        # ── Card: Hunt setup (Method / Starter / Target) ────────────────────
        hunt_card = self._card(p, "Hunt")

        # METHOD
        tk.Label(hunt_card, text="Method", bg=_PANEL2, fg=_MUTED,
                 font=(_FONT_SEMI, 9),
                 anchor="w").pack(fill="x", pady=(0, 4))
        self._method_var = tk.StringVar(value="")
        self._method_cb = ttk.Combobox(hunt_card, textvariable=self._method_var,
                                       values=[],
                                       state="readonly",
                                       style="Dark.TCombobox")
        self._method_cb.pack(fill="x")
        self._method_warn = tk.Label(hunt_card, text="",
                                     bg=_PANEL2, fg=_WARN,
                                     font=("Segoe UI", 9), anchor="w",
                                     wraplength=235, justify="left")
        self._method_warn.pack(fill="x", pady=(2, 0))
        self._method_var.trace_add("write", self._on_method_change)

        # SOFT-RESET CONFIG (sub-frame, only visible when method=Soft reset).
        # Contains: Target dropdown + (conditional Starter picker) +
        # trainer name + press-speed slider. The trainer/speed bits
        # apply to every soft-reset variant; the Starter picker is
        # shown only when Target == "Starters".
        self._starter_frame = tk.Frame(hunt_card, bg=_PANEL2)
        tk.Frame(self._starter_frame, bg=_BORDER, height=1).pack(
            fill="x", pady=(10, 8))

        # Target — what we're soft-resetting for (Starters / Snorlax /
        # Lapras for X/Y; just Starters for other games).
        # Named, so Gifts mode can hide just these two: it shares the
        # trainer-name and press-speed controls below but has no
        # target to pick -- it evaluates whatever the dialog hands over.
        self._sr_target_lbl = tk.Label(
            self._starter_frame, text="Soft-reset target",
            bg=_PANEL2, fg=_MUTED, font=(_FONT_SEMI, 9),
            anchor="w")
        self._sr_target_lbl.pack(fill="x", pady=(0, 4))
        self._sr_target_var = tk.StringVar(value="Starters")
        self._sr_target_cb = ttk.Combobox(
            self._starter_frame, textvariable=self._sr_target_var,
            values=["Starters"], state="readonly",
            style="Dark.TCombobox")
        self._sr_target_cb.pack(fill="x", pady=(0, 8))

        # No Starter picker. The bot cannot choose a starter any more:
        # it holds a direction for the whole sequence and takes whatever
        # sits at that end of the row. A dropdown promising a choice it
        # could not deliver did nothing but tell the species gate to
        # reject perfectly good attempts.
        self._starter_hint = tk.Label(self._starter_frame, text="",
                                      bg=_PANEL2, fg=_MUTED,
                                      font=("Segoe UI", 9, "italic"),
                                      anchor="w",
                                      wraplength=235, justify="left")
        self._starter_hint.pack(fill="x", pady=(2, 8))

        # Trainer name + press-speed live in their own sub-frame so
        # the Starter picker above can be hidden / shown without
        # affecting their position (the picker uses this frame as its
        # `before=` anchor when it re-packs).
        self._sr_rest_frame = tk.Frame(self._starter_frame, bg=_PANEL2)
        self._sr_rest_frame.pack(fill="x")

        # Trainer name (OT) — used to locate the party by content. Pre-
        # filled from config.yaml so it survives between sessions.
        _seed = (_load_config().get("soft_reset", {}) or {})
        tk.Label(self._sr_rest_frame, text="Trainer name (OT)",
                 bg=_PANEL2, fg=_MUTED,
                 font=(_FONT_SEMI, 9),
                 anchor="w").pack(fill="x")
        self._trainer_var = tk.StringVar(value=str(
            _seed.get("trainer_name", "")))
        tk.Entry(self._sr_rest_frame, textvariable=self._trainer_var,
                 bg=_PANEL, fg=_TEXT, insertbackground=_TEXT,
                 bd=0, relief="flat", highlightthickness=1,
                 highlightbackground=_BORDER,
                 highlightcolor=_ACCENT2,
                 font=("Segoe UI", 10)).pack(fill="x", pady=(2, 8),
                                              ipady=4)

        # Press speed — how long each A press is HELD, which is what
        # sets the rate now that the sequence is a detect-driven spam
        # rather than a fixed cadence: 0.03s is ~33 presses/second.
        # The floor is Azahar's, not ours — below ~0.01s it can see the
        # key go down and up inside one polled frame and score no press
        # at all. Shown only for the hunts that read it (_PRESS_SPEED_MODES).
        self._press_frame = tk.Frame(self._sr_rest_frame, bg=_PANEL2)
        self._press_frame.pack(fill="x")
        ps_head = tk.Frame(self._press_frame, bg=_PANEL2)
        ps_head.pack(fill="x")
        tk.Label(ps_head, text="Press speed",
                 bg=_PANEL2, fg=_MUTED,
                 font=(_FONT_SEMI, 9),
                 anchor="w").pack(side="left")
        self._press_var = tk.DoubleVar(value=float(
            _seed.get("press_hold", 0.03)))
        self._press_val_lbl = tk.Label(
            ps_head, text=_press_rate_label(self._press_var.get()),
            bg=_PANEL2, fg=_ACCENT2,
            font=(_FONT_SEMI, 9))
        self._press_val_lbl.pack(side="right")
        tk.Scale(self._press_frame, from_=0.01, to=0.20,
                 resolution=0.01, orient="horizontal",
                 variable=self._press_var, showvalue=False,
                 bg=_PANEL2, fg=_TEXT, troughcolor=_PANEL,
                 highlightthickness=0, bd=0, sliderrelief="flat",
                 activebackground=_ACCENT,
                 command=lambda v: self._press_val_lbl.config(
                     text=_press_rate_label(float(v)))).pack(fill="x")
        tk.Label(self._press_frame,
                 text="Lower = faster button presses. Raise it if "
                      "attempts start timing out — that means Azahar "
                      "is dropping presses.",
                 bg=_PANEL2, fg=_MUTED,
                 font=("Segoe UI", 9, "italic"),
                 anchor="w", wraplength=235, justify="left"
                 ).pack(fill="x", pady=(2, 0))

        # MOVEMENT (sub-dropdown, only visible when method=Random encounters)
        self._movement_frame = tk.Frame(hunt_card, bg=_PANEL2)
        tk.Frame(self._movement_frame, bg=_BORDER, height=1).pack(
            fill="x", pady=(10, 8))
        tk.Label(self._movement_frame, text="Movement",
                 bg=_PANEL2, fg=_MUTED,
                 font=(_FONT_SEMI, 9),
                 anchor="w").pack(fill="x", pady=(0, 4))
        self._movement_choices = ["Horizontal (← →)", "Vertical (↑ ↓)"]
        self._movement_var = tk.StringVar(value=self._movement_choices[0])
        self._movement_cb = ttk.Combobox(self._movement_frame,
                                         textvariable=self._movement_var,
                                         values=self._movement_choices,
                                         state="readonly",
                                         style="Dark.TCombobox")
        self._movement_cb.pack(fill="x")
        tk.Label(self._movement_frame,
                 text="Stand on a tile where you can step both directions "
                      "in tall grass; the bot mashes the dpad pair.",
                 bg=_PANEL2, fg=_MUTED,
                 font=("Segoe UI", 9, "italic"),
                 anchor="w", wraplength=235, justify="left"
                 ).pack(fill="x", pady=(2, 6))

        # DRIFT FIX (sub-frame, only visible for the Gen 7 grass hunt).
        # Some spots drift as the wiggle runs, some do not; this picks
        # what corrects it (random_encounters.gen7_tick).
        self._drift_frame = tk.Frame(hunt_card, bg=_PANEL2)
        tk.Frame(self._drift_frame, bg=_BORDER, height=1).pack(
            fill="x", pady=(10, 8))
        tk.Label(self._drift_frame, text="Drift fix",
                 bg=_PANEL2, fg=_MUTED,
                 font=(_FONT_SEMI, 9),
                 anchor="w").pack(fill="x", pady=(0, 4))
        self._drift_choices = {"Auto (hold the spot)": "auto", "Off": "off",
                               "Up tick": "up", "Down tick": "down"}
        self._drift_var = tk.StringVar(value="Auto (hold the spot)")
        ttk.Combobox(self._drift_frame, textvariable=self._drift_var,
                     values=list(self._drift_choices), state="readonly",
                     style="Dark.TCombobox").pack(fill="x")
        tk.Label(self._drift_frame,
                 text="Auto pushes back to your starting spot when the "
                      "player drifts. Off sends no extra pushes (for a "
                      "spot that does not drift). Up / Down tick adds a "
                      "short push that way every 15 wiggles.",
                 bg=_PANEL2, fg=_MUTED,
                 font=("Segoe UI", 9, "italic"),
                 anchor="w", wraplength=235, justify="left"
                 ).pack(fill="x", pady=(2, 6))

        # NOIBAT (sub-frame, only visible when method=Noibat).
        # Which way the shaking spot is from where the player saved.
        # Four ways, not the encounter mode's two axes: this holds ONE
        # direction to walk into a specific tile, it does not pace back
        # and forth along a line.
        self._noibat_frame = tk.Frame(hunt_card, bg=_PANEL2)
        tk.Frame(self._noibat_frame, bg=_BORDER, height=1).pack(
            fill="x", pady=(10, 8))
        tk.Label(self._noibat_frame, text="Shaking spot direction",
                 bg=_PANEL2, fg=_MUTED,
                 font=(_FONT_SEMI, 9),
                 anchor="w").pack(fill="x", pady=(0, 4))
        self._noibat_dirs = ["Up (↑)", "Right (→)",
                             "Down (↓)", "Left (←)"]
        self._noibat_dir_var = tk.StringVar(value=self._noibat_dirs[0])
        ttk.Combobox(self._noibat_frame,
                     textvariable=self._noibat_dir_var,
                     values=self._noibat_dirs, state="readonly",
                     style="Dark.TCombobox").pack(fill="x")
        tk.Label(self._noibat_frame,
                 text="Save standing beside the spot, facing it. The "
                      "bot HOLDS this direction to walk in, then resets "
                      "unless it is a shiny Noibat — a shiny of any "
                      "other species is reset over too (saved to "
                      "targets/ first).",
                 bg=_PANEL2, fg=_MUTED,
                 font=("Segoe UI", 9, "italic"),
                 anchor="w", wraplength=235, justify="left"
                 ).pack(fill="x", pady=(2, 6))

        # Battle-wait slider — how long to wait after a wild appears
        # before fleeing. Emulator speed varies a lot per user, so
        # this is tunable live (maps to random_encounters.flee_delay).
        fd_head = tk.Frame(self._movement_frame, bg=_PANEL2)
        fd_head.pack(fill="x")
        tk.Label(fd_head, text="Battle wait before flee",
                 bg=_PANEL2, fg=_MUTED, font=(_FONT_SEMI, 9),
                 anchor="w").pack(side="left")
        self._flee_var = tk.DoubleVar(value=5.0)
        self._flee_val_lbl = tk.Label(
            fd_head, text="5.0 s", bg=_PANEL2, fg=_ACCENT2,
            font=(_FONT_SEMI, 9))
        self._flee_val_lbl.pack(side="right")
        tk.Scale(self._movement_frame, from_=0.5, to=12.0,
                 resolution=0.5, orient="horizontal",
                 variable=self._flee_var, showvalue=False,
                 bg=_PANEL2, fg=_TEXT, troughcolor=_PANEL,
                 highlightthickness=0, bd=0, sliderrelief="flat",
                 activebackground=_ACCENT,
                 command=lambda v: self._flee_val_lbl.config(
                     text=f"{float(v):.1f} s")).pack(fill="x")
        tk.Label(self._movement_frame,
                 text="Higher = slower emulator / longer battle intro. "
                      "If it flees before the menu appears, raise this.",
                 bg=_PANEL2, fg=_MUTED,
                 font=("Segoe UI", 9, "italic"),
                 anchor="w", wraplength=235, justify="left"
                 ).pack(fill="x", pady=(2, 0))

        # FISHING (sub-frame, only visible when method=Fishing).
        # One knob: time between the Y cast and the A hook. Different
        # rods / Azahar speeds want slightly different settles.
        self._fishing_frame = tk.Frame(hunt_card, bg=_PANEL2)
        tk.Frame(self._fishing_frame, bg=_BORDER, height=1).pack(
            fill="x", pady=(10, 8))
        tk.Label(self._fishing_frame, text="Fishing",
                 bg=_PANEL2, fg=_MUTED,
                 font=(_FONT_SEMI, 9),
                 anchor="w").pack(fill="x", pady=(0, 6))
        # Battle wait before flee — analogous to the encounter slider
        # but separate because the fishing intro (rod-reel + leap +
        # "Oh! A bite!" dialog) is longer; default 9.0s.
        ff_head = tk.Frame(self._fishing_frame, bg=_PANEL2)
        ff_head.pack(fill="x")
        tk.Label(ff_head, text="Battle wait before flee",
                 bg=_PANEL2, fg=_MUTED, font=(_FONT_SEMI, 9),
                 anchor="w").pack(side="left")
        self._fish_flee_var = tk.DoubleVar(value=9.0)
        self._fish_flee_lbl = tk.Label(
            ff_head, text="9.0 s", bg=_PANEL2, fg=_ACCENT2,
            font=(_FONT_SEMI, 9))
        self._fish_flee_lbl.pack(side="right")
        tk.Scale(self._fishing_frame, from_=3.0, to=12.0,
                 resolution=0.5, orient="horizontal",
                 variable=self._fish_flee_var, showvalue=False,
                 bg=_PANEL2, fg=_TEXT, troughcolor=_PANEL,
                 highlightthickness=0, bd=0, sliderrelief="flat",
                 activebackground=_ACCENT,
                 command=lambda v: self._fish_flee_lbl.config(
                     text=f"{float(v):.1f} s")).pack(fill="x")
        tk.Label(self._fishing_frame,
                 text="Time to wait between detecting the wild and "
                      "touching RUN. Lower if the flee animation feels "
                      "slow; raise if RUN gets eaten by the battle "
                      "intro text.",
                 bg=_PANEL2, fg=_MUTED,
                 font=("Segoe UI", 9, "italic"),
                 anchor="w", wraplength=235, justify="left"
                 ).pack(fill="x", pady=(2, 0))

        # TARGET FILTER (always visible)
        # Keep a reference to the divider so _on_method_change can pack
        # the starter frame BEFORE it (between method and target rather
        # than below the target combo).
        self._target_divider = tk.Frame(hunt_card, bg=_BORDER, height=1)
        self._target_divider.pack(fill="x", pady=(10, 8))
        tk.Label(hunt_card, text="Target filter",
                 bg=_PANEL2, fg=_MUTED,
                 font=(_FONT_SEMI, 9),
                 anchor="w").pack(fill="x", pady=(0, 4))
        self._target_choices = [
            "Shiny only",
            "Any (first match)",
            "Perfect IVs (6×31)",
            "5+ perfect IVs",
            "Shiny + 4+ perfect IVs",
        ]
        self._target_var = tk.StringVar(value="Shiny only")
        self._target_cb = ttk.Combobox(hunt_card, textvariable=self._target_var,
                                       values=self._target_choices,
                                       state="readonly",
                                       style="Dark.TCombobox")
        self._target_cb.pack(fill="x")
        self._refresh_method_options()

        # Options card removed (was clutter in the common hunt flow).
        # Dry-run and verbose-logging are still wired for run.py CLI
        # users; the launcher just always sends both off. We keep the
        # BooleanVars so _start_bot doesn't need conditionals.
        self._dry_var = tk.BooleanVar(value=False)
        self._verb_var = tk.BooleanVar(value=False)

        # ── Card: stream overlays + Discord ─────────────────────────────────
        share = self._card(p, "Stream & Discord")

        def small_btn(parent, text, cmd):
            b = tk.Button(parent, text=text, command=cmd, bg=_PANEL3, fg=_TEXT,
                          relief="flat", bd=0, font=(_FONT, 9), cursor="hand2",
                          activebackground=_PANEL3, activeforeground=_TEXT,
                          padx=10, pady=3, highlightthickness=0)
            _hover(b)
            return b

        if self._overlay is not None:
            for layout, what in (("bar", "counter bar"), ("panel", "stats panel")):
                row = tk.Frame(share, bg=_PANEL2)
                row.pack(fill="x", pady=(0, 6))
                tk.Label(row, text=what.capitalize(), bg=_PANEL2, fg=_TEXT,
                         font=(_FONT, 10), anchor="w").pack(side="left")
                url = self._overlay.url(layout)
                small_btn(row, "Copy link",
                          lambda u=url, w=what: self._copy(u, w)).pack(side="right")
            hint = ("In OBS, add a Browser Source with the link. The "
                    "background is transparent.")
        else:
            hint = ("Overlays are off: their port is in use. Set "
                    "stream.port in config.yaml.")
        tk.Label(share, text=hint, bg=_PANEL2, fg=_MUTED, font=(_FONT, 8),
                 anchor="w", wraplength=235, justify="left").pack(fill="x")

        tk.Frame(share, bg=_BORDER, height=1).pack(fill="x", pady=(10, 8))
        tk.Label(share, text="Discord webhook", bg=_PANEL2, fg=_MUTED,
                 font=(_FONT_SEMI, 9), anchor="w").pack(fill="x")
        from pokebot import discord_notify
        self._webhook_var = tk.StringVar(
            value=discord_notify.load_webhook(self._discord_path))
        tk.Entry(share, textvariable=self._webhook_var, show="•",
                 bg=_PANEL3, fg=_TEXT, insertbackground=_TEXT, relief="flat",
                 font=(_FONT, 9), highlightthickness=1,
                 highlightbackground=_BORDER, highlightcolor=_MUTED
                 ).pack(fill="x", pady=(3, 6), ipady=4)
        btns = tk.Frame(share, bg=_PANEL2)
        btns.pack(fill="x")
        small_btn(btns, "Save", self._save_webhook).pack(side="left")
        small_btn(btns, "Send test", self._test_webhook).pack(side="left", padx=(6, 0))
        self._discord_lbl = tk.Label(
            share, bg=_PANEL2, fg=_MUTED, font=(_FONT, 8), anchor="w",
            wraplength=235, justify="left",
            text=("Shinies are posted to this webhook."
                  if self._webhook_var.get() else
                  "Paste a channel webhook (Channel settings → "
                  "Integrations → Webhooks) to get a post per shiny."))
        self._discord_lbl.pack(fill="x", pady=(6, 0))

    def _build_sticky_actions(self, parent):
        """Always-visible Start/Stop bar at the top of the sidebar."""
        bar = tk.Frame(parent, bg=_PANEL, padx=12, pady=12)
        bar.pack(side="top", fill="x")
        self._start_btn = tk.Button(
            bar, text="▶  Start Bot", command=self._start_bot,
            bg=_ACCENT, fg="white", relief="flat", bd=0,
            font=(_FONT_SEMI, 12), cursor="hand2",
            activebackground=_ACCENT, activeforeground="white",
            padx=10, pady=11, highlightthickness=0)
        self._start_btn.pack(fill="x")
        _hover(self._start_btn)
        self._stop_btn = tk.Button(
            bar, text="■  Stop Bot", command=self._stop_bot,
            bg=_PANEL3, fg=_MUTED, relief="flat", bd=0,
            font=(_FONT, 10), cursor="hand2", state="disabled",
            activebackground=_PANEL3, activeforeground=_MUTED,
            padx=10, pady=8, highlightthickness=0)
        self._stop_btn.pack(fill="x", pady=(8, 0))
        _hover(self._stop_btn)
        # Hairline divider between sticky bar and scrollable area.
        tk.Frame(parent, bg=_BORDER, height=1).pack(side="top", fill="x")

    def _btn(self, parent, text, cmd, bg=_ACCENT, fg="white",
             state="normal", subtle=False):
        b = tk.Button(parent, text=text, command=cmd,
                      bg=bg, fg=fg, relief="flat",
                      font=("Segoe UI", 10, "bold" if not subtle else "normal"),
                      cursor="hand2",
                      activebackground=bg, activeforeground=fg,
                      padx=10, pady=7, bd=0, state=state,
                      highlightthickness=0)
        b.pack(fill="x", padx=12, pady=3)
        _hover(b)
        return b

    # ---- Updates ----------------------------------------------------------

    def _build_update_bar(self) -> None:
        """A strip that appears only when a newer build is published."""
        self._update_bar = tk.Frame(self, bg=_PANEL2, padx=14, pady=8)
        self._update_lbl = tk.Label(self._update_bar, text="", bg=_PANEL2,
                                    fg=_TEXT, font=("Segoe UI", 10),
                                    anchor="w", justify="left")
        self._update_lbl.pack(side="left", fill="x", expand=True)
        self._update_btn = tk.Button(
            self._update_bar, text="Update now", command=self._apply_update,
            bg=_ACCENT, fg="white", relief="flat", bd=0,
            font=(_FONT_SEMI, 9), cursor="hand2",
            activebackground=_ACCENT, activeforeground="white",
            padx=12, pady=4, highlightthickness=0)
        self._update_btn.pack(side="right", padx=(10, 0))
        tk.Button(
            self._update_bar, text="✕", command=self._hide_update_bar,
            bg=_PANEL2, fg=_MUTED, relief="flat", bd=0,
            font=("Segoe UI", 9), cursor="hand2",
            activebackground=_PANEL2, activeforeground=_TEXT,
            padx=6, pady=4, highlightthickness=0).pack(side="right")

    def _show_update_bar(self, text: str) -> None:
        self._update_lbl.config(text=text)
        self._update_bar.pack(fill="x", after=self._stripe)

    def _hide_update_bar(self) -> None:
        self._update_bar.pack_forget()

    def _start_update_check(self) -> None:
        """Ask GitHub what the current build is, off the UI thread."""
        from pokebot import updater
        if not updater.should_check_on_start(self._cfg):
            return
        threading.Thread(target=self._update_check_worker,
                         daemon=True, name="UpdateCheck").start()

    def _update_check_worker(self) -> None:
        try:
            from pokebot import updater
            result = updater.check(ROOT)
        except Exception as exc:
            # A version check is never worth taking the launcher down
            # for; the bot works perfectly well un-updated.
            detail = str(exc)
            self.after(0, lambda: self._log(
                f"Update check failed: {detail}", "muted"))
            return
        self.after(0, self._on_update_checked, result)

    def _on_update_checked(self, result) -> None:
        if not result.ok:
            self._log(f"Update check: {result.detail}", "muted")
            return
        if not result.available:
            self._log(f"Up to date ({result.local.short}).", "muted")
            return
        subject = (result.remote.subject or "").strip()
        self._show_update_bar(
            "A newer build is available — " + result.detail
            + (f'   "{subject}"' if subject else ""))
        self._log(f"Update available: {result.detail}", "good")

    def _apply_update(self) -> None:
        # Replacing files under a running bot is how you get a half-new
        # tree and a confusing traceback. Make it stop first.
        if self._bot.running:
            messagebox.showwarning(
                "Bot is running",
                "Stop the bot before updating — its files are in use.")
            return
        if not messagebox.askyesno(
                "Update pokebot-3ds",
                "Download and install the latest build?\n\n"
                "Your config.yaml, your targets/ exports and your stats "
                "are kept. Replaced files are backed up so you can roll "
                "back."):
            return
        self._update_btn.config(state="disabled", text="Updating…")
        threading.Thread(target=self._update_apply_worker,
                         daemon=True, name="UpdateApply").start()

    def _update_apply_worker(self) -> None:
        try:
            from pokebot import updater
            result = updater.apply_update(
                ROOT, on_log=lambda m: self.after(0, self._log, f"  {m}"))
            if result.ok:
                updater.prune_backups(ROOT)
        except Exception as exc:
            detail = str(exc)
            self.after(0, lambda: self._log(
                f"Update failed: {detail}", "error"))
            self.after(0, lambda: self._update_btn.config(
                state="normal", text="Update now"))
            return
        self.after(0, self._on_update_applied, result)

    def _on_update_applied(self, result) -> None:
        self._update_btn.config(state="normal", text="Update now")
        if not result.ok:
            self._log(f"Update failed: {result.detail}", "error")
            messagebox.showerror("Update failed", result.detail)
            return
        self._log(result.detail, "good")
        self._hide_update_bar()
        if result.restart_required:
            messagebox.showinfo(
                "Update installed",
                result.detail
                + "\n\nClose and reopen pokebot-3ds to run the new "
                  "version.")
        else:
            messagebox.showinfo("Already current", result.detail)

    def _build_log(self, parent):
        # Two-tab Notebook: "Recently Seen" (sprite encounter table) + "Log".
        nb = ttk.Notebook(parent, style="Dark.TNotebook")
        nb.pack(fill="both", expand=True, padx=6, pady=(4, 6))

        # ── Recently Seen tab ───────────────────────────────────────────────
        seen_tab = tk.Frame(nb, bg=_PANEL)
        nb.add(seen_tab, text="Recently seen")
        self._seen = _RecentlySeen(seen_tab)

        # ── Log tab ─────────────────────────────────────────────────────────
        log_tab = tk.Frame(nb, bg=_PANEL)
        nb.add(log_tab, text="Log")
        self._tabs, self._log_tab = nb, log_tab
        self._error_shown = False
        log_hdr = tk.Frame(log_tab, bg=_PANEL)
        log_hdr.pack(fill="x", padx=10, pady=(8, 2))
        clear = tk.Button(log_hdr, text="Clear", command=self._clear_log,
                          bg=_PANEL3, fg=_TEXT, relief="flat", bd=0,
                          font=(_FONT, 9), cursor="hand2",
                          activebackground=_PANEL3, activeforeground=_TEXT,
                          padx=10, pady=3, highlightthickness=0)
        clear.pack(side="right")
        _hover(clear)

        self._log_box = scrolledtext.ScrolledText(
            log_tab, bg=_PANEL2, fg=_TEXT,
            font=("Consolas", 10), relief="flat", bd=0,
            state="disabled", wrap="word",
        )
        self._log_box.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        for tag, col in (("good", _GOOD), ("warn", _WARN),
                         ("error", _DANGER), ("accent", _ACCENT2),
                         ("muted", _MUTED)):
            self._log_box.tag_config(tag, foreground=col)

    # ---- Game / method helpers --------------------------------------------

    def _on_game_change(self, *_):
        self._refresh_method_options()

    def _current_methods(self):
        try:
            from pokebot.games import methods_for
            return methods_for(self._game_var.get())
        except Exception:
            return []

    def _refresh_method_options(self):
        # No game: nothing to offer yet, or one missed status poll. Listing
        # methods anyway let a pick turn into Manual control unnoticed.
        if not self._game_var.get():
            return
        methods = self._current_methods()
        labels = [m.label for m in methods]
        self._method_cb.configure(values=labels)
        # Preserve user's choice if still valid; otherwise pick a sane default.
        if self._method_var.get() not in labels:
            self._method_var.set(labels[0] if labels else "")
        self._refresh_sr_target_options()
        self._on_method_change()

    def _selected_method(self):
        for m in self._current_methods():
            if m.label == self._method_var.get():
                return m
        return None

    def _has_offsets_configured(self) -> bool:
        """True if the bot has a usable party_base for the detected game."""
        # Always re-read config.yaml so offsets pasted after the launcher
        # opened are picked up without a relaunch.
        try:
            self._cfg = _load_config()
        except Exception:
            pass
        # 1. config.yaml override.
        cfg = (self._cfg or {}).get("offsets") or {}
        for v in cfg.values():
            if not v:
                continue
            try:
                if (int(v, 0) if isinstance(v, str) else int(v)):
                    return True
            except (TypeError, ValueError):
                continue
        # 2. Game registry pre-set offsets.
        try:
            from pokebot.games import GAMES
            g = GAMES.get(self._game_var.get())
            if g and (g.offsets.party_base or g.offsets.foe_base):
                return True
        except Exception:
            pass
        return False

    def _refresh_sr_target_options(self):
        """Repopulate the Soft-reset target sub-dropdown for the
        current game. X/Y get the full list (Starters / Snorlax /
        Lapras); other games default to just Starters."""
        try:
            from pokebot.games import soft_reset_targets_for
            options = soft_reset_targets_for(self._game_var.get())
        except Exception:
            options = ["Starters"]
        self._sr_target_cb.configure(values=options)
        if self._sr_target_var.get() not in options:
            self._sr_target_var.set(options[0] if options else "Starters")

    def _on_method_change(self, *_):
        m = self._selected_method()
        # Method descriptions removed by request — keep only the
        # critical shiny-locked safety warning (rarely shown).
        warn = ("⚠ Shiny-locked: this Pokémon cannot be shiny in this "
                "game (see README)." if (m and m.shiny_locked) else "")
        self._method_warn.config(text=warn)

        # Show / hide the method-specific sub-dropdowns. Pack them
        # BEFORE the target divider so the layout inside Hunt card is
        # Method → (Starter or Movement) → Target.
        self._starter_frame.pack_forget()
        self._movement_frame.pack_forget()
        self._fishing_frame.pack_forget()
        self._noibat_frame.pack_forget()
        self._drift_frame.pack_forget()
        if m and m.mode == "soft_reset":
            self._starter_frame.pack(fill="x", pady=(4, 0),
                                     before=self._target_divider)
            self._sr_target_lbl.pack(fill="x", pady=(0, 4),
                                     before=self._starter_hint)
            self._sr_target_cb.pack(fill="x", pady=(0, 8),
                                    before=self._starter_hint)
            self._starter_hint.config(
                text=f"Save at {_starter_spot(self._game_var.get())} with an EMPTY "
                     "party. Whichever starter is at the held end of the "
                     "row is the one taken — change the species in PKHeX "
                     "afterwards if you want a different one.")
        elif m and m.mode == "static_encounter":
            self._starter_frame.pack(fill="x", pady=(4, 0),
                                     before=self._target_divider)
            self._sr_target_lbl.pack_forget()
            self._sr_target_cb.pack_forget()
            self._starter_hint.config(
                text="Stand in front of the Pokémon, facing it, and SAVE "
                     "there. Not shiny resets; a SHINY stops all input "
                     "and leaves the battle for you to catch.")
        elif m and m.mode == "sandygast":
            self._starter_frame.pack(fill="x", pady=(4, 0),
                                     before=self._target_divider)
            self._sr_target_lbl.pack_forget()
            self._sr_target_cb.pack_forget()
            self._starter_hint.config(
                text="SAVE on Hano Beach at the edge of the sand, facing "
                     "into it. Steps Up until a battle; only a SHINY "
                     "SANDYGAST stops all input — Staryu (even shiny) is "
                     "reset over.")
        elif m and m.mode == "ub_grass":
            self._starter_frame.pack(fill="x", pady=(4, 0),
                                     before=self._target_divider)
            self._sr_target_lbl.pack_forget()
            self._sr_target_cb.pack_forget()
            self._starter_hint.config(
                text="SAVE in Poni Grove tall grass, no NPC next to you. "
                     "Wiggles Left / Right until a battle; not shiny "
                     "resets, a SHINY stops all input (no catch).")
        elif m and m.mode in ("wimpod", "static_step"):
            self._starter_frame.pack(fill="x", pady=(4, 0),
                                     before=self._target_divider)
            self._sr_target_lbl.pack_forget()
            self._sr_target_cb.pack_forget()
            self._starter_hint.config(
                text=("SAVE in a Wimpod's path while it is running at you. "
                      "The bot never moves: A only through the title and "
                      "Continue. Not shiny resets; a SHINY stops all input."
                      if m.mode == "wimpod" else
                      "SAVE in the Ultra Space Wilds one step short of the "
                      "legendary / Ultra Beast, facing it. Not shiny "
                      "resets; a SHINY stops all input."))
        elif m and m.mode == "usum_starters":
            self._starter_frame.pack(fill="x", pady=(4, 0),
                                     before=self._target_divider)
            self._sr_target_lbl.pack_forget()
            self._sr_target_cb.pack_forget()
            self._starter_hint.config(
                text="SAVE in Route 1's tall grass before the starters "
                     "appear, EMPTY party. Spams A and taps Left; the "
                     "starter is read at the nickname question. Not shiny "
                     "resets; a SHINY stops all input there — answer it "
                     "yourself, don't reset.")
        elif m and m.mode == "gen7_gifts":
            self._starter_frame.pack(fill="x", pady=(4, 0),
                                     before=self._target_divider)
            self._sr_target_lbl.pack_forget()
            self._sr_target_cb.pack_forget()
            self._starter_hint.config(
                text="Leave a PARTY SLOT OPEN, stand facing whoever gives "
                     "the Pokémon, and SAVE there. Spams A until it is in "
                     "the party; not shiny resets. A SHINY stops all input "
                     "at the nickname question — answer it yourself, then "
                     "save.")
        elif m and m.mode == "type_null":
            self._starter_frame.pack(fill="x", pady=(4, 0),
                                     before=self._target_divider)
            self._sr_target_lbl.pack_forget()
            self._sr_target_cb.pack_forget()
            self._starter_hint.config(
                text="Leave a PARTY SLOT OPEN, stand just left of Gladion "
                     "and SAVE there. Taps Right and spams A until Type: "
                     "Null is in the party; not shiny resets. A SHINY stops "
                     "all input at the nickname question — answer it "
                     "yourself, then save.")
        elif m and m.mode == "poipole":
            self._starter_frame.pack(fill="x", pady=(4, 0),
                                     before=self._target_divider)
            self._sr_target_lbl.pack_forget()
            self._sr_target_cb.pack_forget()
            self._starter_hint.config(
                text="Leave a PARTY SLOT OPEN, stand facing the Ultra Recon "
                     "Squad member who gives Poipole, and SAVE there. Spams "
                     "A until Poipole is in the party; not shiny resets. A "
                     "SHINY stops all input at the nickname question — "
                     "answer it yourself, then save.")
        elif m and m.mode == "gifts":
            # Same trainer-name control, no target picker: this mode
            # evaluates whatever it is handed. (No press speed either:
            # it reads gift_press_hold.)
            self._starter_frame.pack(fill="x", pady=(4, 0),
                                     before=self._target_divider)
            self._sr_target_lbl.pack_forget()
            self._sr_target_cb.pack_forget()
            self._starter_hint.config(
                text="Leave at least one PARTY SLOT OPEN, stand facing "
                     "whoever gives the Pokémon, and SAVE there. Every "
                     "attempt returns to that save. A shiny stops the "
                     "bot — decline the nickname with B, then save.")
        elif m and m.mode == "encounter":
            # Sweet Scent mode picks no direction — it pulls the
            # horde from a menu — so the Movement panel stays hidden.
            self._movement_frame.pack(fill="x", pady=(4, 0),
                                      before=self._target_divider)
        elif m and m.mode == "fishing":
            self._fishing_frame.pack(fill="x", pady=(4, 0),
                                     before=self._target_divider)
        elif m and m.mode == "noibat":
            self._noibat_frame.pack(fill="x", pady=(4, 0),
                                    before=self._target_divider)
        elif m and m.mode == "gen7_encounter":
            self._drift_frame.pack(fill="x", pady=(4, 0),
                                   before=self._target_divider)
        if m and m.mode in self._PRESS_SPEED_MODES:
            self._press_frame.pack(fill="x")
        else:
            self._press_frame.pack_forget()

    # ---- Live Azahar status polling ----------------------------------------

    def _status_poll_loop(self):
        # Lazy-imported so the poller works even if a stale `pokebot`
        # build is on disk; we re-import each tick.
        while self._poll_alive:
            status = {"state": "no_rpc"}
            try:
                from pokebot.citra_rpc import quick_status
                status = quick_status(timeout=0.4)
            except Exception:
                pass
            try:
                self.after(0, self._apply_status, status)
            except Exception:
                return
            time.sleep(2.0)

    def _refresh_windows(self):
        """Re-enumerate the open emulator windows into the dropdown."""
        try:
            from pokebot.platform_utils import list_azahar_windows
            wins = list_azahar_windows()
        except Exception as exc:
            self._window_hint.config(
                text=f"Could not list windows: {exc}", fg=_WARN)
            return

        previous = self._window_var.get()
        labels = [_AUTO_WINDOW]
        self._window_choices = {}
        for w in wins:
            label = f"{w['title']}  (pid {w['pid']})"
            labels.append(label)
            self._window_choices[label] = w
        self._window_menu.config(values=labels)
        # Keep the current pick if that window is still open; a
        # selection silently reverting to Auto is how a restarted
        # emulator would quietly re-point this launcher at the wrong
        # instance.
        self._window_var.set(previous if previous in labels
                             else _AUTO_WINDOW)
        self._apply_window_scope()

        n = len(wins)
        if n == 0:
            self._window_hint.config(text="No emulator window detected.",
                                     fg=_MUTED)
        elif n == 1:
            self._window_hint.config(text="1 emulator window detected.",
                                     fg=_MUTED)
        elif self._window_var.get() == _AUTO_WINDOW:
            self._window_hint.config(
                text=f"{n} windows open — pick one, or two bots will "
                     f"drive the same game.", fg=_WARN)
        else:
            self._window_hint.config(
                text=f"{n} windows open — this launcher drives the one "
                     f"selected above.", fg=_MUTED)

    def _apply_window_scope(self) -> None:
        """Scope persisted stats to the selected window."""
        sel = self._window_choices.get(self._window_var.get())
        set_stats_scope(sel["title"] if sel else "")

    def _on_window_change(self, _evt=None) -> None:
        """User picked a different emulator: re-scope and reload totals."""
        self._apply_window_scope()
        seen = getattr(self, "_seen", None)
        if seen is not None:
            seen.reload_stats()
        self._refresh_windows()

    def _selected_window(self):
        return self._window_choices.get(self._window_var.get())

    @staticmethod
    def _azahar_window_open() -> bool:
        """Is an emulator window on screen right now?

        Distinguishes "Azahar isn't running" from "Azahar is running
        but won't talk to us", which need opposite fixes.
        """
        try:
            from pokebot.platform_utils import list_azahar_windows
            return bool(list_azahar_windows())
        except Exception:
            return False

    def _apply_status(self, status: dict):
        state = status.get("state", "no_rpc")
        if state == "no_rpc":
            # "No RPC" has two unrelated causes, and calling both of
            # them "not detected" sent a user hunting for an emulator
            # that was open in front of them. When a window is up, the
            # emulator is fine and its RPC server is simply switched
            # off -- which is the default on a fresh install. Say which
            # of the two it is, and where the switch lives.
            if self._azahar_window_open():
                self._azahar_lbl.config(
                    text="● Azahar up, RPC server off", fg=_DANGER)
                self._game_detect_lbl.config(
                    text="Emulation > Configure > Debug > tick "
                         "'Enable RPC server', then restart Azahar.")
            else:
                self._azahar_lbl.config(text="● Azahar not detected",
                                        fg=_DANGER)
                self._game_detect_lbl.config(
                    text="Open Azahar and load a Gen 6/7 game.")
            self._game_display_lbl.config(text="Waiting for Azahar…",
                                          fg=_MUTED)
            if self._game_var.get():
                self._game_var.set("")
            self._last_detected_game = None
            return
        if state == "running":
            self._azahar_lbl.config(text="● Azahar running", fg=_WARN)
            self._game_detect_lbl.config(
                text="No Pokémon Gen 6/7 process loaded yet.")
            self._game_display_lbl.config(text="No game loaded", fg=_WARN)
            if self._game_var.get():
                self._game_var.set("")
            self._last_detected_game = None
            return
        if state == "game":
            self._azahar_lbl.config(text="● Azahar + game ready", fg=_GOOD)
            self._game_detect_lbl.config(
                text=f"Detected: {status.get('game', '?')}")
            self._game_display_lbl.config(
                text=status.get("game", "?"), fg=_GOOD)
            tid = status.get("title_id")
            if tid:
                try:
                    from pokebot.games import find_game_by_title_id
                    g = find_game_by_title_id(tid)
                except Exception:
                    g = None
                if g and g.key != self._last_detected_game:
                    self._last_detected_game = g.key
                    if self._game_var.get() != g.key:
                        self._game_var.set(g.key)
                        self._log(f"Auto-selected detected game: {g.key}",
                                  "accent")

    # ---- Offset status helper (no-op stub; kept so callers don't break) ----

    # ---- Actions -----------------------------------------------------------

    #: The hunts that read soft_reset.press_hold, the key --press-speed
    #: sets. The rest have their own (static_press_hold, gift_press_hold),
    #: so the slider would be a dead control for them.
    _PRESS_SPEED_MODES = ("soft_reset", "usum_starters", "gen7_gifts",
                          "type_null", "poipole")

    _TARGET_FILTER_FLAG = {
        "Shiny only":               "shiny",
        "Any (first match)":        "any",
        "Perfect IVs (6×31)":       "perfect6",
        "5+ perfect IVs":           "perfect5",
        "Shiny + 4+ perfect IVs":   "shiny+perfect4",
    }

    def _start_bot(self):
        if self._bot.running:
            return
        if not self._game_var.get():
            messagebox.showwarning(
                "No game detected",
                "Azahar isn't running a Gen 6/7 game yet. Open Azahar "
                "and load your ROM, then try again.")
            return
        method = self._selected_method()
        if not method:
            messagebox.showwarning(
                "No method selected",
                "Pick a method from the dropdown first.")
            return
        # No more preflight modal — soft_reset auto-discovers offsets
        # after the first starter is in the party. The bot logs its
        # progress, and we just note it here so the user knows the first
        # iteration takes a bit longer than subsequent ones.
        if not self._has_offsets_configured():
            self._log("First run — bot will auto-discover memory offsets "
                      "after the first starter is received (~1 min one-time "
                      "scan). Subsequent resets are full-speed.", "warn")
        # Validate starter sub-selection when soft-resetting for the
        # lab starters (Snorlax / Lapras don't need one).
        chosen_sr_target = None
        if method.mode == "soft_reset":
            chosen_sr_target = self._sr_target_var.get().strip().lower() \
                or "starters"
            # No --starter. The bot holds a direction and takes what is
            # at that end of the row, so naming a species could only ever
            # tell the gate to reject attempts that were fine.
            chosen_starter = None
        else:
            chosen_starter = method.starter
        # Resolve the movement axis for encounter mode.
        chosen_movement = None
        if method.movement:
            # The method itself fixes the axis (the Crystal modes ship
            # one entry per direction). This has to come first: the
            # branch below only fires for the Gen 6 mode names, so a
            # Crystal "vertical" method silently walked horizontally.
            chosen_movement = method.movement
        elif method.mode in ("encounter", "horde", "sweet_scent"):
            chosen_movement = (
                "vertical"
                if "Vertical" in self._movement_var.get()
                else "horizontal"
            )
        args = ["--mode", method.mode]
        game = self._game_var.get()
        if game:
            args += ["--game", game]
        if chosen_starter:
            args += ["--starter", chosen_starter]
        if chosen_sr_target:
            args += ["--soft-reset-target", chosen_sr_target]
        if chosen_movement:
            args += ["--movement", chosen_movement]
        if method.mode in ("encounter", "horde", "sweet_scent"):
            try:
                args += ["--flee-delay", f"{float(self._flee_var.get()):.1f}"]
            except Exception:
                pass
        if method.mode == "fishing":
            try:
                args += ["--flee-delay",
                         f"{float(self._fish_flee_var.get()):.1f}"]
            except Exception:
                pass
        # Gifts reads the same soft_reset config section as the
        # targeted soft-resets, so it needs the same two flags. Without
        # the trainer name it cannot tell which PK6 are YOURS, and
        # reports "No party found" on a perfectly good save.
        if method.mode == "gen7_encounter":
            args += ["--gen7-tick",
                     self._drift_choices.get(self._drift_var.get(), "auto")]
        if method.mode == "noibat":
            # "Up (↑)" -> "up"
            args += ["--noibat-direction",
                     self._noibat_dir_var.get().split()[0].lower()]
        if method.mode in ("soft_reset", "gifts", "static_encounter",
                           "usum_starters", "static_step", "wimpod",
                           "gen7_gifts", "sandygast", "type_null",
                           "poipole", "ub_grass"):
            tn = self._trainer_var.get().strip()
            if tn:
                args += ["--trainer-name", tn]
        if method.mode in self._PRESS_SPEED_MODES:
            try:
                args += ["--press-speed",
                         f"{float(self._press_var.get()):.2f}"]
            except Exception:
                pass
        flag = self._TARGET_FILTER_FLAG.get(self._target_var.get())
        if flag:
            args += ["--target", flag]
        if self._dry_var.get():
            args += ["--dry-run"]
        if self._verb_var.get():
            args += ["--verbose"]
        # Pin the bot to this launcher's emulator. Both selectors are
        # passed: the pid is exact, and the title lets the bot
        # re-acquire the same window if Azahar restarts mid-hunt.
        window = self._selected_window()
        if window:
            args += ["--window-pid", str(window["pid"]),
                     "--window-title", window["title"]]
            self._log(f"Driving window: {window['title']} "
                      f"(pid {window['pid']})", "muted")
        elif len(self._window_choices) > 1:
            if not messagebox.askyesno(
                    "Several emulators are open",
                    f"{len(self._window_choices)} Azahar windows are open "
                    f"but this launcher is set to "
                    f"“{_AUTO_WINDOW}”.\n\n"
                    "The bot will drive whichever it finds first, which "
                    "may be the one another instance is already using.\n\n"
                    "Start anyway?"):
                return
        self._log(f"Starting bot — {method.label}", "accent")
        if method.shiny_locked:
            self._log("Note: target is shiny-locked. Bot will run but "
                      "this Pokémon cannot legitimately be shiny.",
                      "warn")
        # Wipe the party strip so the user sees a clean slate while
        # the bot spins up — otherwise it keeps showing whatever the
        # previous run last broadcast (a 6th-slot Pokémon that the
        # player has since deposited, the wrong shiny marker, etc.).
        # The bot's first broadcast_party call repopulates it within
        # ~1 second.
        try:
            self._party.update_from_party([])
        except Exception:
            pass
        self._error_shown = False
        self._bot.start(args)
        self._set_running(True)
        # Focus Azahar so keystrokes land there, not on the launcher
        # itself. The subprocess takes a moment to spin up, so give it
        # ~750ms before we steal foreground.
        self.after(750, self._focus_azahar)

    def _focus_azahar(self):
        try:
            from pokebot.platform_utils import focus_azahar
            ok = focus_azahar()
        except Exception as e:
            ok = False
            self._log(f"focus_azahar failed: {e}", "warn")
        if ok:
            self._log("Focused Azahar — keystrokes will go there now.",
                      "muted")
        else:
            self._log("Couldn't auto-focus Azahar. Click into the Azahar "
                      "window once if the bot's keys aren't landing.",
                      "warn")

    def _stop_bot(self):
        self._log("Stopping bot...", "warn")
        self._bot.stop()

    # ---- Bot callbacks -----------------------------------------------------

    def _on_bot_line(self, line: str) -> None:
        """Called on the bot's stdout READER THREAD. Must not touch Tk.

        This used to call self.after() directly, which is not
        thread-safe: it raised `RuntimeError: main thread is not in
        main loop`, and because that killed the reader thread, every
        later line — including every encounter — was lost. The table
        stayed empty for a whole session.

        So the thread only queues; _pump_bot_lines does the Tk work.
        """
        try:
            self._line_q.put_nowait(line)
        except Exception:
            pass

    def _pump_bot_exit(self) -> None:
        """Apply a finished bot's exit code. Tk thread only."""
        while True:
            try:
                self._exit_q.get_nowait()
            except queue.Empty:
                break
            try:
                self._set_running(False)
            except Exception:
                pass
        self.after(self._PUMP_MS, self._pump_bot_exit)

    def _pump_bot_lines(self) -> None:
        """Drain queued bot output. Tk thread only."""
        for _ in range(200):          # bounded so a burst can't stall the UI
            try:
                line = self._line_q.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle_bot_line(line)
            except Exception as exc:
                try:
                    self._log(f"[line] {type(exc).__name__}: {exc}", "warn")
                except Exception:
                    pass
        self.after(self._PUMP_MS, self._pump_bot_lines)

    def _handle_bot_line(self, line: str) -> None:
        # Structured event line emitted by dashboard_server.broadcast.
        if line.startswith("EVENT: "):
            try:
                import json as _json
                evt = _json.loads(line[len("EVENT: "):])
            except Exception:
                evt = None
            if evt:
                self._dispatch_event(evt)
                return  # don't pollute the log view with raw event JSON
        tag = ""
        ll = line.lower()
        if "error" in ll or "traceback" in ll or "exception" in ll:
            tag = "error"
            # The Log opens behind "Recently seen", so a bot that said why
            # it presses nothing still looked like one that said nothing.
            if not self._error_shown:
                self._error_shown = True
                self._tabs.select(self._log_tab)
        elif "warning" in ll or "warn" in ll:
            tag = "warn"
        elif "target hit" in ll or "shiny" in ll:
            tag = "accent"
        self._log(line, tag)

    def _dispatch_event(self, evt: dict):
        kind = evt.get("type", "")
        # Visible event trace so it's clear what the bot is doing
        # without needing to dig through the bot's debug log.
        if kind == "ready":
            self._log("  ✓ event pipeline ok — bot is ready", "good")
        elif kind == "candidate":
            sp = evt.get("species", "?")
            star = " ★" if evt.get("shiny") else ""
            ivs = evt.get("ivs") or {}
            iv_sum = sum(int(v) for v in ivs.values()) if ivs else 0
            self._log(f"  → candidate: species #{sp}{star} (IV sum {iv_sum})",
                      "muted")
        elif kind == "encounter":
            sp = evt.get("species", "?")
            self._log(f"  → encounter: species #{sp}", "muted")
        elif kind == "target_hit":
            self._log(f"  ★ TARGET HIT — {evt.get('reason', '?')}", "good")
        elif kind == "target_caught":
            sp = evt.get("species", "?")
            star = " ★" if evt.get("shiny") else ""
            self._log(f"  ● CAUGHT species #{sp}{star} "
                      f"({evt.get('caught', '?')} this run) — hunt continues",
                      "good")
        elif kind == "read_failure":
            self._log(f"  ! read failure: {evt.get('reason', '?')}", "warn")
        elif kind == "offset_scan":
            st = evt.get("state", "?")
            target = evt.get("target", "party_base")
            if st == "started":
                self._log(f"  ⌕ scanning memory for {target}…", "muted")
            elif st == "ok":
                addr = evt.get(target, evt.get("party_base", 0))
                self._log(f"  ✓ found {target} = {addr:#010x}", "good")
            elif st == "fail":
                self._log(f"  ✗ {target} scan failed", "warn")
        elif kind == "soft_reset_attempt":
            self._log(f"  ↻ attempt #{evt.get('count', '?')}", "muted")

        # Encounters and starter candidates both populate the table.
        if kind in ("encounter", "candidate", "target_hit"):
            try:
                self._seen.add_pokemon(evt)
            except Exception as e:
                self._log(f"[seen] failed to render: {e}", "warn")
            if kind != "target_hit":
                self._last_evt = dict(evt, _at=time.time())
                if evt.get("shiny"):
                    self._notify_discord(evt)
            self._publish_overlay()
            # Also reflect slot 0 in the party strip up top.
            if kind == "candidate":
                try:
                    self._party.update_from_candidate(evt)
                except Exception as e:
                    self._log(f"[party] update failed: {e}", "warn")
        elif kind == "party":
            try:
                self._party.update_from_party(evt.get("slots", []))
            except Exception as e:
                self._log(f"[party] update failed: {e}", "warn")

    # ---- Stream overlay and Discord -----------------------------------------

    def _start_overlay(self):
        from pokebot import stream_overlay
        try:
            port = int(((self._cfg or {}).get("stream") or {}).get(
                "port", stream_overlay.DEFAULT_PORT))
        except (TypeError, ValueError):
            port = stream_overlay.DEFAULT_PORT
        return stream_overlay.start(port)

    def _publish_overlay(self) -> None:
        if self._overlay is not None:
            self._overlay.publish(
                _overlay_state(self._seen._stats, self._last_evt))

    def _notify_discord(self, evt: dict) -> None:
        from pokebot import discord_notify
        url = discord_notify.load_webhook(self._discord_path)   # saved, not typed
        if not url:
            return
        species = int(evt.get("species") or 0)
        ivs = evt.get("ivs") or {}
        stats = self._seen._stats
        message = discord_notify.shiny_message(
            _species_name(species), _sprite_urls(species, True)[0],
            stats["phase"], stats.get("shinies", 0), evt.get("nature") or "",
            [ivs.get(k) for k in _RecentlySeen._IV_ORDER] if ivs else None,
            self._game_display_lbl.cget("text"))

        def done(err):
            self._log_thread(f"Discord: {err}" if err else
                             "Discord: shiny posted", "warn" if err else "good")
        discord_notify.send_async(url, message, done)

    def _copy(self, text: str, what: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self._log(f"Copied the {what} link: {text}", "muted")

    def _save_webhook(self) -> None:
        from pokebot import discord_notify
        url = self._webhook_var.get().strip()
        if url and not discord_notify.valid_webhook(url):
            self._discord_lbl.config(
                text="Not a Discord webhook URL (https://discord.com/"
                     "api/webhooks/…)", fg=_DANGER)
            return
        discord_notify.save_webhook(self._discord_path, url)
        self._discord_lbl.config(
            text="Saved. Shinies will be posted." if url else
                 "Cleared. Nothing will be posted.", fg=_GOOD)

    def _test_webhook(self) -> None:
        from pokebot import discord_notify
        url = self._webhook_var.get().strip()
        if not discord_notify.valid_webhook(url):
            self._discord_lbl.config(text="Paste a Discord webhook URL first.",
                                     fg=_DANGER)
            return
        self._discord_lbl.config(text="Sending a test…", fg=_MUTED)
        message = discord_notify.shiny_message(
            "Fennekin (test)", _sprite_urls(653, True)[1], 1234,
            self._seen._stats.get("shinies", 0), "Timid",
            game="test message")

        result: list = []           # filled on the sender thread, read here

        def show():
            if not result:
                self.after(200, show)
                return
            err = result[0]
            self._discord_lbl.config(text=err or "Test sent. Check the channel.",
                                     fg=_DANGER if err else _GOOD)
        discord_notify.send_async(url, message, result.append)
        self.after(200, show)

    def _on_bot_exit(self, code: int) -> None:
        """Also called on the reader thread — queue, never touch Tk."""
        try:
            self._line_q.put_nowait(
                f"Bot stopped (exit code {code})")
            self._exit_q.put_nowait(code)
        except Exception:
            pass

    # ---- Helpers -----------------------------------------------------------

    def _set_running(self, running: bool):
        if running:
            self._dot.config(fg=_GOOD)
            self._status_lbl.config(text="running", fg=_GOOD)
            self._start_btn.config(state="disabled",
                                   bg=_PANEL3, fg=_MUTED,
                                   activebackground=_PANEL3)
            self._stop_btn.config(state="normal",
                                  bg=_DANGER, fg="white",
                                  activebackground=_DANGER)
        else:
            self._dot.config(fg=_MUTED)
            self._status_lbl.config(text="stopped", fg=_MUTED)
            self._start_btn.config(state="normal",
                                   bg=_ACCENT, fg="white",
                                   activebackground=_ACCENT)
            self._stop_btn.config(state="disabled",
                                  bg=_PANEL3, fg=_MUTED,
                                  activebackground=_PANEL3)

    def _log(self, text: str, tag: str = ""):
        self._log_box.config(state="normal")
        self._log_box.insert("end", text + "\n", tag)
        self._log_box.see("end")
        self._log_box.config(state="disabled")

    def _log_thread(self, text: str, tag: str = "") -> None:
        """Queue a line from a worker thread. Never calls Tk directly."""
        try:
            self._line_q.put_nowait(text)
        except Exception:
            pass

    def _clear_log(self):
        self._log_box.config(state="normal")
        self._log_box.delete("1.0", "end")
        self._log_box.config(state="disabled")

    def destroy(self):
        # here, not in _on_close: answering "No" to the quit prompt must
        # leave the overlay serving
        if getattr(self, "_overlay", None) is not None:
            self._overlay.close()
            self._overlay = None
        super().destroy()

    def _on_close(self):
        self._poll_alive = False
        if self._bot.running:
            if messagebox.askyesno("Quit", "The bot is running. Stop it and quit?"):
                self._bot.stop()
                self.destroy()
        else:
            self.destroy()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    app = _App()
    app.mainloop()


if __name__ == "__main__":
    main()
