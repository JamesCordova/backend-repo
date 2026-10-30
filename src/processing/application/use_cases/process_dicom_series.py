from dataclasses import dataclass
from pathlib import Path

from processing.application.ports.volume_processor import VolumeProcessor
from processing.domain.entities import Volume

# LOD (niveles de detalle, seccion 2 del documento de arquitectura): "preview"
# a un espaciado mas grueso (menos voxeles, carga casi instantanea) y "full"
# a resolucion completa, on-demand. El nombre es el detail_level que se
# registra despues en la tabla volumes (seccion 21).
DEFAULT_DETAIL_LEVELS: dict[str, float] = {"preview": 4.0, "full": 1.0}


@dataclass(frozen=True, slots=True)
class ProcessDicomSeriesInput:
    dicom_paths: list[Path]
    # detail_level -> target_spacing_mm. Un solo elemento tambien es valido
    # (ej. {"full": 1.0}) si algun caso de uso no necesita preview.
    detail_levels: dict[str, float] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.detail_levels is None:
            object.__setattr__(self, "detail_levels", dict(DEFAULT_DETAIL_LEVELS))


class ProcessDicomSeries:
    """Orquesta el pipeline de la seccion 2 del documento de arquitectura:
    ingesta (con validacion, ver SimpleItkVolumeProcessor.load_series) ->
    resampling isotropico y reorientacion, una vez por nivel de detalle.

    Ya no se recorta ni se normaliza la ventana de Hounsfield (plan E.1): el
    volumen queda en HU reales y se guarda como int16; el contraste lo aplica el
    shader del frontend (RF06). La carga se hace una sola vez (es el costo mayor);
    solo el remuestreo se repite por nivel.
    """

    def __init__(self, processor: VolumeProcessor) -> None:
        self._processor = processor

    def execute(self, data: ProcessDicomSeriesInput) -> dict[str, Volume]:
        raw = self._processor.load_series(data.dicom_paths)
        return {
            detail_level: self._processor.resample_to_isotropic(raw, spacing_mm)
            for detail_level, spacing_mm in data.detail_levels.items()
        }
