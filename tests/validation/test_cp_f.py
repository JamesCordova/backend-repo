"""CP-F01..CP-F10 (Tabla 11 del plan de tesis) sobre la canalizacion real del backend.

Convencion de salida (plan E.1/E.2): grilla canonica alineada a los ejes (direccion
identidad en LPS de ITK, es decir afin RAS diag(-1, -1, 1) al releer con nibabel), 1 mm
en "full" y 4 mm en "preview"; int16 en HU para CT, float32 normalizado si no hay
unidades (`value_kind`).
"""

from __future__ import annotations

import nibabel as nib
import numpy as np
import pytest
from cpf_support import (
    CPTAC_DICOM,
    PHANTOMS,
    compare_world,
    expect_rejection,
    physical_box,
    reference_module,
    require,
    run_dicom,
    run_nifti,
    run_raw,
    value_at,
)

CANONICAL_RAS = np.diag([-1.0, -1.0, 1.0])  # direccion identidad LPS vista desde RAS


def assert_canonical(img: nib.Nifti1Image, spacing_mm: float) -> None:
    np.testing.assert_allclose(img.affine[:3, :3], CANONICAL_RAS * spacing_mm, atol=1e-5)


def raw_params(manifest, name):
    e = manifest[name]["expected"]
    return e["dims_zyx"], e["dtype"], e["spacing_zyx_mm"]


# --- CP-F01: NIfTI valido = nibabel ---------------------------------------------------------


def test_cp_f01_nifti_valido_coincide_con_nibabel(tmp_path, manifest):
    from processing.infrastructure.dicom.simpleitk_volume_processor import SimpleItkVolumeProcessor

    src = require(PHANTOMS / "geometrico_aniso.nii.gz")
    ref = nib.load(str(src))
    # Tabla 11: la LECTURA tiene dims, espaciado y afin identicos a nibabel (la salida se
    # remuestrea a 1 mm a proposito, por eso la afin se compara antes del remuestreo).
    vol = SimpleItkVolumeProcessor().load_nifti(src)
    assert vol.pixel_array.shape[::-1] == ref.shape
    np.testing.assert_allclose(vol.spacing[::-1], ref.header.get_zooms()[:3], atol=1e-6)
    direction = np.asarray(vol.direction).reshape(3, 3)
    affine_lps = np.eye(4)
    affine_lps[:3, :3] = direction * np.asarray(vol.spacing[::-1])
    affine_lps[:3, 3] = vol.origin
    np.testing.assert_allclose(np.diag([-1.0, -1.0, 1.0, 1.0]) @ affine_lps, ref.affine, atol=1e-4)

    run = run_nifti(tmp_path, src)

    full = run.level("full")
    assert_canonical(full, 1.0)
    assert run.metadata["value_kind"] == "hu" and run.metadata["dtype"] == "int16"
    # misma caja fisica (a menos de 1 voxel de salida)
    lo_ref, hi_ref = physical_box(ref.affine, ref.shape)
    lo_out, hi_out = physical_box(full.affine, full.shape)
    np.testing.assert_allclose(lo_out, lo_ref, atol=1.0)
    np.testing.assert_allclose(hi_out, hi_ref, atol=1.0)
    # mismos valores en el mundo donde la referencia es homogenea
    max_diff, n = compare_world(full, np.asarray(ref.get_fdata()), ref.affine)
    assert n >= 100 and max_diff <= 0.5, f"dif. max {max_diff} HU en {n} puntos"
    # y los objetos del fantasma donde dice el manifiesto (esfera R, cubo L)
    data = np.asarray(full.dataobj, dtype=float)
    for shape in manifest["geometrico_aniso.nii.gz"]["expected"]["shapes"]:
        assert value_at(data, full.affine, shape["center"]) == pytest.approx(shape["value"], abs=0.5)


# --- CP-F02: NIfTI danado -> rechazo con causa ------------------------------------------------


