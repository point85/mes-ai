# Legacy Windows server installer

The Inno Setup installer and its build scripts have been removed from this
repository. The replacement [PowerShell CLI](WINDOWS_CLI_INSTALLER.md) has not
yet completed clean-VM validation. This guide is retained only for
operators of an installer built before its removal, especially for recovery
and uninstall.

The x64 installer packages the MES server and NSSM; the database and web
clients are deployed separately. It has not yet been validated through a full
install, upgrade, and uninstall on a clean Windows VM. The generated installer
is unsigned; sign it before distribution.

## Prerequisites

- 64-bit Windows, administrator access, Windows PowerShell, and a reachable,
  already-created database.
- A prepared `.env` with `MES_DATABASE_URL`. The installer copies it; it does
  not secure or remove the original. Do not set `MES_DATABASE_URL` in the
  installer's environment or machine environment, because it can override the
  file.
- For SQL Server, the 64-bit Microsoft ODBC driver named in the database URL.
  The migration reports a missing driver or failed database connection.
- Java 17 or newer on the target machine if the Kafka plugin is used.

Review authentication before installation. The server defaults to **no
authentication**, and its default secret key is unsuitable for production.
The API listens on all interfaces on port 8082; restrict network access and
provide TLS through an appropriate reverse proxy.

The service runs as Windows Local Service. Use database authentication that
works for that account; Local Service cannot provide domain-integrated
credentials to a remote database. Migrations run as the installing
administrator. Ensure both contexts can reach and authenticate to the database.
Client assets are built and hosted separately; see
[the client guide](../clients/README.md).

## First installation

1. Back up the database, and verify that port 8082 is available.
2. Run the installer interactively as an administrator. Select the prepared
   `.env` file when prompted. Silent installation is not supported.
3. Setup installs under `C:\Program Files\MES AI Server`, creates the protected
   `%ProgramData%\MES AI Server` directory, runs migrations, and registers the
   `MesAI` service. It starts the service and waits up to 60 seconds for
   `/health` to report `ok` before enabling automatic startup.
4. Check `http://127.0.0.1:8082/health` and the logs. The endpoint is a basic
   health check, not a substitute for testing the database and plugins.

The `.env` file is readable by administrators, SYSTEM, and Local Service.
Local Service may modify the `logs` and `plugins\user` directories; control
which plugins are installed. If configuration points to other locations,
provision their permissions separately. Logs, including `migration.log`, can
contain sensitive diagnostics.

## Upgrade

Back up the database **and** the installed server bundle and configuration
before every upgrade. Migrations can be irreversible and setup does not
automatically roll back the database. Schedule downtime while the service is
stopped.

Run the new installer interactively as an administrator. It accepts numeric
versions with up to four components, including the same version; downgrades
and non-numeric versions are rejected. It verifies the existing installation,
service, configuration permissions, and NSSM wrapper before stopping anything.
It refuses to take over an unrelated or modified `MesAI` service.

Setup records the previous service state, disables and stops the service,
replaces the bundled files, and runs migrations without overwriting `.env`,
user plugins, or existing logs. A previously running service is restarted and
checked through `/health`; a previously stopped service remains stopped and is
not health-checked. The previous startup mode is restored on success.

If setup is cancelled before files change, it attempts to restore the previous
service state. After files change, a failed or interrupted upgrade leaves the
service disabled and stopped where possible. Any failure to disable or stop it
is reported explicitly. Do not manually start it until the application and
database are known to be compatible.

## Failure and recovery

On failure, review the installer error and
`%ProgramData%\MES AI Server\logs\migration.log`,
`service-stdout.log`, `service-stderr.log`, and `mes_server.log` as applicable.
Setup returns a nonzero exit code. Check the actual service state and startup
mode if cleanup reported an error.

For an interrupted or failed upgrade, the installer records
`UpgradePending`, `UpgradeOriginalStart`, and `UpgradeWasRunning` under:

```text
HKLM\SOFTWARE\Point85\MES AI\{1DD5E74F-F187-45C8-99D8-D4A3C5DD3CA4}
```

While `UpgradePending` exists and is nonzero, setup blocks another upgrade or
reuse of the retained configuration. `UpgradeOriginalStart` is 2 (automatic),
3 (manual), or 4 (disabled); `UpgradeWasRunning` is 1 or 0.

1. Keep the service stopped and disabled. Diagnose the failure.
2. Recover a mutually compatible application bundle and database, using the
   coordinated backups if necessary. Do not assume the previous application
   can run against a partially migrated database.
3. Once recovery is verified, restore the recorded startup mode and, if it was
   running before the upgrade, its running state. An originally disabled but
   running service must be set to manual temporarily to start it, then set back
   to disabled.
4. As administrator, remove only the `UpgradePending` value from the key above
   before retrying setup. Preserve the configuration, logs, and backups.

If configuration-permission checks fail, setup reports the check's diagnostic.
The configuration directory and `.env` must be owned by Administrators or
SYSTEM, with access limited to those accounts and read access for Local Service.
Reparse points in the managed configuration paths are rejected. Review and
repair permissions as an administrator before retrying; do not make the file
world-readable.

## Uninstall and reinstall

Use Windows **Installed apps** to uninstall. After the standard confirmation,
the uninstaller verifies the service belongs to this installation, stops it,
and removes it before deleting application files. If it cannot safely do so,
uninstall stops with an error. Cancelling the confirmation does not stop or
remove the service.

Uninstall retains `%ProgramData%\MES AI Server` (configuration, user plugins,
and logs), the database, and a protected machine registry record identifying the
retained directory. A later fresh installation reuses that data without
overwriting `.env` after verifying its registration, ownership, permissions,
and managed paths. A pending failed upgrade must be recovered first.

An unregistered existing ProgramData directory is never taken over. This
includes data left by an older installer that was uninstalled before upgrading
to this version. Back it up securely and move it aside, then select its `.env`
when installing; restore any user plugins deliberately. Setup likewise refuses
to overwrite an existing unrelated application directory or service.
