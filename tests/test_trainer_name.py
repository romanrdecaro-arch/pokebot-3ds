"""
A hunt whose configured trainer name is not the player's (issue #5).

The shipped config.yaml names the maintainer's trainer, and the party is
found by that name. For anyone else on X/Y the search failed, was not
remembered, and ran again before every step: 15 MB over 1 KB reads each
time. A search can outlast the stall watchdog, and then the player just
stands in the grass. These run the real walking hunt against a fake
console holding real records.
"""
from __future__ import annotations

import logging

import pytest

from hunt_harness import FAST_FLEE, FOE_BASE, SLOT, FakeInput, build_ctx
from pokebot.modes import encounter
from test_gen7 import Console, pk7

PARTY = 0x08C79DA8                      # X/Y's save-block party


@pytest.fixture
def hunt(monkeypatch):
    """Walk ``steps`` steps on a save whose trainer is Aaron, with a
    config.yaml that still says Roman."""
    import pokebot.platform_utils as pu
    monkeypatch.setattr(pu, "focus_azahar", lambda *a, **k: None)
    monkeypatch.setattr(encounter, "ensure_targets_dir", lambda: None)

    def run(console, steps=6, on_step=lambda n: None):
        inp = FakeInput()
        ctx = build_ctx(inp, dict(FAST_FLEE), seconds=30)
        ctx.rpc = console
        ctx.config["soft_reset"] = {"trainer_name": "Roman"}

        def move_running(direction, hold_s=0.1):
            inp.moves.append(direction)
            on_step(len(inp.moves))
            if len(inp.moves) >= steps:
                ctx.request_stop("enough")

        inp.move_running = move_running
        encounter.run(ctx)
        assert len(inp.moves) == steps, "the player stopped walking"
        return [(kind, kw) for kind, kw in ctx.dashboard.events]

    return run


def searches(console, base):
    """How many times the memory at ``base`` was read."""
    return sum(1 for addr, _ in console.reads if addr == base)


def test_the_trainer_name_is_learned_from_the_save(hunt, caplog):
    console = Console()
    # The lead came from a trade, so the first name seen is not enough.
    for i, ot in enumerate(("Mia", "Aaron", "Aaron")):
        console.put(PARTY + i * 260,
                    pk7(key=0x100 + i, species=650 + i, ot=ot, party=True))
    with caplog.at_level(logging.WARNING):
        events = hunt(console)

    strips = [kw["slots"] for kind, kw in events if kind == "party"]
    assert [s["species"] for s in strips[-1]] == [651, 652]
    assert "'Roman'" in caplog.text and "'Aaron'" in caplog.text
    assert searches(console, 0x08C00000) == 1, "it searched again"
    assert searches(console, 0x08000000) == 0, "it swept past the save"


def test_a_hunt_that_finds_no_party_still_walks(hunt, caplog):
    console = Console()
    with caplog.at_level(logging.WARNING):
        hunt(console)
    assert searches(console, 0x08000000) == 1, "a sweep before every step"
    assert "no party found yet" in caplog.text


def test_an_owned_record_is_not_a_wild_when_the_party_is_unknown(hunt):
    console = Console()

    def on_step(n):
        if n == 2:                      # a battle: the lead, and the wild
            console.put(FOE_BASE, pk7(key=0xA1, species=653, ot="Aaron"))
            console.put(SLOT, pk7(key=0xA2, species=661))

    events = hunt(console, on_step=on_step)
    assert [kw["species"] for kind, kw in events
            if kind == "encounter"] == [661]
