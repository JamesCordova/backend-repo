from dataclasses import dataclass
from uuid import UUID

from application.errors import (
    MissingUploadedFileError,
    StudyAccessDeniedError,
    StudyNotFoundError,
)
from application.ports.object_storage import ObjectStorage
from application.ports.study_repository import StudyRepository
from application.ports.task_queue import TaskQueue
from application.use_cases.upload_study_file import object_key_for
from domain.entities import Study

_VALUE_KINDS = {"auto", "hu", "normalized"}


@dataclass(frozen=True, slots=True)
class ConfirmNiftiUploadInput:
    study_id: UUID
    filename: str
    requesting_user_id: UUID
    value_kind: str = "auto"


class ConfirmNiftiUpload:
    """Tercer camino de entrada (plan E.5), junto a DICOM y RAW: un NIfTI ya
    trae dims, spacing, orientacion y escala en su cabecera, asi que el cliente
    solo dice como interpretar los valores. La validacion de la cabecera (firma,
    tamano, NIfTI 4D) la hace el procesamiento, que es quien lee el archivo."""

    def __init__(
        self, studies: StudyRepository, storage: ObjectStorage, tasks: TaskQueue
    ) -> None:
        self._studies = studies
        self._storage = storage
        self._tasks = tasks

    async def execute(self, data: ConfirmNiftiUploadInput) -> Study:
        study = await self._studies.get_by_id(data.study_id)
        if study is None:
            raise StudyNotFoundError(data.study_id)
        if study.created_by != data.requesting_user_id:
            raise StudyAccessDeniedError(data.study_id)

        name = data.filename.lower()
        if not name.endswith((".nii", ".nii.gz")):
            raise ValueError(f"se esperaba un archivo .nii o .nii.gz, llego {data.filename!r}")
        if data.value_kind not in _VALUE_KINDS:
            raise ValueError(
                f"value_kind debe ser uno de {sorted(_VALUE_KINDS)}, llego {data.value_kind!r}"
            )

        key = object_key_for(data.study_id, data.filename)
        if not await self._storage.exists(key):
            raise MissingUploadedFileError(key)

        self._tasks.enqueue_nifti_processing(study.id, key, data.value_kind)
        return study
