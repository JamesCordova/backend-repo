"""CP-M01..CP-M05 sobre la interfaz real (sin modo bench) en Chrome, Edge y Firefox.

    uv run python -m axial_tools.cp_m --out out/cp_manual/cp_m_<fecha>

Sigue los pasos de intern-talk/checklist-casos-manuales.md: inicia sesion, abre el estudio desde
la Biblioteca, arrastra y usa la rueda sobre el lienzo y mueve los controles de lil-gui. Deja una
captura por paso y resultados.json. Chrome y Edge son los instalados; Firefox es el de Playwright.
Necesita el backend en :8000 y el visor en :5199. Los FPS no se miden aqui.

Comprobaciones (zona central del lienzo, sin paneles; "visible" = difiere del fondo):
  M01 la imagen tiene volumen visible y no hay errores de consola.
  M02 (en full: en preview el tope de 2 mm deja el mismo paso al interactuar) la imagen cambia al girar y al ampliar, el paso cambia al interactuar y vuelve al soltar,
      y ningun cuadro tarda mas de 1 s.
  M03 cada recorte cambia la imagen y quita la mitad indicada (X: mitad izquierda de la imagen,
      Y: mitad superior, Z: cambia el interior visible); al restaurar vuelve la imagen inicial.
  M04 cada preset da una imagen distinta, y el rango de contraste cambia la imagen.
  M05 se pide el nivel elegido, la tarjeta lo indica y full difiere de preview.

El estudio se abre sin esperar a la demo inicial (humo): asi se hallo el 2026-12-06 que la demo
apagaba la funcion de transferencia del estudio (out/cp_manual/cp_m_ensayo3), ya corregido.
--esperar-demo prueba el otro orden: abrir el estudio con la demo ya en pantalla.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image
from playwright.sync_api import Page, sync_playwright

THESIS = "Aceleracion y FT (tesis)"
STUDY = "tcia_lidc_0001 (torax)"  # el primero de la lista es el usado en la medicion
VIEWPORT = {"width": 1600, "height": 900}
CENTER = (400, 1200)  # columnas sin paneles; el centro del volumen queda en x=800, y=450
ROWS = (60, 840)  # deja fuera el selector de tejido, abajo al centro
CHANGED = 1.0  # diferencia media minima (0-255) para decir que la imagen cambio
GAPS_JS = """() => { window.__gap = 0; let last = performance.now();
  const f = t => { window.__gap = Math.max(window.__gap, t - last); last = t; requestAnimationFrame(f); };
  requestAnimationFrame(t => { last = t; f(t); }); }"""
GPU_JS = """() => { const gl = document.createElement('canvas').getContext('webgl2');
  const e = gl.getExtension('WEBGL_debug_renderer_info');
  return gl.getParameter(e ? e.UNMASKED_RENDERER_WEBGL : gl.RENDERER); }"""


class Session:
    def __init__(self, page: Page, out: Path, url: str, creds: dict) -> None:
        self.page, self.out, self.url, self.creds = page, out, url, creds
        self.wait_demo = True
        self.errors: list[str] = []
        self.requests: list[str] = []
        self.checks: dict[str, dict] = {}
        page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: self.errors.append(f"pageerror: {e}"))
        page.on("request", lambda r: self.requests.append(r.url) if "detail_level=" in r.url else None)

    def open(self) -> None:
        self.page.goto(self.url)
        if self.page.get_by_placeholder("Email").count():
            self.page.get_by_placeholder("Email").fill(self.creds["email"])
            self.page.get_by_placeholder("Password").fill(self.creds["password"])
            self.page.get_by_role("button", name="Iniciar sesion").click()
        self.page.locator(f'button[title="{STUDY}"]').first.wait_for(timeout=30_000)
        if self.wait_demo:
            field = self.control("Shader Options", "FT RGBA (camino medico)").locator("input").element_handle(timeout=5000)
            # la demo desmarca esta casilla al terminar de cargarse
            self.page.wait_for_function("e => !e.checked", arg=field, timeout=30_000)

    def load(self, level: str) -> None:
        self.page.get_by_role("button", name=level, exact=True).click()
        self.page.locator(f'button[title="{STUDY}"]').first.click()
        self.page.get_by_text(f"Cargado: {STUDY} ({level})").wait_for(timeout=180_000)
        self.page.wait_for_timeout(1500)

    def shot(self, name: str) -> np.ndarray:
        self.page.wait_for_timeout(700)  # mas que los 150 ms que tarda en volver a reposo
        data = self.page.screenshot(path=self.out / f"{name}.png")
        image = np.asarray(Image.open(io.BytesIO(data)).convert("RGB")).astype(np.int16)
        return image[ROWS[0]:ROWS[1], CENTER[0]:CENTER[1]]

    def control(self, folder: str, name: str):
        box = self.page.locator(".lil-gui", has=self.page.locator(
            f':scope > .lil-title:text-is("{folder}")'))
        return box.locator(".lil-controller", has=self.page.locator(f'.lil-name:text-is("{name}")')).last

    def number(self, folder: str, name: str, value: float) -> None:
        field = self.control(folder, name).locator("input")
        field.fill(str(value))
        field.press("Enter")

    def preset(self, name: str) -> None:
        group = self.page.get_by_role("group", name="Resaltar tejido")
        group.get_by_role("button", name=name, exact=True).click()

    def step(self) -> str:
        return self.control(THESIS, "Δs actual").locator("input").input_value()

    def check(self, case: str, conditions: dict[str, bool], **data) -> None:
        conditions["sin_errores_de_consola"] = not self.errors
        self.checks[case] = {"pasa": all(conditions.values()), "condiciones": {k: bool(v) for k, v in conditions.items()},
                             "datos": data, "errores": list(self.errors)}
        self.errors.clear()
        failed = [k for k, v in conditions.items() if not v]
        print(f"  {case}: {'pasa' if not failed else 'FALLA ' + str(failed)} {data}", flush=True)


def diff(a: np.ndarray, b: np.ndarray) -> float:
    return round(float(np.abs(a - b).mean()), 2)


def visible(image: np.ndarray) -> np.ndarray:
    return np.abs(image - image[5, 5]).max(axis=2) > 12


def run(s: Session) -> None:
    page = s.page
    s.open()
    s.load("preview")
    m01 = s.shot("cp_m01")
    s.check("CP-M01", {"volumen_visible": visible(m01).mean() > 0.05},
            fraccion_visible=round(float(visible(m01).mean()), 3))

    s.load("full")
    start = s.shot("cp_m02_inicio")
    page.get_by_text("Controles de desarrollo").click()
    page.wait_for_timeout(700)
    rest = s.step()
    page.evaluate(GAPS_JS)
    # OrbitControls: arrastrar el alto del lienzo (900 px) equivale a 360 grados.
    page.mouse.move(380, 450)
    page.mouse.down()
    steps_seen = set()
    for i in range(1, 91):
        page.mouse.move(380 + 10 * i, 450)
        page.wait_for_timeout(15)
        if i == 45:
            s.page.screenshot(path=s.out / "cp_m02_durante_giro.png")
        if i % 10 == 0:
            steps_seen.add(s.step())
    page.mouse.up()
    page.mouse.move(800, 300)
    page.mouse.down()
    for i in range(1, 46):
        page.mouse.move(800, 300 + 5 * i)
        page.wait_for_timeout(15)
        if i % 10 == 0:
            steps_seen.add(s.step())
    page.mouse.up()
    page.wait_for_timeout(1500)
    rotated = s.shot("cp_m02_girado")
    for _ in range(8):
        page.mouse.wheel(0, -100)
        page.wait_for_timeout(60)
    page.wait_for_timeout(1000)
    near = s.shot("cp_m02_cerca")
    for _ in range(16):
        page.mouse.wheel(0, 100)
        page.wait_for_timeout(60)
    page.wait_for_timeout(1000)
    far = s.shot("cp_m02_lejos")
    gap = page.evaluate("window.__gap")
    s.check("CP-M02", {"gira": diff(start, rotated) > CHANGED,
                       "amplia_y_aleja": visible(near).mean() > visible(rotated).mean() > visible(far).mean(),
                       "paso_cambia_al_interactuar": bool(steps_seen - {rest}),
                       "paso_vuelve_en_reposo": s.step() == rest, "sin_congelamiento": gap < 1000},
            paso_reposo=rest, pasos_vistos=sorted(steps_seen), cuadro_mas_lento_ms=round(gap))

    s.open()  # recargar devuelve la camara a la vista anterior
    s.load("preview")
    page.get_by_text("Controles de desarrollo").click()
    base = s.shot("cp_m03_sin_recorte")
    solid = visible(base)
    half_x, half_y = solid.shape[1] // 2, solid.shape[0] // 2
    clips = "Clipping planes"
    s.number(clips, "Max Z", 0)
    z = s.shot("cp_m03_z")
    s.number(clips, "Max Z", 1)
    s.number(clips, "Min X", 0)
    x = s.shot("cp_m03_x")
    s.number(clips, "Min X", -1)
    s.number(clips, "Max Y", 0)
    y = s.shot("cp_m03_y")
    s.number(clips, "Max Y", 1)
    back = s.shot("cp_m03_restaurado")

    def left(img, part):  # fraccion de lo visible en esa mitad que sigue visible tras el recorte
        return round(float(visible(img)[part].sum() / max(solid[part].sum(), 1)), 3)

    x_cut, x_keep = np.s_[:, :half_x - 20], np.s_[:, half_x + 20:]
    y_cut, y_keep = np.s_[:half_y - 20], np.s_[half_y + 20:]
    data = {"z_diferencia": diff(base, z), "x_quitada": left(x, x_cut), "x_conservada": left(x, x_keep),
            "y_quitada": left(y, y_cut), "y_conservada": left(y, y_keep), "restaurado": diff(base, back)}
    # Con perspectiva, parte de la mitad conservada se proyecta sobre la otra: se pide la mayoria.
    s.check("CP-M03", {"z_recorta": data["z_diferencia"] > CHANGED,
                       "x_quita_derecha_del_paciente": data["x_quitada"] < 0.2 and data["x_conservada"] > 0.8,
                       "y_quita_superior": data["y_quitada"] < 0.2 and data["y_conservada"] > 0.8,
                       "restaura": data["restaurado"] < CHANGED}, **data)

    images, compiled = {}, s.control(THESIS, "Compilado").locator("input").input_value()
    for name, label in (("hueso", "Hueso"), ("piel", "Piel"), ("tejido_blando", "Tejido blando"), ("pulmon", "Pulmón")):
        s.preset(label)
        images[name] = s.shot(f"cp_m04_{name}")
    s.preset("Hueso")
    s.number("Palette", "Palette Min", 0.30)
    s.number("Palette", "Palette Max", 0.45)
    narrow = s.shot("cp_m04_hueso_rango_030_045")
    s.number("Palette", "Palette Min", 0)
    s.number("Palette", "Palette Max", 1)
    back = s.shot("cp_m04_hueso_rango_restaurado")
    data = {"hueso_piel": diff(images["hueso"], images["piel"]),
            "piel_tejido": diff(images["piel"], images["tejido_blando"]),
            "hueso_tejido": diff(images["hueso"], images["tejido_blando"]),
            "pulmon_otros": min(diff(images["pulmon"], images[k]) for k in ("hueso", "piel", "tejido_blando")),
            "rango": diff(images["hueso"], narrow), "restaurado": diff(images["hueso"], back)}
    s.check("CP-M04", {"usa_funcion_de_transferencia": compiled.startswith("FT"),
                       "presets_distintos": min(data["hueso_piel"], data["piel_tejido"], data["hueso_tejido"], data["pulmon_otros"]) > CHANGED,
                       "rango_cambia": data["rango"] > CHANGED, "restaura": data["restaurado"] < CHANGED}, **data)

    s.open()
    shots, asked, badge = {}, {}, {}
    for level in ("full", "preview"):
        s.requests.clear()
        s.load(level)
        shots[level] = s.shot(f"cp_m05_{level}")
        asked[level] = any(f"detail_level={level}" in u for u in s.requests)
        badge[level] = level in page.locator(f'button[title="{STUDY}"]').first.inner_text()
    s.check("CP-M05", {"pide_el_nivel": all(asked.values()), "tarjeta_indica_nivel": all(badge.values()),
                       "imagenes_distintas": diff(shots["full"], shots["preview"]) > CHANGED},
            diferencia=diff(shots["full"], shots["preview"]), peticion=asked, tarjeta=badge)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--browsers", nargs="+", default=["chrome", "msedge", "firefox"])
    parser.add_argument("--url", default="http://localhost:5199/")
    parser.add_argument("--esperar-demo", action="store_true")
    args = parser.parse_args()
    if args.out.exists():
        sys.exit(f"{args.out} ya existe: usar una carpeta nueva para no pisar resultados")
    creds = json.loads(Path("out/backend_user.json").read_text(encoding="utf-8"))
    results = []
    with sync_playwright() as p:
        for name in args.browsers:
            out = args.out / name
            out.mkdir(parents=True)
            browser = (p.firefox.launch(headless=False) if name == "firefox"
                       else p.chromium.launch(headless=False, channel=name))
            page = browser.new_page(viewport=VIEWPORT)
            s = Session(page, out, args.url, creds)
            s.wait_demo = args.esperar_demo
            print(name, browser.version, flush=True)
            failure = None
            try:
                run(s)
            except Exception as error:  # se guarda lo alcanzado y se sigue con el otro navegador
                failure = str(error)
                page.screenshot(path=out / "error.png")
                print("  ERROR:", failure[:600], flush=True)
            results.append({"navegador": name, "version": browser.version, "gpu": page.evaluate(GPU_JS),
                            "fecha": datetime.now().isoformat(timespec="seconds"), "estudio": STUDY,
                            "casos": s.checks, "error": failure})
            browser.close()
            (args.out / "resultados.json").write_text(
                json.dumps(results, indent=2, ensure_ascii=False, default=float), encoding="utf-8")


if __name__ == "__main__":
    main()
