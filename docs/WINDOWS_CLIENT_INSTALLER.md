# Windows client installer

The separate Windows client package bundles the six production builds with
Windows Nginx, its routing configuration, NSSM, and a PowerShell service
manager. Node.js is required only on the build machine. The package is a ZIP,
not a self-extracting installer.

## Build the package

On a 64-bit Windows build machine, install Node.js 20.19.x or 22.12 or newer
and run `npm ci` in each client directory. Prepare:

- The extracted Windows Nginx distribution, containing `nginx.exe` and
  `conf\mime.types`.
- The official NSSM x64 2.24-101 executable. The build verifies its SHA-256
  hash.

Build the six SPAs and package them with Nginx and NSSM:

```powershell
.\build-client-assets.ps1
.\build-windows-client-installer.ps1 `
  -NginxDir C:\build\nginx `
  -NssmPath C:\tools\nssm.exe
```

The ZIP is written to
`clients\dist\installer\mes-ai-clients-<version>-x64.zip`. The builder tests
the Nginx configuration and refuses to overwrite an existing ZIP. Use
`-OutputPath` to select another destination or `-Help` to display all options.
The package is unsigned. The ZIP produced in this workspace bundles Nginx
1.30.9 stable from the official Windows archive; its PGP signature was
verified against the signing key published by nginx.org.

## Build a single-client package

To package only one client as its own Windows service, run the root-level
`build-windows-client-zip.ps1` with a required client key:

Add the extracted Nginx directory (with `nginx.exe` and `conf\mime.types`)
and the directory containing the official NSSM x64 2.24-101 `nssm.exe` to
Windows `PATH`. For the current PowerShell session, for example:

```powershell
$env:Path = "C:\build\nginx;C:\tools;$env:Path"
Get-Command nginx.exe, nssm.exe
.\build-windows-client-zip.ps1 dt-client
```

Valid keys are `dt-client`, `erp-sim`, `equipment-sim`, `rt-client`,
`wip-client`, and `inv-client`. The script checks Node.js and npm,
installs the selected client's locked dependencies with `npm ci` if Vite is
missing, builds only that client, and validates its generated Nginx
configuration. It requires both executables to resolve from `PATH` and
verifies the NSSM SHA-256. Use `-Tracking lot` to build the WIP client with lot
tracking as its default. With no client argument or with `-Help`, the script
prints usage. The output is
`clients\dist\installer\mes-ai-client-<client>-<version>-x64.zip`; existing
files are not overwritten.

The ZIP contains only the selected SPA, a one-port Nginx configuration,
NSSM, and the service manager. Extract it and run `.\manage-clients.ps1
Validate` and `.\manage-clients.ps1 Install` from an elevated PowerShell
session. Each client package has a distinct service and application/data
directory, so installing one does not replace another. Its Nginx configuration
and logs are retained under `%ProgramData%\MES AI Clients\<client-directory>`.
The URL is the port shown for that client in the table below.

## Install and operate

Extract the ZIP, then use an elevated PowerShell session:

```powershell
.\manage-clients.ps1 Validate
.\manage-clients.ps1 Install
```

Installation registers and starts the `MesAIClients` Windows service using
the `NT AUTHORITY\LocalService` account. The clients are available at:

| Client | URL |
| --- | --- |
| Design-Time | `http://localhost:4173` |
| ERP Simulator | `http://localhost:4174` |
| Equipment Simulator | `http://localhost:4175` |
| Run-Time | `http://localhost:4176` |
| WIP | `http://localhost:4177` |
| Inventory | `http://localhost:4178` |

The Nginx configuration proxies `/api/` and `/health` to
`http://127.0.0.1:8082`; the Run-Time client also proxies its WebSocket
endpoint. Ensure the MES server is reachable there, or edit the retained
configuration at `%ProgramData%\MES AI Clients\nginx.conf` and restart the
service. Nginx serves the bundled assets from the installation directory.
The listeners bind to all interfaces; configure Windows Firewall and TLS
appropriately for the deployment. The package does not configure TLS.

Manage the service with `.\manage-clients.ps1 Status`, `Start`, `Stop`, or
`Restart`. To remove it, run `.\manage-clients.ps1 Uninstall` as administrator.
The service and application files are removed; the Nginx configuration,
MIME-type table, service logs, and Nginx logs under
`%ProgramData%\MES AI Clients` are retained. The installer refuses to replace
an existing service or application directory.
