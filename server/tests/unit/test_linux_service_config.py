import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux tmpfiles test")
TMPFILES = Path(__file__).resolve().parents[2] / "installer" / "linux" / "mes-ai-tmpfiles.conf"


def test_tmpfiles_protects_and_preserves_configuration(tmp_path):
    executable = shutil.which("systemd-tmpfiles")
    if not executable:
        pytest.skip("systemd-tmpfiles is not installed")
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    test_config = tmp_path / "tmpfiles.conf"
    uid, gid = os.getuid(), os.getgid()
    test_config.write_text(
        TMPFILES.read_text()
        .replace("root mes-ai", f"{uid} {gid}")
        .replace("mes-ai mes-ai", f"{uid} {gid}"),
        encoding="utf-8",
    )

    def apply():
        subprocess.run(
            [executable, "--create", f"--root={root}", str(test_config)],
            check=True,
            capture_output=True,
            text=True,
        )

    apply()
    directory = root / "etc" / "mes-ai"
    config = directory / ".env"
    assert directory.stat().st_mode & 0o777 == 0o750
    assert config.stat().st_mode & 0o777 == 0o600

    config.write_text("MES_DATABASE_URL=test-value\n", encoding="utf-8")
    config.chmod(0o644)
    apply()
    assert config.read_text(encoding="utf-8") == "MES_DATABASE_URL=test-value\n"
    assert config.stat().st_mode & 0o777 == 0o600
