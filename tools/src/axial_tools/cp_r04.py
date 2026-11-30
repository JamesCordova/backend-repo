"""Capturas reproducibles de CP-R04 (comparacion cualitativa con NiiVue).

    uv run python -m axial_tools.cp_r04 --out out/cp_manual/cp_r04

Mismo volumen (.nii.gz del backend), vista anterior, recorte de la mitad anterior y ventana
[-16,4; 641,4] HU en los dos visores:
  - visor propio: modo capture con bench/views_cp_r04.json (configuracion REF);
  - NiiVue (pagina de la PoC): probe + shot, con &clip= y los mismos cal_min/cal_max.
Necesita el backend en :8000, el visor en :5199 y la PoC en :5299 (ver poc/README.md).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright

from axial_tools.run_bench import launch, login, run_page, save

TORAX = "01a222a6-ee6a-709a-9b4b-2cf30b93b741"
# NiiVue con azimut 0 mira al paciente desde atras; la vista anterior es azimut 180.
# setClipPlane([profundidad, azimut, elevacion]): 0,180,0 quita la mitad anterior, el mismo
# corte que max z = 0,5 en el visor (0,0,0 quita la posterior). Verificado el 2026-12-06 en
# out/cp_manual/cp_r04_az180_2026-12-06; las capturas del 2026-12-05 usaban 0 y 0,0,0 y no valen.
NIIVUE_AZIMUTH = 180
NIIVUE_CLIP = "0,180,0"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--study", default=TORAX)
    parser.add_argument("--lod", default="full")
    parser.add_argument("--profile", default="B")
    parser.add_argument("--niivue-clip", action="append", default=None,
                        help=f"uno o mas planos de NiiVue 'prof,az,el' (por defecto {NIIVUE_CLIP})")
    parser.add_argument("--base-url", default="http://localhost:5199/")
    parser.add_argument("--poc-url", default="http://localhost:5299/")
    parser.add_argument("--email", default=os.environ.get("AXIAL_EMAIL"))
    parser.add_argument("--password", default=os.environ.get("AXIAL_PASSWORD"))
    args = parser.parse_args(argv)
    if not args.email:
        creds = json.loads(Path("out/backend_user.json").read_text(encoding="utf-8"))
        args.email, args.password = creds["email"], creds["password"]
    token = login("http://localhost:8000", args.email, args.password)

    with sync_playwright() as p:
        browser = launch(p, "chrome", args.profile, True)
        runner = {"tool": "cp_r04", "browser": "chrome", "browserVersion": browser.version,
                  "profile": args.profile, "study": args.study, "lod": args.lod}
        q = {"bench": 1, "mode": "capture", "study": args.study, "lod": args.lod, "configs": "REF",
             "views": "bench/views_cp_r04.json", "token": token}
        result, images = run_page(browser, args.base_url + "?" + urlencode(q), 600, args.out / "axial.log")
        save(args.out, "axial", result, images, runner)
        print("axial:", sorted(images or {}))
        for clip in args.niivue_clip or [NIIVUE_CLIP]:
            tag = "niivue_clip_" + clip.replace(",", "_").replace("-", "m")
            q = {"lib": "niivue", "study": args.study, "lod": args.lod, "token": token, "probe": 1,
                 "shot": 1, "az": NIIVUE_AZIMUTH, "clip": clip, "label": tag}
            result, images = run_page(browser, args.poc_url + "?" + urlencode(q), 600, args.out / f"{tag}.log")
            images = {f"{tag}.png": v for v in (images or {}).values()}
            save(args.out, tag, result, images, runner | {"clip": clip, "azimuth": NIIVUE_AZIMUTH})
            print(tag, "error" if result.get("error") else "ok")
        browser.close()


if __name__ == "__main__":
    main()
