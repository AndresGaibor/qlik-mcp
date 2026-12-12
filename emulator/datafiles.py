"""Archivos de la conexión DataFiles: resolver metadatos y descargar, sin escribir en el tenant.

La API publica los metadatos de un data file (`v1/data-files`), no su contenido. La ruta de
descarga no está medida: en el tenant las cuatro rutas REST probadas devolvieron 404 y no había
sesión de Chrome disponible. Por eso `DOWNLOAD_NEEDS_BROWSER` es verdadero y `DOWNLOAD_ROUTE` está
vacía: `download` lo dice con `NecesitaNavegador` en vez de inventar una ruta. Cuando se mida una
ruta REST, se pone en `DOWNLOAD_ROUTE` (plantilla con `{id}`) y se apaga `DOWNLOAD_NEEDS_BROWSER`.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Protocol

from .bridge import BridgeError, valid_id
from .jsonio import Objeto

# Ruta de descarga medida, con `{id}`. Vacía mientras no esté medida (ver docstring del módulo).
DOWNLOAD_ROUTE: str = ""
# Verdadero: la descarga requiere la pestaña de Qlik Cloud (no hay ruta REST medida). No es Final a
# propósito: mypy daría por inalcanzable el resto de `download` y las pruebas lo cambian.
DOWNLOAD_NEEDS_BROWSER: bool = True
MAX_MB: int = int(os.environ.get("DFEMU_MAX_DOWNLOAD_MB", "1024"))

UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


class NecesitaNavegador(BridgeError):
    """La descarga solo es posible desde la pestaña de Qlik Cloud abierta en Chrome."""


class Tenant(Protocol):
    """Lo que este módulo necesita del `Bridge`: lectura y descarga (`Bridge` lo cumple)."""

    def get(self, path: str, query: dict | None = None) -> Any: ...

    def download(self, path: str, dest: str, query: dict | None = None) -> None: ...


def _objeto(valor: object, origen: str) -> Objeto:
    if not isinstance(valor, dict):
        raise BridgeError(f"respuesta sin datos válidos de {origen}")
    return valor


def resolve(bridge: Tenant, conexion: str, file: str, folder: str = "") -> Objeto:
    """Metadatos de un archivo por id (UUID) o por nombre exacto dentro de la conexión.

    `conexion` es el id de la conexión DataFiles del espacio (`Remote.datafiles_connection`).
    Por nombre: cero coincidencias o más de una son error; el segundo caso lista los candidatos.
    """
    if not file:
        raise BridgeError("falta el nombre o el id del archivo")
    if UUID.fullmatch(file):
        return _objeto(bridge.get(f"v1/data-files/{file}"), "v1/data-files")
    consulta = {"connectionId": conexion, "name": file}
    if folder:
        consulta["folderPath"] = folder
    listado = bridge.get("v1/data-files", consulta)
    if not isinstance(listado, list):
        raise BridgeError("respuesta sin datos válidos de v1/data-files")
    coincidencias = [m for m in listado if isinstance(m, dict) and m.get("name") == file]
    if not coincidencias:
        donde = f" en `{folder}`" if folder else ""
        raise BridgeError(f"no hay ningún archivo llamado `{file}`{donde}")
    if len(coincidencias) > 1:
        candidatos = ", ".join(f"{m.get('folderPath') or ''}{file} id={m.get('id')}" for m in coincidencias)
        raise BridgeError(f"hay {len(coincidencias)} archivos llamados `{file}`; indica la carpeta: {candidatos}")
    return _objeto(coincidencias[0], "v1/data-files")


def _nombre_local(meta: Objeto) -> str:
    """Nombre seguro para `dest_dir`: sin separadores, sin puntos iniciales (`..` no sale de la carpeta)."""
    nombre = meta.get("name")
    if not isinstance(nombre, str) or not nombre:
        raise BridgeError("el archivo no trae nombre")
    base = re.split(r"[\\/]", nombre)[-1]
    local = re.sub(r"[^A-Za-z0-9._-]+", "_", base).lstrip(".")
    if not local:
        raise BridgeError("nombre de archivo no utilizable")
    return local


def download(bridge: Tenant, meta: Objeto, dest_dir: str | Path) -> Path:
    """Descarga el archivo a `dest_dir` (sobrescribe el de igual nombre). Devuelve la ruta.

    El tamaño se comprueba antes de cualquier petición. Sin ruta medida lanza `NecesitaNavegador`.
    """
    nombre = _nombre_local(meta)
    tamano = meta.get("size")
    if isinstance(tamano, int) and tamano > MAX_MB * 1024 * 1024:
        raise BridgeError(f"`{nombre}` pesa {tamano} bytes: supera el máximo de {MAX_MB} MB (DFEMU_MAX_DOWNLOAD_MB)")
    if DOWNLOAD_NEEDS_BROWSER:
        raise NecesitaNavegador(
            f"la descarga de `{nombre}` necesita la pestaña de Qlik Cloud abierta: la ruta de la API no está medida"
        )
    identificador = meta.get("id")
    if not valid_id(identificador):
        raise BridgeError("el archivo no trae un id válido")
    destino = Path(dest_dir) / nombre
    destino.parent.mkdir(parents=True, exist_ok=True)
    bridge.download(DOWNLOAD_ROUTE.format(id=identificador), str(destino))
    return destino
