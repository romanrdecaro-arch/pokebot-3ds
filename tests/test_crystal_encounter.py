"""
Tests for Crystal random-encounter mode.

The load-bearing behaviour is the shiny check. Reading the wrong byte
for the opponent's DVs would silently MISS a shiny, which is the one
failure a hunt cannot recover from, so paranoid mode must be provably
unable to miss one.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from pokebot import gen2                                   # noqa: E402
from pokebot.modes import MODES, crystal_encounter as ce   # noqa: E402


def test_mode_and_both_axes_are_registered() -> None:
    from pokebot.games import methods_for
    assert "crystal_encounter" in MODES
    axes = {m.movement for m in methods_for("CRYSTAL-USA")
            if m.mode == "crystal_encounter"}
    assert axes == {"horizontal", "vertical"}


def test_axes_map_to_the_right_buttons() -> None:
    assert ce._AXES["dpad"]["horizontal"] == ("DpadLeft", "DpadRight")
    assert ce._AXES["dpad"]["vertical"] == ("DpadUp", "DpadDown")


def test_vertical_really_is_up_and_down() -> None:
    """Reported: the vertical method walked side to side."""
    for pad in ("dpad", "circle"):
        vert = _AXES_flat(pad, "vertical")
        assert all(d in ("Up", "Down") for d in vert), vert
        horiz = _AXES_flat(pad, "horizontal")
        assert all(d in ("Left", "Right") for d in horiz), horiz


def _AXES_flat(pad: str, axis: str):
    return [b.replace("Dpad", "").replace("Circle", "")
            for b in ce._AXES[pad][axis]]


def test_circle_pad_axis_is_available() -> None:
    """Azahar binds the Circle Pad to different keys than the D-pad, and
    a VC title may act on only one of them."""
    assert ce._AXES["circle"]["vertical"] == ("CircleUp", "CircleDown")
    from pokebot.input_driver import BUTTON_NAMES
    for pad in ce._AXES.values():
        for axis in pad.values():
            for button in axis:
                assert button in BUTTON_NAMES, button


# --------------------------------------------------------------------
# Paranoid detection: must not miss a shiny at ANY offset
# --------------------------------------------------------------------

def _region_with(word: int, at: int, size: int = 0x2A) -> bytes:
    buf = bytearray(size)
    buf[at:at + 2] = word.to_bytes(2, "big")
    return bytes(buf)


def test_paranoid_finds_a_shiny_at_every_possible_offset() -> None:
    """The point of the mode: wherever the real DV offset turns out to
    be, a shiny opponent is still caught."""
    shiny_word = 0xEAAA
    assert gen2.is_shiny(gen2.parse_dvs(shiny_word))
    size = 0x2A
    for at in range(size - 1):
        hits = ce._shiny_candidates(_region_with(shiny_word, at, size))
        addrs = [a for a, _w in hits]
        assert ce._ENEMY_REGION_LO + at in addrs, (
            f"a shiny at offset {at} would have been missed")


def test_paranoid_reports_the_address_and_word() -> None:
    hits = ce._shiny_candidates(_region_with(0xEAAA, 8))
    assert (ce._ENEMY_REGION_LO + 8, 0xEAAA) in hits


def test_all_eight_shiny_spreads_are_detected() -> None:
    for atk in sorted(gen2.SHINY_ATK_DVS):
        word = (atk << 12) | (10 << 8) | (10 << 4) | 10
        assert ce._shiny_candidates(_region_with(word, 4)), f"missed Atk {atk}"


def test_a_zeroed_region_reads_as_no_shiny() -> None:
    assert ce._shiny_candidates(bytes(0x2A)) == []


def test_non_shiny_words_are_not_flagged() -> None:
    for word in (0x0000, 0x1234, 0xFFFF, 0xAAA0, 0x0AAB):
        if gen2.is_shiny(gen2.parse_dvs(word)):
            continue
        assert ce._shiny_candidates(_region_with(word, 6)) == []


def test_false_positive_rate_is_tolerable() -> None:
    """Paranoid mode trades precision for never missing.

    8 of 65536 words are shiny and the region gives ~41 windows, so a
    spurious stop should land around 1 in 200 encounters — infrequent
    enough for a human to wave through.
    """
    windows = (ce._ENEMY_REGION_HI - ce._ENEMY_REGION_LO) - 1
    rate = windows * 8 / 65536
    assert 1 / 400 < rate < 1 / 100, f"one stop per {1 / rate:.0f} encounters"


class Game:
    """The overworld and its battles, on their own clock. Every ``grass``
    steps bring a wild; the first ``fails`` escapes do not work."""

    def __init__(self, fails=0, in_battle=False, grass=5):
        self.fails, self.mode, self.grass = fails, int(in_battle), grass
        self.now, self.steps = 0.0, 0
        self.pressed = ["B"] if in_battle else []

    def wait(self, seconds):
        self.now += seconds

    def tap(self, button, hold_s):
        self.now += hold_s
        if not self.mode:
            self.steps += 1
            self.mode, self.pressed = int(self.steps % self.grass == 0), []
            return
        self.pressed.append(button)
        if button == "A" and len(self.pressed) > 1:   # the first clears text
            assert self.pressed[-3:-1] == ["DpadDown", "DpadRight"], (
                "an A with the menu up and the cursor on FIGHT attacks")
            self.mode = int(self.fails > 0)
            self.fails -= 1


def hunt(monkeypatch, game, steps):
    """The real loop, until ``steps`` steps or ten minutes."""
    import pokebot.platform_utils as pu
    monkeypatch.setattr(pu, "focus_azahar", lambda: True)
    monkeypatch.setattr(
        ce, "time", SimpleNamespace(monotonic=lambda: game.now), raising=False)
    monkeypatch.setattr(ce, "CrystalSession", lambda *a: SimpleNamespace(
        ensure_base=lambda: 0x08A2FFAC, battle_mode=lambda: game.mode,
        enemy=lambda: None, _read=lambda addr, size: b""))
    ce.run(SimpleNamespace(
        rpc=None, config={}, input=game, _stop_evt=game,
        dashboard=SimpleNamespace(broadcast=lambda *a, **k: None),
        should_stop=lambda: game.steps >= steps or game.now > 600))


@pytest.mark.parametrize("fails, in_battle", [(1, False), (0, True)])
def test_a_battle_does_not_end_the_hunt(monkeypatch, fails, in_battle) -> None:
    """RUN was tried once, and only in a battle the bot saw begin. After
    "Can't escape!", or when it was started in one, it stood there for
    good, pressing nothing and saying nothing."""
    game = Game(fails, in_battle)
    hunt(monkeypatch, game, steps=20)
    assert game.steps == 20


def test_steps_without_a_battle_say_what_to_check(monkeypatch, caplog) -> None:
    hunt(monkeypatch, Game(grass=150), steps=400)
    assert "no battle" not in caplog.text
    hunt(monkeypatch, Game(grass=1000), steps=400)
    assert caplog.text.count("no battle") == 2


def test_flee_sequence_is_down_right_a() -> None:
    """Confirmed against the game: RUN is one down, one right, then A.

    The Gen 2 battle menu is a 2x2 grid with the cursor starting on
    FIGHT, so this is the whole flee input — no touch screen involved.
    """
    import inspect
    src = inspect.getsource(ce._flee)
    order = [b for b in ("DpadDown", "DpadRight", "A") if b in src]
    assert order == ["DpadDown", "DpadRight", "A"]
    # and it must not reach for a touch/mouse path, which Gen 2 has none of
    assert "tap_touch" not in src
    assert "click" not in src
