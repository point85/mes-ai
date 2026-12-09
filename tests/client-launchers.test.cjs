const assert = require('node:assert/strict')
const { execFileSync, spawnSync } = require('node:child_process')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const test = require('node:test')

const root = path.resolve(__dirname, '..')
const bash = process.env.BASH || (process.platform === 'win32'
  ? path.resolve(execFileSync('git', ['--exec-path'], { encoding: 'utf8' }).trim(), '../../..', 'bin/bash.exe')
  : 'bash')
const pwshCandidates = process.env.PWSH ? [process.env.PWSH] : ['pwsh', ...(process.platform === 'win32' ? ['powershell.exe'] : [])]
const pwsh = pwshCandidates.find(command => !spawnSync(command, ['-NoProfile', '-Command', 'exit 0']).error)
const clients = ['design_time', 'run_time', 'erp_simulator', 'equipment_simulator', 'wip_client', 'inv_client']

function fixture(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'mes-launchers-'))
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }))
  for (const client of clients) {
    const clientDir = path.join(dir, 'clients', client)
    fs.mkdirSync(path.join(clientDir, 'node_modules'), { recursive: true })
    fs.mkdirSync(path.join(clientDir, 'dist'))
    fs.writeFileSync(path.join(clientDir, 'package.json'), '{"version":"1.0.0"}')
    fs.writeFileSync(path.join(clientDir, 'dist', 'index.html'), '')
  }
  return dir
}

function copy(dir, name) {
  fs.copyFileSync(path.join(root, name), path.join(dir, name))
}

function run(command, args, options = {}) {
  const result = spawnSync(command, args, { encoding: 'utf8', ...options })
  if (result.error) throw result.error
  return result
}

function psQuote(value) {
  return `'${value.replaceAll("'", "''")}'`
}

function shellQuote(value) {
  return `'${value.replaceAll("'", "'\\''")}'`
}

test('installers install all six clients and report npm failures', t => {
  const dir = fixture(t)
  const log = path.join(dir, 'installs.log')
  const ps = fs.readFileSync(path.join(root, 'install.ps1'), 'utf8')
  const psStep = ps.slice(ps.indexOf('# --- Step 8: npm dependencies'), ps.indexOf('# --- Summary', ps.indexOf('# --- Step 8: npm dependencies')))
  assert.ok(psStep.includes('$clients = @('))
  const psHarness = `
$ScriptDir = ${psQuote(dir)}
$SkipClients = $false
function Write-Step([string]$message) {}
function Write-Ok([string]$message) {}
function Write-Warn([string]$message) { Write-Output $message }
function Fail([string]$message) { Write-Output $message; exit 1 }
function npm {
    Add-Content -Path ${psQuote(log)} -Value (Split-Path -Leaf (Get-Location))
    $global:LASTEXITCODE = if ($env:FAIL_INSTALL -eq (Split-Path -Leaf (Get-Location))) { 17 } else { 0 }
}
${psStep}
`
  const psFile = path.join(dir, 'install-step.ps1')
  fs.writeFileSync(psFile, psHarness)
  if (pwsh) {
    let result = run(pwsh, ['-NoProfile', '-File', psFile])
    assert.equal(result.status, 0, result.stderr + result.stdout)
    assert.deepEqual(fs.readFileSync(log, 'utf8').trim().split(/\r?\n/), clients)
    fs.rmSync(log)
    result = run(pwsh, ['-NoProfile', '-File', psFile], { env: { ...process.env, FAIL_INSTALL: 'inv_client' } })
    assert.equal(result.status, 1)
    assert.match(result.stdout, /Inventory client npm install failed/)
    assert.doesNotMatch(result.stdout, /Inventory client ready/)
  } else {
    t.diagnostic('PowerShell unavailable; installer PowerShell cases not run')
  }

  const sh = fs.readFileSync(path.join(root, 'install.sh'), 'utf8')
  const start = sh.indexOf('if [[ "$SKIP_CLIENTS" == "false" ]]; then', sh.indexOf('# ─── Step 9: npm dependencies'))
  const shStep = sh.slice(start, sh.indexOf('# ─── Summary', start))
  assert.ok(shStep.includes('CLIENT_DIRS='))
  const shFile = path.join(dir, 'install-step.sh')
  fs.writeFileSync(shFile, `set -euo pipefail
SCRIPT_DIR=${shellQuote(dir.replaceAll('\\', '/'))}
SKIP_CLIENTS=false
step() { :; }
ok() { :; }
warn() { echo "$*"; }
skip() { :; }
npm() { basename "$PWD" >> "$TEST_LOG"; [[ "\${FAIL_INSTALL:-}" != "$(basename "$PWD")" ]]; }
${shStep}
`)
  fs.rmSync(log, { force: true })
  let result = run(bash, [shFile], { env: { ...process.env, TEST_LOG: log } })
  assert.equal(result.status, 0, result.stderr + result.stdout)
  assert.deepEqual(fs.readFileSync(log, 'utf8').trim().split(/\r?\n/), clients)
  result = run(bash, [shFile], { env: { ...process.env, TEST_LOG: log, FAIL_INSTALL: 'inv_client' } })
  assert.notEqual(result.status, 0)
})

