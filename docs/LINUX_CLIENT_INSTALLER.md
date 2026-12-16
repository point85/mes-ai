# Ubuntu client installers

Each Debian package installs one client SPA, its own Nginx configuration, and
its own systemd service. Packages can be installed together; each depends on
the Ubuntu Nginx and systemd packages and does not modify the system Nginx
configuration.

## Build a package

On Ubuntu or WSL x86-64, use a Linux checkout with Linux Node.js 20.19.x or
22.12+, npm, Python 3, and `dpkg-deb` on `PATH`. From the repository root:

```bash
bash build-client-linux-deb.sh dt-client --check-only
bash build-client-linux-deb.sh dt-client
```

Replace `dt-client` with `erp-sim`, `equipment-sim`, `rt-client`, `wip-client`,
or `inv-client` to build another package. The script builds only the selected
client, running `npm ci` in its directory if Vite is missing. Use
`--tracking lot` for a WIP build with lot tracking as the default. Linux npm
dependencies are platform-specific; do not share a `node_modules` directory
with a Windows checkout. ERP, Run-Time, WIP, and Inventory use shared
Design-Time authentication sources; the builder also runs `npm ci` in
`clients/design_time` if their required shared dependencies are missing.

Alternatively, to package already-built assets without Node.js, pass the
directory containing the client's asset directory:

```bash
bash build-client-linux-deb.sh dt-client --assets-dir clients/dist
```

The default output is
`clients/dist/linux-deb/mes-ai-client-<client>_<version>-1_all.deb`, with the
version from `clients/mes.config.json`. Existing packages are never
overwritten; use `--output-dir` to choose another directory. Use `--help` to
show all options.

## Install and start

Copy the package to an Ubuntu system with systemd. For example, from the
directory containing a Design-Time package:

```bash
sudo apt install ./mes-ai-client-dt-client_1.10.2-1_all.deb
sudo systemctl enable --now mes-ai-client-dt-client.service
sudo systemctl status mes-ai-client-dt-client.service
```

Use the actual version in the filename and substitute the selected client
key for `dt-client`. The package does not start or enable its service during
installation. Each client has its own origin:

| Client key | URL |
| --- | --- |
| `dt-client` | `http://localhost:4173` |
| `erp-sim` | `http://localhost:4174` |
| `equipment-sim` | `http://localhost:4175` |
| `rt-client` | `http://localhost:4176` |
| `wip-client` | `http://localhost:4177` |
| `inv-client` | `http://localhost:4178` |

Each service runs Nginx as `www-data`, separately from `nginx.service`.
Its `/etc/mes-ai-client-<client>/servers.conf` file contains the HTTP port
and proxies `/api/` and `/health` to `http://127.0.0.1:8082`; Run-Time also
proxies `/api/v1/events/ws` with WebSocket upgrades. Edit that file if needed,
then restart the corresponding service. The package does not configure TLS or
firewall rules; its listener binds to all interfaces.

For example, check Design-Time logs and response with:

```bash
sudo journalctl -u mes-ai-client-dt-client.service -n 100 --no-pager
curl -f http://127.0.0.1:4173/
```

An upgrade restarts an already-running service. Remove one client with
`sudo apt remove mes-ai-client-dt-client`; its configuration and logs are
retained. `sudo apt purge mes-ai-client-dt-client` also removes its package
configuration.

The previous all-client `mes-ai-clients` package conflicts with the individual
packages because it uses the same ports. Remove it first with
`sudo apt remove mes-ai-clients`; its configuration is retained, but is not
automatically copied to the new packages.
