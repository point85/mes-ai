# MES AI Server

Open-source Manufacturing Execution System framework with plugin architecture.

See [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md) for the full design.

## Server entry point

The `mes-server` command accepts a configuration directory containing `.env`.
Run migrations and start the API separately:

```powershell
mes-server --config-dir C:\path\to\config migrate
mes-server --config-dir C:\path\to\config serve --host 0.0.0.0 --port 8082
```

The configuration directory is also the working directory. Set
`MES_PLUGIN_DIR` and `MES_PLUGIN_USER_DIR` in `.env` to the desired plugin
directories; relative paths and logs are resolved from that directory.
Use `postgresql+asyncpg`, `mssql+aioodbc`, or `oracle+oracledb` for the
database URL. The API also accepts legacy `mssql+pyodbc` URLs and translates
them to `mssql+aioodbc`; Alembic uses `pyodbc` synchronously for those legacy
URLs. SQL Server requires the 64-bit Microsoft ODBC driver named in the URL.
Oracle and SQL Server deployments must be validated against their target
databases before use.
SQLAlchemy 2.1 supports Oracle JSON columns using BLOB storage before Oracle
21c and native JSON on Oracle 21c and later. The Oracle migration has not yet
been validated against a live database.

On SQL Server and Oracle, the active-code index migration permits reusing a
code after its previous record is soft-deleted. Downgrading that migration
requires all codes to be unique again, including codes on deleted records.

For SQL Server offline baseline SQL generation, supply the target user's
default schema explicitly, for example `alembic -x offline_schema=dbo upgrade
4b608427bd14 --sql`. Later data migrations require a live connection.

Built-in plugin directories can contain `plugin.pyc` and sibling compiled
modules instead of Python source. User plugins can continue to use `plugin.py`.
Bytecode is specific to the Python version used to build it and does not
prevent code inspection.

## Windows x64 server bundle

On a 64-bit Windows build machine, install Python, JDK 17 or newer, and Maven.
From the repository root, using a fresh virtual environment:

```powershell
python -m pip install -e ".\server[windows-bundle]"
python .\server\scripts\build_windows_bundle.py
```

The script builds the Kafka bridge JAR and gRPC stubs in temporary staging
directories and creates `server\dist\mes-server`. It refuses to overwrite an
existing bundle; use `--dist-dir` to choose another output directory. Distribute
the entire directory, not just the executable. Built-in plugins and migrations
are included as Python bytecode, while external user plugins remain supported.
Their dependencies must be included in the bundle; the target machine does not
have a Python environment into which they can be installed. Plugin installation
checks the bundled package metadata rather than running pip; unavailable or
incompatible dependencies are reported as errors. URL and extra requirements
are not supported in a frozen server. Bytecode can still
be inspected and user-plugin bytecode must match the bundled Python version.

Create a separate configuration directory containing `.env` with at least
`MES_DATABASE_URL`, then run:

```powershell
.\mes-server.exe --config-dir C:\path\to\config migrate
.\mes-server.exe --config-dir C:\path\to\config serve
```

By default, bundled system plugins are discovered inside the bundle and user
plugins under `plugins\user` in the configuration directory. `MES_PLUGIN_DIR`
and `MES_PLUGIN_USER_DIR` override those locations. Keep the configuration
directory and credentials protected; service installation and access control
are separate from this bundle build. SQL Server requires the appropriate
64-bit ODBC driver on the target machine. The Kafka plugin additionally
requires Java 17 or newer at runtime; its bundled bridge cannot be rebuilt on
the target machine. The database is external, and client assets are not
included in this step.

## Linux x64 server bundle

Build on a Linux x86-64 system with Python 3.12 or newer, JDK 17 or newer,
Maven, and the unixODBC runtime library. For example, on Ubuntu:

```bash
sudo apt install python3-venv python3-pip libodbc2 openjdk-21-jdk maven build-essential
python3 -m venv "$HOME/mes-ai-build-venv"
source "$HOME/mes-ai-build-venv/bin/activate"
python -m pip install -e './server[linux-bundle]'
python server/scripts/build_linux_bundle.py
```

Run these commands from the repository root. The output is
`server/dist/linux-x64/mes-server`; use `--dist-dir` for a different parent
directory. The builder refuses to overwrite an existing bundle. Distribute the
entire directory and preserve its symbolic links and executable permissions.
The bundle includes system plugins, compiled migrations, and the Kafka bridge;
the same plugin and external configuration limitations described above apply.

Create a separate protected configuration directory containing `.env` with
`MES_DATABASE_URL`, then run:

```bash
./mes-server --config-dir /path/to/config migrate
./mes-server --config-dir /path/to/config serve
```

The target needs a compatible x86-64 Linux distribution with glibc at least as
new as the build system's; building on Ubuntu 26.04 does not guarantee
compatibility with earlier releases. SQL Server also requires the appropriate
Microsoft ODBC driver on the target, and the Kafka plugin requires Java 17 or
newer. The database and client assets remain external.

## Ubuntu x64 Debian package

