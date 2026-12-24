"""The card calculates a room like the core does."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from custom_components.house_fingerprint.core import room_at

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
console.log(JSON.stringify(cases.map((c) => Card.roomAt(...c))));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_room_temperature_matches_the_core():
    cases = [
        (ratio, flow, outdoor, half)
        for ratio in (0.2, 0.31, 0.5)
        for flow in (30, 50, 70)
        for outdoor in (-14, 5)
        for half in (0.5, 2.5, 5)
    ]
    out = subprocess.run(
        ["node", "-e", RUN, str(CARD), json.dumps(cases)],
        capture_output=True,
        text=True,
        check=True,
    )
    expected = [room_at(*case) for case in cases]
    assert json.loads(out.stdout) == pytest.approx(expected)
