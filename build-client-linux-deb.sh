#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: bash build-client-linux-deb.sh CLIENT [--build] [--assets-dir DIR]
       [--output-dir DIR] [--tracking unit|lot] [--check-only] [-h|--help]

Build a separate Ubuntu/Debian package for one client:
  dt-client | erp-sim | equipment-sim | rt-client | wip-client | inv-client

By default, builds the selected client using Node.js and npm. Installs missing
locked npm dependencies for it and, when needed, shared authentication code.
  --assets-dir DIR  Use prebuilt assets under DIR/<client-directory> instead.
  --output-dir DIR  Output directory (default: clients/dist/linux-deb).
  --tracking MODE   WIP default tracking mode: unit (default) or lot.
  --build           Build the package (the default).
  --check-only      Check prerequisites without building or installing packages.
  -h, --help        Display this help.

The target installs Nginx and systemd through package dependencies. Existing
.deb files are never replaced. Use a Linux checkout and Linux Node.js for builds.
EOF
}

fail() {
    printf 'Error: %s\n' "$*" >&2
    exit 1
}

if (($# == 0)); then
    usage
    exit 0
fi

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
assets_dir=
output_dir="$root/clients/dist/linux-deb"
tracking=unit
client=
check_only=false
build_requested=false

while (($#)); do
    case "$1" in
        --assets-dir|--output-dir|--tracking)
            option=$1
            (($# >= 2)) || fail "$option requires a value."
            [[ -n $2 && $2 != --* ]] || fail "$option requires a value."
            case "$option" in
                --assets-dir) assets_dir=$2 ;;
                --output-dir) output_dir=$2 ;;
                --tracking) tracking=$2 ;;
            esac
            shift 2
            ;;
        --check-only) check_only=true; shift ;;
        --build) build_requested=true; shift ;;
        -h|--help) usage; exit 0 ;;
        -*) fail "Unknown option: $1. Use --help for usage." ;;
        *)
            [[ -z $client ]] || fail "Only one client may be specified."
            client=$1
            shift
            ;;
    esac
done

[[ -n $client ]] || fail "A client name is required. Use --help for usage."
if $build_requested && $check_only; then
    fail "--build cannot be combined with --check-only."
fi
case "$client" in
    dt-client) client_dir=design_time ;;
    erp-sim) client_dir=erp_simulator ;;
    equipment-sim) client_dir=equipment_simulator ;;
    rt-client) client_dir=run_time ;;
    wip-client) client_dir=wip_client ;;
    inv-client) client_dir=inv_client ;;
    *) fail "Unknown client: $client. Use --help for valid client names." ;;
esac
[[ $tracking == unit || $tracking == lot ]] || fail "--tracking must be unit or lot."
[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] ||
    fail "Build this architecture-independent package on Linux x86-64 or WSL x86-64."
command -v dpkg-deb >/dev/null || fail "dpkg-deb is required to build the package."
command -v python3 >/dev/null || fail "python3 is required to read the package version."

if [[ -n $assets_dir ]]; then
    [[ -d $assets_dir && ! -L $assets_dir ]] || fail "Assets directory not found or is a symlink: $assets_dir"
    assets_dir=$(cd -- "$assets_dir" && pwd -P)
    assets="$assets_dir/$client_dir"
    [[ -d $assets && ! -L $assets && -f $assets/index.html ]] ||
        fail "Built assets are missing $client_dir/index.html in $assets_dir."
    if find "$assets" -type l -print -quit | grep -q .; then
        fail "Symlinks are not allowed in built assets: $assets"
    fi
