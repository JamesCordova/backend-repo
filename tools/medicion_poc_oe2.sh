#!/usr/bin/env bash
# Prueba de concepto OE2 (plan de tesis 3.1.2). Retomable: --skip-existing.
#
#   bash medicion_poc_oe2.sh           # perfil A y luego B (~75 min)
#   bash medicion_poc_oe2.sh A         # solo un perfil
#
# Antes: backend en Docker; visor servido en :5199 (VITE_AXIAL_API_URL=http://localhost:8000
# pnpm build && npx vite preview --port 5199) y la PoC en :5299 (cd volume-renderer-ts/poc &&
# pnpm build && npx vite preview --port 5299). Laptop enchufada y sin usarla mientras corre.
set -euo pipefail
cd "$(dirname "$0")"

OUT="${OUT:-out/poc_oe2}"
creds=out/backend_user.json
export AXIAL_EMAIL="$(python -c "import json;print(json.load(open('$creds'))['email'])")"
export AXIAL_PASSWORD="$(python -c "import json;print(json.load(open('$creds'))['password'])")"

check() {
    curl -sf http://localhost:8000/health >/dev/null || { echo "Backend caido"; exit 1; }
    curl -sf -o /dev/null http://localhost:5199/ || { echo "Visor no servido en :5199"; exit 1; }
    curl -sf -o /dev/null http://localhost:5299/ || { echo "PoC no servida en :5299"; exit 1; }
    local ac
    ac="$(powershell -NoProfile -Command "(Get-CimInstance Win32_Battery).BatteryStatus")"
    if [ "${ac//[$'\r\n ']}" != "2" ] && [ -n "${ac//[$'\r\n ']}" ]; then
        echo "La laptop no esta enchufada. Abortando."; exit 1
    fi
}

run() {  # perfil gpu
    if [ -n "${1:-}" ] && [ -n "${ONLY:-}" ] && [ "$1" != "$ONLY" ]; then return 0; fi
    check
    echo "=== $(date '+%H:%M') chrome perfil $1 ($2) ==="
    uv run python -m axial_tools.run_poc out/plan_poc_oe2.json --browser chrome --profile "$1" \
        --expect-gpu "$2" --out "$OUT" --skip-existing
}

ONLY="${1:-}"
run A Intel
run B NVIDIA
echo "=== $(date '+%H:%M') listo: $OUT ==="
