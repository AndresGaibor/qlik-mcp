"""Data Flow -> Impala sin que el usuario escriba esquemas, SQL ni rutas.

Lo que sale de un Data Flow son los `STORE ... INTO [lib://...]` de su script. Este módulo los lee, propone una tabla
por archivo y elige la conexión de Impala; el tipo de cada columna lo mide el escritor (`impala.writer_script`) al
ejecutarse. No toca el tenant: `mcp.Tools.pipeline_create` lo usa para armar la automatización.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath
from typing import Any

from . import impala, policy

_STORE = re.compile(r"\bSTORE\b[^;]*?\bINTO\s+\[(lib://[^\]]+)\]", re.IGNORECASE | re.DOTALL)


def stores(script: str) -> list[str]:
    """Rutas `lib://` de los `STORE ... INTO [...]` de un script, sin repetir y sin comentarios `//`."""
    sin_comentarios = re.sub(r"(?m)^\s*//.*$", "", script)
    vistas: list[str] = []
    for m in _STORE.finditer(sin_comentarios):
        ruta = m.group(1).strip()
        if PurePosixPath(ruta).suffix.lower() in impala.FORMATOS_ESCRITOR and ruta not in vistas:
            vistas.append(ruta)
    return vistas


def table_for(path: str, prefixes: Iterable[str] | None = None) -> str:
    """Nombre de tabla de Impala derivado del archivo: minúsculas, sin acentos ni símbolos y con el prefijo permitido."""
    pref = tuple(prefixes or policy.load().prefixes)
    stem = impala.normaliza(PurePosixPath(path).stem)
    return stem if stem.startswith(pref[0]) else f"{pref[0]}{stem}"


def automation_name(flow_name: str, prefixes: Iterable[str] | None = None) -> str:
    """Nombre de la automatización de un Data Flow: `<tabla derivada del flujo>_a_impala`."""
    return f"{table_for(flow_name, prefixes)}_a_impala"


def plan(script: str, table: str | Mapping[str, str] = "", mode: str = "replace",
         database: str = "default") -> list[dict[str, str]]:
    """Un destino de Impala por cada archivo que el flujo escribe: `{table, source, mode, database}`.

    `table` opcional: un nombre (solo si el flujo escribe un archivo) o `{archivo_sin_extension: tabla}` para
    cambiar el nombre propuesto de alguno.
    """
    rutas = stores(script)
    if not rutas:
        raise ValueError("el flujo no escribe ningún archivo (STORE ... INTO [lib://...]); añade un destino de archivo")
    if mode not in impala.MODES:
        raise ValueError(f"modo no válido: {mode} (usa {', '.join(impala.MODES)})")
    if isinstance(table, str) and table and len(rutas) > 1:
        raise ValueError(f"el flujo escribe {len(rutas)} archivos: pasa `tables` como {{archivo: tabla}} o déjalo vacío")
    destinos = []
    for ruta in rutas:
        stem = PurePosixPath(ruta).stem
        nombre = table if isinstance(table, str) and table else (table.get(stem, "") if isinstance(table, Mapping) else "")
        destinos.append({"table": nombre or table_for(ruta), "source": ruta, "mode": mode, "database": database})
    vistas: set[str] = set()
    for d in destinos:
        if d["table"] in vistas:
            raise ValueError(f"dos archivos van a la misma tabla `{d['table']}`: renombra con `tables`")
        vistas.add(d["table"])
    return destinos


def impala_connection(conexiones: Iterable[Mapping[str, Any]], espacios: Mapping[str, str], nombre: str = "") -> str:
    """Referencia `Espacio:Nombre` de la conexión Impala; con varias hay que decir cuál (`nombre`)."""
    candidatas = [c for c in conexiones if c.get("datasourceID") == "impala"]
    if nombre:
        elegidas = [c for c in candidatas if str(c.get("qName")) == nombre or nombre.endswith(f":{c.get('qName')}")]
        candidatas = elegidas
    if not candidatas:
        raise ValueError("no hay una conexión de Impala visible (pide que la compartan con el espacio o pasa `connection`)")
    if len(candidatas) > 1:
        lista = ", ".join(sorted(f"{espacios.get(str(c.get('space')), '?')}:{c.get('qName')}" for c in candidatas))
        raise ValueError(f"hay varias conexiones de Impala; elige una con `connection`: {lista}")
    c = candidatas[0]
    return f"{espacios.get(str(c.get('space')), str(c.get('space')))}:{c['qName']}"
