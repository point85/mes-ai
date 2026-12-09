#!/usr/bin/env bash
# run-client-production.sh — Serve a MES AI client from its production build (dist/).
# Compatible with bash and zsh.
#
# Builds the selected client if no dist/ folder exists (or when --build is
# given), then serves the production bundle via 'vite preview', which
# honours the same vite.config.ts proxy rules used by the dev server.
#
# The build version (from package.json) and build timestamp (from
# dist/index.html) are printed before the server starts.
#
# Usage:
#   ./run-client-production.sh <Client> [options]
#
# Run  ./run-client-production.sh --help  for full documentation.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------
CLIENT=""
PORT=0
SERVER_URL=""
DO_BUILD=0
TRACKING=""

# ---------------------------------------------------------------------------
# Help
# ---------------------------------------------------------------------------
show_help() {
    cat <<'EOF'

USAGE
  ./run-client-production.sh <Client> [options]

ARGUMENTS
  Client               (required)  Client application to serve (case-insensitive):
                                     dt-client       Design-Time client     (port 4173)
                                     rt-client       Run-Time client        (port 4176)
                                     erp-sim         ERP Simulator          (port 4174)
                                     equipment-sim   Equipment Simulator    (port 4175)
                                    wip-client      WIP Client              (port 4177)
                                    inv-client      Inventory Client        (port 4178)

OPTIONS
  --port       NUM   Override the Vite preview server port.
  --server-url URL   MES server to proxy API calls to (default: http://localhost:8082).
                     Sets MES_SERVER_URL env var read by vite.config.ts.
  --tracking TYPE   Default WIP tracking type for the wip-client: lot | unit.
                     Sets WIP_TRACKING env var read by vite.config.ts.
  --build            Force a fresh production build before serving.
  -h, --help         Show this help message.

EXAMPLES
  ./run-client-production.sh dt-client
  ./run-client-production.sh rt-client --port 4000
  ./run-client-production.sh rt-client --server-url http://localhost:8083
  ./run-client-production.sh erp-sim --build
  ./run-client-production.sh equipment-sim
  ./run-client-production.sh wip-client --tracking lot
  ./run-client-production.sh inv-client

EOF
}

# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------
if [[ $# -eq 0 ]]; then
    show_help
    exit 0
fi

POSITIONAL=()

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            show_help
            exit 0
            ;;
        --port)
            if [[ -z "${2:-}" ]]; then
                echo "Error: --port requires a value." >&2
                exit 1
            fi
            PORT="$2"
            shift 2
            ;;
        --server-url)
            if [[ -z "${2:-}" ]]; then
                echo "Error: --server-url requires a value." >&2
                exit 1
            fi
            SERVER_URL="$2"
            shift 2
            ;;
        --build)
            DO_BUILD=1
            shift
            ;;
        --tracking)
            if [[ -z "${2:-}" ]]; then
                echo "Error: --tracking requires a value." >&2
                exit 1
            fi
            TRACKING="$2"
            shift 2
            ;;
        -*)
            echo "Error: Unknown option '$1'." >&2
            show_help
            exit 1
            ;;
        *)
            POSITIONAL+=("$1")
            shift
            ;;
    esac
done

if [[ ${#POSITIONAL[@]} -ge 1 ]]; then
    CLIENT="${POSITIONAL[0]}"
fi

# ---------------------------------------------------------------------------
# Resolve client
# ---------------------------------------------------------------------------
CLIENT_LOWER="$(echo "$CLIENT" | tr '[:upper:]' '[:lower:]')"

case "$CLIENT_LOWER" in
    dt-client)
        CLIENT_DIR="$SCRIPT_DIR/clients/design_time"
        DEFAULT_PORT=4173
        LABEL="Design-Time Client"
        ;;
    rt-client)
        CLIENT_DIR="$SCRIPT_DIR/clients/run_time"
        DEFAULT_PORT=4176
        LABEL="Run-Time Client"
        ;;
    erp-sim)
        CLIENT_DIR="$SCRIPT_DIR/clients/erp_simulator"
        DEFAULT_PORT=4174
        LABEL="ERP Simulator"
        ;;
    equipment-sim)
        CLIENT_DIR="$SCRIPT_DIR/clients/equipment_simulator"
        DEFAULT_PORT=4175
        LABEL="Equipment Simulator"
        ;;
    wip-client)
        CLIENT_DIR="$SCRIPT_DIR/clients/wip_client"
        DEFAULT_PORT=4177
        LABEL="WIP Client"
        ;;
    inv-client)
        CLIENT_DIR="$SCRIPT_DIR/clients/inv_client"
        DEFAULT_PORT=4178
        LABEL="Inventory Client"
        ;;
    "")
        echo "Error: Client argument is required." >&2
        show_help
        exit 1
        ;;
    *)
        echo "Error: Unknown client '$CLIENT'." >&2
        echo "Valid options: dt-client, rt-client, erp-sim, equipment-sim, wip-client, inv-client" >&2
        exit 1
        ;;
