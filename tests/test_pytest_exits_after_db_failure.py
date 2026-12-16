"""A failing async test must not keep the pytest process alive.

aiosqlite runs a non-daemon worker thread that only stops when the connection
is closed. When a test fails, pytest keeps the traceback (and with it every
fixture object, including the open connection) alive until interpreter
shutdown, where no event loop is left to stop that thread. The process then
hangs after printing its summary. conftest closes test databases before each
test's event loop is closed; this test locks that in.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PROBE_NAME = "test__tmp_hang_probe.py"

FAILING_DB_TEST = '''import pytest

from cscode.storage.db import Database


@pytest.fixture
async def db():
    database = Database(":memory:")
    await database.init()
    return database


async def test_deliberately_failing_with_open_connection(db):
    assert False
'''


def test_pytest_exits_after_a_failing_test_left_a_database_open() -> None:
    probe = REPO_ROOT / "tests" / PROBE_NAME
    probe.write_text(FAILING_DB_TEST, encoding="utf-8")
    try:
        # Before the fix this never returned: the child hung at exit after "1 failed".
        result = subprocess.run(
            [sys.executable, "-m", "pytest", str(probe), "-q", "-p", "no:cacheprovider"],
            cwd=REPO_ROOT,
            env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")},
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
    finally:
        probe.unlink(missing_ok=True)
    assert result.returncode == 1, result.stdout[-500:] + result.stderr[-500:]
    assert "1 failed" in result.stdout
