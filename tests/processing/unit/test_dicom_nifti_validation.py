"""Validacion de entrada (plan E.3 y E.5) con el adaptador real de SimpleITK:
series DICOM defectuosas y NIfTI (incluido 4D)."""

import numpy as np
import pytest
import SimpleITK as sitk
from fixtures.synthetic_dicom import write_series_at

from processing.infrastructure.dicom.simpleitk_volume_processor import SimpleItkVolumeProcessor

processor = SimpleItkVolumeProcessor()


def _per_slice(volume) -> np.ndarray:
    return volume.pixel_array[:, 0, 0]


def test_serie_uniforme_no_genera_advertencias(tmp_path):
    volume = processor.load_series(write_series_at(tmp_path, [0, 2, 4, 6, 8]))
    assert volume.warnings == ()
    assert volume.value_kind == "hu"
    np.testing.assert_allclose(_per_slice(volume), [0, 20, 40, 60, 80])
    assert volume.spacing[0] == pytest.approx(2.0)


def test_corte_faltante_se_remuestrea_con_advertencia(tmp_path):
    # falta el corte de z = 4 -> salto de 4 mm donde el resto es de 2 mm
    volume = processor.load_series(write_series_at(tmp_path, [0, 2, 6, 8, 10]))
    assert len(volume.warnings) == 1
    assert "faltan 1 corte" in volume.warnings[0]
    assert volume.spacing[0] == pytest.approx(2.0)
    # el corte que faltaba se reconstruye interpolando: 10 * 4 = 40
    np.testing.assert_allclose(_per_slice(volume), [0, 20, 40, 60, 80, 100], atol=1e-3)


def test_separacion_no_uniforme_se_remuestrea_con_advertencia(tmp_path):
    volume = processor.load_series(write_series_at(tmp_path, [0, 2, 4, 7, 9, 11]))
    assert len(volume.warnings) == 1
    assert "no uniforme" in volume.warnings[0]
    step = volume.spacing[0]
    expected = 10 * step * np.arange(volume.pixel_array.shape[0])
    np.testing.assert_allclose(_per_slice(volume), expected, atol=1e-3)


def test_orden_de_archivos_desordenado_igual_queda_bien(tmp_path):
    paths = write_series_at(tmp_path, [0, 2, 4, 6])
    volume = processor.load_series([paths[i] for i in (3, 1, 0, 2)])
    np.testing.assert_allclose(_per_slice(volume), [0, 20, 40, 60])


def test_cortes_duplicados_se_rechazan(tmp_path):
    with pytest.raises(ValueError, match="duplicados"):
        processor.load_series(write_series_at(tmp_path, [0, 2, 2, 4]))


def test_mezcla_de_series_se_rechaza_listando_las_series(tmp_path):
    paths = write_series_at(tmp_path, [0, 2, 4], series_uid="1.2.3", prefix="a")
    paths += write_series_at(tmp_path, [0, 2], series_uid="9.8.7", prefix="b")
    with pytest.raises(ValueError, match=r"2 series distintas.*1\.2\.3: 3 cortes.*9\.8\.7: 2 cortes"):
        processor.load_series(paths)


def test_modalidad_distinta_de_ct_se_rechaza(tmp_path):
    with pytest.raises(ValueError, match="Modality=MR"):
        processor.load_series(write_series_at(tmp_path, [0, 2, 4], modality="MR"))


# --- NIfTI ------------------------------------------------------------------------------------

def _write_nifti(path, array: np.ndarray, spacing=(1.0, 1.0, 1.0)) -> None:
    image = sitk.GetImageFromArray(array, isVector=False)
    image.SetSpacing(spacing if array.ndim == 3 else (*spacing, 1.0))
    sitk.WriteImage(image, str(path))


def test_nifti_3d_conserva_valores_y_spacing(tmp_path):
    data = np.arange(4 * 5 * 6, dtype=np.int16).reshape(4, 5, 6) - 1000
    _write_nifti(tmp_path / "v.nii.gz", data, spacing=(0.5, 0.7, 2.0))
    volume = processor.load_nifti(tmp_path / "v.nii.gz")
    np.testing.assert_array_equal(volume.pixel_array, data)
    assert volume.spacing == pytest.approx((2.0, 0.7, 0.5))  # (z, y, x)
    assert volume.warnings == ()


