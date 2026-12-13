# Windows PowerShell server installer

The CLI installer has not yet been validated through a complete install,
upgrade, and uninstall on a clean Windows VM. Test it there before deployment.
It manages the server and NSSM; the database and clients are separate. It does
not adopt installations made by the removed GUI installer.

## Build a package

Build the Windows x64 server bundle as described in the
[server guide](../server/README.md#windows-x64-server-bundle). On Windows,
place the official NSSM x64 2.24-101-g897c7ad executable on PATH and run
from the repository root:

```powershell
.\build-windows-installer.ps1
```

The ZIP is created in `server\dist\installer`. Use `-Help` to see options
for selecting a different bundle, NSSM executable, version, or output path.
The default version comes from the current server project; verify that it
matches the already-built bundle, or specify the bundle's version with
`-Version`. The builder checks NSSM's SHA-256 hash and
refuses to overwrite the output. The ZIP is unsigned: verify its provenance
through a trusted distribution channel. Its manifest detects accidental
changes but does not authenticate the package.

## Install

Extract the ZIP into a trusted directory. From an elevated **64-bit PowerShell
7 or Windows PowerShell 5.1** session, run:

```powershell
.\manage-server.ps1 Validate
.\manage-server.ps1 Install -EnvFile C:\path\to\.env
```

Run `.\manage-server.ps1` or `.\manage-server.ps1 -Help` to display the
available actions and options without making changes.

The database must already exist and be accessible to both the administrator
running migrations and the Windows Local Service account. The `.env` must
contain `MES_DATABASE_URL`. Do not set that variable in the installer process
or machine environment. The original `.env` is not removed or protected by
the installer; secure it separately.

The installer refuses to overwrite an existing `MesAI` service, application
directory, or unregistered configuration directory. It lists detected
conflicts and their paths in the error and installer log. It installs under
`C:\Program Files\MES AI Server`, stores configuration in
`%ProgramData%\MES AI Server`, runs migrations, and starts the service for a
`/health` check. Its startup type remains Manual; it does not start
automatically after a reboot. The service description is
`MES AI server for Vite runtime clients.` Authentication defaults to none unless
configured; set a unique secret, restrict network access, and use TLS.

An installer log is created in the administrator's temporary directory and
its path is printed. Once the protected configuration exists, subsequent
entries are also written to `%ProgramData%\MES AI Server\installer-logs\installer.log`.
Migration output is in the same directory as `migration.log`. These logs can
contain sensitive diagnostics.

## Upgrade and recovery

Back up the database, application bundle, and configuration before upgrading.
Extract the new package into a separate trusted directory and run
`.\manage-server.ps1 Upgrade` as administrator. The installer retains `.env`,
user plugins, logs, and a copy of the previous bundle. A running service is
restarted and health-checked; a previously stopped service remains stopped.
Downgrades are rejected.

If an upgrade fails after it is marked pending, the installer attempts to stop
and disable the service. Check the actual service state, logs, and backup
location printed by the CLI. Migrations may be irreversible; recover a
compatible application and database before starting the service. The pending
record under `HKLM\SOFTWARE\Point85\MES AI CLI` blocks further operations.
After recovery, an administrator must reconcile the recorded service startup
mode and remove `UpgradePending` before retrying.

A failed first install can leave files, protected configuration, or a service
behind. Inspect the error and actual service state before cleaning up; no
unrelated existing service should be removed. Keep the installer log for
diagnosis.

## Uninstall and reinstall

Run `.\manage-server.ps1 Uninstall` from an extracted package as administrator.
It checks the service registration, stops and removes the service and its
application files, and retains configuration, logs, database, and upgrade
backups. To reinstall with a new configuration, run
`.\manage-server.ps1 Install -EnvFile C:\path\to\.env`. The previous
configuration is retained as a backup in the protected configuration
directory, and its path is recorded in the installer log. Secure and remove
that backup when it is no longer needed. Omit `-EnvFile` to reuse the existing
CLI-managed configuration. A failed reinstall after configuration replacement
may leave the new configuration in place; consult the installer log and backup.
An interrupted uninstall is marked
`RemovalPending`; inspect and recover it manually before retrying.
