"""The repository scanner reports a location without copying private text into logs."""

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check-sensitive.sh"


@pytest.mark.parametrize("mode", ["all", "staged"])
def test_scanner_reports_locations_only(tmp_path, mode):
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("requires a POSIX shell")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)  # noqa: S603, S607
    test_value = "dummy-private-value"
    local_value = "local-private-marker"
    name = "fixture with spaces.txt"
    (tmp_path / name).write_text(
        f"reader@example.org\nreader@example.org key for test: {test_value}\n{local_value}\n",
        encoding="utf-8",
    )
    fixture = tmp_path / name
    fixture.write_text(fixture.read_text().replace("key for test:", "password:"), encoding="utf-8")
    (tmp_path / ".sensitive-patterns").write_text(local_value, encoding="utf-8")
    subprocess.run(["git", "add", "--", name], cwd=tmp_path, check=True)  # noqa: S603, S607

    result = subprocess.run(  # noqa: S603
        [shell, SCRIPT.as_posix(), mode], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert result.returncode == 1, result.stderr
    assert name in result.stdout
    assert "generic pattern, line 2" in result.stdout
    assert "local pattern, line 3" in result.stdout
    assert test_value not in result.stdout
    assert local_value not in result.stdout
