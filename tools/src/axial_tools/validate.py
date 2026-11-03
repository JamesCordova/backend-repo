"""Casos de prueba de renderizado (Tabla 11) en un navegador real, repetibles por navegador.

    uv run axial-validate --browser msedge --out results/validacion
    uv run axial-validate --browser chrome --datasets ../../volume-renderer-ts/public/datasets

Requiere el frontend servido (`pnpm dev` o un build) y los fantasmas NIfTI en
`volume-renderer-ts/public/phantoms` (`uv run axial-phantoms --out ... --nifti-only`).
La pagina se abre en modo `?bench=1&mode=api`: solo expone `window.__axial`, sin bucle de
render propio.

Casos:
- CP-R01: tamano aparente con camara ortografica (fantasma geometrico, esfera de 80 mm y
  cubo de 50 mm, voxel 0,7 x 0,7 x 2,5 mm). Umbral a media altura entre objeto y aire,
  FT plana (`umbral`). Criterio: error <= 2 %.
- CP-R02: el mismo volumen guardado en RAS, LPS y "sagital" (PIR) se ve igual (SSIM >= 0,99)
  y los marcadores quedan donde corresponde (derecha del paciente a la izquierda en la vista
  anterior, superior arriba, anterior a la izquierda en la vista lateral izquierda).
- CP-R03: `sampleAt` == nibabel en 20 voxeles (NIfTI con scl_slope/scl_inter) y la FT
  evaluada en sus puntos de control con diferencia <= 1/255.
- CP-F01 (opcional, --datasets): dims, afin y 20 intensidades iguales a nibabel en cada
  NIfTI real convertido por axial-datasets.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
from datetime import datetime
from pathlib import Path

import nibabel as nib
import numpy as np
from PIL import Image
from playwright.sync_api import Page, sync_playwright

from axial_tools.ssim import ssim_rgb

TOOLS_DIR = Path(__file__).resolve().parents[2]
DEFAULT_PUBLIC = TOOLS_DIR.parent.parent / "volume-renderer-ts" / "public"
HU_RANGE = (-1024.0, 3071.0)  # rango global del frontend para volumenes en HU


def hu_tex(hu: float) -> float:
    return (hu - HU_RANGE[0]) / (HU_RANGE[1] - HU_RANGE[0])


def capture(page: Page, size: int) -> np.ndarray:
    result = page.evaluate(f"window.__axial.captureImage({size}, 256)")
    data = base64.b64decode(result["dataUrl"].split(",", 1)[1])
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))


def view(position, up=(0, 1, 0), preset="hueso", **camera) -> dict:
    return {"id": "v", "camera": {"position": list(position), "target": [0, 0, 0], "up": list(up),
                                  "fov": 45, **camera}, "preset": preset}


def cp_r01(page: Page) -> dict:
    page.evaluate("window.__axial.loadUrl('phantoms/geometrico_aniso.nii.gz')")
    page.evaluate("window.__axial.setConfig('C0')")
    size, rows = 1024, []
    for name, pos, up in (("anterior", (0, 0, 3), (0, 1, 0)), ("superior", (0, 3, 0), (0, 0, -1))):
        page.evaluate(f"window.__axial.applyView({json.dumps(view(pos, up, 'umbral', orthographic=True, orthoHeight=2.2))})")
        px_mm = page.evaluate(f"window.__axial.getPixelSizeMm({size})")
        # esfera en x RAS = +50 (derecha del paciente -> mitad izquierda), cubo en x = -50
        for label, hu, theory, half in (("esfera", 1000, 80.0, 0), ("cubo", 400, 50.0, 1)):
            page.evaluate(f"window.__axial.setCutoff({hu_tex((hu - 1000) / 2)}, 1)")
            mask = capture(page, size).max(axis=2) > 10
            mask[:, (1 - half) * size // 2:(2 - half) * size // 2] = False
            cols = np.nonzero(mask.any(axis=0))[0]
            lines = np.nonzero(mask.any(axis=1))[0]
            for axis, extent in (("ancho", cols), ("alto", lines)):
                measured = (extent.max() - extent.min() + 1) * px_mm if extent.size else 0.0
                error = abs(measured - theory) / theory * 100
                rows.append({"vista": name, "objeto": label, "eje": axis, "medido_mm": round(measured, 2),
                             "teorico_mm": theory, "error_pct": round(error, 2), "ok": error <= 2.0})
    return {"caso": "CP-R01", "ok": all(r["ok"] for r in rows), "detalle": rows}


def cp_r02(page: Page) -> dict:
    markers = {"derecha": 800, "anterior": 400, "superior": 1500}
    shots, centroids, rows = {}, {}, []
    for stored in ("marcadores_ras", "marcadores_lps", "marcadores_sagital"):
        page.evaluate(f"window.__axial.loadUrl('phantoms/{stored}.nii.gz')")
        page.evaluate("window.__axial.setConfig('C0')")
        for vname, pos in (("anterior", (0, 0, 2.6)), ("lateral_izq", (2.6, 0, 0))):
            page.evaluate(f"window.__axial.applyView({json.dumps(view(pos))})")
            shots[(stored, vname)] = capture(page, 512)
            for label, hu in markers.items():
                page.evaluate(f"window.__axial.setCutoff({hu_tex(hu - 60)}, {hu_tex(hu + 60)})")
                mask = capture(page, 512).max(axis=2) > 10
                ys, xs = np.nonzero(mask)
                centroids[(stored, vname, label)] = (float(xs.mean()), float(ys.mean())) if xs.size else None
            page.evaluate("window.__axial.setCutoff(0, 1)")
        c = 256
        checks = {
            "derecha a la izquierda (vista anterior)": centroids[(stored, "anterior", "derecha")][0] < c - 40,
            "superior arriba": centroids[(stored, "anterior", "superior")][1] < c - 40,
            "anterior a la izquierda (vista lateral izq.)": centroids[(stored, "lateral_izq", "anterior")][0] < c - 40,
        }
        rows.append({"almacenamiento": stored, **checks})
    for vname in ("anterior", "lateral_izq"):
        for other in ("marcadores_lps", "marcadores_sagital"):
            value = ssim_rgb(shots[("marcadores_ras", vname)], shots[(other, vname)])
            rows.append({"comparacion": f"ras vs {other} ({vname})", "ssim": round(value, 4),
                         "igual": value >= 0.99})
    ok = all(v for r in rows for k, v in r.items() if isinstance(v, bool))
    return {"caso": "CP-R02", "ok": ok, "detalle": rows}


def cp_r03(page: Page, public: Path) -> dict:
    page.evaluate("window.__axial.loadUrl('phantoms/nifti_scl.nii.gz')")
    reference = np.asarray(nib.load(str(public / "phantoms" / "nifti_scl.nii.gz")).get_fdata())
    rng = np.random.default_rng(20261128)
    points = [tuple(int(rng.integers(0, s)) for s in reference.shape) for _ in range(20)]
    values = page.evaluate(f"{json.dumps(points)}.map(([i,j,k]) => window.__axial.sampleAt(i,j,k))")
    max_diff = max(abs(v - reference[p]) for v, p in zip(values, points, strict=True))

    page.evaluate("window.__axial.setPreset('hueso'); window.__axial.setWindow(0, 1); "
                  "window.__axial.setCutoff(0, 1)")
    control = [(-1024, [0.96, 0.92, 0.82, 0.0]), (150, [0.96, 0.92, 0.82, 0.0]),
               (300, [0.9, 0.82, 0.68, 0.25]), (700, [0.96, 0.92, 0.82, 0.6]),
               (3071, [1.0, 1.0, 1.0, 0.85])]
    worst = 0.0
    for hu, rgba in control:
        got = page.evaluate(f"window.__axial.evalTransferFunctionHu({hu})")
        worst = max(worst, max(abs(a - b) for a, b in zip(got, rgba, strict=True)))
    rows = [{"intensidades_20_puntos_dif_max": float(max_diff), "ok": max_diff == 0},
            {"ft_puntos_de_control_dif_max_x255": round(worst * 255, 3), "ok": worst <= 1 / 255}]
    return {"caso": "CP-R03", "ok": all(r["ok"] for r in rows), "detalle": rows}


def cp_f01(page: Page, datasets: Path) -> dict:
    manifest = json.loads((datasets / "manifest.json").read_text(encoding="utf-8"))
    rows = []
    for ds_id, entry in manifest.items():
        ref_img = nib.load(str(datasets / entry["file"]))
        reference = np.asarray(ref_img.dataobj)
        page.evaluate(f"window.__axial.loadUrl('datasets/{entry['file']}')")
        info = page.evaluate("window.__axial.getVolumeInfo()")
        rng = np.random.default_rng(1)
        points = [tuple(int(rng.integers(0, s)) for s in reference.shape) for _ in range(20)]
        values = page.evaluate(f"{json.dumps(points)}.map(([i,j,k]) => window.__axial.sampleAt(i,j,k))")
        diff = max(abs(v - float(reference[p])) for v, p in zip(values, points, strict=True))
        affine_err = float(np.abs(np.array(info["affine"]) - ref_img.affine).max())
        ok = list(info["sourceDims"]) == list(reference.shape) and affine_err < 1e-3 and diff == 0
        rows.append({"dataset": ds_id, "dims_ok": list(info["sourceDims"]) == list(reference.shape),
                     "afin_err": affine_err, "intensidad_dif_max": float(diff),
                     "ejes": "".join(nib.aff2axcodes(ref_img.affine)), "ok": ok})
    return {"caso": "CP-F01 (frontend)", "ok": all(r["ok"] for r in rows), "detalle": rows}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://localhost:5173/")
    parser.add_argument("--browser", choices=["msedge", "chrome", "chromium", "firefox"], default="msedge")
    parser.add_argument("--public", type=Path, default=DEFAULT_PUBLIC,
                        help="carpeta public/ del frontend (para leer las referencias con nibabel)")
    parser.add_argument("--datasets", type=Path, default=None,
                        help="carpeta con los NIfTI reales + manifest.json (servida en /datasets)")
    parser.add_argument("--out", type=Path, default=Path("results") / "validacion")
    args = parser.parse_args(argv)

    with sync_playwright() as p:
        if args.browser == "firefox":
            browser = p.firefox.launch(headless=False)
        else:
            channel = {"msedge": "msedge", "chrome": "chrome", "chromium": None}[args.browser]
            browser = p.chromium.launch(headless=False, channel=channel)
        page = browser.new_context(viewport={"width": 1280, "height": 720}, device_scale_factor=1).new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(args.base_url.rstrip("/") + "/?bench=1&mode=api")
        page.wait_for_function("window.__benchDone === true && !!window.__axial", timeout=60_000)
        page.evaluate("window.__axial.setBackground('#000000'); window.__axial.setJitter(true)")
        gpu = page.evaluate("window.__axial.gpuInfo()")
        results = [cp_r01(page), cp_r02(page), cp_r03(page, args.public)]
        if args.datasets:
            results.append(cp_f01(page, args.datasets))
        version = browser.version
        browser.close()

    report = {"navegador": args.browser, "version": version, "gpu": gpu,
              "fecha": datetime.now().astimezone().isoformat(timespec="seconds"),
              "errores_de_pagina": errors, "casos": results}
    args.out.mkdir(parents=True, exist_ok=True)
    out_file = args.out / f"validacion_{args.browser}.json"
    out_file.write_text(json.dumps(report, indent=2, ensure_ascii=False,
                                   default=lambda o: o.item() if hasattr(o, "item") else str(o)),
                        encoding="utf-8")
    for r in results:
        print(f"{r['caso']:20} {'OK' if r['ok'] else 'FALLA'}")
        for row in r["detalle"]:
            if not row.get("ok", True) or r["caso"] == "CP-R01":
                print("    ", row)
    passed = sum(r["ok"] for r in results)
    print(f"{passed}/{len(results)} casos superados en {args.browser} {version} ({gpu['renderer']}) -> {out_file}")


if __name__ == "__main__":
    main()
