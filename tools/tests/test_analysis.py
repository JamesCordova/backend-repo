"""Estadistica y SSIM con datos conocidos, y el analisis completo sobre JSON sinteticos."""

import csv
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from scipy import stats as sps

from axial_tools import stats
from axial_tools.ssim import ssim_rgb


def test_median_iqr_known():
    assert stats.median_iqr([1, 2, 3, 4, 5]) == (3.0, 2.0, 4.0)


def test_bootstrap_ci_is_deterministic_and_contains_median():
    x = [28, 30, 31, 33, 35, 29, 32]
    lo, hi = stats.bootstrap_ci_median(x)
    assert lo <= np.median(x) <= hi
    assert (lo, hi) == stats.bootstrap_ci_median(x)
    assert stats.bootstrap_ci_median([7.0]) == (7.0, 7.0)


def test_frame_stats_constant_and_mixed():
    s = stats.frame_stats([10.0] * 100)
    assert s["fps_medio"] == pytest.approx(100)
    assert s["fps_mediana"] == pytest.approx(100)
    assert s["fps_p1"] == pytest.approx(100)
    assert s["fps_min"] == pytest.approx(100)
    s = stats.frame_stats([10.0] * 99 + [100.0])
    assert s["fps_min"] == pytest.approx(10)
    assert s["fps_medio"] == pytest.approx(1000 * 100 / (990 + 100))
    assert s["frame_ms_p99"] > 10


def test_pct_change():
    assert stats.pct_change(45, 30) == pytest.approx(50)
    assert np.isnan(stats.pct_change(10, 0))


def test_holm_matches_hand_computation():
    np.testing.assert_allclose(stats.holm([0.01, 0.04, 0.03]), [0.03, 0.06, 0.06])


def test_friedman_matches_scipy_and_detects_order():
    rng = np.random.default_rng(0)
    blocks = {}
    for b in range(8):
        base = rng.normal(30, 3)
        blocks[(b,)] = {t: base + i * 5 + rng.normal(0, 0.5) for i, t in enumerate(stats.MAIN_CONFIGS)}
    f = stats.friedman(blocks, stats.MAIN_CONFIGS)
    expected = sps.friedmanchisquare(*[[blk[t] for blk in blocks.values()] for t in stats.MAIN_CONFIGS])
    assert f["estadistico"] == pytest.approx(expected.statistic)
    assert f["p"] == pytest.approx(expected.pvalue)
    assert f["significativo"]
    pairs = stats.wilcoxon_pairs(blocks, stats.MAIN_CONFIGS)
    assert len(pairs) == 10 and all(p["p_holm"] >= p["p"] for p in pairs)


def test_friedman_ignores_incomplete_blocks():
    blocks = {(1,): {"C0@0.5": 1, "C1@0.5": 2}, (2,): {t: 1.0 for t in stats.MAIN_CONFIGS}}
    assert stats.friedman(blocks, stats.MAIN_CONFIGS)["bloques"] == 1


def test_ssim_identical_and_noisy():
    rng = np.random.default_rng(1)
    ramp = np.linspace(0, 255, 64)
    img = np.stack([np.add.outer(ramp, ramp) / 2] * 3, axis=2).astype(np.uint8)  # imagen suave
    assert ssim_rgb(img, img) == pytest.approx(1.0)
    noisy = np.clip(img.astype(int) + rng.integers(-40, 40, img.shape), 0, 255).astype(np.uint8)
    assert ssim_rgb(img, noisy) < 0.9


# --- analisis completo ---------------------------------------------------------------------------
# Disenio de la revision del protocolo: ambos perfiles en ambos niveles, una repeticion por
# archivo (repeticiones intercaladas) y captura de C4 durante la interaccion ("C4i").

BASE_FPS = {("preview", "A"): 40.0, ("full", "A"): 20.0, ("preview", "B"): 80.0, ("full", "B"): 40.0}
CONFIGS = ["C0", "C1", "C2", "C3", "C4"]


def _runner(volume, lod, mode, profile="A", **extra):
    return {"browser": "msedge", "browserVersion": "1", "profile": profile,
            "volume": volume, "lod": lod, "mode": mode, **extra}


def _meta():
    return {"gpu": {"renderer": "GPU de prueba"}}


