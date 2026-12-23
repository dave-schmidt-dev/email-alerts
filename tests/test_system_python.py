"""The launchd callers run `bin/email-alert` under macOS system Python (3.9)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

SYSTEM_PYTHON = Path("/usr/bin/python3")
LAUNCHER = Path(__file__).resolve().parents[1] / "bin" / "email-alert"


def test_launcher_imports_under_system_python() -> None:
    """`--help` imports every module, so a 3.10-only import-time expression fails here."""
    if not SYSTEM_PYTHON.exists():
        pytest.skip("no /usr/bin/python3 on this machine")

    result = subprocess.run(
        [str(SYSTEM_PYTHON), "-B", str(LAUNCHER), "--help"],
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "usage: email-alert" in result.stdout
