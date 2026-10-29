from dataclasses import dataclass
from pathlib import Path

import nibabel as nib
import numpy as np
import pydicom
import SimpleITK as sitk

from processing.application.ports.volume_processor import VolumeProcessor
from processing.domain.entities import Volume

# Valor fuera del volumen original al reorientar/remuestrear: aire en HU, 0 en escala
# normalizada (antes era siempre 0, que en HU es agua y dejaba un borde gris).
_AIR_HU = -1024.0

# Tope de voxeles por nivel remuestreado (~0,8 GB en float32): 3 veces la clase "grande"
# de la tesis (6e7). Protege al proceso de procesamiento de cabeceras con unidades absurdas.
MAX_OUTPUT_VOXELS = 2e8

# Tolerancia relativa para considerar uniforme la separacion entre cortes (plan E.3).
_SPACING_TOLERANCE = 0.01


@dataclass(frozen=True, slots=True)
class _SliceHeader:
    path: Path
    series_uid: str
    modality: str
    position: float  # ImagePositionPatient proyectada sobre la normal
    ipp: tuple[float, float, float]
    iop: tuple[float, ...]


class SimpleItkVolumeProcessor(VolumeProcessor):
    def load_series(self, dicom_paths: list[Path]) -> Volume:
        """Lee una serie DICOM ya validada (plan E.3):

        - una sola serie (SeriesInstanceUID) y modalidad CT, si no se rechaza;
        - cortes ordenados por posicion, no por nombre de archivo (las exportaciones
          reales, ej. TCIA, no estan en orden espacial);
        - cortes duplicados -> rechazo; separacion no uniforme o cortes faltantes ->
          se remuestrea a separacion uniforme y se registra una advertencia.

        sitk.ImageSeriesReader aplica RescaleSlope/RescaleIntercept: el resultado ya
        viene en Hounsfield units."""
        headers = _read_headers(dicom_paths)
        _validate_series(headers)
        if headers[0].iop is None:
            # Sin geometria no hay como ordenar: se respeta el orden recibido.
            reader = sitk.ImageSeriesReader()
            reader.SetFileNames([str(h.path) for h in headers])
            return _image_to_volume(reader.Execute())

        headers = sorted(headers, key=lambda h: h.position)
        positions = np.array([h.position for h in headers])
        gaps = np.diff(positions)
        warnings: list[str] = []

        if len(headers) > 1:
            step = float(np.median(gaps))
            duplicated = np.nonzero(gaps < max(1e-3, step * _SPACING_TOLERANCE))[0]
            if len(duplicated):
                where = ", ".join(f"{positions[i]:.2f} mm" for i in duplicated[:5])
                raise ValueError(f"La serie tiene cortes duplicados (misma posicion: {where})")

        reader = sitk.ImageSeriesReader()
        reader.SetFileNames([str(h.path) for h in headers])
        image = reader.Execute()

        if len(headers) > 1 and np.max(np.abs(gaps - step)) > step * _SPACING_TOLERANCE:
            missing = int(sum(round(g / step) - 1 for g in gaps if g > 1.5 * step))
            detail = (f"faltan {missing} corte(s)" if missing
                      else "separacion entre cortes no uniforme")
            # Paso uniforme lo mas cercano a la mediana que cubra EXACTAMENTE la
            # extension de la serie (sin extrapolar mas alla del ultimo corte).
            extent = float(positions[-1] - positions[0])
            intervals = max(1, round(extent / step))
            uniform_step = extent / intervals
            warnings.append(
                f"{detail} (separacion de {gaps.min():.3f} a {gaps.max():.3f} mm); "
                f"se remuestreo a {uniform_step:.3f} mm uniforme"
            )
            image = _resample_slices_uniform(image, headers, positions, uniform_step, intervals + 1)

        volume = _image_to_volume(image)
        return Volume(
            pixel_array=volume.pixel_array, spacing=volume.spacing, direction=volume.direction,
            origin=volume.origin, value_kind="hu", warnings=tuple(warnings),
        )

    def load_nifti(self, path: Path) -> Volume:
        """Lee y valida un NIfTI (.nii / .nii.gz) con nibabel (plan E.5).

        SimpleITK no sirve para validar: acepta en silencio una cabecera con la firma
        danada o un .nii.gz truncado (verificado con los fantasmas de CP-F02), y con
        un 4D real se quedo colgado. nibabel valida la firma y el tamano, aplica
        scl_slope/scl_inter y, en un 4D, lee SOLO el primer volumen (decision
        2026-11-28: el visor solo acelera volumenes estaticos), con advertencia.
        La afin RAS se pasa a la geometria LPS de ITK para el resto del pipeline."""
        try:
            image = nib.load(str(path))
        except Exception as exc:  # nibabel lanza varios tipos segun el defecto
            # Sin el texto de nibabel: incluye la ruta temporal del servidor.
            raise ValueError(
                "NIfTI invalido o danado: la firma o la cabecera no se reconocen"
            ) from exc
        if not isinstance(image, (nib.Nifti1Image, nib.Nifti2Image)):
            raise ValueError("El archivo no es un NIfTI (firma invalida)")  # noqa: TRY004 (dato invalido, no error de tipo)

        warnings: list[str] = []
        shape = image.shape
        try:
            if len(shape) == 4:
                warnings.append(f"NIfTI 4D con {shape[3]} volumenes: se proceso solo el primero")
                data = np.asarray(image.dataobj[..., 0], dtype=np.float32)
            elif len(shape) == 3:
                data = np.asarray(image.dataobj, dtype=np.float32)
            else:
                raise ValueError(f"NIfTI de {len(shape)} dimensiones: se esperaban 3 (o 4)")
        except ValueError:
            raise
        except Exception as exc:  # EOFError, OSError, zlib.error...
            raise ValueError(
                f"NIfTI truncado o danado: los datos no coinciden con la cabecera ({exc})"
            ) from exc
        if not np.all(np.isfinite(data)):
            raise ValueError("El NIfTI contiene valores NaN o infinitos")

        unit = image.header.get_xyzt_units()[0]
        to_mm = {"meter": 1000.0, "micron": 1e-3}.get(unit, 1.0)
        affine_lps = np.diag([-1.0, -1.0, 1.0, 1.0]) @ image.affine
        matrix = affine_lps[:3, :3] * to_mm
        spacing_xyz = np.linalg.norm(matrix, axis=0)
        if np.any(spacing_xyz <= 0):
            raise ValueError(f"Espaciado invalido en la cabecera: {spacing_xyz.tolist()}")
        direction = matrix / spacing_xyz
        return Volume(
            pixel_array=np.ascontiguousarray(data.transpose(2, 1, 0)),  # (i, j, k) -> (z, y, x)
            spacing=tuple(float(v) for v in spacing_xyz[::-1]),
            direction=tuple(float(v) for v in direction.ravel()),
            origin=tuple(float(v) for v in affine_lps[:3, 3] * to_mm),
            value_kind="hu",
            warnings=tuple(warnings),
        )

    def resample_to_isotropic(self, volume: Volume, target_spacing_mm: float) -> Volume:
        """Remuestreo isotropico y, en el MISMO Resample, reorientacion a la grilla
        canonica (plan E.2): direccion identidad en el espacio LPS de ITK (x -> L,
        y -> P, z -> S), cubriendo la caja fisica del volumen de entrada. Asi el
        frontend recibe siempre un volumen alineado a los ejes, se haya adquirido
        en axial, coronal, sagital u oblicuo (gantry tilt), sin interpretar la afin.
        Para una entrada ya canonica (RAW, DICOM axial estandar) el tamano es el
        mismo que antes: round(size * spacing / nuevo_spacing)."""
        image = volume_to_image(volume)
        size = np.array(image.GetSize())

        # Caja fisica de los BORDES de los voxeles (indices -0.5 y size - 0.5).
        corners = []
        for cx in (-0.5, size[0] - 0.5):
            for cy in (-0.5, size[1] - 0.5):
                for cz in (-0.5, size[2] - 0.5):
                    corners.append(image.TransformContinuousIndexToPhysicalPoint((cx, cy, cz)))
        corners = np.array(corners)
        low, high = corners.min(axis=0), corners.max(axis=0)

        new_spacing = (target_spacing_mm, target_spacing_mm, target_spacing_mm)
        new_size = [max(1, round(float(e) / target_spacing_mm)) for e in high - low]
        voxels = float(np.prod(new_size))
        if voxels > MAX_OUTPUT_VOXELS:
            # Sin este limite, una cabecera con unidades raras (ej. el NIfTI de humo de
            # los demos: voxel de 40 "unidades desconocidas" -> cubo de 2 m) pedia 8e9
            # voxeles y el sistema operativo mataba el proceso de procesamiento.
            raise ValueError(
                f"el volumen a {target_spacing_mm:g} mm tendria {new_size[0]}x{new_size[1]}x"
                f"{new_size[2]} voxeles ({voxels:.1e}); revisa el espaciado y las unidades "
                f"de la cabecera (extension {', '.join(f'{e:.0f}' for e in high - low)} mm)"
            )
        new_origin = tuple(float(v) for v in low + target_spacing_mm / 2)
        outside = _AIR_HU if volume.value_kind == "hu" else 0.0

        resampled = sitk.Resample(
            image,
            new_size,
            sitk.Transform(),
            sitk.sitkLinear,
            new_origin,
            new_spacing,
            (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0),
            outside,
            sitk.sitkFloat32,
        )
        result = _image_to_volume(resampled)
        return Volume(
            pixel_array=result.pixel_array, spacing=result.spacing, direction=result.direction,
            origin=result.origin, value_kind=volume.value_kind, warnings=volume.warnings,
        )


