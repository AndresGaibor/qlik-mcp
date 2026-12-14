"""Punto de entrada del CLI `dfemu`: reparto por subcomando.

Cada subcomando vive en su modulo (`pull`, `translate`, `maintenance`, `remote_ops`) y comparte
con los demas `common` (lectura de JSON, `Bridge`, `Remote` y UTF-8 en la consola). `parser.py`
define los argumentos y `dispatch.py` decide quien atiende cada uno. El paquete reexporta la API
que usaban los imports de antes del reparto (`from emulator.cli import main`).
"""
from __future__ import annotations

from .common import _load_json, _sanitize, make_bridge, utf8_stdout
from .dispatch import _dispatch, main
from .maintenance import _cleanup, _compare, _conservado, _coverage, _marca, _validate
from .parser import build_parser
from .pull import _pull, _validate_remote, _write_pull
from .remote_ops import _reload, _script_node, _task
from .translate import _compare_translation, _read_script, _translate

__all__ = [
    "_cleanup", "_compare", "_compare_translation", "_conservado", "_coverage", "_dispatch",
    "_load_json", "_marca", "_pull", "_read_script", "_reload", "_sanitize", "_script_node",
    "_task", "_translate", "_validate", "_validate_remote", "_write_pull", "build_parser",
    "main", "make_bridge", "utf8_stdout",
]
