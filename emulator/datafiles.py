"""Archivos de DataFiles: subida por la CLI y descarga por el motor.

La API no entrega el contenido de un data file (las rutas de descarga probadas dan 404 o 406). Por eso
`download` carga el archivo en una app auxiliar `emu_dl_export`, recarga y lee el resultado por páginas
con `app eval`. Lo que se descarga es el contenido que lee el motor (números, fechas y textos según
Qlik), no los bytes originales del archivo.
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol, TypedDict

import duckdb

from . import oracle, reload
from .bridge import Bridge, BridgeError
from .impala import load_format
from .jsonio import Objeto

if TYPE_CHECKING:
    from .remote import Remote

MAX_MB: int = int(os.environ.get("DFEMU_MAX_DOWNLOAD_MB", "1024"))
MAX_ROWS: int = int(os.environ.get("DFEMU_MAX_EXPORT_ROWS", "200000"))
EXPORT_APP = "emu_dl_export"
PAGE_ROWS = 500  # filas por página al leer la app auxiliar
FORMATOS = ("csv", "parquet")
DIMENSIONES_INTERNAS = ("__rowno", "__page")

UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


class Source(TypedDict, total=False):
    """Origen de una exportación: una ruta `lib://` o una consulta SQL sobre una conexión."""

    lib: str
    sql: str
    connection: str


class ExportResult(NamedTuple):
    path: Path
    rows: int
    columns: list[str]


class Tenant(Protocol):
    """Lo que las lecturas de este módulo necesitan del `Bridge`."""

    def get(self, path: str, query: dict | None = None) -> object: ...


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


def _buscar(bridge: Tenant, conexion: str, name: str) -> Objeto | None:
    """Archivo con ese nombre exacto en la conexión, o None. Más de uno es error."""
    listado = bridge.get("v1/data-files", {"connectionId": conexion, "name": name})
    if not isinstance(listado, list):
        raise BridgeError("respuesta sin datos válidos de v1/data-files")
    coincidencias = [m for m in listado if isinstance(m, dict) and m.get("name") == name]
    if len(coincidencias) > 1:
        raise BridgeError(f"hay {len(coincidencias)} archivos llamados `{name}`; no se puede elegir")
    return coincidencias[0] if coincidencias else None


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


def upload(bridge: Bridge, remote: Remote, local: Path, name: str, space_id: str, overwrite: bool = False) -> Objeto:
    """Sube `local` a DataFiles del espacio con el nombre `name`. Con `overwrite` reemplaza el existente."""
    conexion = remote.datafiles_connection(space_id)
    existente = _buscar(bridge, conexion, name)
    if existente is not None and not overwrite:
        raise ValueError(f"ya existe `{name}`; repite con overwrite=true")
    file_id = str(existente.get("id") or "") if existente is not None else ""
    return _objeto(bridge.upload_datafile(str(local), name, conexion, space_id, file_id), "data-file")


def _nombre_espacio(remote: Remote, sid: str) -> str:
    for espacio in remote.spaces():
        if espacio.get("id") == sid and espacio.get("name"):
            return espacio["name"]
    raise BridgeError("no encuentro el nombre del espacio para la ruta lib://")


def _app_auxiliar(remote: Remote) -> str:
    try:
        return remote.find_app(EXPORT_APP).app_id
    except BridgeError:
        return remote.create_app(EXPORT_APP, remote.space_id(""))


def _script(fuente: Source, limite: int) -> str:
    """Script que carga el origen con `RecNo()`, limita a `limite` filas y numera las páginas."""
    if ("lib" in fuente) == ("sql" in fuente):
        raise ValueError("pasa `lib`, o `sql` con `connection`; no ambos ni ninguno")
    cabecera = ""
    if "lib" in fuente:
        ruta = fuente["lib"]
        if "]" in ruta or "\n" in ruta:
            raise ValueError("ruta lib:// no válida")
        cabecera = ""
        fuente_script = (
            f"[dfemu_src]: LOAD *, RecNo() AS __rowno FROM [{ruta}] ({load_format(ruta)});"
        )
    else:
        sql = fuente.get("sql", "")
        conexion = fuente.get("connection", "")
        if not sql or not conexion:
            raise ValueError("`sql` necesita `connection`")
        if ";" in sql or "'" in conexion or "\n" in conexion:
            raise ValueError("consulta o conexión no válidas para el script de exportación")
        cabecera = f"LIB CONNECT TO '{conexion}';\n"
        fuente_script = (
            f"[dfemu_raw]: SQL {sql};\n"
            "[dfemu_src]: LOAD *, RowNo() AS __rowno RESIDENT dfemu_raw;\n"
            "DROP TABLE dfemu_raw;"
        )
    return (
        "// dfemu:export v1\n"
        f"{cabecera}"
        f"{fuente_script}\n"
        f"[dfemu_export]: LOAD *, Ceil(__rowno / {PAGE_ROWS}) AS __page RESIDENT dfemu_src "
        f"WHERE __rowno <= {limite};\n"
        "DROP TABLE dfemu_src;\n"
    )


def _matriz(salida: str) -> list[Any]:
    """Filas de la matriz de `app eval --json` (cada fila es la lista de celdas)."""
    try:
        filas = json.loads(salida)[0]["qMatrix"]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise BridgeError("respuesta de eval no reconocida") from e
    if not isinstance(filas, list):
        raise BridgeError("respuesta de eval no reconocida")
    return filas


def _texto(celda: object) -> str:
    """Texto que muestra el motor para una celda. El `-` del motor es nulo y se devuelve vacío."""
    if not isinstance(celda, dict):
        raise BridgeError("celda de eval no reconocida")
    texto = celda.get("qText")
    if not isinstance(texto, str) or texto == "-":
        return ""
    return texto


def _leer_paginas(bridge: Bridge, app: str, campos: list[str], total: int) -> dict[int, list[str]]:
    """Lee páginas de la app auxiliar; reduce columnas si QIX trunca una matriz ancha."""
    registros: dict[int, list[str]] = {}
    tamano_bloque = len(campos)

    def consultar(pagina: int, columnas: list[str]) -> list[Any]:
        salida = bridge.cli_read(
            ["app", "eval", "--app", app, *[f"Only([{c}])" for c in columnas],
             "by", "__rowno", "where", "__page", "is", str(pagina), "--rows", str(PAGE_ROWS), "--json"]
        )
        return _matriz(salida)

    def incorporar(matriz: list[Any], inicio: int, columnas: list[str], destino: dict[int, list[str]]) -> None:
        for fila in matriz:
            if not isinstance(fila, list) or len(fila) != len(columnas) + 1:
                raise BridgeError("fila de eval con columnas inesperadas")
            try:
                numero = int(_texto(fila[0]))
            except ValueError as e:
                raise BridgeError("número de fila no reconocido") from e
            registro = destino.setdefault(numero, [""] * len(campos))
            for indice, celda in enumerate(fila[1:], start=inicio):
                registro[indice] = _texto(celda)

    for pagina in range(1, math.ceil(total / PAGE_ROWS) + 1):
        esperado = min(PAGE_ROWS, total - (pagina - 1) * PAGE_ROWS)
        pagina_registros: dict[int, list[str]] = {}
        if tamano_bloque == len(campos):
            matriz = consultar(pagina, campos)
            if len(matriz) == esperado:
                incorporar(matriz, 0, campos, pagina_registros)
            if len(pagina_registros) == esperado:
                registros.update(pagina_registros)
                continue
            pagina_registros.clear()
            tamano_bloque = max(1, (len(campos) + 1) // 2)

        while True:
            if tamano_bloque >= len(campos):
                raise BridgeError(f"página {pagina} incompleta incluso leyendo un campo")
            pagina_registros.clear()
            completa = True
            for inicio in range(0, len(campos), tamano_bloque):
                columnas = campos[inicio:inicio + tamano_bloque]
                matriz = consultar(pagina, columnas)
                if len(matriz) != esperado:
                    completa = False
                    break
                incorporar(matriz, inicio, columnas, pagina_registros)
            if completa and len(pagina_registros) == esperado:
                break
            if tamano_bloque == 1:
                raise BridgeError(f"página {pagina} incompleta al exportar {esperado} filas")
            tamano_bloque = max(1, (tamano_bloque + 1) // 2)
        registros.update(pagina_registros)

    if len(registros) != total:
        raise BridgeError(f"se leyeron {len(registros)} filas de {total}")
    return registros


def _sql(valor: Path | str) -> str:
    return "'" + str(valor).replace("'", "''") + "'"


def _escribir_csv(path: Path, campos: list[str], filas: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        escritor = csv.writer(f)
        escritor.writerow(campos)
        escritor.writerows(filas)


def _escribir(dest: Path, campos: list[str], filas: list[list[str]]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.suffix.lower() == ".csv":
        _escribir_csv(dest, campos, filas)
        return
    tmp = dest.with_name(dest.name + ".csv.tmp")
    _escribir_csv(tmp, campos, filas)
    try:
        with duckdb.connect() as con:
            con.execute(
                f"COPY (SELECT * FROM read_csv({_sql(tmp)}, all_varchar=true, header=true)) "
                f"TO {_sql(dest)} (FORMAT parquet)"
            )
    finally:
        tmp.unlink(missing_ok=True)


def engine_export(bridge: Bridge, remote: Remote, fuente: Source, dest: Path, max_rows: int | None = None) -> ExportResult:
    """Exporta `fuente` a `dest` (csv o parquet según la extensión) leyendo el contenido que muestra el motor.

    Recarga la app auxiliar `emu_dl_export` (escritura: exige `apply`) y lee las filas por páginas.
    `max_rows` se cruza con `MAX_ROWS` (`DFEMU_MAX_EXPORT_ROWS`).
    """
    fmt = dest.suffix.lower().removeprefix(".")
    if fmt not in FORMATOS:
        raise ValueError(f"formato no admitido: `{dest.suffix}`; usa csv o parquet")
    limite = MAX_ROWS if max_rows is None else min(max_rows, MAX_ROWS)
    if limite < 1:
        raise ValueError("max_rows debe ser al menos 1")
    script = _script(fuente, limite)
    app = _app_auxiliar(remote)
    bridge.script_set(app, script)
    res = reload.run(bridge, app, timeout=600)
    if not res.get("ok"):
        raise BridgeError(f"la exportación no terminó bien: {reload.summary(res)}")
    tablas = oracle.parse_tables(bridge.cli_read(["app", "tables", "--app", app]))
    if "dfemu_export" not in tablas:
        raise BridgeError("la app de exportación no trae la tabla dfemu_export")
    total, todos = tablas["dfemu_export"]
    campos = [c for c in todos if c not in DIMENSIONES_INTERNAS]
    registros = _leer_paginas(bridge, app, campos, total)
    filas = [registros[numero] for numero in sorted(registros)]
    _escribir(dest, campos, filas)
    return ExportResult(dest, len(filas), campos)


def download(
    bridge: Bridge,
    remote: Remote,
    meta: Objeto,
    dest_dir: str | Path,
    fmt: str = "csv",
    space_id: str = "",
    max_rows: int | None = None,
) -> ExportResult:
    """Exporta el archivo `meta` (de `resolve`) a `dest_dir` por el motor. `space_id` vacío = espacio de pruebas.

    El tamaño se comprueba antes de cualquier petición. El nombre local sale de `_nombre_local`.
    """
    if fmt not in FORMATOS:
        raise ValueError(f"formato no admitido: `{fmt}`; usa csv o parquet")
    tamano = meta.get("size")
    if isinstance(tamano, int) and tamano > MAX_MB * 1024 * 1024:
        raise BridgeError(f"el archivo pesa {tamano} bytes: supera el máximo de {MAX_MB} MB (DFEMU_MAX_DOWNLOAD_MB)")
    crudo = meta.get("name")
    if not isinstance(crudo, str) or not crudo:
        raise BridgeError("el archivo no trae nombre")
    carpeta = str(meta.get("folderPath") or "").strip("/")
    ruta = f"{carpeta}/{crudo}" if carpeta else crudo
    espacio = _nombre_espacio(remote, remote.space_id(space_id))
    destino = Path(dest_dir) / f"{Path(_nombre_local(meta)).stem}.{fmt}"
    return engine_export(bridge, remote, {"lib": f"lib://{espacio}:DataFiles/{ruta}"}, destino, max_rows)
