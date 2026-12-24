"""The card calculates a room like the core does."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from custom_components.house_fingerprint.core import flow_for, room_at

CARD = (
    Path(__file__).parents[1]
    / "custom_components/house_fingerprint/frontend/house-fingerprint-card.js"
)
RUN = """
globalThis.HTMLElement = class {};
globalThis.window = globalThis;
globalThis.customElements = { define: (_, card) => (globalThis.Card = card) };
require(process.argv[1]);
const cases = JSON.parse(process.argv[2]);
console.log(JSON.stringify(cases.map((c) => Card[process.argv[3]](...c))));
"""


def run(function, cases):
    out = subprocess.run(
        ["node", "-e", RUN, str(CARD), json.dumps(cases), function],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(out.stdout)


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_room_temperature_matches_the_core():
    cases = [
        (ratio, flow, outdoor, half)
        for ratio in (0.2, 0.31, 0.5)
        for flow in (30, 50, 70)
        for outdoor in (-14, 5)
        for half in (0.5, 2.5, 5)
    ]
    assert run("roomAt", cases) == pytest.approx([room_at(*case) for case in cases])


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_a_stronger_radiator_holds_the_target():
    room = {"ratio": 0.31, "half_spread": 2.5, "target": 20}
    (factor,) = run("radiatorFactor", [(room, 45, -14)])
    assert factor > 1
    assert flow_for(0.31 * factor, 20, -14, 2.5) == pytest.approx(45)


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_a_fraction_of_a_degree_is_not_too_cold():
    room = {"ratio": 0.255, "half_spread": 2.5, "target": 18, "needed_flow": 59.7}
    cases = [(room, flow, -14) for flow in (60, 59, 57)]
    assert run("isCold", cases) == [False, False, True]
