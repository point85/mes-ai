# Linux server installer

The Debian package installs the MES AI server and a systemd service. The
database and web clients are deployed separately. The package has passed
isolated package lifecycle tests, but has not yet been validated through a
complete install, upgrade, and uninstall on a clean Linux VM.

## Requirements

- An x86-64 Ubuntu or compatible Debian-based system with systemd, `sudo`,
  and glibc at least as new as the build system's. The provided package was
  built on Ubuntu 26.04 and requires glibc 2.43 or newer.
- A reachable, already-created database and credentials with the permissions
  needed to run migrations and operate the server. Back up the database before
  migrating it.
- The Microsoft ODBC driver named in the URL when using SQL Server. The
  package installs the unixODBC runtime dependency, not Microsoft's driver.
- Java 17 or newer on the target if the Kafka plugin is used.

The package includes Python, server dependencies, migrations, and system
plugins; a Python installation is not required on the target. Client assets
are built and hosted separately; see the [client guide](../clients/README.md).

**Secure the installation before starting it.** Authentication defaults to
`none`, the default secret is unsuitable for production, and the API listens on
all interfaces on port 8082. Configure appropriate authentication and a unique
secret, restrict network access, and use TLS. See the
[configuration reference](ARCHITECTURE.md).

## Build the package

Build on Linux x86-64 or WSL with Python 3.12 or newer, the server's
`linux-bundle` dependencies, unixODBC, GCC and Make, a JDK 17 or newer,
Maven, and `dpkg-deb`. From the repository root, using the prepared WSL build
environment:

```bash
bash build-linux-installer.sh --python "$HOME/mes-ai-build-venv/bin/python"
```

Without `--python`, the script uses the active virtual environment, the
repository's `.venv`, or `python3` on `PATH`, in that order. It checks the
Python dependencies, unixODBC loading, build tools, and Maven's JDK before
building; it does not install missing dependencies. To check without building:

```bash
bash build-linux-installer.sh --python "$HOME/mes-ai-build-venv/bin/python" --check-only
```

Running the script with no arguments, or with `--help`, displays its options.
Use `--build` to build with the default Python and output directory.

The builder creates
`server/dist/linux-deb/mes-ai-server_<version>-1_amd64.deb`. It builds a fresh
server bundle and refuses to overwrite an existing package. For example:

```bash
bash build-linux-installer.sh --python "$HOME/mes-ai-build-venv/bin/python" \
  --output-dir /path/to/another-directory
```

The generated package requires at least the build machine's glibc version;
build on a compatible baseline for the intended target.

For the package built in this workspace, the WSL path is
`/mnt/c/dev/mes_ai/server/dist/linux-deb/mes-ai-server_1.10.1-1_amd64.deb`.
For example, from WSL, copy it to a Linux target with SSH:

```bash
scp /mnt/c/dev/mes_ai/server/dist/linux-deb/mes-ai-server_1.10.1-1_amd64.deb linux-user@linux-host:/tmp/
```

Replace `linux-user` and `linux-host` with the target's SSH account and address.
If building again or using another release, substitute the actual package name.

## First installation

1. Copy the package to the target, verify that it is compatible, and install it:

   ```bash
   cd /tmp
   sudo apt install ./mes-ai-server_1.10.1-1_amd64.deb
   ```

   Replace the filename if using a different build. Installation creates the
   service account and an empty protected configuration file. It does **not**
   configure the database, run migrations, enable, or start the service.

2. Edit the configuration and review the supplied settings example:

   ```bash
   sudo cat /usr/share/doc/mes-ai-server/env.example
   sudoedit /etc/mes-ai/.env
   ```

   Set `MES_DATABASE_URL`, authentication, and a unique `MES_SECRET_KEY`.
   Supported URL forms include:

   ```text
   postgresql+asyncpg://user:password@host:5432/mes_ai
   mssql+aioodbc://user:password@host/mes_ai?driver=ODBC+Driver+18+for+SQL+Server
   oracle+oracledb://user:password@host:1521/?service_name=mes_ai
   ```

   Replace the placeholders and URL-encode special characters in credentials.
   Do not paste real credentials into commands or unprotected files.
   Environment variables override `.env`; review systemd overrides as well as
   the environment used for manual commands.