def _read_headers(dicom_paths: list[Path]) -> list[_SliceHeader]:
    headers = []
    for path in dicom_paths:
        ds = pydicom.dcmread(str(path), stop_before_pixels=True)
        iop = tuple(float(v) for v in ds.ImageOrientationPatient) \
            if "ImageOrientationPatient" in ds else None
        ipp = tuple(float(v) for v in ds.ImagePositionPatient) \
            if "ImagePositionPatient" in ds else None
        position = 0.0
        if iop is not None and ipp is not None:
            normal = np.cross(iop[:3], iop[3:])
            position = float(np.dot(ipp, normal))
        else:
            iop = None
        headers.append(_SliceHeader(
            path=path, series_uid=str(ds.get("SeriesInstanceUID", "")),
            modality=str(ds.get("Modality", "")), position=position, ipp=ipp, iop=iop,
        ))
    if not headers:
        raise ValueError("No se recibio ningun archivo DICOM")
    if any(h.iop is None for h in headers):
        headers = [_SliceHeader(h.path, h.series_uid, h.modality, 0.0, h.ipp, None)
                   for h in headers]
    return headers


def _validate_series(headers: list[_SliceHeader]) -> None:
    counts: dict[str, int] = {}
    for h in headers:
        counts[h.series_uid] = counts.get(h.series_uid, 0) + 1
    if len(counts) > 1:
        listing = "; ".join(f"{uid or '(sin UID)'}: {n} cortes" for uid, n in counts.items())
        raise ValueError(f"Se subieron {len(counts)} series distintas, sube una sola ({listing})")
    modalities = {h.modality for h in headers}
    if modalities != {"CT"}:
        raise ValueError(
            f"La serie no es de tomografia computarizada (Modality={', '.join(sorted(modalities))})"
        )