@pytest.mark.parametrize(("name", "cause"), [
    ("nifti_cabecera_danada.nii", r"firma|cabecera"),
    ("nifti_truncado.nii.gz", r"truncado|danado"),
])
def test_cp_f02_nifti_danado_se_rechaza_con_causa(tmp_path, name, cause):
    status = expect_rejection(run_nifti, tmp_path, require(PHANTOMS / name), match=cause)
    assert str(tmp_path) not in status.failed, "el mensaje no debe exponer rutas del servidor"


# --- CP-F03: scl_slope / scl_inter -> HU = referencia ---------------------------------------


def test_cp_f03_scl_slope_inter_da_hu_iguales_a_la_referencia(tmp_path, manifest):
    src = require(PHANTOMS / "nifti_scl.nii.gz")
    ref = nib.load(str(src))
    expected = manifest["nifti_scl.nii.gz"]["expected"]
    # el fantasma si usa escala (nibabel la consume al cargar y deja NaN en el header)
    assert float(ref.dataobj.slope) == expected["scl_slope"]
    run = run_nifti(tmp_path, src)
    full = run.level("full")
    assert run.metadata["value_kind"] == "hu"
    max_diff, n = compare_world(full, np.asarray(ref.get_fdata()), ref.affine)
    assert n >= 100 and max_diff <= 0.5, f"dif. max {max_diff} HU en {n} puntos"
    present = set(np.unique(np.asarray(full.dataobj)).tolist())
    assert set(expected["hu_values"]) <= present


# --- CP-F04: serie DICOM = SimpleITK en dims, espaciado y orientacion -----------------------


def test_cp_f04_serie_dicom_igual_a_simpleitk_y_a_pydicom(tmp_path):
    import SimpleITK as sitk

    from processing.infrastructure.dicom.simpleitk_volume_processor import SimpleItkVolumeProcessor

    folder = require(PHANTOMS / "dicom" / "geometrico_axial")
    files = sorted(folder.iterdir())
    # Tabla 11: la lectura (antes del remuestreo) coincide con el lector de series de SimpleITK
    reader = sitk.ImageSeriesReader()
    reader.SetFileNames(reader.GetGDCMSeriesFileNames(str(folder)))
    sitk_img = reader.Execute()
    vol = SimpleItkVolumeProcessor().load_series(files)
    assert vol.pixel_array.shape[::-1] == sitk_img.GetSize()
    np.testing.assert_allclose(vol.spacing[::-1], sitk_img.GetSpacing(), atol=1e-6)
    np.testing.assert_allclose(vol.direction, sitk_img.GetDirection(), atol=1e-6)
    np.testing.assert_allclose(vol.origin, sitk_img.GetOrigin(), atol=1e-4)
    assert vol.warnings == ()

    # y la salida de la canalizacion completa coincide con la lectura independiente (pydicom)
    ref = reference_module().read_dicom_series(folder)
    run = run_dicom(tmp_path, folder)
    full = run.level("full")
    assert_canonical(full, 1.0)
    max_diff, n = compare_world(full, ref.data, ref.affine)
    assert n >= 100 and max_diff <= 0.5, f"dif. max {max_diff} HU en {n} puntos"


# --- CP-F05: corte faltante / espaciado no uniforme -> remuestreo + advertencia ------------


@pytest.mark.parametrize(("name", "detail"), [
    ("corte_faltante", r"falta"),
    ("espaciado_no_uniforme", r"no uniforme"),
])
def test_cp_f05_hueco_entre_cortes_se_remuestrea_con_advertencia(tmp_path, name, detail):
    import re

    run = run_dicom(tmp_path, PHANTOMS / "dicom" / name)
    # La advertencia llega a mark_succeeded (processing_tasks.warnings), que es lo que
    # expone GET /estudios/{id} -> consultable por el usuario.
    assert any(re.search(detail, w) and "remuestreo" in w for w in run.warnings), run.warnings
    assert_canonical(run.level("full"), 1.0)


