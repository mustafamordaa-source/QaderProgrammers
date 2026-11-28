"""The committed move rules file matches app/transitions.py.

The frontend tests compare their own rule tables with that file, so a rule
changed here without `python export_move_rules.py` fails this test, and a rule
changed in the frontend alone fails `npm test`.
"""

from __future__ import annotations

import json

import pytest

from export_move_rules import OUTPUT, build


def test_committed_move_rules_match_transitions():
    if not OUTPUT.parent.is_dir():
        # The Docker test stage copies the backend folder only.
        pytest.skip("frontend folder not present")
    assert OUTPUT.exists(), "Run: python export_move_rules.py"
    assert json.loads(OUTPUT.read_text(encoding="utf-8")) == build(), (
        "frontend/src/lib/moveRules.server.json is out of date. Run "
        "`python export_move_rules.py` in backend/, then make "
        "frontend/src/lib/constants.js match."
    )
