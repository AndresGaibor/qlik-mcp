"""DataFiles, conexiones, Impala y previsualizacion de archivos."""
from __future__ import annotations

from typing import Any

from ..core import (Failed, USER_ACTION, _FORMATOS, _celda, _escribir_csv, _humano, _origen_duck)
from .base import ToolsBase


class FileTools(ToolsBase):
    """DataFiles, conexiones, Impala y previsualizacion de archivos."""

    def connection_list(self, space: str = "", type: str = "", query: str = "") -> str:
        sid = self.remote(False).space_id(space) if space else None
        conexiones = self._conexiones(sid, type, query)
        return "\n".join(self._linea_conexion(c) for c in conexiones) or "sin conexiones"

    def _conexiones(self, sid: str | None, tipo: str, query: str) -> list[dict[str, Any]]:
        from ... import connections

        remote = self.remote(False)
        nombres = {str(e["id"]): str(e["name"]) for e in remote.spaces()}
        filtradas: list[dict[str, Any]] = []
        for c in remote.connections(sid):
            if tipo and tipo.lower() not in f"{c.get('datasourceID', '')} {c.get('qType', '')}".lower():
                continue
            if query and query.lower() not in str(c.get("qName", "")).lower():
                continue
            filtradas.append(connections.summarize(c, nombres))
        return filtradas

    @staticmethod
    def _linea_conexion(c: dict[str, Any]) -> str:
        return f"- {c.get('qName')} [{c.get('datasourceID')}] espacio={c.get('space_name')} -> {c.get('reference')}"

    def _docs_de(self, connector: str) -> list[str]:
        """Rutas de docs/ que mencionan el conector, una por archivo."""
        vistos: set[str] = set()
        rutas: list[str] = []
        for linea in self.docs_search(connector, 5).splitlines():
            if not linea.startswith("docs/"):
                continue
            ruta = linea.split(":", 1)[0]
            if ruta not in vistos:
                vistos.add(ruta)
                rutas.append(ruta)
        return rutas

    def connection_request(self, connector: str, purpose: str, space: str = "", suggested_name: str = "") -> str:
        from ... import connections

        remote = self.remote(False)
        sid = remote.space_id(space)
        espacio = next((str(e["name"]) for e in remote.spaces() if str(e["id"]) == sid), sid)
        existentes = self._conexiones(sid, connector, "")
        if existentes:
            lista = "\n".join(self._linea_conexion(c) for c in existentes)
            return f"{lista}\n\nusa una de estas; no hace falta crear nada"
        guia = connections.guide(connector, espacio, purpose, suggested_name, self._docs_de(connector))
        respuesta = self._ask(
            guia,
            {"creada": {"type": "boolean"}, "nombre": {"type": "string"}},
            ["creada"],
        )
        if respuesta is None or not respuesta.get("creada"):
            return (f"{USER_ACTION}: pide al usuario que cree la conexión siguiendo estos pasos y que te avise; "
                    f"luego verifica con dfemu_connection_list.\n\n{guia}")
        nombre = str(respuesta.get("nombre") or suggested_name)
        for c in self._conexiones(sid, connector, nombre):
            if c.get("qName") == nombre:
                return f"verificada: {c.get('reference')}"
        return f"no la encuentro con el nombre {nombre} en {espacio}"

    def file_list(self, space: str = "", folder: str = "", pattern: str = "", limit: int = 100) -> str:
        remote = self.remote(False)
        sid = remote.space_id(space)
        consulta: dict[str, str | int] = {
            "connectionId": remote.datafiles_connection(sid),
            "includeFolders": "true",
            "limit": min(max(1, limit), 1000),
        }
        if folder:
            consulta["folderPath"] = folder
        if pattern:
            consulta["baseNameWildcard"] = pattern
        listado = self.bridge(False).get("v1/data-files", consulta)
        if not isinstance(listado, list):
            raise Failed("respuesta sin datos válidos de v1/data-files")
        lineas = []
        for it in listado:
            if not isinstance(it, dict):
                continue
            marca = "/" if it.get("isFolder") else ""
            lineas.append(f"- {it.get('name', '')}{marca} {_humano(it.get('size'))} "
                          f"{it.get('modifiedDate', '')} id={it.get('id')}")
        return "\n".join(lineas) or "sin archivos"

    def file_download(self, file: str = "", space: str = "", folder: str = "", lib: str = "",
                      connection: str = "", sql: str = "", format: str = "csv",
                      max_rows: int | None = None) -> str:
        from ... import datafiles

        if format not in datafiles.FORMATOS:
            raise Failed(f"format no admitido `{format}`: usa csv o parquet")
        origenes = sum([bool(file), bool(lib), bool(connection or sql)])
        if origenes != 1 or (bool(connection) != bool(sql)):
            raise Failed("pasa `file`, `lib` o `connection`+`sql`")
        b = self.bridge(True)
        remote = self.remote(True)
        destino_dir = self.root / "out" / "downloads"
        destino_dir.mkdir(parents=True, exist_ok=True)
        if file:
            sid = remote.space_id(space)
            meta = datafiles.resolve(b, remote.datafiles_connection(sid), file, folder)
            origen = str(meta.get("name"))
            resultado = datafiles.download(b, remote, meta, destino_dir, format, sid, max_rows)
            filas, columnas, ruta = resultado.rows, resultado.columns, resultado.path
        else:
            fuente: datafiles.Source = {"lib": lib} if lib else {"sql": sql, "connection": connection}
            origen = lib or f"sql en {connection}"
            base = (lib.replace(":", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0] if lib else "consulta") or "consulta"
            nombre = "".join(c if c.isalnum() or c in "-_" else "_" for c in base)
            resultado = datafiles.engine_export(b, remote, fuente, destino_dir / f"{nombre}.{format}", max_rows)
            filas, columnas, ruta = resultado.rows, resultado.columns, resultado.path
        return (f"{origen} -> out/downloads/{ruta.name} ({filas} filas, {len(columnas)} columnas)\n"
                "usa dfemu_file_preview para verlo")

    def file_upload(self, path: str, name: str = "", space: str = "", overwrite: bool = False) -> str:
        from ... import datafiles

        local = self._ruta(path)
        if not local.is_file():
            raise Failed(f"no existe el archivo local `{path}`")
        nombre = name or local.name
        b = self.bridge(True)
        remote = self.remote(True)
        sid = remote.space_id(space)
        self._check_write(nombre, sid, "el archivo")
        meta = datafiles.upload(b, remote, local, nombre, sid, overwrite)
        return f"subido {meta.get('name', nombre)} (id={meta.get('id')}) al espacio de DataFiles"

    def impala_script(self, kind: str, connection: str, table: str = "", source: str = "", sql: str = "",
                      store_to: str = "", mode: str = "create", database: str = "default",
                      batch_rows: int = 500) -> str:
        from ... import impala

        if kind == "writer":
            if not table or not source:
                raise Failed("writer necesita `table` y `source` (lib://)")
            return impala.writer_script(connection, table, source, mode, database, batch_rows)
        if kind == "reader":
            if not sql:
                raise Failed("reader necesita `sql` (SELECT o WITH)")
            return impala.reader_script(connection, sql, store_to)
        if kind == "drop":
            if not table:
                raise Failed("drop necesita `table`")
            return impala.drop_script(connection, table, database)
        raise Failed(f"kind no válido `{kind}`: usa writer, reader o drop")

    def file_preview(self, path: str, rows: int = 20, to_csv: bool = False) -> str:
        from ... import qvd

        ruta = self._ruta(path)
        ext = ruta.suffix.lower()
        if ext not in _FORMATOS:
            raise Failed(f"formato no admitido `{ext or path}`: usa {', '.join(sorted(_FORMATOS))}")
        n = min(max(1, rows), 200)
        destino = self.root / "out" / "downloads" / f"{ruta.stem}.csv"
        if ext == ".qvd":
            total = qvd.header(str(ruta)).records
            columnas, datos = qvd.read(str(ruta), None if to_csv else n)
            if to_csv:
                _escribir_csv(destino, columnas, datos)
        else:
            import duckdb

            origen = _origen_duck(ruta, ext)
            con = duckdb.connect()
            try:
                fila_total = con.execute(f"select count(*) from {origen}").fetchone()
                if fila_total is None:
                    raise Failed("DuckDB no devolvió el recuento de filas")
                total = int(fila_total[0])
                columnas = [str(c[0]) for c in con.execute(f"select * from {origen} limit 0").description]
                datos = [] if to_csv else [list(fila) for fila in con.execute(f"select * from {origen} limit {n}").fetchall()]
                if to_csv and destino.resolve() != ruta.resolve():
                    destino.parent.mkdir(parents=True, exist_ok=True)
                    salida = str(destino).replace("'", "''")
                    con.execute(f"copy (select * from {origen}) to '{salida}' (header, delimiter ',')")
            finally:
                con.close()
        lineas = [f"{ruta.name}: {total} filas, {len(columnas)} columnas", " | ".join(columnas)]
        lineas += [" | ".join(_celda(v) for v in fila) for fila in datos[:n]]
        if to_csv:
            lineas.append(f"csv completo: out/downloads/{destino.name} ({total} filas)")
        return "\n".join(lineas)