else
    command -v node >/dev/null || fail "Linux Node.js 20.19.x or 22.12+ is required on PATH."
    command -v npm >/dev/null || fail "Linux npm is required on PATH."
    node_version=$(node --version) || fail "Could not determine the Node.js version."
    [[ $node_version =~ ^v([0-9]+)\.([0-9]+)\.([0-9]+)$ ]] || fail "Invalid Node.js version: $node_version"
    major=$((10#${BASH_REMATCH[1]}))
    minor=$((10#${BASH_REMATCH[2]}))
    (( (major == 20 && minor >= 19) || (major == 22 && minor >= 12) || major > 22 )) ||
        fail "Node.js $node_version is unsupported. Install Node.js 20.19.x or 22.12+."
    source_dir="$root/clients/$client_dir"
    [[ -f $source_dir/package.json && -f $source_dir/package-lock.json ]] ||
        fail "Client sources or package-lock.json are missing: $source_dir"
    case "$client" in
        erp-sim|rt-client|wip-client|inv-client)
            shared_dir="$root/clients/design_time"
            [[ -f $shared_dir/package.json && -f $shared_dir/package-lock.json &&
               -f $shared_dir/src/authentication/ClientAuth.tsx &&
               -f $shared_dir/src/authentication/ClientAuthCore.ts ]] ||
                fail "Design-Time shared authentication sources or package files are missing: $shared_dir"
            ;;
    esac
fi

for source in \
    "$root/clients/nginx.conf" \
    "$root/clients/nginx-linux.conf" \
    "$root/clients/mes-ai-clients.service" \
    "$root/clients/installer/linux/postinst" \
    "$root/clients/installer/linux/prerm" \
    "$root/clients/installer/linux/postrm"; do
    [[ -f $source ]] || fail "Required client installer file is missing: $source"
done

version=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["mesVersion"])' \
    "$root/clients/mes.config.json") || fail "Could not read clients/mes.config.json."
[[ $version =~ ^[0-9]+(\.[0-9]+){1,2}$ ]] || fail "Invalid client package version: $version"
package_version="${version}-1"
package="mes-ai-client-$client"
package_name="${package}_${package_version}_all.deb"

if $check_only; then
    printf 'Linux client package prerequisites passed for %s version %s.\n' "$client" "$package_version"
    exit 0
fi

mkdir -p -- "$output_dir"
output_dir=$(cd -- "$output_dir" && pwd -P)
output="$output_dir/$package_name"
[[ ! -e $output && ! -L $output ]] || fail "Package already exists: $output"

temporary=$(mktemp -d "${TMPDIR:-/tmp}/mes-ai-client-deb.XXXXXX")
temporary_output=
cleanup() {
    [[ -z $temporary_output || ! -e $temporary_output ]] || rm -f -- "$temporary_output"
    rm -rf -- "$temporary"
}
trap cleanup EXIT

if [[ -z $assets_dir ]]; then
    if [[ ! -f $source_dir/node_modules/vite/bin/vite.js ]] ||
       ! (cd -- "$source_dir" && node -e "require('rollup')") >/dev/null 2>&1; then
        printf 'Installing locked npm dependencies for %s...\n' "$client"
        (cd -- "$source_dir" && npm ci --include=optional)
    fi
    if [[ -n ${shared_dir:-} ]] &&
       [[ ! -f $shared_dir/node_modules/react/package.json ||
          ! -f $shared_dir/node_modules/@types/react/package.json ||
          ! -f $shared_dir/node_modules/axios/package.json ]]; then
        printf 'Installing locked npm dependencies for shared authentication...\n'
        (cd -- "$shared_dir" && npm ci)
    fi
    assets="$temporary/assets"
    mkdir -p -- "$assets"
    printf 'Building %s assets with Node.js %s...\n' "$client" "$node_version"
    (cd -- "$source_dir" && WIP_TRACKING="$tracking" npm run build -- --outDir "$assets" --emptyOutDir)
    [[ -f $assets/index.html ]] || fail "The $client build did not produce index.html."
    if find "$assets" -type l -print -quit | grep -q .; then
        fail "Symlinks are not allowed in built assets: $assets"
    fi
fi

stage="$temporary/package"
control="$stage/DEBIAN"
install -d -m 755 "$control" "$stage/etc/$package" \
    "$stage/usr/lib/systemd/system" "$stage/var/www/$package"

cat > "$control/control" <<EOF
Package: $package
Version: $package_version
Architecture: all
Maintainer: MES AI contributors
Depends: nginx, systemd
Conflicts: mes-ai-clients
Section: web
Priority: optional
Description: MES AI $client static web client and Nginx service
 A standalone Vite client with MES API and health proxying.
EOF
cat > "$control/conffiles" <<EOF
/etc/$package/nginx.conf
/etc/$package/servers.conf
EOF

sed "s/mes-ai-clients/$package/g" "$root/clients/nginx-linux.conf" > "$stage/etc/$package/nginx.conf"
awk -v wanted="/var/www/mes-ai-clients/$client_dir" '
    /^server \{/ { block = $0 ORS; in_server = 1; match_root = 0; next }
    in_server {
        block = block $0 ORS
        if ($1 == "root" && $2 == wanted ";") match_root = 1
        if ($0 == "}") {
            if (match_root) { printf "%s", block; count++ }
            in_server = 0
        }
    }
    END { if (count != 1) exit 1 }
' "$root/clients/nginx.conf" > "$temporary/server.conf" ||
    fail "Expected exactly one Nginx server block for $client_dir."
sed "s|/var/www/mes-ai-clients/$client_dir|/var/www/$package|g" \
    "$temporary/server.conf" > "$stage/etc/$package/servers.conf"
sed "s/mes-ai-clients/$package/g" "$root/clients/mes-ai-clients.service" \
    > "$stage/usr/lib/systemd/system/$package.service"
cp -a -- "$assets/." "$stage/var/www/$package/"
find "$stage/var/www/$package" -type d -exec chmod 755 {} +
find "$stage/var/www/$package" -type f -exec chmod 644 {} +

for script in postinst prerm postrm; do
    sed "s/mes-ai-clients/$package/g" "$root/clients/installer/linux/$script" > "$control/$script"
    chmod 755 "$control/$script"
done
chmod 755 "$control"
chmod 644 "$control/control" "$control/conffiles" \
    "$stage/etc/$package/nginx.conf" "$stage/etc/$package/servers.conf" \
    "$stage/usr/lib/systemd/system/$package.service"

temporary_output=$(mktemp "$output_dir/.${package}-${package_version}.XXXXXX")
rm -f -- "$temporary_output"
dpkg-deb --root-owner-group --build "$stage" "$temporary_output"
dpkg-deb --info "$temporary_output" >/dev/null
chmod 644 "$temporary_output"
ln -- "$temporary_output" "$output" ||
    fail "Could not publish package without overwriting an existing file: $output"
rm -f -- "$temporary_output"
temporary_output=
printf 'Package created at %s\n' "$output"
