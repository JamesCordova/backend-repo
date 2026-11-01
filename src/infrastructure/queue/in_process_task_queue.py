"""Adaptador en proceso del puerto TaskQueue -- reemplaza a CeleryTaskQueue
(que enviaba un mensaje a Redis para que un proceso `worker` aparte lo
consumiera). No hay broker ni un segundo servicio de aplicacion: el
procesamiento pesado corre en el mismo proceso de la API, en un
`ProcessPoolExecutor` (creado una sola vez al arrancar -- ver
interfaces/api/main.py:lifespan) para no bloquear el event loop de uvicorn ni
competir por el GIL con los requests HTTP normales mientras SimpleITK/numpy
procesan un volumen.

Mismo contrato que CeleryTaskQueue: fire-and-forget -- `enqueue_processing`/
`enqueue_raw_processing` someten el trabajo real al pool y retornan de
inmediato, sin esperar el resultado. El progreso se refleja en Postgres
(processing_tasks/studies.status), actualizado por el propio proceso hijo
-- ver processing/jobs.py, que es literalmente el codigo que antes vivia en
worker-repo.
"""

import asyncio
import logging
from collections.abc import Callable
from concurrent.futures import Executor
from concurrent.futures.process import BrokenProcessPool
from typing import Any
from uuid import UUID

from application.ports.task_queue import TaskQueue
from infrastructure.queue.process_pool_holder import ProcessPoolHolder
from processing.jobs import (
    mark_study_crashed,
    run_dicom_processing,
    run_nifti_processing,
    run_raw_volume_processing,
)

logger = logging.getLogger(__name__)


class InProcessTaskQueue(TaskQueue):
    def __init__(self, pool: Executor | ProcessPoolHolder) -> None:
        # Un ProcessPoolHolder (produccion, ver interfaces/api/deps.py) permite
        # reponer el pool si un proceso hijo muere; un Executor directo (tests) no.
        self._holder = pool if isinstance(pool, ProcessPoolHolder) else None
        self._pool = pool.pool if isinstance(pool, ProcessPoolHolder) else pool

    def _current_pool(self) -> Executor:
        return self._holder.pool if self._holder is not None else self._pool

    def _submit(self, func: Callable[..., Any], *args: Any) -> None:
        # Se llama siempre desde dentro de un endpoint async (ver
        # confirm_study_upload.py/confirm_raw_volume_upload.py), asi que
        # siempre hay un loop corriendo -- get_running_loop() nunca falla aca.
        loop = asyncio.get_running_loop()
        pool = self._current_pool()
        try:
            future = loop.run_in_executor(pool, func, *args)
        except BrokenProcessPool:
            if self._holder is None:
                raise
            pool = self._holder.renew(pool)
            future = loop.run_in_executor(pool, func, *args)

        def _log_if_failed(f: "asyncio.Future[Any]") -> None:
            exc = f.exception()
            if exc is None:
                return
            # processing/jobs.py ya llamo a status_repo.mark_failed(...) antes de
            # relanzar la excepcion -- esto es solo para que no quede silenciosa
            # (nadie mas espera este future, a diferencia de un request HTTP).
            logger.error("tarea de procesamiento fallo: %s", exc)
            if isinstance(exc, BrokenProcessPool):
                # El proceso hijo murio de golpe (ej. sin memoria): no llego a
                # marcar el estudio como fallido, y el pool quedo inservible.
                if self._holder is not None:
                    self._holder.renew(pool)
                if args and isinstance(args[0], str):
                    loop.run_in_executor(None, mark_study_crashed, args[0])

        future.add_done_callback(_log_if_failed)

    def enqueue_processing(self, study_id: UUID, dicom_object_keys: list[str]) -> None:
        self._submit(run_dicom_processing, str(study_id), dicom_object_keys)

    def enqueue_raw_processing(
        self,
        study_id: UUID,
        raw_object_key: str,
        dims: list[int],
        dtype: str,
        spacing: list[float],
        value_range: tuple[float, float] | None = None,
        value_kind: str | None = None,
        rescale: tuple[float, float] | None = None,
        byte_order: str = "little",
    ) -> None:
        args: list[Any] = [
            str(study_id),
            raw_object_key,
            dims,
            dtype,
            spacing,
            list(value_range) if value_range is not None else None,
        ]
        # Opciones nuevas (plan E.1/E.4) solo si se usan: sin ellas, la llamada es
        # exactamente la de antes.
        if value_kind is not None or rescale is not None or byte_order != "little":
            args += [value_kind, list(rescale) if rescale is not None else None, byte_order]
        self._submit(run_raw_volume_processing, *args)

    def enqueue_nifti_processing(
        self, study_id: UUID, nifti_object_key: str, value_kind: str = "auto"
    ) -> None:
        self._submit(run_nifti_processing, str(study_id), nifti_object_key, value_kind)