@pytest.mark.parametrize(("name", "cause"), [
    ("cortes_duplicados", r"duplicados"),
    ("mezcla_series", r"series distintas"),
    ("no_ct", r"Modality=MR"),
])
def test_cp_f05_series_invalidas_se_rechazan(tmp_path, name, cause):
    expect_rejection(run_dicom, tmp_path, require(PHANTOMS / "dicom" / name), match=cause)


# --- CP-F06: serie coronal real (CPTAC) -> grilla canonica ---------------------------------


def test_cp_f06_serie_coronal_real_queda_en_la_grilla_canonica(tmp_path):
    import pydicom

    folder = require(CPTAC_DICOM)
    first = pydicom.dcmread(str(next(iter(sorted(folder.iterdir())))), stop_before_pixels=True)
    iop = np.array(first.ImageOrientationPatient, float)
    normal = np.cross(iop[:3], iop[3:])
    assert abs(normal[1]) > 0.9, f"se esperaba una serie coronal (normal ~ eje AP), IOP={iop}"

    ref = reference_module().read_dicom_series(folder)
    run = run_dicom(tmp_path, folder)
    full = run.level("full")
    assert_canonical(full, 1.0)
    max_diff, n = compare_world(full, ref.data, ref.affine)
    assert n >= 100 and max_diff <= 0.5, f"dif. max {max_diff} HU en {n} puntos"


def test_cp_f06_fantasma_sagital_igual_al_axial(tmp_path, manifest):
    """Mismo objeto adquirido en axial y en sagital: tras la conversion, iguales en el mundo."""
    axial = run_dicom(tmp_path / "ax", require(PHANTOMS / "dicom" / "marcadores_axial")).level()
    sagital = run_dicom(tmp_path / "sag", require(PHANTOMS / "dicom" / "marcadores_sagital")).level()
    assert_canonical(sagital, 1.0)
    a = np.asarray(axial.dataobj, dtype=float)
    s = np.asarray(sagital.dataobj, dtype=float)
    for marker in manifest["dicom/marcadores_axial"]["expected"]["markers"]:
        center = marker.get("center", [0.0, 0.0, 0.0])
        assert value_at(a, axial.affine, center) == pytest.approx(marker["value"], abs=0.5)
        assert value_at(s, sagital.affine, center) == pytest.approx(marker["value"], abs=0.5)


# --- CP-F07 / F08 / F09: RAW ------------------------------------------------------------------


def test_cp_f07_raw_correcto_igual_a_la_referencia(tmp_path, manifest):
    name = "raw_geometrico_int16_le.raw"
    dims, dtype, spacing = raw_params(manifest, name)
    src = require(PHANTOMS / name)
    ref = reference_module().read_raw(src, dims, dtype, spacing)
    run = run_raw(tmp_path, src, dims, dtype, spacing, value_kind="hu", rescale=(1.0, 0.0))
    full = run.level("full")
    assert run.metadata["value_kind"] == "hu" and run.metadata["dtype"] == "int16"
    assert_canonical(full, 1.0)
    # Un RAW no trae orientacion: se compara en el espacio de indices (distancia en mm
    # desde el primer voxel a lo largo de cada eje del arreglo), que no depende de la
    # convencion de ejes. La convencion en el mundo la cubre el test siguiente.
    out = np.asarray(full.dataobj, dtype=float)
    ref_idx = np.diag([*np.asarray(spacing, float)[::-1], 1.0])
    out_lo = physical_box(np.diag([1.0, 1.0, 1.0, 1.0]), out.shape)[0]
    in_lo = physical_box(ref_idx, ref.data.shape)[0]
    out_idx = np.diag([1.0, 1.0, 1.0, 1.0])
    out_idx[:3, 3] = in_lo - out_lo  # misma esquina fisica
    max_diff, n = compare_world(nib.Nifti1Image(out, out_idx), ref.data, ref_idx)
    assert n >= 100 and max_diff <= 0.5, f"dif. max {max_diff} HU en {n} puntos"


