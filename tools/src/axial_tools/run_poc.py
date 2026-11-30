"""Prueba de concepto OE2 (plan de tesis 3.1.2): vtk.js, Cornerstone3D y NiiVue frente al
shader propio (C0 y C4), con el mismo procedimiento que la medicion del 4.1.2.

    uv run python -m axial_tools.run_poc out/plan_poc_oe2.json --browser chrome --profile A \
        --expect-gpu Intel --out out/poc_oe2

Reutiliza run_bench (lanzamiento sin vsync, GPU forzada por perfil, lienzo 1920x1080 con
pixelRatio 1, una pagina/contexto nuevo por corrida, verificacion de la GPU) en vez de
duplicar la logica de Playwright.

Cada repeticion = una pagina nueva por alternativa; el orden de las alternativas rota en
cada repeticion (igual que las configuraciones en run_bench), para que el calentamiento
de la laptop no favorezca a la primera.
  - Bibliotecas (volume-renderer-ts/poc, servida en `poc_base_url`): una pagina hace carga en
    frio + calentamiento 2 s + trayectoria 30 s.
  - Shader propio (visor, `base_url`): mode=fps con la configuracion (igual que la medicion
    oficial) y, aparte, mode=load con warm=0 (carga en frio).

Plan (JSON):
{
  "base_url": "http://localhost:5199/",          visor (build de produccion)
  "poc_base_url": "http://localhost:5299/",      PoC (build de produccion, con proxy /vol)
  "api_url": "http://localhost:8000",
  "volumes": [{"key": "torax", "study": "<uuid>", "lods": ["preview", "full"]}],
  "libs": ["vtk", "cornerstone", "niivue"],
  "own_configs": ["C0", "C4"],
  "reps": 5,
  "timeout_s": 900
}
Un volumen puede llevar su propio "reps" (p. ej. 1 para un sondeo).
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from urllib.parse import urlencode, urljoin

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from axial_tools.run_bench import check_gpu, launch, login, run_page, save


def jobs(plan: dict):
    alternatives = [("lib", lib) for lib in plan.get("libs", ["vtk", "cornerstone", "niivue"])]
    alternatives += [("own", cfg) for cfg in plan.get("own_configs", ["C0", "C4"])]
    alternatives += [("own_load", "load")] if plan.get("own_configs") else []
    for vol in plan["volumes"]:
        for lod in vol.get("lods", ["preview", "full"]):
            for rep in range(vol.get("reps", plan.get("reps", 5))):
                shift = rep % len(alternatives)
                for kind, name in alternatives[shift:] + alternatives[:shift]:
                    yield vol, lod, rep, kind, name


def build_url(plan: dict, vol: dict, lod: str, rep: int, kind: str, name: str, token: str) -> tuple[str, str]:
    label = f"{vol['key']}/{lod}/{name}/r{rep}"
    if kind == "lib":
        q = {"lib": name, "study": vol["study"], "lod": lod, "token": token, "label": label}
        if rep == 0:
            q["shot"] = 1  # captura del primer fotograma: evidencia de que dibuja el volumen
        return urljoin(plan["poc_base_url"], "?" + urlencode(q)), f"{name}__r{rep}"
    if kind == "own":
        tag = name if "@" in name else f"{name}@0.5"
        q = {"bench": "1", "mode": "fps", "study": vol["study"], "lod": lod, "config": name,
             "reps": 1, "token": token, "label": label}
        return urljoin(plan["base_url"], "?" + urlencode(q)), f"axial_{tag}__r{rep}"
    q = {"bench": "1", "mode": "load", "study": vol["study"], "lod": lod, "warm": 0,
         "token": token, "label": label}
    return urljoin(plan["base_url"], "?" + urlencode(q)), f"axial_load__r{rep}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--browser", choices=["msedge", "chrome", "chromium"], required=True)
    parser.add_argument("--profile", required=True, help="A (integrada) o B (dedicada)")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--email", default=os.environ.get("AXIAL_EMAIL"))
    parser.add_argument("--password", default=os.environ.get("AXIAL_PASSWORD"))
    parser.add_argument("--expect-gpu", default=None)
    parser.add_argument("--only", default=None, help="solo estas alternativas (coma): vtk,niivue,C0,...")
    parser.add_argument("--only-volume", default=None, help="solo este volumen (key)")
    parser.add_argument("--skip-existing", action="store_true", help="no repetir JSON ya guardados")
    args = parser.parse_args(argv)

    plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))  # tolera BOM (PowerShell 5.1)
    token = login(plan.get("api_url", "http://localhost:8000"), args.email, args.password)
    only = set(args.only.split(",")) if args.only else None

    with sync_playwright() as p:
        browser = launch(p, args.browser, args.profile, True)
        version = browser.version
        print(f"{args.browser} {version}, perfil {args.profile} -> {args.out}")
        for vol, lod, rep, kind, name in jobs(plan):
            if only and name not in only:
                continue
            if args.only_volume and vol["key"] != args.only_volume:
                continue
            url, fname = build_url(plan, vol, lod, rep, kind, name, token)
            folder = args.out / f"{args.browser}__{args.profile}" / f"{vol['key']}__{lod}"
            if args.skip_existing and (folder / f"{fname}.json").exists():
                continue
            print(f"  {vol['key']} {lod} {fname} ...", end="", flush=True)
            started = time.time()
            try:
                result, images = run_page(browser, url, plan.get("timeout_s", 900), folder / f"{fname}.log")
            except PlaywrightError as exc:  # timeout o pagina caida: es un dato, se guarda
                result, images = {"schema": "axial-poc/1", "error": f"runner: {exc}".splitlines()[0]}, {}
            runner = {"browser": args.browser, "browserVersion": version, "profile": args.profile,
                      "volume": vol["key"], "lod": lod, "alternative": name, "kind": kind, "rep": rep,
                      "seconds": round(time.time() - started, 1), "tool": "run_poc"}
            save(folder, fname, result, images or {}, runner)
            print(" ERROR: " + str(result["error"]) if result.get("error") else f" ok ({runner['seconds']} s)")
            if (result.get("meta") or {}).get("gpu"):
                check_gpu(result, args.expect_gpu)
        browser.close()


if __name__ == "__main__":
    main()
