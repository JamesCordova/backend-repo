"""Criterios de la Tabla 10 de la tesis que se comprueban con tomografias reales.

- Intensidades: media de una region de aire entre -1050 y -950 HU.
- Niveles de detalle: campo de vision conservado (a lo sumo un voxel del nivel) y
  diferencia media absoluta <= 5 HU frente al remuestreo lineal hecho aparte con
  SimpleITK (lectura con su propio lector de series, no con el codigo del backend).

Datos: series DICOM de `tools/out/datasets_cache` (`uv run axial-datasets`).
"""

from __future__ import annotations

import numpy as np
import pytest
import SimpleITK as sitk
from cpf_support import DATA, physical_box, reference_module, require, run_dicom

SERIES = ["tcia_lidc_0001", "tcia_pancreas_0051", "tcia_cptac_head_cor"]
SPACING = {"full": 1.0, "preview": 4.0}


@pytest.fixture(scope="module", params=SERIES)
def case(request, tmp_path_factory):
    folder = require(DATA / "datasets_cache" / request.param / "dicom")
    return request.param, folder, run_dicom(tmp_path_factory.mktemp(request.param), folder)


def air_center(ref) -> np.ndarray:
    """Punto RAS situado 25 mm por delante de la piel, en el corte y la columna centrales.

    La piel se busca en la lectura de referencia (pydicom), no en la salida del backend."""
    to_vox = np.linalg.inv(ref.affine)
    center = ref.world_of((np.array(ref.data.shape) - 1) / 2)
    _, high = physical_box(ref.affine, ref.data.shape)
    for y in np.arange(high[1] - 1, center[1], -1.0):  # de anterior hacia el centro
        run = []
        for depth in range(10):  # 10 mm seguidos de tejido: piel, no una sabana ni un cable
            ijk = np.rint(to_vox @ [center[0], y - depth, center[2], 1.0])[:3].astype(int)
            run.append(ref.data[tuple(ijk)] > -300)
        if all(run):
            return np.array([center[0], y + 25.0, center[2]])
    raise AssertionError("no se encontro la piel en la columna central")


def test_media_de_una_region_de_aire(case, record_property):
    name, folder, run = case
    ref = reference_module().read_dicom_series(folder)
    point = air_center(ref)
    _, high = physical_box(ref.affine, ref.data.shape)
    if point[1] + 10 > high[1]:
        pytest.skip(f"{name}: no hay 35 mm de aire delante de la piel dentro del campo de vision")
    full = run.level("full")
    i, j, k = np.rint(np.linalg.inv(full.affine) @ np.append(point, 1.0))[:3].astype(int)
    cube = np.asarray(full.dataobj)[i - 10:i + 10, j - 10:j + 10, k - 10:k + 10].astype(float)  # 20 mm
    record_property("media_aire_hu", round(float(cube.mean()), 1))
    print(f"\n{name}: aire {cube.mean():.1f} HU (min {cube.min():.0f}, max {cube.max():.0f}, n={cube.size})")
    assert cube.size == 8000
    assert -1050 <= cube.mean() <= -950


@pytest.mark.parametrize("level", ["full", "preview"])
def test_nivel_de_detalle_igual_al_remuestreo_de_referencia(case, level, record_property):
    name, folder, run = case
    reader = sitk.ImageSeriesReader()
    reader.SetFileNames(reader.GetGDCMSeriesFileNames(str(folder)))
    source = sitk.Cast(reader.Execute(), sitk.sitkFloat32)
    out = sitk.ReadImage(str(run.storage.kept[f"{level}.nii.gz"]))

    np.testing.assert_allclose(out.GetSpacing(), [SPACING[level]] * 3, atol=1e-5)
    size = np.array(source.GetSize())
    corners = np.array([source.TransformContinuousIndexToPhysicalPoint((x, y, z))
                        for x in (-0.5, size[0] - 0.5) for y in (-0.5, size[1] - 0.5)
                        for z in (-0.5, size[2] - 0.5)])
    extent = corners.max(axis=0) - corners.min(axis=0)
    fov_diff = np.abs(np.array(out.GetSize()) * SPACING[level] - extent).max()
    assert fov_diff <= SPACING[level], f"el campo de vision difiere {fov_diff:.2f} mm"

    expected = sitk.GetArrayFromImage(sitk.Resample(source, out, sitk.Transform(), sitk.sitkLinear, -1024.0))
    mad = float(np.abs(sitk.GetArrayFromImage(out).astype(np.float32) - expected).mean())
    record_property("dif_media_abs_hu", round(mad, 3))
    print(f"\n{name} {level}: dif. media abs. {mad:.3f} HU, campo de vision {fov_diff:.2f} mm")
    assert mad <= 5.0