test('production launchers select inventory and preserve WIP tracking', t => {
  const dir = fixture(t)
  const log = path.join(dir, 'launch.log')
  copy(dir, 'run-client-production.sh')
  copy(dir, 'run-client-production.ps1')
  const bin = path.join(dir, 'bin')
  fs.mkdirSync(bin)
  fs.writeFileSync(path.join(bin, 'npx'), '#!/usr/bin/env bash\nprintf "%s|%s|%s|%s\\n" "$PWD" "$*" "$MES_SERVER_URL" "$WIP_TRACKING" > "$TEST_LOG"\n', { mode: 0o755 })
  fs.writeFileSync(path.join(bin, 'npm'), '#!/usr/bin/env bash\nprintf "%s" "$WIP_TRACKING" > "$BUILD_LOG"\n', { mode: 0o755 })
  const buildLog = path.join(dir, 'build.log')
  const env = { ...process.env, PATH: `${bin}${path.delimiter}${process.env.PATH}`, TEST_LOG: log, BUILD_LOG: buildLog }
  let result = run(bash, [path.join(dir, 'run-client-production.sh'), 'inv-client'], { env })
  assert.equal(result.status, 0, result.stderr + result.stdout)
  assert.match(fs.readFileSync(log, 'utf8'), /clients\/inv_client\|vite preview --port 4178\|http:\/\/localhost:8082\|/)
  result = run(bash, [path.join(dir, 'run-client-production.sh'), 'wip-client', '--tracking', 'LOT', '--build'], { env })
  assert.equal(result.status, 0, result.stderr + result.stdout)
  assert.equal(fs.readFileSync(buildLog, 'utf8'), 'lot')
  assert.match(fs.readFileSync(log, 'utf8'), /clients\/wip_client\|vite preview --port 4177\|http:\/\/localhost:8082\|lot/)
  result = run(bash, [path.join(dir, 'run-client-production.sh'), 'inv-client', '--tracking', 'invalid'], { env })
  assert.notEqual(result.status, 0)
  assert.match(result.stderr, /Invalid tracking/)

  const psHarness = path.join(dir, 'launch.ps1')
  fs.writeFileSync(psHarness, `
param([string]$Client, [string]$Tracking = '')
function npx {
    Set-Content -Path ${psQuote(log)} -Value "$((Get-Location).Path)|$($args -join ' ')|$env:MES_SERVER_URL|$env:WIP_TRACKING"
}
& ${psQuote(path.join(dir, 'run-client-production.ps1'))} $Client -Tracking $Tracking
`)
  if (pwsh) {
    result = run(pwsh, ['-NoProfile', '-File', psHarness, 'inv-client'])
    assert.equal(result.status, 0, result.stderr + result.stdout)
    assert.match(fs.readFileSync(log, 'utf8'), /clients[\\/]inv_client\|vite preview --port 4178\|http:\/\/localhost:8082\|/)
    result = run(pwsh, ['-NoProfile', '-File', psHarness, 'wip-client', 'LOT'])
    assert.equal(result.status, 0, result.stderr + result.stdout)
    assert.match(fs.readFileSync(log, 'utf8'), /clients[\\/]wip_client\|vite preview --port 4177\|http:\/\/localhost:8082\|lot/)
    result = run(pwsh, ['-NoProfile', '-File', psHarness, 'inv-client', 'invalid'])
    assert.notEqual(result.status, 0)
    assert.match(result.stderr, /Invalid -Tracking/)
  } else {
    t.diagnostic('PowerShell unavailable; production PowerShell cases not run')
  }
})

