#!/usr/bin/env bash
# Medicion oficial de la tesis (Tablas 12-14). Se puede cortar y volver a lanzar:
# --skip-existing retoma donde quedo. Uso (Git Bash, desde backend-repo/tools):
#
#   bash medicion_oficial.sh              # todo (~9-10 h)
#   bash medicion_oficial.sh chrome A     # solo un bloque (navegador y perfil)
#
# Antes: backend en Docker con los estudios cargados (out/studies.json), build de produccion
# servido en http://localhost:5199 (ver README, seccion 2), laptop enchufada, modo de alto
# rendimiento, sin otras aplicaciones abiertas y SIN USAR la laptop mientras corre (~8-9 h).
set -euo pipefail
cd "$(dirname "$0")"

OUT="${OUT:-out/medicion_oficial}"
FIREFOX_EXE="$(cygpath -w "$HOME/AppData/Local/ms-playwright/firefox-1572/firefox/firefox.exe")"
GPU_KEY='HKCU\Software\Microsoft\DirectX\UserGpuPreferences'

creds=out/backend_user.json
export AXIAL_EMAIL="$(python -c "import json;print(json.load(open('$creds'))['email'])")"
export AXIAL_PASSWORD="$(python -c "import json;print(json.load(open('$creds'))['password'])")"

check() {
    curl -sf http://localhost:8000/health >/dev/null || { echo "Backend caido (docker compose up -d)"; exit 1; }
    curl -sf -o /dev/null http://localhost:5199/ || { echo "Frontend no servido en :5199 (vite preview)"; exit 1; }
    local ac
    ac="$(powershell -NoProfile -Command "(Get-CimInstance Win32_Battery).BatteryStatus")"
    if [ "${ac//[$'\r\n ']}" != "2" ] && [ -n "${ac//[$'\r\n ']}" ]; then
        echo "La laptop no esta enchufada: el protocolo exige corriente. Abortando."; exit 1
    fi
}

firefox_gpu() {  # 1 = ahorro de energia (Intel), 2 = alto rendimiento (NVIDIA)
    reg add "$GPU_KEY" //v "$FIREFOX_EXE" //t REG_SZ //d "GpuPreference=$1;" //f >/dev/null
}
trap 'reg delete "$GPU_KEY" //v "$FIREFOX_EXE" //f >/dev/null 2>&1 || true' EXIT

ONLY_BROWSER="${1:-}"
ONLY_PROFILE="${2:-}"

run() {  # navegador perfil gpu plan
    if [ -n "$ONLY_BROWSER" ] && [ "$1" != "$ONLY_BROWSER" ]; then return 0; fi
    if [ -n "$ONLY_PROFILE" ] && [ "$2" != "$ONLY_PROFILE" ]; then return 0; fi
    check
    echo "=== $(date '+%H:%M') $1 perfil $2 ($3) ==="
    uv run axial-bench "$4" --browser "$1" --profile "$2" --expect-gpu "$3" --out "$OUT" --skip-existing
}

# Chrome: todas las configuraciones, red local y Fast 4G (Tabla 14)
run chrome A Intel out/plan_oficial_chrome.json
run chrome B NVIDIA out/plan_oficial_chrome.json
# Edge y Firefox: C0 y C4 para la comparacion entre navegadores
run msedge A Intel out/plan_oficial_navegadores.json
run msedge B NVIDIA out/plan_oficial_navegadores.json
firefox_gpu 1
run firefox A Intel out/plan_oficial_navegadores.json
firefox_gpu 2
run firefox B NVIDIA out/plan_oficial_navegadores.json

uv run axial-stats "$OUT"
echo "=== $(date '+%H:%M') listo: $OUT/analisis ==="