For complete installation, upgrade, recovery, and uninstall instructions, see
the [Linux installer guide](../docs/LINUX_INSTALLER.md).

On the same Linux build machine, build a fresh bundle and package using the
prerequisite-checking wrapper:

```bash
bash build-linux-installer.sh --python "$HOME/mes-ai-build-venv/bin/python"
```

The output is `server/dist/linux-deb/mes-ai-server_<version>-1_amd64.deb`;
`--output-dir` changes the output directory, and `--check-only` checks the
build prerequisites without creating a package. The builder requires `dpkg-deb`,
never overwrites a package, and declares a dependency on at least the build
machine's glibc version. A package built on Ubuntu 26.04 therefore requires
glibc 2.43 or newer; it is not suitable for older Ubuntu releases. The `-1`
Debian revision distinguishes this package from the earlier unrevisioned build.

Install on a compatible system with systemd. Before starting the service,
configure authentication, a unique secret, and appropriate network protection;
the default is unauthenticated access on port 8082.

```bash
sudo apt install ./mes-ai-server_<version>-1_amd64.deb
sudoedit /etc/mes-ai/.env
sudo -u mes-ai /opt/mes-ai/mes-server/mes-server --config-dir /etc/mes-ai check-db
sudo -u mes-ai /opt/mes-ai/mes-server/mes-server --config-dir /etc/mes-ai migrate
sudo systemctl enable --now mes-ai.service
```

Replace `<version>` with the package version and use the actual package path.
Installation creates an empty protected configuration file but does not prompt,
migrate, enable, or start the service. Configure `MES_DATABASE_URL` and review
`/usr/share/doc/mes-ai-server/env.example` first. The driver check verifies
that the packaged PostgreSQL or Oracle Python module loads, or that the exact
named SQL Server ODBC driver is registered. It does **not** connect to the
database or prove that a registered ODBC driver library can load. Migrations
then exercise the actual database connection. The SQL Server service check
requires a `driver` URL query parameter; DSN and raw `odbc_connect` URLs are not
supported. Install the selected Microsoft ODBC driver separately.

To upgrade, back up the database, configuration, and user plugins first, then
install the new package. The package stops and disables the service, including
runtime enablement, and does not migrate or restart it. After reviewing the
release's migration and compatibility requirements, run the driver check and
migrations above and enable and start the service when ready. This is required
even if the service was enabled before the upgrade. If the upgrade fails, the
service may remain stopped and disabled; resolve the package error and check
the database and configuration before starting it.

Remove the package with `sudo apt remove mes-ai-server`, or use
`sudo apt purge mes-ai-server`. Both stop and disable the service and preserve
the service account, `/etc/mes-ai` configuration, `/var/lib/mes-ai` state and
user plugins, and `/var/log/mes-ai` logs. They do not remove the database.
Protect or delete these retained files manually when they are no longer needed.

Reinstallation reuses retained data only when the root-owned installation
marker in `/etc/mes-ai` matches the retained service account and group.
Unexpected accounts, paths, or unsafe marker ownership are rejected rather
than taken over. Packages built before upgrade support do not create this
marker: upgrade them before removing them if automatic reuse is required.
Existing installations removed before that upgrade require manual recovery.
Clean-VM lifecycle validation remains pending.

## Linux systemd service assets

The templates in `installer/linux` are installed by the Debian package but
not enabled by default. The service expects the complete bundle at
`/opt/mes-ai/mes-server`, a dedicated `mes-ai` system account, and a protected
configuration file at `/etc/mes-ai/.env`. Check that an existing `mes-ai`
account or those paths do not belong to another application before provisioning.

The sysusers and tmpfiles definitions create the account, a root-owned
`/etc/mes-ai` directory accessible to its group, and an initially empty `.env`
owned by the service account with mode `0600`. Existing configuration content
is not overwritten. Root and the service account can edit this file, allowing
the admin settings API to work; code running as the service account, including
plugins, can also change it. Restrict access to that account and protect any
original configuration file or backup. Enter `MES_DATABASE_URL` and review
`installer/linux/env.example` when preparing the file; do not put real secrets
in the example or the bundle.

Before starting the service, run the bundled `migrate` command against the
intended database as the service account. Migrations are not run automatically
at every service start. The service creates private state and log directories
under `/var/lib/mes-ai` and `/var/log/mes-ai`, and restarts after failures.
It sets `MES_PLUGIN_USER_DIR` and `MES_LOG_FILE` to those locations; change
them through a systemd service drop-in and ensure the new paths are writable.
Environment variables take precedence over values in `.env`.

The API listens on all interfaces on port 8082 by default, and authentication
defaults to **none**. Configure authentication and a unique secret, restrict
network access, and use TLS before exposing it. Logs can contain sensitive
diagnostics. Clean-VM validation remains a future step.

## Windows installer

See the [PowerShell installer guide](../docs/WINDOWS_CLI_INSTALLER.md) for
packaging and service management. Clean-VM validation is still required. The
[legacy installer guide](../docs/WINDOWS_INSTALLER.md) retains recovery and
uninstall information for existing GUI installations.