test('service launchers resolve inventory with the correct default ports', t => {
  const dir = fixture(t)
  const bin = path.join(dir, 'bin')
  fs.mkdirSync(bin)
  fs.writeFileSync(path.join(bin, 'systemctl'), '#!/usr/bin/env bash\nexit 0\n', { mode: 0o755 })
  const env = { ...process.env, PATH: `${bin}${path.delimiter}${process.env.PATH}` }
  const config = path.join(dir, 'inv-service.conf')
  fs.writeFileSync(config, fs.readFileSync(path.join(root, 'inv-service.conf'), 'utf8')
    .replace('MesAI-InvClient', `mes-ai-inventory-test-${process.pid}`))
  for (const [file, port] of [['run-client-service.sh', 5178], ['run-client-service-production.sh', 4178]]) {
    const source = fs.readFileSync(path.join(root, file), 'utf8')
    const start = source.indexOf('resolve_client() {')
    const end = source.indexOf('\n# ---------------------------------------------------------------------------', start)
    assert.ok(start >= 0 && end > start)
    const harness = path.join(dir, file)
    fs.writeFileSync(harness, `set -euo pipefail\nSCRIPT_DIR=${shellQuote(dir.replaceAll('\\', '/'))}\n${source.slice(start, end)}\nresolve_client inv-client\nprintf '%s|%s|%s\\n' "$CLIENT_DIR" "$DEFAULT_PORT" "$CLIENT_LABEL"\n`)
    const result = run(bash, [harness])
    assert.equal(result.status, 0, result.stderr + result.stdout)
    assert.match(result.stdout, new RegExp(`clients/inv_client\\|${port}\\|Inventory Client`))
    copy(dir, file)
    const status = run(bash, [harness, 'status', '--config', config], { env })
    assert.equal(status.status, 0, status.stderr + status.stdout)
    assert.match(status.stdout, /Client\s+:\s+Inventory Client/)
  }
  for (const [file, port] of pwsh ? [['run-client-service.ps1', 5178], ['run-client-service-production.ps1', 4178]] : []) {
    const source = fs.readFileSync(path.join(root, file), 'utf8')
    const match = source.match(/\$ClientMap = @\{[\s\S]*?\n\}/)
    assert.ok(match)
    const harness = path.join(dir, file)
    fs.writeFileSync(harness, `${match[0]}\n$info = $ClientMap['inv-client']\nWrite-Output "$($info.Dir)|$($info.DefaultPort)|$($info.Label)"\n`)
    const result = run(pwsh, ['-NoProfile', '-File', harness])
    assert.equal(result.status, 0, result.stderr + result.stdout)
    assert.match(result.stdout, new RegExp(`clients\\\\inv_client\\|${port}\\|Inventory Client`))
    if (process.platform === 'win32') {
      copy(dir, file)
      const status = run(pwsh, ['-NoProfile', '-File', harness, 'status', '-ConfigFile', config])
      assert.equal(status.status, 0, status.stderr + status.stdout)
      assert.match(status.stdout, /Client\s+:\s+Inventory Client/)
    }
  }
  if (!pwsh) t.diagnostic('PowerShell unavailable; service PowerShell cases not run')
})
