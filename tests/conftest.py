from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def data_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keeps every test away from the real ~/.crewboard."""
    folder = tmp_path / "crewboard-data"
    monkeypatch.setenv("CREWBOARD_DATA_DIR", str(folder))
    return folder