@pytest.mark.xfail(strict=True, reason=(
    "Hallazgo 2026-12-05: el RAW sin cabecera recibe direccion identidad LPS (x -> izquierda "
    "del paciente); el fantasma se genero con x -> derecha (RAS). Queda espejado en x respecto "
    "del NIfTI equivalente. Convencion pendiente de decidir (no se cambio el backend)."))
def test_cp_f07_raw_mismo_mundo_que_el_nifti_equivalente(tmp_path, manifest):
    """Manifiesto: el RAW es 'identico a geometrico_aniso.nii.gz' (mismo arreglo). Sin
    cabecera, el backend le asigna direccion identidad LPS (x -> izquierda del paciente)."""
    name = "raw_geometrico_int16_le.raw"
    dims, dtype, spacing = raw_params(manifest, name)
    run = run_raw(tmp_path, require(PHANTOMS / name), dims, dtype, spacing,
                  value_kind="hu", rescale=(1.0, 0.0))
    full = run.level("full")
    data = np.asarray(full.dataobj, dtype=float)
    # La esfera (1000 HU) esta en +x RAS (derecha) en el NIfTI. Se mide de que lado queda
    # en la salida del RAW respecto del centro de la caja.
    lo, hi = physical_box(full.affine, full.shape)
    center = (lo + hi) / 2
    right = value_at(data, full.affine, center + [50.0, 0.0, 0.0])
    left = value_at(data, full.affine, center + [-50.0, 0.0, 0.0])
    assert right == pytest.approx(1000, abs=0.5), (
        f"esfera del RAW del lado opuesto al NIfTI (der={right}, izq={left}): el RAW sin "
        "orientacion se interpreta con x -> izquierda (LPS) y el fantasma con x -> derecha (RAS)"
    )


def test_cp_f08_raw_con_tamano_que_no_cuadra_se_rechaza(tmp_path, manifest):
    name = "raw_tamano_incorrecto.raw"
    dims, dtype, spacing = raw_params(manifest, name)
    expect_rejection(run_raw, tmp_path, require(PHANTOMS / name), dims, dtype, spacing,
                     match=r"pesa \d+ bytes", value_kind="hu")


def test_cp_f09_byte_order_incorrecto_advierte_sin_rechazar(tmp_path, manifest):
    name = "raw_int16_big_endian.raw"
    dims, dtype, spacing = raw_params(manifest, name)
    run = run_raw(tmp_path, require(PHANTOMS / name), dims, dtype, spacing,
                  value_kind="hu", rescale=(1.0, 0.0), byte_order="little")
    assert run.status.succeeded, "no debe rechazarse"
    assert any("rango de intensidades sospechoso" in w for w in run.warnings), run.warnings


# --- CP-F10: marcadores asimetricos en las posiciones RAS esperadas -----------------------


@pytest.mark.parametrize("source", [
    "marcadores_ras.nii.gz", "marcadores_lps.nii.gz", "marcadores_sagital.nii.gz",
    "dicom/marcadores_axial",
])
def test_cp_f10_marcadores_en_las_posiciones_ras_esperadas(tmp_path, manifest, source):
    path = require(PHANTOMS / source)
    run = run_dicom(tmp_path, path) if path.is_dir() else run_nifti(tmp_path, path)
    full = run.level("full")
    assert_canonical(full, 1.0)
    data = np.asarray(full.dataobj, dtype=float)
    for marker in manifest[source]["expected"]["markers"]:
        center = marker.get("center", [0.0, 0.0, 0.0])
        got = value_at(data, full.affine, center)
        assert got == pytest.approx(marker["value"], abs=0.5), f"{marker['label']} en {center}: {got}"
