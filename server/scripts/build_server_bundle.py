"""Shared builder for standalone server distributions."""

from __future__ import annotations

import argparse
import importlib
from importlib.metadata import version
import os
import platform
import py_compile
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Literal

import yaml
from packaging.requirements import Requirement


SERVER = Path(__file__).resolve().parents[1]
PLUGINS = SERVER / "plugins" / "system"
KAFKA = PLUGINS / "kafka_java_bridge"
PLUGIN_MODULES = {
    "aiomqtt": "aiomqtt",
    "asyncua": "asyncua",
    "grpcio": "grpc",
    "httpx-ntlm": "httpx_ntlm",
    "oracledb": "oracledb",
    "pymodbus": "pymodbus",
    "stomp-py": "stomp",
}


def compile_file(source: Path, destination: Path, display_path: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    py_compile.compile(str(source), cfile=str(destination), dfile=display_path, doraise=True)


def stage_resources(stage: Path) -> set[str]:
    migrations = SERVER / "alembic"
    compile_file(migrations / "env.py", stage / "alembic" / "env.pyc", "alembic/env.py")
    for source in sorted((migrations / "versions").glob("*.py")):
        compile_file(
            source, stage / "alembic" / "versions" / (source.name + "c"),
            f"alembic/versions/{source.name}",
        )

    ini = (SERVER / "alembic.ini").read_text(encoding="utf-8")
    ini = "\n".join(
        line for line in ini.splitlines()
        if not line.startswith(("sqlalchemy.url =", "prepend_sys_path ="))
    )
    (stage / "alembic.ini").write_text(ini + "\n", encoding="utf-8")

    distributions: set[str] = set()
    for plugin in sorted(PLUGINS.iterdir()):
        if not plugin.is_dir() or not (plugin / "manifest.yaml").is_file():
            continue
        destination = stage / "plugins" / "system" / plugin.name
        destination.mkdir(parents=True)
        shutil.copy2(plugin / "manifest.yaml", destination / "manifest.yaml")
        manifest = yaml.safe_load((plugin / "manifest.yaml").read_text(encoding="utf-8"))
        for dependency in manifest.get("pip_dependencies", []):
            requirement = Requirement(dependency)
            if requirement.url or requirement.extras:
                raise ValueError(f"Unsupported bundled plugin dependency: {dependency}")
            if requirement.marker and not requirement.marker.evaluate():
                continue
            if requirement.name.lower() not in PLUGIN_MODULES:
                raise ValueError(f"Add an explicit bundled module for plugin dependency: {dependency}")
            installed = version(requirement.name)
            if not requirement.specifier.contains(installed):
                raise ValueError(f"Installed {requirement.name} {installed} does not satisfy {dependency}")
            distributions.add(requirement.name)
        for source in sorted(plugin.glob("*.py")):
            compile_file(source, destination / (source.name + "c"), f"plugins/system/{plugin.name}/{source.name}")

    proto = KAFKA / "proto" / "kafka_bridge.proto"
    proto_stage = stage / "generated_proto"
    proto_stage.mkdir()
    subprocess.run(
        [
            sys.executable, "-m", "grpc_tools.protoc", f"--proto_path={proto.parent}",
            f"--python_out={proto_stage}", f"--grpc_python_out={proto_stage}", str(proto),
        ],
        check=True,
    )
    grpc_stub = proto_stage / "kafka_bridge_pb2_grpc.py"
    text = grpc_stub.read_text(encoding="utf-8")
    original = "import kafka_bridge_pb2 as kafka__bridge__pb2"
    if original not in text:
        raise RuntimeError("Generated Kafka gRPC stub has an unexpected import")
    grpc_stub.write_text(text.replace(original, "from . " + original), encoding="utf-8")
    destination = stage / "plugins" / "system" / "kafka_java_bridge" / "proto"
    for source in sorted(proto_stage.glob("*.py")):
        compile_file(source, destination / (source.name + "c"), f"plugins/system/kafka_java_bridge/proto/{source.name}")

    mvn = shutil.which("mvn")
    if mvn is None:
        raise RuntimeError("Maven is required to build the Kafka bridge")
    bridge = stage / "kafka_bridge_build"
    bridge.mkdir()
    shutil.copy2(KAFKA / "bridge" / "pom.xml", bridge / "pom.xml")
    bridge_src = KAFKA / "bridge" / "src"
    for source in sorted(bridge_src.rglob("*")):
        if source.is_file() and source.suffix in {".java", ".proto"}:
            target = bridge / "src" / source.relative_to(bridge_src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    subprocess.run([mvn, "-B", "-f", str(bridge / "pom.xml"), "package", "-q"], check=True)
    jar = bridge / "target" / "kafka-bridge-1.0.0-shaded.jar"
    jar_destination = stage / "plugins" / "system" / "kafka_java_bridge" / "bridge" / "target"
    jar_destination.mkdir(parents=True)
    shutil.copy2(jar, jar_destination / jar.name)
    return distributions


def main(target: Literal["windows", "linux"]) -> None:
    parser = argparse.ArgumentParser(description=f"Build the {target} x64 server bundle.")
    default_dist = SERVER / "dist"
    if target == "linux":
        default_dist /= "linux-x64"
    parser.add_argument("--dist-dir", type=Path, default=default_dist)
    args = parser.parse_args()
    if target == "windows" and (sys.platform != "win32" or struct.calcsize("P") != 8):
        parser.error("A 64-bit Windows Python interpreter is required")
    if target == "linux" and (
        sys.platform != "linux" or struct.calcsize("P") != 8
        or platform.machine().lower() not in {"x86_64", "amd64"}
    ):
        parser.error("A Linux x86-64 Python interpreter is required")
    dist = args.dist_dir.resolve()
    if (dist / "mes-server").exists():
        parser.error(f"Output already exists; choose an empty destination: {dist / 'mes-server'}")
    if target == "linux":
        try:
            importlib.import_module("pyodbc")
        except ImportError as exc:
            parser.error(
                f"Cannot load pyodbc: {exc}. Install the linux-bundle dependencies "
                "and the system unixODBC library (libodbc2 on Ubuntu)."
            )
    dist.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="mes-server-bundle-") as temporary:
        temp = Path(temporary)
        stage = temp / "resources"
        stage.mkdir()
        distributions = stage_resources(stage)
        command = [
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir",
            "--name", "mes-server", "--paths", str(SERVER / "src"),
            "--distpath", str(dist), "--workpath", str(temp / "work"),
            "--specpath", str(temp),
        ]
        for source, target in [
            (stage / "alembic.ini", "."),
            (stage / "alembic", "alembic"),
            (stage / "plugins", "plugins"),
            (SERVER / "src" / "mes" / "adapters" / "erp" / "fixtures", "mes/adapters/erp/fixtures"),
        ]:
            command.extend(["--add-data", f"{source}{os.pathsep}{target}"])
        for module in (
            "mes", "uvicorn", "sqlalchemy.dialects", "asyncpg", "aioodbc", "pyodbc",
            "redis", "serial", "google.protobuf", *PLUGIN_MODULES.values(),
        ):
            command.extend(["--collect-submodules", module])
        for distribution in sorted(distributions):
            command.extend(["--copy-metadata", distribution])
        command.append(str(SERVER / "src" / "mes" / "server_cli.py"))
        subprocess.run(command, check=True, cwd=SERVER)
    print(f"Bundle created at {dist / 'mes-server'}")
