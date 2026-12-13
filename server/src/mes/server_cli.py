"""Entry point for the packaged MES server."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(prog="mes-server")
    parser.add_argument("--config-dir", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8082)
    commands.add_parser("migrate")
    commands.add_parser("check-db")
    args = parser.parse_args()

    config_dir = args.config_dir.resolve()
    if not (config_dir / ".env").is_file():
        parser.error(f"configuration file not found: {config_dir / '.env'}")
    from dotenv import dotenv_values

    config_values = dotenv_values(config_dir / ".env")
    database_url = os.environ.get("MES_DATABASE_URL", config_values.get("MES_DATABASE_URL"))
    if not database_url:
        parser.error("MES_DATABASE_URL must be set in the environment or configuration file")
    os.chdir(config_dir)
    os.environ["MES_CONFIG_FILE"] = str(config_dir / ".env")

    bundle_root = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False):
        if not isinstance(bundle_root, str):
            raise RuntimeError("Frozen application bundle directory is missing")
        root = Path(bundle_root)
        if "MES_PLUGIN_DIR" not in os.environ and "MES_PLUGIN_DIR" not in config_values:
            os.environ["MES_PLUGIN_DIR"] = str(root / "plugins" / "system")
    else:
        root = Path(__file__).resolve().parents[2]

    if args.command == "check-db":
        from mes.database_preflight import DatabaseDriverError, check_database_driver

        try:
            check_database_driver(database_url)
        except DatabaseDriverError as exc:
            parser.error(str(exc))
        print("Database driver check passed; database connectivity was not tested.")
    elif args.command == "migrate":
        from alembic import command
        from alembic.config import Config

        config = Config(str(root / "alembic.ini"))
        config.set_main_option("script_location", str(root / "alembic").replace("%", "%%"))
        if getattr(sys, "frozen", False):
            config.set_main_option("sourceless", "true")
        command.upgrade(config, "head")
    else:
        import uvicorn

        uvicorn.run("mes.main:app", host=args.host, port=args.port, loop="asyncio")


if __name__ == "__main__":
    main()
