"""Pool de procesos que se repone solo.

Un `ProcessPoolExecutor` queda roto para siempre si uno de sus procesos hijo muere
de golpe (ej. el sistema operativo lo mata por memoria): desde ese momento todo
submit() lanza BrokenProcessPool y ningun estudio mas se procesa hasta reiniciar la
app. Verificado con un NIfTI cuyas unidades pedian 8e9 voxeles. Este contenedor
guarda el pool actual y lo reemplaza por uno nuevo cuando se detecta roto.
"""

from concurrent.futures import ProcessPoolExecutor


class ProcessPoolHolder:
    def __init__(self, max_workers: int | None) -> None:
        self._max_workers = max_workers
        self.pool = ProcessPoolExecutor(max_workers=max_workers)
        self.renewals = 0

    def renew(self, broken: ProcessPoolExecutor) -> ProcessPoolExecutor:
        """Reemplaza el pool si `broken` sigue siendo el actual (idempotente: dos
        tareas que fallan a la vez no crean dos pools)."""
        if self.pool is broken:
            broken.shutdown(wait=False, cancel_futures=True)
            self.pool = ProcessPoolExecutor(max_workers=self._max_workers)
            self.renewals += 1
        return self.pool

    def shutdown(self, wait: bool = True) -> None:
        self.pool.shutdown(wait=wait)
