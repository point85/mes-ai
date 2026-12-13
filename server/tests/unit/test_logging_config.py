import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("absolute", [False, True])
def test_log_file_parent_is_created_without_extra_directories(tmp_path, absolute):
    working = tmp_path / "config"
    working.mkdir()
    destination = tmp_path / "external" / "server.log" if absolute else Path("server.log")
    env = {key: value for key, value in os.environ.items() if not key.startswith("MES_")}
    env["MES_LOG_FILE"] = str(destination)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from mes.framework.logging_config import configure_logging; configure_logging()",
        ],
        cwd=working,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    expected = destination if absolute else working / "logs" / destination
    assert expected.is_file()
    if absolute:
        assert not (working / "logs").exists()