def _resample_slices_uniform(
    image: sitk.Image, headers: list[_SliceHeader], positions: np.ndarray, step: float,
    count: int,
) -> sitk.Image:
    """Interpolacion lineal entre cortes vecinos sobre una grilla uniforme de paso
    `step` a lo largo de la normal; la geometria (origen y direccion) sale del IOP y
    del IPP del primer corte, no de lo que infirio ITK con espaciado irregular."""
    array = sitk.GetArrayFromImage(image).astype(np.float32)  # (k, filas, columnas)
    targets = positions[0] + step * np.arange(count)
    frac = np.interp(targets, positions, np.arange(len(positions)))
    lower = np.clip(np.floor(frac).astype(int), 0, len(positions) - 1)
    upper = np.clip(lower + 1, 0, len(positions) - 1)
    weight = (frac - lower).astype(np.float32)[:, None, None]
    uniform = array[lower] * (1 - weight) + array[upper] * weight

    out = sitk.GetImageFromArray(uniform)
    sx, sy, _ = image.GetSpacing()
    out.SetSpacing((sx, sy, step))
    iop = np.array(headers[0].iop)
    row, col = iop[:3], iop[3:]
    normal = np.cross(row, col)
    out.SetDirection(tuple(float(v) for v in np.column_stack([row, col, normal]).ravel()))
    out.SetOrigin(headers[0].ipp)
    return out


def _image_to_volume(image: sitk.Image) -> Volume:
    array = sitk.GetArrayFromImage(image)  # shape (z, y, x)
    sx, sy, sz = image.GetSpacing()  # SimpleITK da (x, y, z)
    return Volume(
        pixel_array=array,
        spacing=(sz, sy, sx),
        direction=tuple(float(v) for v in image.GetDirection()),
        origin=tuple(float(v) for v in image.GetOrigin()),
    )


def volume_to_image(volume: Volume) -> sitk.Image:
    """Publica (sin "_") a proposito -- tambien la reusa
    infrastructure/dicom/simpleitk_volume_serializer.py para escribir NIfTI,
    sin duplicar la conversion de ejes/spacing."""
    image = sitk.GetImageFromArray(volume.pixel_array)  # espera (z, y, x)
    sz, sy, sx = volume.spacing
    image.SetSpacing((sx, sy, sz))  # SimpleITK espera (x, y, z)
    image.SetDirection(volume.direction)
    image.SetOrigin(volume.origin)
    return image
