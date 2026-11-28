"""Write the move rules to a JSON file the frontend tests read.

    python export_move_rules.py          # rewrite the file
    python export_move_rules.py --check  # exit 1 when the file is out of date

The file holds the rule tables of app/transitions.py and, for every status,
resume status, role and worker flag, the targets check_transition accepts.
tests/test_move_rules_export.py fails when the file is stale;
frontend/src/lib/moveRules.parity.test.js fails when the JS rules differ from it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.models import CLOSED_STATUSES, LEGACY_IN_PROGRESS, Role, TaskStatus
from app.transitions import (
    ALLOWED_TRANSITIONS,
    LEADER_ONLY_MOVES,
    LEADER_ONLY_TARGETS,
    PARKABLE,
    PARKING,
    TransitionError,
    check_transition,
)

OUTPUT = Path(__file__).resolve().parent.parent / "frontend" / "src" / "lib" / "moveRules.server.json"

# The frontend name for each server role.
ROLE_NAMES = {Role.leader: "leader", Role.programmer: "member", Role.viewer: "viewer"}

LIVE = [s for s in TaskStatus if s not in LEGACY_IN_PROGRESS]


def _names(statuses) -> list[str]:
    """Status values in enum order, so the file does not depend on set order."""
    return [s.value for s in LIVE if s in statuses]


def _accepted(current, resume, role, worker) -> list[str]:
    accepted = []
    for target in LIVE:
        try:
            check_transition(
                current=current, target=target, role=role, is_assignee=worker, resume_status=resume
            )
        except TransitionError:
            continue
        accepted.append(target.value)
    return accepted


def build() -> dict:
    cases = []
    for current in LIVE:
        resumes = [None, *[s for s in LIVE if s in PARKABLE]] if current in PARKING else [None]
        for resume in resumes:
            for role, role_name in ROLE_NAMES.items():
                for worker in (True, False):
                    cases.append(
                        {
                            "status": current.value,
                            "resume_status": resume.value if resume else None,
                            "role": role_name,
                            "worker": worker,
                            "targets": _accepted(current, resume, role, worker),
                        }
                    )
    return {
        "generated_by": "backend/export_move_rules.py (do not edit by hand)",
        "statuses": _names(LIVE),
        "allowed_transitions": {s.value: _names(ALLOWED_TRANSITIONS[s]) for s in LIVE},
        "parkable": _names(PARKABLE),
        "parking": _names(PARKING),
        "closed": _names(CLOSED_STATUSES),
        "leader_only_targets": _names(LEADER_ONLY_TARGETS),
        "leader_only_moves": [
            f"{a.value}>{b.value}" for a in LIVE for b in LIVE if (a, b) in LEADER_ONLY_MOVES
        ],
        "cases": cases,
    }


def render() -> str:
    return json.dumps(build(), indent=2) + "\n"


if __name__ == "__main__":
    if "--check" in sys.argv:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
        if current != render():
            sys.exit(f"{OUTPUT} is out of date. Run: python export_move_rules.py")
    else:
        OUTPUT.write_text(render(), encoding="utf-8", newline="\n")
        print(f"Wrote {OUTPUT}")
