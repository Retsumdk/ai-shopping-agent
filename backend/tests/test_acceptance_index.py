"""The acceptance index, asserted inside the suite as well as by ``scripts/check_acceptance.py``.

DESIGN §6 promises that AC-01…AC-15 each map to a named test ``test_ac_NN_*`` and that a missing
one fails the build. The script is the build gate; this test is the same promise from inside
``pytest``, so a criterion can never lose its test without the suite going red even if the CI step
is edited away.

It asks the whole ``tests/`` tree what pytest actually collects — not what a file happens to
contain — so a test that is renamed, removed or broken by an import error is reported as missing,
while running a subset of files still answers honestly about the full suite.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
CRITERIA = tuple(f"AC-{number:02d}" for number in range(1, 16))


def collected_test_names() -> set[str]:
    """Every test name pytest collects under ``tests/``, collected in a child process."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-o", "addopts=", "tests"],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert result.returncode == 0, f"collecting tests/ failed:\n{result.stdout[-2000:]}"
    names: set[str] = set()
    for line in result.stdout.splitlines():
        if "::" in line:
            names.add(line.rsplit("::", 1)[-1].strip())
    assert names, f"pytest collected nothing under tests/: {result.stdout[-2000:]}"
    return names


def test_every_acceptance_criterion_has_a_test_the_suite_collects() -> None:
    names = collected_test_names()
    missing = [
        criterion
        for criterion in CRITERIA
        if not any(name.startswith(f"test_ac_{criterion[3:]}_") for name in names)
    ]
    assert not missing, f"no collected test_ac_NN_* test for: {', '.join(missing)}"
