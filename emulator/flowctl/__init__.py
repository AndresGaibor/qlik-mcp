"""`dfemu flow`: control de flujos del tenant pensado para agentes, via Chrome.

Salida compacta, copia de seguridad antes de cada escritura y sin API key. Las escrituras
exigen --apply. Detalle en docs/banco-de-pruebas/03-control-de-flujos.md."""
from __future__ import annotations

import subprocess  # noqa: F401 - las pruebas parchean flowctl.subprocess.run
from ..bridge import ROOT  # noqa: F401 - lo usan scripts/ui_probe.py y docs
from .config import SESSION, BACKUPS, MAX_STALE_PUTS, UUID, APP_ID, PROCESSORS
from .browser import FlowError, _JS, run_js, call
from .recording import _CAPTURE_START, _CAPTURE_DUMP, capture_summary, capture_cdp, INTERESANTES, capture_adopt, capture
from .graph import _allowed_names, check_writable, find_node, _handle, _edge, REQ_IN, _ref_handle, add_node, merge, set_node, add_source_node, target_node, connect, remove_node, _cfg, render
from .tenant import resolve, backup, push, _json, run, main

__all__ = [
    "APP_ID",
    "BACKUPS",
    "INTERESANTES",
    "MAX_STALE_PUTS",
    "PROCESSORS",
    "REQ_IN",
    "SESSION",
    "UUID",
    "_CAPTURE_DUMP",
    "_CAPTURE_START",
    "_JS",
    "FlowError",
    "_allowed_names",
    "_cfg",
    "_edge",
    "_handle",
    "_json",
    "_ref_handle",
    "add_node",
    "add_source_node",
    "backup",
    "call",
    "capture",
    "capture_adopt",
    "capture_cdp",
    "capture_summary",
    "check_writable",
    "connect",
    "find_node",
    "main",
    "merge",
    "push",
    "remove_node",
    "render",
    "resolve",
    "run",
    "run_js",
    "set_node",
    "target_node",
]
