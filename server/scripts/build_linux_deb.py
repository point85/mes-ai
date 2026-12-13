"""Build a Linux x86-64 Debian package from a fresh server bundle."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib


SERVER = Path(__file__).resolve().parents[1]
INSTALLER = SERVER / "installer" / "linux"


def install_text(source: Path, destination: Path, mode: int = 0o644) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    text = source.read_text(encoding="utf-8")
    destination.write_text(text, encoding="utf-8", newline="\n")
    destination.chmod(mode)


def stage_bundle(bundle: Path, destination: Path) -> None:
    shutil.copytree(bundle, destination, symlinks=True)
    for path in (destination, *destination.rglob("*")):
        if path.is_symlink():
            target = Path(os.readlink(path))
            if target.is_absolute() or not path.resolve(strict=True).is_relative_to(destination):
                raise ValueError(f"Bundle symlink escapes the bundle: {path}")
        elif path.is_dir():
            path.chmod(0o755)
        elif path.is_file():
            if path.name == ".env":
                raise ValueError(f"Configuration files must not be bundled: {path}")
            executable = bool(path.stat().st_mode & 0o111)
            path.chmod(0o755 if executable else 0o644)
        else:
            raise ValueError(f"Unsupported bundle file: {path}")


def build_package(bundle: Path, output: Path, version: str, glibc: str) -> None:
    if output.exists():
        raise FileExistsError(f"Package already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mes-deb-stage-") as temporary:
        stage = Path(temporary) / "package"
        control = stage / "DEBIAN"
        control.mkdir(parents=True)
        control_file = control / "control"
        control_file.write_text(
            "Package: mes-ai-server\n"
            f"Version: {version}\n"
            "Architecture: amd64\n"
            "Maintainer: MES AI contributors\n"
            f"Depends: libc6 (>= {glibc}), libodbc2, systemd (>= 240)\n"
            "Section: misc\n"
            "Priority: optional\n"
            "Description: MES AI server and systemd service\n"
            " Bundled MES API server; database and client assets are external.\n",
            encoding="utf-8",
            newline="\n",
        )
        control_file.chmod(0o644)
        for name in ("preinst", "postinst", "prerm", "postrm"):
            install_text(INSTALLER / name, control / name, 0o755)
        for source, target in (
            ("mes-ai.service", "usr/lib/systemd/system/mes-ai.service"),
            ("mes-ai-sysusers.conf", "usr/lib/sysusers.d/mes-ai.conf"),
            ("mes-ai-tmpfiles.conf", "usr/lib/tmpfiles.d/mes-ai.conf"),
            ("env.example", "usr/share/doc/mes-ai-server/env.example"),
        ):
            install_text(INSTALLER / source, stage / target)
        stage_bundle(bundle, stage / "opt" / "mes-ai" / "mes-server")
        stage.chmod(0o755)
        for path in stage.rglob("*"):
            if not path.is_symlink() and path.is_dir():
                path.chmod(0o755)
        package = Path(temporary) / "mes-ai-server.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(stage), str(package)], check=True)

        descriptor, name = tempfile.mkstemp(dir=output.parent, prefix=".mes-ai-deb-")
        temporary_output = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as target:
                with package.open("rb") as source:
                    shutil.copyfileobj(source, target)
                target.flush()
                os.fchmod(target.fileno(), 0o644)
                os.fsync(target.fileno())
            os.link(temporary_output, output)
        finally:
            temporary_output.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=SERVER / "dist" / "linux-deb")
    args = parser.parse_args()
    if sys.platform != "linux" or platform.machine().lower() not in {"x86_64", "amd64"}:
        parser.error("A Linux x86-64 build machine is required")
    if not shutil.which("dpkg-deb"):
        parser.error("dpkg-deb is required to build the Debian package")
    libc, glibc = platform.libc_ver()
    if libc != "glibc" or not re.fullmatch(r"\d+\.\d+", glibc):
        parser.error("Unable to determine the build system's glibc version")
    with (SERVER / "pyproject.toml").open("rb") as source:
        version = tomllib.load(source)["project"]["version"]
    if not re.fullmatch(r"\d+(?:\.\d+)*", version):
        parser.error("The project version must contain only numeric components")
    version = f"{version}-1"
    output = args.output_dir.resolve() / f"mes-ai-server_{version}_amd64.deb"
    if output.exists():
        parser.error(f"Package already exists: {output}")
    with tempfile.TemporaryDirectory(prefix="mes-deb-bundle-") as temporary:
        subprocess.run(
            [
                sys.executable, str(SERVER / "scripts" / "build_linux_bundle.py"),
                "--dist-dir", temporary,
            ],
            check=True,
        )
        build_package(Path(temporary) / "mes-server", output, version, glibc)
    print(f"Package created at {output}")


if __name__ == "__main__":
    main()
