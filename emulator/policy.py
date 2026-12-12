"""Política de escritura: qué espacios y nombres puede tocar dfemu en el tenant.

Por omisión solo el espacio de pruebas (`DFEMU_SPACE_ID`) y los objetos `emu_`. El usuario amplía la
lista en `dfemu.local.json` (ignorado por git) con `write_spaces` (ids de espacio) y `write_prefixes`
(prefijos de nombre). El archivo se lee en cada llamada: un cambio vale sin reiniciar el servidor MCP.
Un archivo que falta o está roto da solo los valores por omisión.

Este módulo no importa `bridge` (que lo importa a él): `SafetyError` vive aquí y `bridge` lo reexporta.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from . import jsonio

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT_DIR, "dfemu.local.json")
DEFAULT_PREFIX = "emu_"
_SIN_ESPACIO = "000000000000000000000000"
# Caracteres que Qlik interpreta dentro de una ruta lib:// (variables, corchetes, separadores). Un prefijo con
# ellos podría expandirse al ejecutar o salir de la carpeta: se ignora.
_PROHIBIDOS = frozenset("$[]/\\")


class SafetyError(Exception):
    """Operación fuera de la política de escritura o no permitida por el Bridge."""


@dataclass(frozen=True)
class Policy:
    spaces: frozenset[str]
    prefixes: tuple[str, ...]

    def writable(self, name: object, space_id: object) -> bool:
        """`True` si el objeto tiene nombre de texto con un prefijo permitido y está en un espacio permitido."""
        return (isinstance(name, str) and isinstance(space_id, str)
                and name.startswith(self.prefixes) and space_id in self.spaces)

    def describe(self) -> str:
        return f"espacios: {len(self.spaces)} (sandbox incluido); prefijos: {', '.join(self.prefixes)}"


def _textos(datos: jsonio.Objeto, clave: str, avisos: list[str]) -> list[str]:
    """Entradas de texto de una lista del JSON; lo vacío, lo que no es texto o lo peligroso se ignora y se avisa."""
    valor = datos.get(clave, [])
    if not isinstance(valor, list):
        avisos.append(f"{clave} no es una lista: se ignora")
        return []
    limpias: list[str] = []
    for item in valor:
        texto = item.strip() if isinstance(item, str) else ""
        if not texto or _PROHIBIDOS.intersection(texto):
            avisos.append(f"{clave}: entrada vacía o no válida ignorada")
            continue
        limpias.append(texto)
    return limpias


def _leer(config: str) -> tuple[Policy, list[str]]:
    """La política y los avisos de las entradas ignoradas (sin mostrar sus valores)."""
    try:
        datos = jsonio.read_object(config)
    except (OSError, ValueError):
        datos = {}
    avisos: list[str] = []
    espacios = {os.environ.get("DFEMU_SPACE_ID", _SIN_ESPACIO), *_textos(datos, "write_spaces", avisos)}
    prefijos = (DEFAULT_PREFIX, *_textos(datos, "write_prefixes", avisos))
    return Policy(frozenset(espacios), prefijos), avisos


def load(config: str | None = None) -> Policy:
    """La política vigente; `config` por omisión es `CONFIG` (se resuelve en cada llamada)."""
    return _leer(CONFIG if config is None else config)[0]


def avisos(config: str | None = None) -> list[str]:
    """Entradas de `dfemu.local.json` que se ignoran (vacías, no textuales o con caracteres de Qlik)."""
    return _leer(CONFIG if config is None else config)[1]


def check(name: str, space_id: str, what: str = "el objeto") -> None:
    pol = load()
    if not pol.writable(name, space_id):
        raise SafetyError(f"{what} `{name}` no es escribible: el nombre debe empezar por "
                          f"{', '.join(pol.prefixes)} y estar en un espacio de write_spaces (dfemu.local.json)")
