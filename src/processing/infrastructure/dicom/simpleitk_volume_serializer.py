from pathlib import Path

import numpy as np
import SimpleITK as sitk

from processing.application.ports.volume_serializer import VolumeSerializer
from processing.domain.entities import Volume
from processing.infrastructure.dicom.simpleitk_volume_processor import volume_to_image


def output_dtype(volume: Volume) -> str:
    """Formato de salida (plan E.1, decision 2026-11-28): HU reales en int16 (sin
    recortar: el hueso cortical > 1000 HU no se satura, y la mitad de bytes que
    float32); escalas sin unidad conocida en float32 normalizado a [0, 1]."""
    return "int16" if volume.value_kind == "hu" else "float32"


class SimpleItkVolumeSerializer(VolumeSerializer):
    """Escribe el volumen como NIfTI comprimido (.nii.gz) -- formato que ya
    sabe leer el frontend (volume-renderer-ts, via nifti-reader-js), cerrando
    la decision de formato que quedaba pendiente (seccion 20 del documento de
    arquitectura). Reusa SimpleITK, ya una dependencia para leer DICOM, en vez
    de agregar una libreria nueva (ej. nibabel) solo para escribir NIfTI --
    SimpleITK soporta el formato nativamente, sin IO adicional."""

    def save(self, volume: Volume, path: Path) -> None:
        if output_dtype(volume) == "int16":
            data = np.clip(np.rint(volume.pixel_array), -32768, 32767).astype(np.int16)
        else:
            data = volume.pixel_array.astype(np.float32)
        image = volume_to_image(
            Volume(pixel_array=data, spacing=volume.spacing, direction=volume.direction,
                   origin=volume.origin, value_kind=volume.value_kind)
        )
        sitk.WriteImage(image, str(path))
