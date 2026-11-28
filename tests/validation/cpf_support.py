"""Casos CP-F (Tabla 11 del plan de tesis) contra la canalizacion REAL del backend.

Se ejecutan las mismas funciones que somete la cola de procesamiento
(`processing.jobs._process_nifti`, `_process_raw_volume`, `_process_study`) con el
procesador y el serializador reales (SimpleITK); solo la base de datos y el
almacenamiento son dobles en memoria. El resultado (.nii.gz) se relee con nibabel y se
compara con lecturas INDEPENDIENTES (nibabel / pydicom / numpy de
`tools/src/axial_tools/reference.py`; nunca SimpleITK como referencia de si mismo).

Datos: los fantasmas de `tools/out/phantoms` (los genera `uv run axial-phantoms` en
`backend-repo/tools`) y la serie coronal real CPTAC de `tools/out/datasets_cache`
(`uv run axial-datasets`). No estan en git: si faltan, el test se salta con el motivo.
Otra ubicacion: variable de entorno AXIAL_VALIDATION_DATA (carpeta equivalente a tools/out).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

import nibabel as nib
import numpy as np
import pytest

BACKEND = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("AXIAL_VALIDATION_DATA", BACKEND / "tools" / "out"))
PHANTOMS = DATA / "phantoms"
CPTAC_DICOM = DATA / "datasets_cache" / "tcia_cptac_head_cor" / "dicom"
STUDY = "00000000-0000-0000-0000-0000000000cf"


def require(path: Path) -> Path:
    if not path.exists():
        pytest.skip(f"falta {path} (generar con axial-phantoms / axial-datasets en backend-repo/tools)")
    return path


def reference_module():
    """axial_tools.reference por ruta: solo usa nibabel, pydicom y numpy (ya dependencias
    del monolito), asi que no se agrega nada al proyecto."""
    tools_src = BACKEND / "tools" / "src"
    if not (tools_src / "axial_tools" / "reference.py").exists():
        pytest.skip("falta tools/src/axial_tools/reference.py")
    if str(tools_src) not in sys.path:
        sys.path.insert(0, str(tools_src))
    from axial_tools import reference

    return reference


def load_manifest() -> dict[str, dict]:
    entries = json.loads(require(PHANTOMS / "manifest.json").read_text(encoding="utf-8"))
    return {e["file"]: e for e in entries}


# --- dobles de la base de datos y del almacenamiento -------------------------------------


@dataclass
class FakeStatus:
    succeeded: dict = field(default_factory=dict)
    failed: str | None = None

    def start_processing(self, study_id: UUID) -> UUID:
        return UUID(int=1)

    def update_progress(self, *_args) -> None:
        pass

    def mark_succeeded(self, study_id, task_id, warnings=(), result_metadata=None) -> None:
        self.succeeded = {"warnings": tuple(warnings), "metadata": result_metadata}

    def mark_failed(self, study_id, task_id, message) -> None:
        self.failed = message


class FakeVolumes:
    def create(self, **_kwargs) -> None:
        pass


class MapStorage:
    """download_to copia el archivo fuente de cada key; upload_from conserva los resultados."""

    def __init__(self, sources: dict[str, Path], keep_dir: Path) -> None:
        self.sources = sources
        self.keep_dir = keep_dir
        keep_dir.mkdir(parents=True, exist_ok=True)
        self.kept: dict[str, Path] = {}

    def download_to(self, key: str, local_path: Path) -> None:
        shutil.copy(self.sources[key], local_path)

    def upload_from(self, local_path: Path, key: str) -> None:
        target = self.keep_dir / Path(key).name
        shutil.copy(local_path, target)
        self.kept[Path(key).name] = target


@dataclass
class PipelineRun:
    status: FakeStatus
    storage: MapStorage

    @property
    def warnings(self) -> tuple[str, ...]:
        return self.status.succeeded.get("warnings", ())

    @property
    def metadata(self) -> dict:
        return self.status.succeeded.get("metadata") or {}

    def level(self, name: str = "full") -> nib.Nifti1Image:
        return nib.load(str(self.storage.kept[f"{name}.nii.gz"]))


def run_nifti(tmp_path: Path, source: Path, value_kind: str = "auto", status=None) -> PipelineRun:
    from processing.infrastructure.dicom.simpleitk_volume_processor import SimpleItkVolumeProcessor
    from processing.infrastructure.dicom.simpleitk_volume_serializer import (
        SimpleItkVolumeSerializer,
    )
    from processing.jobs import _process_nifti

    status, storage = status or FakeStatus(), MapStorage({"in/" + source.name: source}, tmp_path)
    _process_nifti(status, SimpleItkVolumeProcessor(), storage, FakeVolumes(),
                   SimpleItkVolumeSerializer(), STUDY, "in/" + source.name, value_kind)
    return PipelineRun(status, storage)


def run_raw(tmp_path: Path, source: Path, dims_zyx, dtype, spacing_zyx, status=None,
            **kwargs) -> PipelineRun:
    from processing.infrastructure.dicom.simpleitk_volume_serializer import (
        SimpleItkVolumeSerializer,
    )
    from processing.jobs import _process_raw_volume

    status, storage = status or FakeStatus(), MapStorage({"in/v.raw": source}, tmp_path)
    _process_raw_volume(status, storage, FakeVolumes(), SimpleItkVolumeSerializer(), STUDY,
                        "in/v.raw", list(dims_zyx), dtype, list(spacing_zyx), **kwargs)
    return PipelineRun(status, storage)


def run_dicom(tmp_path: Path, folder: Path, status=None) -> PipelineRun:
    from processing.infrastructure.dicom.simpleitk_volume_processor import SimpleItkVolumeProcessor
    from processing.infrastructure.dicom.simpleitk_volume_serializer import (
        SimpleItkVolumeSerializer,
    )
    from processing.jobs import _process_study

    files = sorted(p for p in require(folder).iterdir() if p.is_file())
    sources = {f"in/{p.name}": p for p in files}
    status, storage = status or FakeStatus(), MapStorage(sources, tmp_path)
    _process_study(status, SimpleItkVolumeProcessor(), storage, FakeVolumes(),
                   SimpleItkVolumeSerializer(), STUDY, list(sources))
    return PipelineRun(status, storage)


def expect_rejection(runner, *args, match: str, **kwargs) -> FakeStatus:
    """La canalizacion debe fallar con ValueError, marcar el estudio como fallido y no
    subir resultados."""
    status = FakeStatus()
    with pytest.raises(ValueError, match=match):
        runner(*args, status=status, **kwargs)
    assert status.failed, "el estudio no quedo marcado como fallido"
    assert not status.succeeded, "un estudio rechazado no debe marcarse como exitoso"
    return status


# --- comparacion en coordenadas del mundo (RAS, mm) ---------------------------------------


def value_at(img_data: np.ndarray, affine: np.ndarray, xyz_ras) -> float | None:
    """Valor del voxel mas cercano al punto RAS (None si cae fuera del volumen)."""
    ijk = np.rint(np.linalg.inv(affine) @ np.append(np.asarray(xyz_ras, float), 1.0))[:3].astype(int)
    if np.any(ijk < 0) or np.any(ijk >= np.array(img_data.shape[:3])):
        return None
    return float(img_data[tuple(ijk)])


def homogeneous_points(ref_data: np.ndarray, ref_affine: np.ndarray, n: int, seed: int = 20261205):
    """Puntos del mundo cuyo vecindario 3x3x3 en la referencia es constante: ahi el
    remuestreo lineal no puede cambiar el valor, asi que la salida debe coincidir."""
    rng = np.random.default_rng(seed)
    shape = np.array(ref_data.shape[:3])
    points, tries = [], 0
    while len(points) < n and tries < n * 200:
        tries += 1
        ijk = rng.integers(2, shape - 2)
        block = ref_data[ijk[0] - 1:ijk[0] + 2, ijk[1] - 1:ijk[1] + 2, ijk[2] - 1:ijk[2] + 2]
        if np.ptp(block) == 0:
            points.append((ref_affine[:3, :3] @ ijk + ref_affine[:3, 3], float(ref_data[tuple(ijk)])))
    return points


def compare_world(out: nib.Nifti1Image, ref_data: np.ndarray, ref_affine: np.ndarray, n: int = 300):
    """Max. diferencia y cantidad de puntos comparados entre la salida y la referencia."""
    out_data = np.asarray(out.dataobj, dtype=np.float64)
    diffs = []
    for xyz, expected in homogeneous_points(ref_data, ref_affine, n):
        got = value_at(out_data, out.affine, xyz)
        if got is not None:
            diffs.append(abs(got - expected))
    return (max(diffs) if diffs else float("inf")), len(diffs)


def physical_box(affine: np.ndarray, shape) -> tuple[np.ndarray, np.ndarray]:
    """Caja del mundo cubierta por los BORDES de los voxeles."""
    corners = np.array([[i, j, k] for i in (-0.5, shape[0] - 0.5) for j in (-0.5, shape[1] - 0.5)
                        for k in (-0.5, shape[2] - 0.5)])
    world = corners @ affine[:3, :3].T + affine[:3, 3]
    return world.min(axis=0), world.max(axis=0)
