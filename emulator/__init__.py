"""Carga `dfemu.local.json` (creado por `dfemu setup`) como variables de entorno por omision."""
import json
import os

from . import paths

try:
    with open(paths.home() / "dfemu.local.json", encoding="utf-8") as _fh:
        for _k, _v in json.load(_fh).items():
            os.environ.setdefault(_k, str(_v))
except (OSError, ValueError):
    pass

# La version vive en `_version.py` (un literal) y la lee tambien `pyproject.toml`: una sola fuente.
from ._version import __version__

__all__ = ["__version__"]
