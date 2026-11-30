"""Analisis de la prueba de concepto OE2 (salida de run_poc).

    uv run python -m axial_tools.poc_stats out/poc_oe2

Escribe en <carpeta>/analisis/:
  poc_repeticiones.csv  una fila por pagina (repeticion) y alternativa
  tabla_poc.csv         una fila por perfil x volumen x lod x alternativa: exitos, FPS (mismo
                        calculo que stats.py: mediana y percentil 1 sobre todos los fotogramas;
                        IC 95 % por bootstrap sobre las medianas por repeticion), carga en frio
                        (mediana e IC 95 %), MB descargados y memoria JS, preset y causas de fallo.
Estadistica descriptiva solamente: con 4 alternativas y un solo bloque por condicion no se
aplica Friedman (decision del traspaso 2026-12-05).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from axial_tools.ssim import write_csv
from axial_tools.stats import bootstrap_ci_median, frame_stats, median_iqr

ORDER = {"axial_C0@0.5": 0, "axial_C4@0.5": 1, "vtk": 2, "cornerstone": 3, "niivue": 4}
LABEL = {"axial_C0@0.5": "Shader propio C0", "axial_C4@0.5": "Shader propio C4",
         "vtk": "vtk.js", "cornerstone": "Cornerstone3D", "niivue": "NiiVue"}


def _alt(runner: dict) -> str:
    kind, name = runner.get("kind"), runner.get("alternative")
    if kind == "own":
        return f"axial_{name if '@' in name else name + '@0.5'}"
    if kind == "own_load":
        return "axial_load"
    return name


def load_rows(root: Path) -> list[dict]:
    rows = []
    for f in sorted(root.glob("*__*/*__*/*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        runner = data.get("runner") or {}
        if runner.get("tool") != "run_poc":
            continue
        gpu = ((data.get("meta") or {}).get("gpu") or {}).get("renderer")
        row = {"perfil": runner["profile"], "navegador": runner["browser"],
               "version_navegador": runner.get("browserVersion"), "volumen": runner["volume"],
               "lod": runner["lod"], "alternativa": _alt(runner), "rep": runner.get("rep"),
               "gpu": gpu, "error": data.get("error"), "archivo": f.name}
        lib = data.get("library") or {}
        row["version_lib"] = lib.get("version")
        runs = data.get("runs") or []
        if runs and runs[0].get("frameMs"):
            row.update(frame_stats(runs[0]["frameMs"]))
            row["_frames"] = runs[0]["frameMs"]
        load = data.get("load") or {}
        if data.get("loads"):  # carga en frio del visor (mode=load, warm=0)
            ld = data["loads"][0]
            row["carga_ms"] = ld.get("totalMs")
            row["mb_descarga"] = (ld.get("transferSize") or ld.get("bytes") or 0) / 1e6
            row["mb_textura"] = (ld.get("textureBytes") or 0) / 1e6
        elif load and runner.get("kind") == "lib":
            row["carga_ms"] = load.get("totalMs")
            # Cornerstone descarga por su cuenta: 'bytes' es su cache decodificada, no lo transferido
            row["mb_descarga"] = None if row["alternativa"] == "cornerstone" else (load.get("bytes") or 0) / 1e6
            row["mb_cache_cornerstone"] = (load.get("bytes") or 0) / 1e6 if row["alternativa"] == "cornerstone" else None
            mem = data.get("memoryAfterLoad") or {}
            row["mb_heap_js"] = mem.get("usedJSHeapMb")
            row["preset"] = (data.get("settings") or {}).get("preset")
            row["dims"] = "x".join(str(d) for d in load.get("dims") or [])
        rows.append(row)
    return rows


def summarize(rows: list[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault((r["perfil"], r["volumen"], r["lod"], r["alternativa"]), []).append(r)
    own_load = {k[:3]: v for k, v in groups.items() if k[3] == "axial_load"}
    table = []
    for (perfil, vol, lod, alt), items in sorted(groups.items(), key=lambda kv: (kv[0][:3], ORDER.get(kv[0][3], 9))):
        if alt == "axial_load":
            continue
        ok = [i for i in items if not i["error"] and i.get("_frames")]
        frames = [ms for i in ok for ms in i["_frames"]]
        row = {"perfil": perfil, "volumen": vol, "lod": lod, "alternativa": LABEL.get(alt, alt),
               "version": next((i["version_lib"] for i in items if i.get("version_lib")), "este trabajo"),
               "exitos": f"{len(ok)}/{len(items)}"}
        if frames:
            s = frame_stats(frames)
            rep_meds = [i["fps_mediana"] for i in ok]
            lo, hi = bootstrap_ci_median(rep_meds)
            med_rep = median_iqr(rep_meds)[0]
            row.update(fps_mediana=round(s["fps_mediana"], 1), fps_p1=round(s["fps_p1"], 1),
                       fps_mediana_rep=round(med_rep, 1), fps_ic95=f"[{lo:.1f}, {hi:.1f}]")
        loads_src = own_load.get((perfil, vol, lod), []) if alt.startswith("axial_") else items
        loads = [i["carga_ms"] for i in loads_src if not i["error"] and i.get("carga_ms") is not None]
        if loads:
            lo, hi = bootstrap_ci_median(loads)
            row.update(carga_fria_ms=round(float(np.median(loads)), 0), carga_ic95=f"[{lo:.0f}, {hi:.0f}]",
                       n_cargas=len(loads))
        mb = [i.get("mb_descarga") for i in loads_src if i.get("mb_descarga")]
        row["mb_descarga"] = round(mb[0], 2) if mb else None
        heap = [i.get("mb_heap_js") for i in items if i.get("mb_heap_js")]
        row["mb_heap_js_mediana"] = round(float(np.median(heap)), 1) if heap else None
        row["preset"] = next((i.get("preset") for i in items if i.get("preset")), "hueso (views.json)")
        errors = sorted({i["error"] for i in items if i["error"]})
        row["fallos"] = " | ".join(errors) if errors else ""
        row["gpu"] = next((i["gpu"] for i in items if i["gpu"]), None)
        table.append(row)
    return table


def _uniform(rows: list[dict]) -> list[dict]:
    """Mismas columnas en todas las filas (write_csv toma las de la primera)."""
    keys: list[str] = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    return [{k: r.get(k) for k in keys} for r in rows]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path)
    args = parser.parse_args(argv)
    rows = load_rows(args.root)
    table = summarize(rows)
    out = args.root / "analisis"
    write_csv(out / "poc_repeticiones.csv", _uniform([{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]))
    write_csv(out / "tabla_poc.csv", _uniform(table))
    for t in table:
        print(f"{t['perfil']} {t['volumen']:8} {t['lod']:7} {t['alternativa']:17} {t['exitos']:>4}  "
              f"FPS {t.get('fps_mediana', float('nan')):6.1f} p1 {t.get('fps_p1', float('nan')):5.1f} "
              f"IC {t.get('fps_ic95', '-'):14} carga {t.get('carga_fria_ms', float('nan')):7.0f} ms  "
              f"{t['fallos'][:60]}")
    print(f"-> {out}")


if __name__ == "__main__":
    main()
