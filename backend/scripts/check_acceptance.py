#!/usr/bin/env python3
"""Fail the build when an acceptance criterion has no named test (DESIGN §6).

DESIGN promises two things: every criterion AC-01…AC-15 maps to a named test ``test_ac_NN_*``, and
a script fails the build when one is missing. This is that script. It reads the test tree with
``ast`` rather than importing it, so it runs before anything is installed, and it also fails an
acceptance id the design does not define (``AC-16`` is a typo or a criterion nobody wrote down).

    python backend/scripts/check_acceptance.py

Exit 0 means every criterion is named; exit 1 prints the ones that are not.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

CRITERIA = {f"AC-{number:02d}" for number in range(1, 16)}
TESTS = Path(__file__).resolve().parent.parent / "tests"
PATTERN = re.compile(r"^test_ac_(\d{2})_")


def named_tests() -> dict[str, list[str]]:
    """Every named acceptance test, by criterion id, in file order."""
    found: dict[str, list[str]] = {}
    for path in sorted(TESTS.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            match = PATTERN.match(node.name)
            if match is None:
                continue
            found.setdefault(f"AC-{match.group(1)}", []).append(f"{path.name}::{node.name}")
    return found


def main() -> int:
    found = named_tests()
    missing = sorted(CRITERIA - found.keys())
    unknown = sorted(found.keys() - CRITERIA)
    for criterion in sorted(CRITERIA & found.keys()):
        names = found[criterion]
        print(f"{criterion}  {len(names)} test(s)  {names[0]}")
    if unknown:
        print(f"FAIL — acceptance ids DESIGN does not define: {', '.join(unknown)}")
    if missing:
        print(f"FAIL — no named test for: {', '.join(missing)}")
    if missing or unknown:
        return 1
    print(f"RESULT: PASS — {len(CRITERIA)} criteria, every one named")
    return 0


if __name__ == "__main__":
    sys.exit(main())