def test_nifti_4d_usa_el_primer_volumen_con_advertencia(tmp_path):
    data = np.stack([np.full((3, 4, 5), t * 100, np.int16) for t in range(3)])  # (t, z, y, x)
    _write_nifti(tmp_path / "v4d.nii.gz", data)
    volume = processor.load_nifti(tmp_path / "v4d.nii.gz")
    assert volume.pixel_array.shape == (3, 4, 5)
    assert np.all(volume.pixel_array == 0)
    assert volume.warnings == ("NIfTI 4D con 3 volumenes: se proceso solo el primero",)


def test_nifti_danado_da_un_error_claro(tmp_path):
    (tmp_path / "roto.nii").write_bytes(b"esto no es un nifti" * 20)
    with pytest.raises(ValueError, match="NIfTI invalido"):
        processor.load_nifti(tmp_path / "roto.nii")


def _valid_nii_bytes(tmp_path) -> bytes:
    _write_nifti(tmp_path / "ok.nii", np.zeros((4, 4, 4), np.int16))
    return (tmp_path / "ok.nii").read_bytes()


def test_nifti_con_firma_danada_se_rechaza(tmp_path):
    """CP-F02: SimpleITK aceptaba este archivo en silencio."""
    raw = bytearray(_valid_nii_bytes(tmp_path))
    raw[344:348] = b"xxxx"
    (tmp_path / "danado.nii").write_bytes(bytes(raw))
    with pytest.raises(ValueError, match="NIfTI"):
        processor.load_nifti(tmp_path / "danado.nii")


def test_nifti_truncado_se_rechaza(tmp_path):
    """CP-F02: SimpleITK aceptaba este archivo en silencio."""
    import gzip
    raw = _valid_nii_bytes(tmp_path)
    (tmp_path / "corto.nii.gz").write_bytes(gzip.compress(raw[: len(raw) - 60]))
    with pytest.raises(ValueError, match="truncado|danado"):
        processor.load_nifti(tmp_path / "corto.nii.gz")


def test_nifti_orientacion_ras_pasa_a_geometria_lps_de_itk(tmp_path):
    """Una afin RAS (i -> R) es direccion -x en LPS de ITK: el remuestreo canonico
    debe dar el mismo volumen que el NIfTI leido por SimpleITK."""
    import nibabel as nib
    data = np.arange(3 * 4 * 5, dtype=np.int16).reshape(3, 4, 5) - 100
    affine = np.diag([0.8, 1.2, 2.0, 1.0])
    affine[:3, 3] = [10, -20, 30]
    nib.save(nib.Nifti1Image(data, affine), str(tmp_path / "ras.nii.gz"))
    volume = processor.load_nifti(tmp_path / "ras.nii.gz")
    reference = sitk.ReadImage(str(tmp_path / "ras.nii.gz"))
    np.testing.assert_allclose(volume.direction, reference.GetDirection(), atol=1e-6)
    np.testing.assert_allclose(volume.origin, reference.GetOrigin(), atol=1e-5)
    np.testing.assert_allclose(volume.spacing[::-1], reference.GetSpacing(), atol=1e-6)
    np.testing.assert_array_equal(volume.pixel_array, sitk.GetArrayFromImage(reference))


def test_volumen_absurdamente_grande_se_rechaza_en_vez_de_agotar_la_memoria(tmp_path):
    """Una cabecera con voxeles de 40 mm (unidades desconocidas) pedia 8e9 voxeles a
    1 mm y el sistema operativo mataba el proceso; ahora es un error claro."""
    import nibabel as nib
    nib.save(nib.Nifti1Image(np.zeros((50, 50, 50), np.uint8), np.diag([40.0, 40.0, 40.0, 1.0])),
             str(tmp_path / "humo.nii.gz"))
    volume = processor.load_nifti(tmp_path / "humo.nii.gz")
    with pytest.raises(ValueError, match="voxeles"):
        processor.resample_to_isotropic(volume, 1.0)
