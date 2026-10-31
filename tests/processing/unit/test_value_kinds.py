"""Formato de salida (plan E.1) y metadatos/advertencias (E.6) de punta a punta en
los caminos RAW y NIfTI, con el serializador real (se relee el .nii.gz escrito)."""

import shutil
from pathlib import Path
from uuid import UUID

import numpy as np
import pytest
import SimpleITK as sitk

from processing.infrastructure.dicom.simpleitk_volume_processor import SimpleItkVolumeProcessor
from processing.infrastructure.dicom.simpleitk_volume_serializer import SimpleItkVolumeSerializer
from processing.jobs import _process_nifti, _process_raw_volume

STUDY = "00000000-0000-0000-0000-000000000001"


class FakeStatus:
    def __init__(self) -> None:
        self.calls: list = []
        self.succeeded_with: dict = {}

    def start_processing(self, study_id: UUID) -> UUID:
        return UUID(int=7)

    def update_progress(self, *_args) -> None:
        pass

    def mark_succeeded(self, study_id, task_id, warnings=(), result_metadata=None) -> None:
        self.calls.append("succeeded")
        self.succeeded_with = {"warnings": warnings, "result_metadata": result_metadata}

    def mark_failed(self, study_id, task_id, message) -> None:
        self.calls.append(("failed", message))


class FakeVolumes:
    def create(self, **_kwargs) -> None:
        pass


class KeepingStorage:
    """download_to copia el archivo fuente; upload_from guarda una copia del resultado."""

    def __init__(self, source: Path, keep_dir: Path) -> None:
        self.source = source
        self.keep_dir = keep_dir
        self.kept: dict[str, Path] = {}

    def download_to(self, key: str, local_path: Path) -> None:
        shutil.copy(self.source, local_path)

    def upload_from(self, local_path: Path, key: str) -> None:
        target = self.keep_dir / key.replace("/", "_")
        shutil.copy(local_path, target)
        self.kept[Path(key).name] = target


def _run_raw(tmp_path, array, dtype, byte_order="little", **kwargs):
    src = tmp_path / "v.raw"
    src.write_bytes(array.astype(np.dtype(dtype).newbyteorder("<" if byte_order == "little" else ">"))
                    .tobytes())
    status, storage = FakeStatus(), KeepingStorage(src, tmp_path)
    _process_raw_volume(status, storage, FakeVolumes(), SimpleItkVolumeSerializer(), STUDY,
                        "raws/v.raw", list(array.shape), dtype, [1.0, 1.0, 1.0],
                        byte_order=byte_order, **kwargs)
    return status, storage


def test_raw_declarado_en_hu_se_guarda_int16_sin_normalizar(tmp_path):
    stored = np.full((8, 8, 8), 24, np.uint16)  # HU = 24 - 1024 = -1000 (aire)
    stored[2:6, 2:6, 2:6] = 2524  # HU 1500 (hueso cortical: antes se recortaba a 1000)
    status, storage = _run_raw(tmp_path, stored, "uint16", value_kind="hu", rescale=(1.0, -1024.0))

    meta = status.succeeded_with["result_metadata"]
    assert meta["value_kind"] == "hu" and meta["dtype"] == "int16"
    assert meta["levels"]["full"]["dims"] == [8, 8, 8]
    full = sitk.ReadImage(str(storage.kept["full.nii.gz"]))
    assert full.GetPixelID() == sitk.sitkInt16
    values = sitk.GetArrayFromImage(full)
    assert values.max() == 1500 and values.min() == -1000
    assert status.succeeded_with["warnings"] == ()


def test_raw_sin_unidades_sigue_siendo_float32_normalizado(tmp_path):
    status, storage = _run_raw(tmp_path, np.arange(512, dtype=np.uint16).reshape(8, 8, 8), "uint16")
    meta = status.succeeded_with["result_metadata"]
    assert meta["value_kind"] == "normalized" and meta["dtype"] == "float32"
    values = sitk.GetArrayFromImage(sitk.ReadImage(str(storage.kept["full.nii.gz"])))
    assert values.min() >= 0.0 and values.max() <= 1.0


def test_raw_big_endian_declarado_se_lee_bien(tmp_path):
    hu = np.full((4, 4, 4), 300, np.int16)
    _status, storage = _run_raw(tmp_path, hu, "int16", byte_order="big", value_kind="hu")
    values = sitk.GetArrayFromImage(sitk.ReadImage(str(storage.kept["full.nii.gz"])))
    assert np.all(values == 300)


def test_raw_con_orden_de_bytes_equivocado_advierte_rango_sospechoso(tmp_path):
    hu = np.random.default_rng(0).integers(-1000, 1500, (8, 8, 8)).astype(np.int16)
    src = tmp_path / "v.raw"
    src.write_bytes(hu.astype(">i2").tobytes())  # big-endian real, declarado little
    status, storage = FakeStatus(), KeepingStorage(src, tmp_path)
    _process_raw_volume(status, storage, FakeVolumes(), SimpleItkVolumeSerializer(), STUDY,
                        "raws/v.raw", [8, 8, 8], "int16", [1.0, 1.0, 1.0], value_kind="hu")
    assert "sospechoso" in status.succeeded_with["warnings"][0]


def test_raw_con_bytes_sobrantes_se_rechaza(tmp_path):
    src = tmp_path / "v.raw"
    src.write_bytes(np.zeros(64, np.int16).tobytes() + b"\x01")  # 1 byte de mas
    status = FakeStatus()
    with pytest.raises(ValueError, match="bytes"):
        _process_raw_volume(status, KeepingStorage(src, tmp_path), FakeVolumes(),
                            SimpleItkVolumeSerializer(), STUDY, "raws/v.raw", [4, 4, 4], "int16",
                            [1.0, 1.0, 1.0])
    assert status.calls[-1][0] == "failed"


def _run_nifti(tmp_path, array, value_kind="auto"):
    src = tmp_path / "in.nii.gz"
    image = sitk.GetImageFromArray(array, isVector=False)
    sitk.WriteImage(image, str(src))
    status, storage = FakeStatus(), KeepingStorage(src, tmp_path)
    _process_nifti(status, SimpleItkVolumeProcessor(), storage, FakeVolumes(),
                   SimpleItkVolumeSerializer(), STUDY, "uploads/in.nii.gz", value_kind)
    return status, storage


def test_nifti_ct_se_detecta_como_hu(tmp_path):
    ct = np.full((6, 6, 6), -1000, np.int16)
    ct[2:4, 2:4, 2:4] = 1800
    status, storage = _run_nifti(tmp_path, ct)
    meta = status.succeeded_with["result_metadata"]
    assert meta["value_kind"] == "hu" and meta["dtype"] == "int16"
    values = sitk.GetArrayFromImage(sitk.ReadImage(str(storage.kept["full.nii.gz"])))
    assert values.max() == 1800


def test_nifti_sin_valores_negativos_se_normaliza(tmp_path):
    status, _ = _run_nifti(tmp_path, np.arange(216, dtype=np.uint8).reshape(6, 6, 6))
    assert status.succeeded_with["result_metadata"]["value_kind"] == "normalized"


def test_nifti_4d_registra_la_advertencia(tmp_path):
    data = np.stack([np.full((4, 4, 4), -1000 + t, np.int16) for t in range(2)])
    status, _ = _run_nifti(tmp_path, data)
    assert status.succeeded_with["warnings"] == (
        "NIfTI 4D con 2 volumenes: se proceso solo el primero",
    )
