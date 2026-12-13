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
host or port), serving it at `/`. Configure that site's web server to:

- Serve `index.html` for client-side routes that do not match a static file.
- Reverse-proxy `/api/` to the MES server, preserving the path and WebSocket
  upgrade headers. The runtime client uses `/api/v1/events/ws`.
- Reverse-proxy `/health` to the MES server as well. Clients use it to detect
  the authentication mode; it must not return the SPA fallback page.
- Use HTTPS for production deployments as appropriate.

All clients use same-origin `/api` URLs. `MES_SERVER_URL` configures the Vite
development proxy; it does not configure a deployed static build. The existing
[`nginx.conf`](./nginx.conf) illustrates SPA fallback and API/WebSocket
proxying. Change its `root` and upstream for each deployment; its
`mes-server` hostname is specific to the Docker network. Do not put credentials
or other secrets in Vite environment variables or client assets; anything
embedded in a browser build is public.

Node.js is needed only on the build machine, not on the machine serving the
built files. Client assets and the static web server are separate from the
Windows server bundle and installer.

To run the production browser smoke tests after building, use pytest and
Playwright with Chromium installed:

```powershell
python -m pytest clients\tests\test_production_clients.py -q
```
