# Production client assets

The six clients are built as separate static sites. On the Windows build
machine, install Node.js 20.19.x or 22.12 or newer and run `npm ci` in each client
directory, then from the repository root run:

```powershell
.\build-client-assets.ps1
```

The output is `clients\dist`, with one directory per client. The script refuses
to overwrite an existing output directory; use `-OutputDir C:\path\to\new-dir`
for another build. It leaves any existing per-client `dist` directories
untouched. If a build fails, its partial output is left for inspection; choose
a new output directory for the next attempt.

The WIP client defaults to unit tracking. To build it with lot tracking as the
default, pass `-Tracking lot`. The existing `?tracking=unit` or
`?tracking=lot` query parameter can override the default at runtime.

Copy each built client directory to its own static-site origin (a distinct
host or port), serving it at `/`. The production port assignments are:

| Client | Port |
| --- | ---: |
| Design-Time | 4173 |
| ERP Simulator | 4174 |
| Equipment Simulator | 4175 |
| Run-Time | 4176 |
| WIP | 4177 |
| Inventory | 4178 |

Each origin must serve `index.html` as the SPA fallback, reverse-proxy `/api/`
and `/health` to the MES server while preserving request paths, and use HTTPS
for production deployments as appropriate. The Run-Time client additionally
requires WebSocket upgrade proxying for `/api/v1/events/ws`; `/health` must
reach the MES server rather than return the SPA fallback.

All clients use same-origin `/api` URLs. `MES_SERVER_URL` configures the Vite
development proxy; it does not configure a deployed static build. Do not put
credentials or other secrets in Vite environment variables or client assets;
anything embedded in a browser build is public.

[`nginx.conf`](./nginx.conf) provides six port-specific server blocks for these
clients. It expects assets under `/var/www/mes-ai-clients/<client>` and the
MES server at `127.0.0.1:8082`; adjust the roots or upstream for another
deployment. Node.js is needed only on the build machine, not on the machine
serving the built files. Client assets and the static web server are separate
from the Windows server bundle and installer.
The separate installer guides cover the [Windows client ZIP](../docs/WINDOWS_CLIENT_INSTALLER.md)
and [Ubuntu client package](../docs/LINUX_CLIENT_INSTALLER.md).

To run the production browser smoke tests after building, use pytest and
Playwright with Chromium installed:

```powershell
python -m pytest clients\tests\test_production_clients.py -q
```
