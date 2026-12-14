"""Lotes de llamadas en segundo plano."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ...jobs import DEFAULT_PAUSE_MS, Jobs, leer_llamadas
from ..core import Failed
from .base import ToolsBase


class BatchTools(ToolsBase):
    """Lotes de llamadas en segundo plano."""

    def _lotes(self) -> Jobs:
        if self.jobs is None:
            raise Failed("los lotes solo existen dentro de un servidor MCP")
        return self.jobs

    def batch_start(self, calls: list[dict[str, Any]] | None = None, calls_file: str = "",
                    stop_on_error: bool = False, pause_ms: int = DEFAULT_PAUSE_MS) -> str:
        if bool(calls) == bool(calls_file):
            raise Failed("pasa `calls` (lista) o `calls_file` (JSONL): exactamente uno")
        try:
            if calls_file:
                ruta = Path(calls_file)
                calls = leer_llamadas(ruta if ruta.is_absolute() else self.root / ruta)
            return self._lotes().start(calls, stop_on_error, pause_ms)
        except (OSError, ValueError) as e:
            raise Failed(str(e)) from e

    def batch_status(self, job: str, tail: int = 20) -> str:
        try:
            return self._lotes().status(job, tail)
        except ValueError as e:
            raise Failed(str(e)) from e

    def batch_cancel(self, job: str) -> str:
        try:
            return self._lotes().cancel(job)
        except ValueError as e:
            raise Failed(str(e)) from e

    def batch_retry(self, job: str) -> str:
        try:
            return self._lotes().retry(job)
        except ValueError as e:
            raise Failed(str(e)) from e

    def batch_list(self) -> str:
        return self._lotes().list_jobs()