esac

EFFECTIVE_PORT="${PORT:-$DEFAULT_PORT}"
if [[ "$PORT" -eq 0 ]]; then
    EFFECTIVE_PORT="$DEFAULT_PORT"
fi
EFFECTIVE_SERVER_URL="${SERVER_URL:-http://localhost:8082}"

# Validate tracking type (wip-client program argument 1)
TRACKING_LOWER="$(echo "$TRACKING" | tr '[:upper:]' '[:lower:]')"
case "$TRACKING_LOWER" in
    ""|lot|unit) ;;
    *)
        echo "Error: Invalid tracking '$TRACKING'. Valid values: lot, unit." >&2
        exit 1
        ;;
esac
export WIP_TRACKING="$TRACKING_LOWER"

if [[ ! -d "$CLIENT_DIR" ]]; then
    echo "Error: Client directory not found: $CLIENT_DIR" >&2
    exit 1
fi

# ---------------------------------------------------------------------------
# Install dependencies if needed
# ---------------------------------------------------------------------------
if [[ ! -d "$CLIENT_DIR/node_modules" ]]; then
    echo "Installing npm dependencies..."
    cd "$CLIENT_DIR"
    npm install
fi

# ---------------------------------------------------------------------------
# Build if dist/ is missing or --build requested
# ---------------------------------------------------------------------------
if [[ "$DO_BUILD" -eq 1 ]] || [[ ! -d "$CLIENT_DIR/dist" ]]; then
    if [[ ! -d "$CLIENT_DIR/dist" ]]; then
        echo "No dist/ folder found — running production build..."
    else
        echo "Running production build (--build flag set)..."
    fi
    export MES_SERVER_URL="$EFFECTIVE_SERVER_URL"
    cd "$CLIENT_DIR"
    npm run build
fi

# ---------------------------------------------------------------------------
# Build version
# ---------------------------------------------------------------------------
BUILD_VERSION="unknown"
BUILD_TIMESTAMP="unknown"

if [[ -f "$CLIENT_DIR/package.json" ]]; then
    # Extract version field with sed (no jq dependency required)
    BUILD_VERSION="$(sed -n 's/.*"version"\s*:\s*"\([^"]*\)".*/\1/p' "$CLIENT_DIR/package.json" | head -1)"
    BUILD_VERSION="${BUILD_VERSION:-unknown}"
fi

DIST_INDEX="$CLIENT_DIR/dist/index.html"
if [[ -f "$DIST_INDEX" ]]; then
    if stat --version &>/dev/null 2>&1; then
        # GNU stat (Linux)
        BUILD_TIMESTAMP="$(stat -c '%y' "$DIST_INDEX" | cut -c1-19)"
    else
        # BSD stat (macOS)
        BUILD_TIMESTAMP="$(stat -f '%Sm' -t '%Y-%m-%d %H:%M:%S' "$DIST_INDEX")"
    fi
fi

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
echo ""
echo "MES AI Client — Production"
echo "=========================="
echo "  Client        : $LABEL"
echo "  Version       : $BUILD_VERSION"
echo "  Built         : $BUILD_TIMESTAMP"
echo "  Serving from  : $CLIENT_DIR/dist"
echo "  URL           : http://localhost:${EFFECTIVE_PORT}"
echo "  MES Server    : $EFFECTIVE_SERVER_URL"
if [[ "$CLIENT_LOWER" == "wip-client" ]]; then
    TRACKING_LABEL="${TRACKING_LOWER:-(client default: unit)}"
    echo "  Tracking      : $TRACKING_LABEL"
fi
echo ""

# ---------------------------------------------------------------------------
# Start Vite preview server (serves dist/ with vite.config.ts proxy rules)
# ---------------------------------------------------------------------------
echo "Starting $LABEL (production)..."
echo "Press Ctrl+C to stop."
echo ""

export MES_SERVER_URL="$EFFECTIVE_SERVER_URL"
cd "$CLIENT_DIR"
npx vite preview --port "$EFFECTIVE_PORT"
