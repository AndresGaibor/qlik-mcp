"""Utilidades de entrada y salida del CLI, y la unica puerta al tenant.

`common.Remote` y `common.make_bridge` son los nombres que las pruebas sustituyen: todo el
paquete los consulta aqui en tiempo de llamada, para que el parche alcance a cualquier subcomando.
"""
from __future__ import annotations

import re
import unicodedata
from .. import jsonio
from ..bridge import Bridge
from ..remote import Remote
from ..console import utf8_stdout as _utf8_stdout

__all__ = ["Remote", "_load_json", "_sanitize", "make_bridge", "utf8_stdout"]


def _load_json(path: str) -> dict:
    """Lee un JSON del disco (workspace de una automatizacion, conexiones del .dfw)."""
    return jsonio.read_object(path)


def make_bridge(apply: bool) -> Bridge:
    return Bridge(apply=apply)


def _sanitize(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")


def utf8_stdout() -> None:
    """Fuerza UTF-8 en stdout/stderr (ver `emulator.console`); se llama al entrar en el CLI."""
    _utf8_stdout()
