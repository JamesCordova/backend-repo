#!/usr/bin/env bash
# Corrida confirmatoria del C4 revisado (paso de interaccion 1 voxel con tope de 2 mm y sin
# jitter al interactuar; ver intern-talk/resultados-medicion-oficial.md). C0 se repite en la
# misma sesion como contraste. Chrome, perfiles A y B, 5 repeticiones intercaladas, capturas
# en reposo y durante la interaccion. ~1,5 h. Mismas condiciones que medicion_oficial.sh.
set -euo pipefail
cd "$(dirname "$0")"
OUT="${OUT:-out/medicion_confirmatoria}"
creds=out/backend_user.json
export AXIAL_EMAIL="$(python -c "import json;print(json.load(open('$creds'))['email'])")"
export AXIAL_PASSWORD="$(python -c "import json;print(json.load(open('$creds'))['password'])")"
curl -sf http://localhost:8000/health >/dev/null || { echo "Backend caido"; exit 1; }
curl -sf -o /dev/null http://localhost:5199/ || { echo "Frontend no servido en :5199"; exit 1; }
for profile_gpu in "A Intel" "B NVIDIA"; do
    set -- $profile_gpu
    echo "=== $(date '+%H:%M') chrome perfil $1 ($2) ==="
    uv run axial-bench out/plan_confirmatorio.json --browser chrome --profile "$1" --expect-gpu "$2" \
        --out "$OUT" --skip-existing
done
uv run axial-stats "$OUT"
echo "=== $(date '+%H:%M') listo: $OUT/analisis ==="