def _write(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def results(tmp_path) -> Path:
    root = tmp_path / "res"
    rng = np.random.default_rng(2)
    for (lod, profile), base_fps in BASE_FPS.items():
        folder = root / f"msedge__{profile}" / f"torso__{lod}"
        for rep in range(5):
            for i, cfg in enumerate(CONFIGS):
                fps = base_fps * (1 + 0.25 * i)  # C4 = 2 x C0
                run = {"rep": 0, "frameMs": list(1000 / (fps + rng.normal(0, 0.5, 300))), "t": [],
                       "summary": {}}
                _write(folder / f"fps__{cfg}@0.5__r{rep}.json", {
                    "schema": "axial-bench/1", "mode": "fps", "meta": _meta(),
                    "config": {"id": cfg, "stepVoxels": 0.5}, "runs": [run],
                    "runner": _runner("torso", lod, "fps", profile, rep=rep)})
        for v in range(10):
            _write(folder / f"load__v{v:02d}.json", {
                "schema": "axial-bench/1", "mode": "load", "meta": _meta(),
                "loads": [{"cold": True, "totalMs": 5000 + 100 * v, "marks": {"primer_fotograma": 5000},
                           "bytes": 1_000_000, "transferSize": 1_000_500, "textureBytes": 2_000_000,
                           "voxels": 1_000_000, "dims": [100, 100, 100]},
                          {"cold": False, "totalMs": 900, "marks": {}, "bytes": 1, "transferSize": 0,
                           "textureBytes": 2_000_000, "voxels": 1_000_000, "dims": [100, 100, 100]}],
                "runner": _runner("torso", lod, "load", profile, visit=v)})
        # imagen suave sobre fondo negro (el SSIM principal es en la region del volumen)
        img = np.zeros((48, 48, 3), np.uint8)
        ramp = np.linspace(40, 220, 24)
        img[12:36, 12:36] = np.stack([np.add.outer(ramp, ramp) / 2] * 3, axis=2).astype(np.uint8)
        caps = []
        (folder / "capture").mkdir(parents=True, exist_ok=True)
        for view in ("anterior", "lateral"):
            for cfg, step, noise in (("REF", 0.25, 0), ("C0", 0.5, 2), ("C4", 0.5, 4), ("C4i", 2, 8)):
                name = f"{view}__{cfg}@{step}.png"
                shot = img.astype(int)
                shot[12:36, 12:36] += rng.integers(-noise, noise + 1, (24, 24, 3))
                Image.fromarray(np.clip(shot, 0, 255).astype(np.uint8)).save(folder / "capture" / name)
                caps.append({"view": view, "config": cfg, "stepVoxels": step, "file": name})
        _write(folder / "capture.json", {"schema": "axial-bench/1", "mode": "capture", "meta": _meta(),
                                         "captures": caps,
                                         "runner": _runner("torso", lod, "capture", profile,
                                                           images_dir="capture")})
    return root


def _read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_full_analysis(results):
    tables = stats.analyze(results)
    out = results / "analisis"
    for name in ("tabla_fps", "tabla_carga", "tabla_ssim", "pruebas_friedman", "hipotesis"):
        assert (out / f"{name}.csv").exists()

    fps = {(t["lod"], t["perfil"], t["config"]): t for t in tables["tabla_fps"]}
    assert fps[("preview", "A", "C0@0.5")]["fps_mediana"] == pytest.approx(40, rel=0.02)
    assert fps[("preview", "A", "C4@0.5")]["cambio_pct_vs_C0"] == pytest.approx(100, abs=3)
    # una repeticion por archivo: el analisis las junta por la repeticion del runner
    assert fps[("preview", "A", "C4@0.5")]["repeticiones"] == 5
    assert fps[("preview", "A", "C4@0.5")]["ssim_min"] is not None

    cold = next(t for t in tables["tabla_carga"]
                if t["tipo"] == "frio" and t["lod"] == "preview" and t["perfil"] == "A")
    assert cold["n"] == 9  # se descarta la primera visita
    assert cold["mediana_ms"] == pytest.approx(5500)
    assert cold["cumple"] is True


def test_friedman_usa_un_bloque_por_condicion_no_por_repeticion(results):
    tables = stats.analyze(results)
    friedman = {r["comparacion"]: r for r in tables["pruebas_friedman"]}
    total = friedman["configuraciones (todas las condiciones)"]
    # 2 niveles x 2 perfiles = 4 bloques (no 4 x 5 repeticiones = 20)
    assert total["bloques"] == 4
    assert total["significativo"]  # orden perfecto C0 < ... < C4 en los 4 bloques
    assert friedman["configuraciones (perfil A)"]["bloques"] == 2


def test_hipotesis_decide_con_full_en_la_gpu_integrada(results):
    hyp = stats.analyze(results)["hipotesis"]
    by = {r["criterio"]: r for r in hyp}
    main = by["mediana FPS C4 >= 30 (full, perfil A)"]
    assert main["valor"] == pytest.approx(40, rel=0.02) and main["cumple"] and main["decide"]
    contrast = by["contraste: mediana FPS C0 (sin aceleracion) (full, perfil A)"]
    assert contrast["valor"] == pytest.approx(20, rel=0.02) and contrast["cumple"]  # C0 < 30
    assert not contrast["decide"]
    # SSIM en reposo y durante la interaccion, ambos deciden
    ssim_rows = [r for r in hyp if r["criterio"].startswith("SSIM C4")]
    assert {"en reposo", "durante la interaccion"} <= {
        "en reposo" if "reposo" in r["criterio"] else "durante la interaccion" for r in ssim_rows}
    assert all(r["decide"] for r in ssim_rows)
    assert hyp[-1]["criterio"].startswith("HIPOTESIS") and hyp[-1]["cumple"] is True


def test_ssim_principal_es_en_la_region_del_volumen(results):
    stats.analyze(results)
    rows = _read(results / "analisis" / "ssim_por_vista.csv")
    noisy = [r for r in rows if r["config"] == "C4i@2"]
    assert noisy
    # el fondo negro identico infla el SSIM de imagen completa
    assert all(float(r["ssim"]) < float(r["ssim_imagen_completa"]) for r in noisy)


def test_carga_con_red_limitada_se_agrupa_aparte(results):
    folder = results / "msedge__A" / "torso__preview"
    for v in range(3):
        _write(folder / f"load_fast4g__v{v:02d}.json", {
            "schema": "axial-bench/1", "mode": "load", "meta": _meta(),
            "loads": [{"cold": True, "totalMs": 20000 + v, "marks": {}, "bytes": 1, "transferSize": 1,
                       "textureBytes": 1, "voxels": 1, "dims": [1, 1, 1]}],
            "runner": _runner("torso", "preview", "load", "A", visit=v, network="fast4g")})
    tables = stats.analyze(results)
    by_net = {(t["red"], t["tipo"]): t for t in tables["tabla_carga"]
              if t["lod"] == "preview" and t["perfil"] == "A"}
    assert by_net[("fast4g", "frio")]["n"] == 2
    # preview por Fast 4G tiene criterio (<= 10 s): 20 s no cumple
    assert by_net[("fast4g", "frio")]["cumple"] is False
    assert by_net[("local", "frio")]["cumple"] is True
