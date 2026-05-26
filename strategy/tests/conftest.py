import shutil
from pathlib import Path

import pytest


@pytest.fixture
def tmp_cache(tmp_path: Path) -> Path:
    d = tmp_path / "snapshots"
    d.mkdir()
    yield d
    shutil.rmtree(d, ignore_errors=True)