3. Check the driver and run migrations as the service account:

   ```bash
   sudo -u mes-ai /opt/mes-ai/mes-server/mes-server --config-dir /etc/mes-ai check-db
   sudo -u mes-ai /opt/mes-ai/mes-server/mes-server --config-dir /etc/mes-ai migrate
   ```

   `check-db` loads the PostgreSQL or Oracle Python module, or checks that the
   named SQL Server ODBC driver is registered. It does **not** test database
   connectivity or prove a registered ODBC library can load. SQL Server URLs
   must name a `driver` query parameter; DSN and raw `odbc_connect` URLs are not
   supported by this service check. Migrations use the actual database
   connection; resolve any errors before continuing.

4. Once configuration and migrations are verified, enable and start the service:

   ```bash
   sudo systemctl enable --now mes-ai.service
   sudo systemctl status mes-ai.service
   curl -f http://127.0.0.1:8082/health
   ```

   The health endpoint is a basic service check, not a database or plugin
   integration test.

## Files and service operation

| Purpose | Location |
| --- | --- |
| Server bundle | `/opt/mes-ai/mes-server` |
| Protected configuration | `/etc/mes-ai/.env` |
| User plugins and service state | `/var/lib/mes-ai` |
| Server logs | `/var/log/mes-ai` |
| systemd unit | `mes-ai.service` |

The configuration directory is root-owned; `.env` is owned by the service
account with mode `0600`. The account can modify it so that the admin settings
API can save configuration. Code running as that account, including plugins, can
also modify it. Protect configuration backups and restrict plugin access.

Useful commands:

```bash
sudo systemctl status mes-ai.service
sudo journalctl -u mes-ai.service -n 100 --no-pager
sudo systemctl restart mes-ai.service
sudo systemctl stop mes-ai.service
```

The service checks the database driver before every start. Its default log and
user-plugin paths are supplied by the unit; use a systemd drop-in to change
them and ensure the new locations are writable by `mes-ai`.

## Upgrade

1. Back up the database, `/etc/mes-ai`, and user plugins and state. Protect
   those backups; configuration and logs may contain secrets.
2. Copy the newer package to the target and install it:

   ```bash
   sudo apt install ./mes-ai-server_1.10.1-1_amd64.deb
   ```

   Replace the filename with the new package's full version, including its
   Debian revision, and use the actual package path. The earlier unrevisioned
   `1.10.1` package can upgrade to `1.10.1-1`.
3. The upgrade stops and disables the service, including runtime enablement. It
   preserves configuration and data but does **not** migrate or restart the
   service, even if it was previously enabled and running.
4. Review the release's compatibility and migration requirements. Run
   `check-db` and `migrate` as shown above, then enable and start the service
   and check its health when ready.

Migrations may be irreversible; do not assume an older server can run against a
partially migrated database. If the upgrade fails, the service may remain
stopped and disabled. Resolve the package error and verify that the application
and database are compatible before starting it. After correcting an
interrupted package configuration, `sudo dpkg --configure -a` can retry it.

## Uninstall and reinstall

For the upgrade-capable package, either command stops and disables the service
before removing package files:

```bash
sudo apt remove mes-ai-server
# Or, to purge package metadata as well:
sudo apt purge mes-ai-server
```

Both commands retain `/etc/mes-ai`, `/var/lib/mes-ai`, `/var/log/mes-ai`,
the `mes-ai` account and group, and the database. Retained files may contain
sensitive data; protect them or delete them deliberately when no longer needed.

A later installation reuses retained data only when the root-owned
`/etc/mes-ai/.mes-ai-managed` marker and the account and group match the
installer's ownership checks. Do not edit the marker. The installer refuses
unsafe ownership or conflicting accounts, service units, or application paths
instead of taking them over.

The earlier package built before upgrade support does not create that marker.
Upgrade it before removing it if automatic reuse is required. If it was already
removed, securely back up and manually recover its configuration and data;
the new installer will not automatically take over the unmarked installation.
If removing that earlier package instead, stop and disable its service first.
After reinstalling, check the configuration and driver, run any required
migrations, and enable and start the service manually.
