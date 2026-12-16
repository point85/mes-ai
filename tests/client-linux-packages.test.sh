#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
temp=$(mktemp -d "${TMPDIR:-/tmp}/mes-client-deb-test.XXXXXX")
trap 'rm -rf -- "$temp"' EXIT

clients=(dt-client erp-sim equipment-sim rt-client wip-client inv-client)
directories=(design_time erp_simulator equipment_simulator run_time wip_client inv_client)
ports=(4173 4174 4175 4176 4177 4178)
mkdir -p "$temp/assets" "$temp/out"
for directory in "${directories[@]}"; do
    mkdir -p "$temp/assets/$directory"
    printf '%s\n' "$directory" > "$temp/assets/$directory/index.html"
done

for i in "${!clients[@]}"; do
    client=${clients[$i]}
    directory=${directories[$i]}
    port=${ports[$i]}
    package="mes-ai-client-$client"
    bash "$root/build-client-linux-deb.sh" "$client" --assets-dir "$temp/assets" --output-dir "$temp/out"
    deb=$(find "$temp/out" -maxdepth 1 -name "${package}_*_all.deb")
    [[ -n $deb && $(dpkg-deb -f "$deb" Package) == "$package" ]]
    [[ $(dpkg-deb -f "$deb" Conflicts) == mes-ai-clients ]]
    dpkg-deb -x "$deb" "$temp/$client"
    dpkg-deb -e "$deb" "$temp/$client-control"
    config="$temp/$client/etc/$package/servers.conf"
    [[ $(grep -c '^[[:space:]]*listen ' "$config") -eq 1 ]]
    grep -Fq "listen $port;" "$config"
    grep -Fq "root /var/www/$package;" "$config"
    grep -Fq 'location /api/' "$config"
    grep -Fq 'location = /health' "$config"
    grep -Fq 'try_files $uri $uri/ /index.html;' "$config"
    if [[ $client == rt-client ]]; then
        grep -Fq 'location = /api/v1/events/ws' "$config"
        grep -Fq 'proxy_set_header Upgrade $http_upgrade;' "$config"
    elif grep -Fq 'location = /api/v1/events/ws' "$config"; then
        echo "Unexpected WebSocket route in $client" >&2
        exit 1
    fi
    [[ $(cat "$temp/$client/var/www/$package/index.html") == "$directory" ]]
    [[ $(find "$temp/$client/var/www" -name index.html | wc -l) -eq 1 ]]
    grep -Fq "/etc/$package/servers.conf" "$temp/$client/etc/$package/nginx.conf"
    for temp_path in client_body proxy fastcgi uwsgi scgi; do
        grep -Fq "/var/cache/$package/$temp_path;" "$temp/$client/etc/$package/nginx.conf"
    done
    grep -Fq "RuntimeDirectory=$package" "$temp/$client/usr/lib/systemd/system/$package.service"
    grep -Fq "LogsDirectory=$package" "$temp/$client/usr/lib/systemd/system/$package.service"
    grep -Fq "CacheDirectory=$package" "$temp/$client/usr/lib/systemd/system/$package.service"
    grep -Fxq "/etc/$package/servers.conf" "$temp/$client-control/conffiles"
    for script in postinst prerm postrm; do
        sh -n "$temp/$client-control/$script"
        grep -Fq "$package.service" "$temp/$client-control/$script" || [[ $script == postrm ]]
    done
    find "$temp/$client" -type f -printf '%P\n' | sort > "$temp/$client.files"
done

for i in "${!clients[@]}"; do
    for ((j=i+1; j<${#clients[@]}; j++)); do
        [[ -z $(comm -12 "$temp/${clients[$i]}.files" "$temp/${clients[$j]}.files") ]]
    done
done
if bash "$root/build-client-linux-deb.sh" dt-client --assets-dir "$temp/assets" --output-dir "$temp/out" 2>/dev/null; then
    echo 'Existing package was overwritten' >&2
    exit 1
fi
if bash "$root/build-client-linux-deb.sh" invalid --assets-dir "$temp/assets" --check-only 2>/dev/null; then
    echo 'Invalid client was accepted' >&2
    exit 1
fi

fixture="$temp/build-fixture"
mkdir -p "$fixture/clients/installer/linux" "$fixture/clients/wip_client/node_modules/vite/bin" \
    "$fixture/clients/design_time/src/authentication" "$temp/bin" "$temp/built"
cp "$root/build-client-linux-deb.sh" "$fixture/"
cp "$root/clients/"{nginx.conf,nginx-linux.conf,mes-ai-clients.service,mes.config.json} "$fixture/clients/"
cp "$root/clients/installer/linux/"{postinst,prerm,postrm} "$fixture/clients/installer/linux/"
cp "$root/clients/wip_client/"{package.json,package-lock.json} "$fixture/clients/wip_client/"
cp "$root/clients/design_time/"{package.json,package-lock.json} "$fixture/clients/design_time/"
cp "$root/clients/design_time/src/authentication/"{ClientAuth.tsx,ClientAuthCore.ts} \
    "$fixture/clients/design_time/src/authentication/"
: > "$fixture/clients/wip_client/node_modules/vite/bin/vite.js"
cat > "$temp/bin/node" <<'EOF'
#!/usr/bin/env bash
printf 'v22.12.0\n'
EOF
cat > "$temp/bin/npm" <<'EOF'
#!/usr/bin/env bash
if [[ $1 == ci ]]; then
    [[ $PWD == */clients/design_time ]]
    mkdir -p node_modules/react node_modules/@types/react node_modules/axios
    touch node_modules/react/package.json node_modules/@types/react/package.json node_modules/axios/package.json
    exit 0
fi
[[ $1 == run && $2 == build && $3 == -- && $4 == --outDir ]]
printf '%s\n' "$WIP_TRACKING" > "$5/index.html"
EOF
chmod +x "$temp/bin/node" "$temp/bin/npm"
PATH="$temp/bin:$PATH" bash "$fixture/build-client-linux-deb.sh" wip-client \
    --tracking lot --output-dir "$temp/built"
deb=$(find "$temp/built" -name 'mes-ai-client-wip-client_*_all.deb')
dpkg-deb -x "$deb" "$temp/built-result"
[[ $(cat "$temp/built-result/var/www/mes-ai-client-wip-client/index.html") == lot ]]
[[ -f $fixture/clients/design_time/node_modules/axios/package.json ]]

echo 'All six isolated client packages passed.'
