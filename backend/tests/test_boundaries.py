"""D-04: the commerce-data library must not know the agent or the API exists."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.conftest import BACKEND


def test_import_contracts_are_kept() -> None:
    result = subprocess.run(  # noqa: S603
        [str(Path(sys.executable).parent / "lint-imports")],
        cwd=BACKEND,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Contracts: 3 kept, 0 broken" in result.stdout
