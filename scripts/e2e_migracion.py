"""Campaña de migración SAS a Qlik Cloud: escenarios exclusivamente emu_mig_*.

Escribe en el tenant solo con --apply. El perfil de corpus nunca se incorpora al repositorio ni a los resultados.
Uso: python scripts/e2e_migracion.py --tanda 1 --apply
     python scripts/e2e_migracion.py --escenario mig_semilla --apply
     python scripts/e2e_migracion.py --limpiar --apply
Todo lo impreso pasa por redact.texto.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from datetime import datetime
from functools import partial
from decimal import Decimal
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import duckdb  # noqa: E402
import e2e_produccion as base  # noqa: E402
from emulator import console, impala, mcp, redact  # noqa: E402

DATOS = ROOT / "out" / "e2e" / "migracion" / "datos"
LIBM = base.LIB
SFTP = f"lib://{base.ESPACIO_CONEXIONES}:SFTP//upload"
TANDAS = {
    1: ["mig_semilla", "mig_ultima_ingesta", "mig_ctas_pushdown", "mig_fechas_macro", "mig_otro_esquema", "mig_texto_especial"],
    2: ["mig_archivo_sftp", "mig_excel_usuario", "mig_include_compartido", "mig_parametros_usuario", "mig_programada"],
    3: ["mig_union_esquemas", "mig_join_duplicados", "mig_case_when", "mig_lista_in", "mig_transpose"],
    4: ["mig_cadena_fallo", "mig_contrato_datos", "mig_volumen", "mig_flujo_completo"],
}


def _suma_xlsx(ruta: Path) -> Decimal:
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    total = Decimal(0)
    with zipfile.ZipFile(ruta) as archive:
        root = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    for cell in root.findall(f".//{ns}row/{ns}c"):
        reference = str(cell.get("r", ""))
        column = reference.rstrip("0123456789")
        row = reference[len(column):]
        if not row.isdigit() or int(row) == 1 or not ("B" <= column <= "M"):
            continue
        value = cell.find(f"{ns}v")
        if value is not None and value.text:
            total += Decimal(value.text)
    return total


def _script_excel() -> str:
    return f"""Wide:
LOAD * FROM [{LIBM}/emu_mig_mensual.xlsx] (ooxml, embedded labels, table is [Mensual_Wide]);
Dic:
LOAD * FROM [{LIBM}/emu_mig_mensual.xlsx] (ooxml, embedded labels, table is [Diccionario]);
STORE Wide INTO [{LIBM}/emu_mig_mensual_wide.csv] (txt, delimiter is ',');
"""


def mig_excel_usuario(t: mcp.Tools, e: base.Escenario) -> None:
    """Importa hojas Excel desde DataFiles y compara métricas con las celdas del libro."""
    datos_migracion()
    script = _script_excel()

    def importar() -> str:
        subir(t, "emu_mig_mensual.xlsx")
        _poner_script(t, "emu_mig_excel", script)
        return base.recarga_ok(t, "emu_mig_excel", timeout=900)

    if e.paso("subir libro y recargar importación Excel", importar) is None:
        return
    esperado = _suma_xlsx(DATOS / "emu_mig_mensual.xlsx")

    def comparar_filas() -> str:
        filas = numero(t, "emu_mig_excel", "Count(cliente_id)")
        base.exige(filas == 60, f"se esperaban 60 filas, se encontraron {filas}")
        return f"{int(filas)} filas en Mensual_Wide"

    e.paso("comparar filas de Mensual_Wide", comparar_filas)

    def comparar_diccionario() -> str:
        count = numero(t, "emu_mig_excel", "Count(Campo)")
        base.exige(count == 3, f"se esperaban 3 campos, se encontraron {count}")
        return f"{int(count)} filas en Diccionario"

    e.paso("comparar filas de Diccionario", comparar_diccionario)

    def comparar_suma() -> str:
        obtenido = numero(t, "emu_mig_excel", " + ".join(f"Sum({month})" for month in
                                                         ("ene", "feb", "mar", "abr", "may", "jun",
                                                          "jul", "ago", "sep", "oct", "nov", "dic")))
        base.exige(abs(Decimal(str(obtenido)) - esperado) <= Decimal("0.01"), "suma mensual distinta al XLSX")
        return f"suma mensual: {esperado}"

    e.paso("comparar suma de meses", comparar_suma)

    def medir_dataflow_xlsx() -> str:
        spec = {
            "name": "emu_mig_df_xlsx",
            "sources": [{
                "dataset": "emu_mig_mensual.xlsx", "label": "wide",
                "fields": ["cliente_id", "ene", "feb", "mar", "abr", "may", "jun",
                           "jul", "ago", "sep", "oct", "nov", "dic"],
            }],
            "steps": [],
            "target": {"label": "Destino", "file": "emu_mig_df_xlsx.csv", "after": "wide",
                       "connection": "DataFiles"},
        }
        try:
            base.descartar_si_existe(t, "emu_mig_df_xlsx")
            state = base.construir_con_espera(t, spec)
            return f"estado de build: {state.splitlines()[0]}"
        except Exception as error:  # noqa: BLE001 - límite informativo; la conversión por script ya se midió
            return f"Data Flow XLSX no disponible: {type(error).__name__}"

    e.paso("medir fuente XLSX en Data Flow (informativo)", medir_dataflow_xlsx, reintentar=False)


def _copy(con: duckdb.DuckDBPyConnection, query: str, name: str, datos_dir: Path) -> None:
    target = (datos_dir / name).as_posix().replace("'", "''")
    con.execute(f"COPY ({query}) TO '{target}' (HEADER, DELIMITER ',')")


def _copy_determinista(con: duckdb.DuckDBPyConnection, query: str, name: str, datos_dir: Path) -> None:
    target = (datos_dir / name).as_posix().replace("'", "''")
    con.execute(f"COPY ({query}) TO '{target}' (HEADER, DELIMITER ',', FORCE_QUOTE *)")


def datos_migracion(destino: Path = DATOS) -> None:
    datos_dir = destino
    datos_dir.mkdir(parents=True, exist_ok=True)
    with duckdb.connect() as con:
        trx = (ROOT / "data/practica/transacciones.csv").as_posix()
        cli = (ROOT / "data/practica/clientes.csv").as_posix()
        dirty = (ROOT / "data/practica/clientes_sucios.csv").as_posix()
        source = f"read_csv('{trx}', header=true, all_varchar=true)"
        query = f"SELECT transaccion_id AS mov_id, cuenta_id, cliente_id, fecha_ts AS fecha_mov, tipo, CAST(monto AS DECIMAL(18,2)) AS monto, canal, ciudad, comercio, estado, 10000 + 2 * (CAST(regexp_extract(transaccion_id, '[0-9]+$') AS BIGINT) % 300) AS cod_producto, year(CAST(fecha_ts AS TIMESTAMP)) AS anio, month(CAST(fecha_ts AS TIMESTAMP)) AS mes, day(CAST(fecha_ts AS TIMESTAMP)) AS dia_ing FROM {source} ORDER BY transaccion_id LIMIT 20000"
        _copy_determinista(con, query, "emu_mig_movimientos.csv", datos_dir)
        _copy_determinista(con, query.replace("LIMIT 20000", "LIMIT 5000"), "emu_mig_mov_5k.csv", datos_dir)
        canal_b = f"SELECT transaccion_id AS mov_id, cuenta_id, cliente_id, fecha_ts AS fecha_mov, tipo, CAST(monto AS DECIMAL(18,2)) AS monto, canal, ciudad, 'X' || cuenta_id AS cta_destino FROM {source} ORDER BY transaccion_id LIMIT 5000 OFFSET 20000"
        _copy_determinista(con, canal_b, "emu_mig_mov_canal_b.csv", datos_dir)
        _copy(con, f"SELECT * FROM read_csv('{cli}', header=true, all_varchar=true)", "emu_mig_clientes.csv", datos_dir)
        _copy(con, f"SELECT * FROM read_csv('{dirty}', header=true, all_varchar=true)", "emu_mig_clientes_dup.csv", datos_dir)
        _copy(con, "SELECT 10000 + 2 * i AS cod_producto FROM range(150) t(i)", "emu_mig_codigos.csv", datos_dir)
        _copy(con, f"SELECT * FROM read_csv('{cli}', header=true, all_varchar=true) LIMIT 0", "emu_mig_clientes_vacio.csv", datos_dir)
        _copy(con, f"SELECT *, 'EC' AS pais FROM read_csv('{cli}', header=true, all_varchar=true)", "emu_mig_clientes_pais.csv", datos_dir)
    special = ["O'Brien", 'comillas "dobles"', "punto;y;coma", "barra \\\\ invertida", "salto\nde línea", "dólar $(vX) fin", "tab\t interno", "Ñandú áéíóú", "emoji 😀", "", "  espacios  ", "normal"]
    with (datos_dir / "emu_mig_texto_especial.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, quoting=csv.QUOTE_ALL, lineterminator="\n")
        writer.writerow(["id", "id_largo", "texto", "monto", "fecha_ok", "fecha_mixta"])
        amounts = [-0.01, 9999999999.99, 0, 1.005, -1234.5, 0.1, 0.2, 100, -100, 3.14159, 42, 7]
        for k, text in enumerate(special, 1):
            fecha = f"2026-01-{k:02d}"
            writer.writerow([f"{100 + k:06d}", f"1234567890123456789{k % 10}", text, amounts[k - 1], fecha,
                             "2026-02-30" if k == 6 else fecha])
    with (datos_dir / "emu_mig_usuario_latin1.csv").open("w", encoding="cp1252", newline="") as f:
        writer = csv.writer(f, delimiter=";", lineterminator="\r\n")
        writer.writerow(["Código Oficina", "Nombre Oficina", "Valor Mes", "Fecha Corte"])
        names = ["Peñón", "Galápagos Norte", "Cañar Centro", "Río Verde", "Pájaro Azul", "Montaña Alta", "Logroño Sur", "Ébano", "Ñuflo", "Árbol Seco"]
        for office, name in enumerate(names, 1):
            for month, fecha in enumerate(("31/01/2026", "28/02/2026", "31/03/2026"), 1):
                value = office * 1000.5 + month * 0.25
                rendered = f"{value:,.2f}".replace(",", "~").replace(".", ",").replace("~", ".")
                writer.writerow([f"OF{office:02d}", name, rendered, fecha])
    include = "SET vMigRango = If($1 <= -1000, 'ALTO', If($1 < 0, 'MEDIO', 'BAJO'));\nSUB emu_mig_cuenta(vTabla)\n TRACE filas $(vTabla);\nEND SUB\n"
    (datos_dir / "emu_mig_lib.txt").write_text(include, encoding="utf-8")
    (datos_dir / "emu_mig_lib.qvs").write_text(include, encoding="utf-8")

    (datos_dir / "emu_mig_mensual.xlsx").write_bytes((ROOT / "data/practica/transacciones_mensuales.xlsx").read_bytes())


def _poner_script(t: mcp.Tools, app: str, script: str) -> str:
    """Crea o actualiza la app de campaña en el espacio que contiene sus fuentes DataFiles."""
    try:
        t._app(app)
    except Exception:  # noqa: BLE001 - la app de campaña aún no existe
        return t.app_create(app, space=base.ESPACIO, script=script)
    return t.script_set(app, script=script)


def _poner_y_recargar(t: mcp.Tools, app: str, script: str, timeout: int) -> str:
    _poner_script(t, app, script)
    return base.recarga_ok(t, app, timeout=timeout)


def subir(t: mcp.Tools, nombre: str) -> str:
    return t.file_upload(str(DATOS / nombre), nombre, space=base.ESPACIO, overwrite=True)


def _requiere_archivo(t: mcp.Tools, nombre: str, escenario: str) -> None:
    if nombre not in t.file_list(space=base.ESPACIO, pattern=nombre):
        raise AssertionError(f"ejecuta antes {escenario}")


def numero(t: mcp.Tools, app: str, expr: str) -> float:
    formatted = f"Num(({expr}), '0.################', '.', '')"
    result = t.app_eval(app, formatted)
    try:
        cell = json.loads(result)[0]["qMatrix"][0][0]
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise AssertionError("resultado de eval sin celda numérica") from error
    value = cell.get("qNum") if isinstance(cell, dict) else None
    if isinstance(value, (int, float)):
        return float(value)
    text = cell.get("qText") if isinstance(cell, dict) else None
    if isinstance(text, str) and re.fullmatch(r"-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", text):
        return float(text)
    raise AssertionError("resultado de eval no numérico")


def sql_impala(t: mcp.Tools, sql: str, nombre: str = "consulta") -> tuple[list[str], list[list[str]]]:
    t.file_download(connection=base.conexion_impala(t), sql=sql, format="csv")
    return base.leer(ROOT / "out/downloads/consulta.csv")


def impala_tiene(tabla: str, esquema: str = "default") -> bool:
    text = base.lab('curl -s "http://127.0.0.1:25000/catalog?json"')
    if not text:
        raise AssertionError("hace falta DFEMU_LAB_SSH")
    data = json.loads(text)
    return any(t.get("name", "").lower() == tabla.lower() for d in data.get("databases", [])
               if d.get("name", "").lower() == esquema.lower() for t in d.get("tables", []))


def _lab_run(command: list[str], datos: bytes | None = None) -> None:
    try:
        subprocess.run(command, input=datos, capture_output=True, check=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"operación SFTP fallida ({type(error).__name__})") from None


def lab_put(nombre: str, datos: bytes) -> None:
    if not re.fullmatch(r"emu_mig_[a-z0-9_]+\.(csv|txt)", nombre):
        raise ValueError("nombre SFTP no permitido")
    host = os.environ.get("DFEMU_LAB_SSH") or base._local().get("DFEMU_LAB_SSH", "")
    if not host:
        raise AssertionError("hace falta DFEMU_LAB_SSH")
    command = ["ssh", "-o", "BatchMode=yes", host,
               f"docker run --rm -i -v /srv/sftp/sftpqlik/upload:/u --entrypoint sh postgres:16-alpine -c 'cat > /u/{nombre} && chown 1001:1009 /u/{nombre} && chmod 640 /u/{nombre}'"]
    _lab_run(command, datos)


def lab_rm(nombre: str) -> None:
    if not re.fullmatch(r"emu_mig_[a-z0-9_]+\.(csv|txt)", nombre):
        raise ValueError("nombre SFTP no permitido")
    host = os.environ.get("DFEMU_LAB_SSH") or base._local().get("DFEMU_LAB_SSH", "")
    if not host:
        raise AssertionError("hace falta DFEMU_LAB_SSH")
    _lab_run(["ssh", "-o", "BatchMode=yes", host,
              f"docker run --rm -i -v /srv/sftp/sftpqlik/upload:/u --entrypoint sh postgres:16-alpine -c 'rm -f /u/{nombre}'"])


def _recarga_reciente(t: mcp.Tools, app: str) -> tuple[str, str]:
    app_id = t._app(app).app_id
    response = t.bridge(False).get("v1/reloads", {"appId": app_id, "limit": 1})
    rows = response.get("data", []) if isinstance(response, dict) else response
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return "", ""
    return str(rows[0].get("id") or ""), str(rows[0].get("status") or "").upper()


def ultima_recarga(t: mcp.Tools, app: str) -> str:
    return _recarga_reciente(t, app)[0]


def _borrar_apps(t: mcp.Tools, solo: str = "") -> int:
    """Borra las apps `emu_mig_*` (o la de nombre exacto `solo`); `list_emu` no las ve todas."""
    borradas = 0
    for _ in range(10):
        response = t.bridge(True).get("v1/items", {"resourceType": "app", "name": solo or "emu_mig_", "limit": 100})
        items = response.get("data", []) if isinstance(response, dict) else response
        objetivo = [str(i["resourceId"]) for i in items
                    if str(i.get("name", "")).startswith("emu_mig_") and (not solo or i.get("name") == solo)]
        if not objetivo:
            break
        for app_id in objetivo:
            t.remote(True).discard(app_id)
            borradas += 1
    return borradas


def limpiar(t: mcp.Tools) -> None:
    catalog_text = base.lab('curl -s "http://127.0.0.1:25000/catalog?json"')
    if not catalog_text:
        raise AssertionError("hace falta DFEMU_LAB_SSH")
    catalog = json.loads(catalog_text)
    for schema in ("default", "poc_ingesta_parquet"):
        names = [tab.get("name", "") for db in catalog.get("databases", []) if db.get("name", "").lower() == schema
                 for tab in db.get("tables", []) if tab.get("name", "").lower().startswith("emu_mig_")]
        if names:
            ref = base.conexion_impala(t)
            drops = (line for name in names
                     for line in impala.drop_script(ref, name, schema).splitlines()
                     if not line.startswith("LIB CONNECT"))
            script = "LIB CONNECT TO '" + ref + "';\n" + "\n".join(drops)
            app = "emu_mig_limpieza"
            _borrar_apps(t, app)
            t.app_create(app, space=base.ESPACIO, script=script)
            base.recarga_ok(t, app, timeout=3600)
    remote = t.remote(True)
    flows, files, autos = remote.list_emu()
    try:
        t._app("emu_mig_ultima")
    except mcp.Failed:
        task_listing = ""
    else:
        task_listing = t.task_list("emu_mig_ultima")
    for task_id in re.findall(r"\b[A-Za-z0-9_-]{16,}\b", task_listing):
        t.task_delete(task_id)
    _borrar_apps(t)
    for flow in flows:
        if flow.name.startswith("emu_mig_"):
            remote.discard(flow.app_id)
    own_files = [name for name in files if name.startswith("emu_mig_")]
    if own_files:
        remote.discard_files(own_files)
    for auto in autos:
        if auto["name"].startswith("emu_mig_"):
            remote.discard_automation(auto["id"])

    for name in ("emu_mig_usuario_latin1.csv", "emu_mig_sftp_salida.csv"):
        lab_rm(name)

    remaining_catalog_text = base.lab('curl -s "http://127.0.0.1:25000/catalog?json"')
    if not remaining_catalog_text:
        raise AssertionError("no se pudo verificar el catálogo tras la limpieza")
    remaining_tables = [
        f"{db.get('name')}.{table.get('name')}"
        for db in json.loads(remaining_catalog_text).get("databases", [])
        if db.get("name", "").lower() in {"default", "poc_ingesta_parquet"}
        for table in db.get("tables", [])
        if table.get("name", "").lower().startswith("emu_mig_")
    ]
    base.exige(not remaining_tables, "quedaron tablas emu_mig_ en Impala")
    remaining_flows, remaining_files, remaining_autos = remote.list_emu()
    base.exige(
        not any(item.name.startswith("emu_mig_") for item in remaining_flows)
        and not any(name.startswith("emu_mig_") for name in remaining_files)
        and not any(item["name"].startswith("emu_mig_") for item in remaining_autos),
        "quedaron objetos emu_mig_ en Qlik",
    )
    files_after = t.file_list(space=base.ESPACIO, pattern="emu_mig_*")
    base.exige("emu_mig_" not in files_after, "quedaron archivos emu_mig_ en DataFiles")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--escenario", action="append", choices=sorted(ESCENARIOS), default=[])
    parser.add_argument("--tanda", type=int, choices=sorted(TANDAS), action="append", default=[])
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--limpiar", action="store_true")
    args = parser.parse_args(argv)
    if not args.apply:
        print("error: la campaña escribe en el tenant; repite con --apply", file=sys.stderr)
        return 2
    names = list(dict.fromkeys(args.escenario + [n for batch in args.tanda for n in TANDAS[batch]]))
    faltan = [name for name in names if name not in ESCENARIOS]
    if faltan:
        print("error: tanda no ejecutable; faltan escenarios implementados", file=sys.stderr)
        return 2
    console.utf8_stdout()
    tools = mcp.Tools()
    if args.limpiar:
        limpiar(tools)
        return 0
    success = True
    for name in names:
        scenario = base.Escenario(name)
        try:
            ESCENARIOS[name](tools, scenario)
        except Exception as error:  # noqa: BLE001 - cada escenario registra fallos y se continúa con el lote
            scenario.pasos.append({"paso": "escenario", "ok": False, "ms": 0,
                                   "detalle": redact.texto(f"{type(error).__name__}: {error}")})
        success = scenario.guardar() and success
    return 0 if success else 1


def _script_semilla(conexion: str) -> str:
    """Construye la carga multi-tabla con ámbitos de nombres distintos por escritor."""
    fuentes = (
        ("s1", "emu_mig_movimientos", "emu_mig_movimientos.csv"),
        ("s2", "emu_mig_clientes", "emu_mig_clientes.csv"),
        ("s3", "emu_mig_codigos", "emu_mig_codigos.csv"),
    )
    return "\n".join(
        impala.writer_script(conexion, tabla, f"{LIBM}/{filename}", mode="replace", batch_rows=1000, label=label)
        for label, tabla, filename in fuentes
    )


def _script_ultima(conexion: str) -> str:
    return f"""LIB CONNECT TO '{conexion}';
[ult]: SQL SELECT MAX(anio * 10000 + mes * 100 + dia_ing) AS k FROM default.emu_mig_movimientos;
LET vK = Peek('k', 0, 'ult');
[ultima]: SQL SELECT * FROM default.emu_mig_movimientos
WHERE anio * 10000 + mes * 100 + dia_ing = $(vK);
STORE [ultima] INTO [{LIBM}/emu_mig_ultima.parquet] (parquet);
"""


def mig_ultima_ingesta(t: mcp.Tools, e: base.Escenario) -> None:
    """Filtra las filas de la fecha de ingesta más reciente y guarda el resultado en Parquet."""
    datos_migracion()
    if not impala_tiene("emu_mig_movimientos"):
        raise AssertionError("ejecuta antes mig_semilla")

    script = _script_ultima(base.conexion_impala(t))

    def ejecutar() -> str:
        _poner_script(t, "emu_mig_ultima", script)
        return base.recarga_ok(t, "emu_mig_ultima", timeout=900)

    e.paso("recargar última ingesta", ejecutar)

    def comprobar_maximo() -> str:
        with duckdb.connect() as con:
            fila = con.execute(
                f"SELECT MAX(CAST(anio AS BIGINT) * 10000 + CAST(mes AS BIGINT) * 100 + CAST(dia_ing AS BIGINT)) FROM read_csv('{(DATOS / 'emu_mig_movimientos.csv').as_posix()}', header=true, all_varchar=true)"
            ).fetchone()
        if fila is None:
            raise AssertionError("DuckDB no devolvió la fecha máxima")
        esperado = fila[0]
        obtenido = numero(t, "emu_mig_ultima", "Only(k)")
        base.exige(obtenido == float(esperado), "clave de última fecha distinta a DuckDB")
        return f"fecha máxima calculada: {int(obtenido)}"

    e.paso("comparar fecha máxima con DuckDB", comprobar_maximo)

    def comprobar_filas() -> str:
        _, rows = sql_impala(t, "SELECT COUNT(*) AS n FROM default.emu_mig_movimientos WHERE "
                                "anio * 10000 + mes * 100 + dia_ing = "
                                "(SELECT MAX(anio * 10000 + mes * 100 + dia_ing) FROM default.emu_mig_movimientos)")
        esperado = int(rows[0][0])
        obtenido = numero(t, "emu_mig_ultima", "Count(mov_id)")
        base.exige(obtenido == esperado, "recuento de la última fecha no coincide con Impala")
        return f"{esperado} filas para la fecha máxima"

    e.paso("comparar filas de última fecha", comprobar_filas)


def _script_ctas(conexion: str) -> str:
    return f"""LIB CONNECT TO '{conexion}';
SQL DROP TABLE IF EXISTS default.emu_mig_resumen PURGE !EXECUTE_NON_SELECT_QUERY;
SQL CREATE TABLE default.emu_mig_resumen STORED AS PARQUET AS
SELECT ciudad, tipo, CAST(SUM(monto) AS DECIMAL(18,2)) AS total, COUNT(*) AS n
FROM default.emu_mig_movimientos WHERE estado = 'APROBADA' GROUP BY ciudad, tipo
!EXECUTE_NON_SELECT_QUERY;
SQL COMPUTE STATS default.emu_mig_resumen !EXECUTE_NON_SELECT_QUERY;
[chk]: SQL SELECT COUNT(*) AS grupos, SUM(total) AS total FROM default.emu_mig_resumen;
SQL DROP TABLE IF EXISTS default.emu_mig_resumen_part PURGE !EXECUTE_NON_SELECT_QUERY;
SQL CREATE TABLE default.emu_mig_resumen_part PARTITIONED BY (anio, mes) STORED AS PARQUET AS
SELECT ciudad, tipo, monto, anio, mes FROM default.emu_mig_movimientos
!EXECUTE_NON_SELECT_QUERY;
[chk_part]: SQL SELECT COUNT(*) AS filas, COUNT(DISTINCT anio * 100 + mes) AS particiones
FROM default.emu_mig_resumen_part;
"""


def _script_fechas(conexion: str) -> str:
    return f"""LIB CONNECT TO '{conexion}';
SET vRef = '2026-08-31';
LET vDesde = Date(Date#('$(vRef)', 'YYYY-MM-DD') - 5, 'YYYY-MM-DD');
LET vMesAnt = Date(MonthStart(AddMonths(Date#('$(vRef)', 'YYYY-MM-DD'), -1)), 'YYYY-MM-DD');
LET vMesIni = Date(MonthStart(Date#('$(vRef)', 'YYYY-MM-DD')), 'YYYY-MM-DD');
[q]: SQL SELECT
  SUM(CASE WHEN fecha_mov >= CAST('$(vDesde)' AS TIMESTAMP) THEN 1 ELSE 0 END) AS q_desde,
  SUM(CASE WHEN fecha_mov >= CAST('$(vMesAnt)' AS TIMESTAMP)
            AND fecha_mov < CAST('$(vMesIni)' AS TIMESTAMP) THEN 1 ELSE 0 END) AS q_mes
FROM default.emu_mig_movimientos;
[i]: SQL SELECT
  SUM(CASE WHEN fecha_mov >= DATE_SUB(CAST('$(vRef)' AS TIMESTAMP), 5) THEN 1 ELSE 0 END) AS i_desde,
  SUM(CASE WHEN fecha_mov >= TRUNC(ADD_MONTHS(CAST('$(vRef)' AS TIMESTAMP), -1), 'MM')
            AND fecha_mov < TRUNC(CAST('$(vRef)' AS TIMESTAMP), 'MM') THEN 1 ELSE 0 END) AS i_mes
FROM default.emu_mig_movimientos;
[reloj]: LOAD Timestamp(Now()) AS q_local, Timestamp(UTC()) AS q_utc AUTOGENERATE 1;
[reloj_impala]: SQL SELECT CAST(NOW() AS STRING) AS ahora_impala,
  CAST(UTC_TIMESTAMP() AS STRING) AS utc_impala;
"""


def mig_fechas_macro(t: mcp.Tools, e: base.Escenario) -> None:
    """Compara ventanas de fechas calculadas por Qlik, Impala y DuckDB."""
    if not impala_tiene("emu_mig_movimientos"):
        raise AssertionError("ejecuta antes mig_semilla")
    script = _script_fechas(base.conexion_impala(t))

    def ejecutar() -> str:
        _poner_script(t, "emu_mig_fechas", script)
        return base.recarga_ok(t, "emu_mig_fechas", timeout=900)

    e.paso("recargar cálculos de fechas", ejecutar)

    archivo = (DATOS / "emu_mig_movimientos.csv").as_posix()
    with duckdb.connect() as con:
        fila = con.execute(
            f"""SELECT
              SUM(CASE WHEN CAST(fecha_mov AS TIMESTAMP) >= TIMESTAMP '2026-08-26 00:00:00' THEN 1 ELSE 0 END),
              SUM(CASE WHEN CAST(fecha_mov AS TIMESTAMP) >= TIMESTAMP '2026-07-01 00:00:00'
                        AND CAST(fecha_mov AS TIMESTAMP) < TIMESTAMP '2026-08-01 00:00:00' THEN 1 ELSE 0 END)
            FROM read_csv('{archivo}', header=true, all_varchar=true)"""
        ).fetchone()
    if fila is None:
        raise AssertionError("DuckDB no devolvió los conteos de fechas")

    def comparar_metrica(nombre: str, esperado: int) -> None:
        def verificar() -> str:
            obtenido = numero(t, "emu_mig_fechas", f"Only({nombre})")
            base.exige(obtenido == float(esperado), f"{nombre} no coincide con DuckDB")
            return f"{nombre}: {esperado}"

        e.paso(f"comparar {nombre}", verificar)

    for field, expected in (("q_desde", int(fila[0])), ("i_desde", int(fila[0])),
                            ("q_mes", int(fila[1])), ("i_mes", int(fila[1]))):
        comparar_metrica(field, expected)

    def medir_reloj() -> str:
        qlik = t.app_eval("emu_mig_fechas", "Only(q_local)")
        utc = t.app_eval("emu_mig_fechas", "Only(q_utc)")
        _, impala_rows = sql_impala(t, "SELECT CAST(NOW() AS STRING), CAST(UTC_TIMESTAMP() AS STRING)")
        return f"Qlik: {qlik} / UTC: {utc} / Impala: {impala_rows}"

    e.paso("reloj Qlik e Impala (informativo)", medir_reloj, reintentar=False)


def mig_ctas_pushdown(t: mcp.Tools, e: base.Escenario) -> None:
    """Mide CTAS agrupado, particionado y COMPUTE STATS sobre las tablas semilla."""
    if not impala_tiene("emu_mig_movimientos"):
        raise AssertionError("ejecuta antes mig_semilla")
    script = _script_ctas(base.conexion_impala(t))

    def ejecutar() -> str:
        _poner_script(t, "emu_mig_ctas", script)
        return base.recarga_ok(t, "emu_mig_ctas", timeout=900)

    e.paso("CTAS, particionado y estadísticas", ejecutar)

    def comparar_resumen() -> str:
        archivo = (DATOS / "emu_mig_movimientos.csv").as_posix()
        with duckdb.connect() as con:
            fila = con.execute(
                f"SELECT COUNT(*), ROUND(SUM(total), 2) FROM (SELECT ciudad, tipo, SUM(TRY_CAST(monto AS DECIMAL(18,2))) AS total FROM read_csv('{archivo}', header=true, all_varchar=true) WHERE estado = 'APROBADA' GROUP BY ciudad, tipo)"
            ).fetchone()
        if fila is None:
            raise AssertionError("DuckDB no devolvió el resumen")
        _, filas = sql_impala(t, "SELECT COUNT(*) AS grupos, ROUND(SUM(total), 2) AS total "
                                 "FROM default.emu_mig_resumen")
        base.exige(int(float(filas[0][0])) == int(fila[0]), "cantidad de grupos CTAS distinta a DuckDB")
        base.exige(abs(float(filas[0][1]) - float(fila[1])) <= 0.01, "total CTAS distinto a DuckDB")
        return f"{fila[0]} grupos; total {fila[1]}"

    e.paso("comparar resumen agrupado con DuckDB", comparar_resumen)

    def comparar_particiones() -> str:
        archivo = (DATOS / "emu_mig_movimientos.csv").as_posix()
        with duckdb.connect() as con:
            expected = con.execute(
                f"SELECT COUNT(DISTINCT CAST(anio AS INTEGER) * 100 + CAST(mes AS INTEGER)) "
                f"FROM read_csv('{archivo}',header=true,all_varchar=true)"
            ).fetchone()
        if expected is None:
            raise AssertionError("DuckDB no devolvió las particiones")
        _, filas = sql_impala(
            t, "SELECT COUNT(*) AS filas, COUNT(DISTINCT anio * 100 + mes) AS particiones "
               "FROM default.emu_mig_resumen_part")
        base.exige(int(float(filas[0][0])) == 20_000, "recuento de tabla particionada distinto")
        base.exige(int(float(filas[0][1])) == int(expected[0]), "particiones distintas a DuckDB")
        return f"{filas[0][0]} filas; {filas[0][1]} particiones"

    e.paso("comprobar CTAS particionado", comparar_particiones)

    def sync_ddl() -> str:
        _poner_script(t, "emu_mig_sync", _script_sync(base.conexion_impala(t)))
        return t.app_reload("emu_mig_sync", timeout=300)

    e.paso("medir SET SYNC_DDL (informativo)", sync_ddl, reintentar=False)


def _script_sync(conexion: str) -> str:
    return f"LIB CONNECT TO '{conexion}';\nSQL SET SYNC_DDL=1 !EXECUTE_NON_SELECT_QUERY;"


def _script_otro_esquema(conexion: str, database: str) -> str:
    return impala.writer_script(
        conexion, "emu_mig_otro", f"{LIBM}/emu_mig_codigos.csv", mode="replace",
        database=database, batch_rows=1000, label="otro",
    )


def mig_otro_esquema(t: mcp.Tools, e: base.Escenario) -> None:
    """Escribe en un esquema alternativo y registra el rechazo de uno inexistente."""
    if not impala_tiene("emu_mig_codigos"):
        raise AssertionError("ejecuta antes mig_semilla")
    _requiere_archivo(t, "emu_mig_codigos.csv", "mig_semilla")
    conexion = base.conexion_impala(t)
    correcto = _script_otro_esquema(conexion, "poc_ingesta_parquet")

    def ejecutar_correcto() -> str:
        _poner_script(t, "emu_mig_otro_esquema", correcto)
        return base.recarga_ok(t, "emu_mig_otro_esquema", timeout=900)

    e.paso("escribir en esquema alternativo", ejecutar_correcto)

    def comprobar_correcto() -> str:
        _, rows = sql_impala(t, "SELECT COUNT(*) AS n FROM poc_ingesta_parquet.emu_mig_otro")
        base.exige(int(float(rows[0][0])) == 150, "la tabla del esquema alternativo no tiene 150 filas")
        base.exige(impala_tiene("emu_mig_otro", "poc_ingesta_parquet"), "falta la tabla en el catálogo")
        return "poc_ingesta_parquet.emu_mig_otro: 150 filas"

    e.paso("comprobar tabla en catálogo", comprobar_correcto)

    def rechazar_esquema_inexistente() -> str:
        incorrecto = _script_otro_esquema(conexion, "emu_mig_no_existe")
        try:
            _poner_script(t, "emu_mig_otro_esquema", incorrecto)
            resultado = t.app_reload("emu_mig_otro_esquema", timeout=900)
        finally:
            _poner_script(t, "emu_mig_otro_esquema", correcto)
        base.exige("FAILED" in resultado and "diagnostico:" in resultado,
                   "el esquema inexistente no produjo FAILED con diagnóstico")
        base.exige(not impala_tiene("emu_mig_otro", "emu_mig_no_existe"),
                   "se encontró una tabla en el esquema inexistente")
        return "esquema inexistente rechazado con diagnóstico"

    e.paso("rechazar esquema inexistente", rechazar_esquema_inexistente, reintentar=False)


def _fecha_equivalente(esperada: str, obtenida: str) -> bool:
    try:
        valor_esperado = datetime.fromisoformat(esperada)
    except ValueError:
        return False
    try:
        valor_obtenido = datetime.fromisoformat(obtenida)
    except ValueError:
        try:
            valor_obtenido = datetime.strptime(obtenida, "%m/%d/%Y %I:%M:%S %p")
        except ValueError:
            return False
    return valor_esperado == valor_obtenido


def _script_texto_especial(conexion: str) -> str:
    return impala.writer_script(
        conexion, "emu_mig_texto", f"{LIBM}/emu_mig_texto_especial.csv",
        mode="replace", batch_rows=1000, label="texto",
    )


def mig_texto_especial(t: mcp.Tools, e: base.Escenario) -> None:
    """Comprueba escritura de tipos y celdas con caracteres especiales en Impala."""
    datos_migracion()
    conexion = base.conexion_impala(t)
    script = _script_texto_especial(conexion)

    def cargar() -> str:
        subir(t, "emu_mig_texto_especial.csv")
        _poner_script(t, "emu_mig_texto", script)
        return base.recarga_ok(t, "emu_mig_texto", timeout=900)

    if e.paso("subir, escribir y recargar", cargar) is None:
        return

    def comparar_celdas() -> str:
        with (DATOS / "emu_mig_texto_especial.csv").open(encoding="utf-8", newline="") as source:
            expected = list(csv.reader(source))
        columns, actual = sql_impala(t, "SELECT * FROM default.emu_mig_texto ORDER BY id")
        base.exige(columns == expected[0], "el esquema de salida no coincide con el CSV")
        base.exige(len(actual) == len(expected) - 1, "el número de filas no coincide")
        differences: list[str] = []
        # Límites medidos de Qlik (no del escritor): el LOAD recorta espacios de los extremos (también con
        # `SET Verbatim = 1`, medido 2026-12) y parte un carácter fuera del plano básico en dos U+FFFD.
        medidos = {(9, "texto"): "emoji \ufffd\ufffd", (11, "texto"): "espacios"}
        for row_num, (expected_row, actual_row) in enumerate(zip(expected[1:], actual, strict=True), start=1):
            for column, expected_value, actual_value in zip(columns, expected_row, actual_row, strict=True):
                if expected_value == "" and actual_value in ("", "NULL", "None"):
                    continue
                if medidos.get((row_num, column)) == actual_value:
                    continue
                if column == "monto":
                    try:
                        if abs(float(expected_value) - float(actual_value)) <= 0.000001:
                            continue
                    except ValueError:
                        pass
                elif column == "fecha_ok":
                    if _fecha_equivalente(expected_value, actual_value):
                        continue
                elif expected_value == actual_value:
                    continue
                differences.append(f"fila {row_num}, {column}")
        base.exige(not differences, "diferencias: " + ", ".join(differences[:12]))
        return f"{len(actual)} filas, {len(columns)} columnas; límites medidos de Qlik: emoji y espacios de borde"

    e.paso("comparar celdas con el fixture", comparar_celdas)

    def comprobar_tipos() -> str:
        try:
            columns, rows = sql_impala(t, "DESCRIBE default.emu_mig_texto")
        except Exception as error:  # noqa: BLE001 - DESCRIBE puede no estar disponible por el conector
            return f"DESCRIBE no disponible ({type(error).__name__})"
        if not rows or len(rows[0]) < 2:
            return f"DESCRIBE sin filas utilizables ({len(columns)} columnas)"
        types = {row[0].strip().lower(): row[1].strip().upper() for row in rows if len(row) >= 2}
        expected = {"id": "STRING", "id_largo": "STRING", "fecha_ok": "TIMESTAMP",
                    "fecha_mixta": "STRING", "monto": "DOUBLE"}
        base.exige(all(types.get(name) == kind for name, kind in expected.items()),
                   "tipos de columnas distintos al esperado")
        return "; ".join(f"{name}: {types[name]}" for name in expected)

    e.paso("medir tipos con DESCRIBE (informativo)", comprobar_tipos, reintentar=False)


def _script_include(include_name: str) -> str:
    return f"""$(Must_Include={LIBM}/{include_name});
Movs:
LOAD mov_id, monto, $(vMigRango(monto)) AS rango
FROM [{LIBM}/emu_mig_movimientos.csv] (txt, utf8, embedded labels, delimiter is ',', msq);
CALL emu_mig_cuenta('Movs');
"""


def mig_include_compartido(t: mcp.Tools, e: base.Escenario) -> None:
    """Carga una biblioteca Qlik compartida y prueba la llamada a un subprograma."""
    if not impala_tiene("emu_mig_movimientos"):
        raise AssertionError("ejecuta antes mig_semilla")
    _requiere_archivo(t, "emu_mig_movimientos.csv", "mig_semilla")
    datos_migracion()
    include_name = "emu_mig_lib.txt"

    def subir_include() -> str:
        return f"biblioteca compartida subida: {subir(t, include_name)}"

    e.paso("subir biblioteca compartida", subir_include)
    script = _script_include(include_name)
    _poner_script(t, "emu_mig_include", script)
    if e.paso("cargar script con Must_Include", lambda: base.recarga_ok(t, "emu_mig_include", timeout=900)) is None:
        return

    with duckdb.connect() as con:
        csv_path = (DATOS / "emu_mig_movimientos.csv").as_posix()
        row = con.execute(
            f"SELECT COUNT(*) FROM read_csv('{csv_path}', header=true, all_varchar=true) "
            "WHERE TRY_CAST(monto AS DOUBLE) <= -1000"
        ).fetchone()
    if row is None:
        raise AssertionError("DuckDB no devolvió el conteo de clasificación")
    expected = int(row[0])

    e.paso(
        "comparar clasificación ALTO",
        lambda: base.exige(numero(t, "emu_mig_include", "Count({<rango={'ALTO'}>} mov_id)") == expected,
                           "el conteo ALTO no coincide con DuckDB"),
    )

    def rechazar_include_ausente() -> str:
        try:
            _poner_script(t, "emu_mig_include", _script_include("emu_mig_no_existe.qvs"))
            app_id = t._app("emu_mig_include").app_id

            def recargas() -> list[dict[str, Any]]:
                response = t.bridge(False).get("v1/reloads", {"appId": app_id, "limit": 20})
                rows = response.get("data", []) if isinstance(response, dict) else response or []
                return [row for row in rows if isinstance(row, dict)]

            previous_ids = {str(row.get("id")) for row in recargas()}
            result = t.app_reload("emu_mig_include", timeout=900)
            base.exige("FAILED" in result, "el include inexistente no produjo FAILED")
            reload_row = next((row for row in recargas() if str(row.get("id")) not in previous_ids), None)
            if reload_row is None:
                raise AssertionError("no se encontró la recarga nueva del include ausente")
            message = str(reload_row.get("errorMessage", ""))
            code = str(reload_row.get("errorCode", ""))
            base.exige(str(reload_row.get("status", "")).upper() == "FAILED" and
                       code == "EngineReloadScriptError" and "file not found" in message.lower(),
                       "Must_Include falló sin diagnóstico de archivo ausente")
            return "Must_Include rechazado: EngineReloadScriptError (file not found)"
        finally:
            _poner_script(t, "emu_mig_include", script)

    e.paso("rechazar include inexistente", rechazar_include_ausente, reintentar=False)


def mig_programada(t: mcp.Tools, e: base.Escenario) -> None:
    """Programa y ejecuta una recarga diaria de la última ingesta."""
    try:
        t._app("emu_mig_ultima")
    except Exception as error:
        raise AssertionError("ejecuta antes mig_ultima_ingesta") from error

    task_id = ""

    def programar() -> str:
        nonlocal task_id
        result = t.task_schedule(
            "emu_mig_ultima", "emu_mig_tarea", "RRULE:FREQ=DAILY;BYHOUR=6;BYMINUTE=0",
            "America/Guayaquil", enabled=False,
        )
        match = re.search(r"tarea\s+(\S+)\s+creada", result)
        if not match:
            raise AssertionError("no se pudo leer el identificador de la tarea")
        task_id = match.group(1)
        return "tarea diaria creada deshabilitada"

    e.paso("programar tarea diaria", programar, reintentar=False)
    if not task_id:
        return

    try:
        task_script = _script_ultima(base.conexion_impala(t))
        if e.paso("preparar script para la tarea", lambda: _poner_script(t, "emu_mig_ultima", task_script),
                  reintentar=False) is None:
            return
        if e.paso("habilitar tarea", lambda: t.task_set_enabled(task_id, True),
                  reintentar=False) != "tarea habilitada":
            return
        before = ultima_recarga(t, "emu_mig_ultima")
        if e.paso("iniciar tarea", lambda: t.task_start(task_id), reintentar=False) is None:
            return

        def esperar_recarga() -> str:
            deadline = time.monotonic() + 600
            while time.monotonic() < deadline:
                reload_id, status = _recarga_reciente(t, "emu_mig_ultima")
                if reload_id and reload_id != before:
                    if status == "SUCCEEDED":
                        return "la tarea produjo una recarga SUCCEEDED"
                    if status == "FAILED":
                        raise AssertionError("la recarga programada terminó FAILED")
                time.sleep(15)
            raise AssertionError("la recarga programada no apareció en 10 minutos")

        e.paso("esperar recarga programada", esperar_recarga, reintentar=False)
    finally:
        e.paso("borrar tarea", lambda: t.task_delete(task_id), reintentar=False)


def _script_sftp(codepage: str = "1252") -> str:
    encoding = "utf8" if codepage.lower() == "utf8" else f"codepage is {codepage}"
    return f"""Usu:
LOAD [Código Oficina] AS cod, [Nombre Oficina] AS nombre,
Num#([Valor Mes], '#.##0,00', ',', '.') AS valor,
Date#([Fecha Corte], 'DD/MM/YYYY') AS corte
FROM [{SFTP}/emu_mig_usuario_latin1.csv] (txt, {encoding}, embedded labels, delimiter is ';', msq);
STORE Usu INTO [{SFTP}/emu_mig_sftp_salida.csv] (txt);
"""


def mig_archivo_sftp(t: mcp.Tools, e: base.Escenario) -> None:
    """Importa un archivo CP1252 escrito en el SFTP del laboratorio."""
    datos_migracion()
    payload = (DATOS / "emu_mig_usuario_latin1.csv").read_bytes()

    def preparar() -> str:
        lab_put("emu_mig_usuario_latin1.csv", payload)
        return "archivo CP1252 instalado en el SFTP de campaña"

    e.paso("preparar archivo SFTP", preparar)
    script = _script_sftp()
    _poner_script(t, "emu_mig_sftp", script)
    if e.paso("recargar importación SFTP", lambda: base.recarga_ok(t, "emu_mig_sftp", timeout=900)) is None:
        return

    with (DATOS / "emu_mig_usuario_latin1.csv").open(encoding="cp1252", newline="") as file:
        rows = list(csv.DictReader(file, delimiter=";"))
    expected_sum = sum(
        (Decimal(row["Valor Mes"].replace(".", "").replace(",", ".")) for row in rows),
        Decimal(0),
    )

    def comprobar(expr: str, expected: float | Decimal, label: str) -> str:
        actual = numero(t, "emu_mig_sftp", expr)
        base.exige(abs(Decimal(str(actual)) - Decimal(str(expected))) <= Decimal("0.01"),
                   f"{label}: esperado {expected}, obtenido {actual}")
        return f"{label}: {actual}"

    checks: tuple[tuple[str, str, float | Decimal], ...] = (
        ("filas", "Count(cod)", 30),
        ("suma", "Sum(valor)", expected_sum),
        ("fechas distintas", "Count(DISTINCT corte)", 3),
        ("filas Peñón", "Count({<nombre={'Peñón'}>} cod)", 3),
    )
    for label, expr, expected in checks:
        def run_check(expr: str = expr, expected: float | Decimal = expected, label: str = label) -> str:
            return comprobar(expr, expected, label)

        e.paso(f"comprobar {label}", run_check)

    def probar_utf8() -> str:
        try:
            _poner_script(t, "emu_mig_sftp", _script_sftp("utf8"))
            result = t.app_reload("emu_mig_sftp", timeout=900)
            if "FAILED" in result:
                return "UTF-8 rechazado por el motor"
            count = numero(t, "emu_mig_sftp", "Count({<nombre={'Peñón'}>} cod)")
            return f"UTF-8: {int(count)} filas con nombre Peñón"
        finally:
            _poner_script(t, "emu_mig_sftp", script)

    e.paso("medir importación UTF-8 (informativo)", probar_utf8, reintentar=False)


def _script_parametros(conexion: str) -> str:
    return f"""LIB CONNECT TO '{conexion}';
SQL DROP TABLE IF EXISTS default.emu_mig_conciliar_{{{{usuario}}}} PURGE !EXECUTE_NON_SELECT_QUERY;
SQL CREATE TABLE default.emu_mig_conciliar_{{{{usuario}}}} STORED AS PARQUET AS
SELECT cliente_id, SUM(monto) AS total
FROM default.emu_mig_movimientos
WHERE anio * 100 + mes = {{{{periodo}}}}
GROUP BY cliente_id !EXECUTE_NON_SELECT_QUERY;
[conteo]: SQL SELECT COUNT(*) AS filas FROM default.emu_mig_conciliar_{{{{usuario}}}};
"""


def mig_parametros_usuario(t: mcp.Tools, e: base.Escenario) -> None:
    """Prueba parámetros de Automate en nombres de tabla y filtros de período."""
    if not impala_tiene("emu_mig_movimientos"):
        raise AssertionError("ejecuta antes mig_semilla")
    conexion = base.conexion_impala(t)
    app_script = "SET vCampaignApp = 'emu_mig_param';"
    _poner_script(t, "emu_mig_param_app", app_script)
    app_id = str(t._app("emu_mig_param_app").app_id)
    automation = "emu_mig_auto_param"
    template = _script_parametros(conexion)

    try:
        created = e.paso(
            "crear automatización parametrizada",
            lambda: t.automation_template(
                "script_reload", automation, {"app": app_id, "usuario": "ana", "periodo": "202608"},
                space=base.ESPACIO, script_template=template,
            ),
        )
        if created is None:
            return
        automation_id = base.id_creado(created)
        if e.paso("ejecutar período inicial", lambda: base.correr(t, automation_id)) is None:
            return

        def comprobar(periodo: str, tabla: str) -> str:
            with duckdb.connect() as con:
                row = con.execute(
                    f"SELECT COUNT(DISTINCT cliente_id) FROM read_csv('{(DATOS / 'emu_mig_movimientos.csv').as_posix()}', header=true, all_varchar=true) "
                    f"WHERE CAST(anio AS INTEGER) * 100 + CAST(mes AS INTEGER) = {periodo}"
                ).fetchone()
            if row is None:
                raise AssertionError("DuckDB no devolvió el recuento de clientes")
            _, rows = sql_impala(t, f"SELECT COUNT(*) AS n FROM default.{tabla}")
            base.exige(int(float(rows[0][0])) == int(row[0]), "tabla parametrizada no coincide con DuckDB")
            return f"{tabla}: {row[0]} clientes"

        e.paso("comparar conciliación de agosto", lambda: comprobar("202608", "emu_mig_conciliar_ana"))
        if e.paso(
            "cambiar parámetros y ejecutar julio",
            lambda: (t.automation_set_params(automation_id, {"usuario": "luis", "periodo": "202607"}),
                     base.correr(t, automation_id))[1],
        ) is None:
            return
        e.paso("comparar conciliación de julio", lambda: comprobar("202607", "emu_mig_conciliar_luis"))

        def rechazar_inyección() -> str:
            try:
                t.automation_set_params(automation_id, {"usuario": "ana; DROP TABLE x"})
            except ValueError:
                return "valor rechazado antes de modificar la automatización"
            raise AssertionError("se aceptó un parámetro que contiene SQL")

        e.paso("rechazar parámetro con SQL", rechazar_inyección, reintentar=False)
    finally:
        base.descartar_automatizacion(t, automation)


def mig_semilla(t: mcp.Tools, e: base.Escenario) -> None:
    """Sube las fuentes sintéticas y crea las tres tablas base de Impala."""
    datos_migracion()

    def registrar_subida(filename: str) -> None:
        def subir_archivo() -> str:
            return subir(t, filename)

        e.paso(f"subir {filename}", subir_archivo)

    for filename in ("emu_mig_movimientos.csv", "emu_mig_clientes.csv", "emu_mig_codigos.csv"):
        registrar_subida(filename)

    script = _script_semilla(base.conexion_impala(t))

    def cargar() -> str:
        _poner_script(t, "emu_mig_semilla", script)
        result = base.recarga_ok(t, "emu_mig_semilla", timeout=3600)
        return result

    e.paso("escribir tablas semilla y recargar", cargar)

    def comprobar(tabla: str, expected: int) -> str:
        _, rows = sql_impala(t, f"SELECT COUNT(*) AS n FROM default.{tabla}")
        base.exige(bool(rows) and int(float(rows[0][0])) == expected, f"recuento inesperado en {tabla}")
        return f"{tabla}: {expected} filas"

    def registrar_comprobacion(table: str, expected: int) -> None:
        def comprobar_tabla() -> str:
            return comprobar(table, expected)

        e.paso(f"comprobar {table}", comprobar_tabla)

    for table, expected in (("emu_mig_movimientos", 20_000), ("emu_mig_clientes", 500), ("emu_mig_codigos", 150)):
        registrar_comprobacion(table, expected)

    def comprobar_suma() -> str:
        with duckdb.connect() as con:
            path = (DATOS / "emu_mig_movimientos.csv").as_posix()
            expected = con.execute(
                f"SELECT SUM(TRY_CAST(monto AS DECIMAL(18,2))) "
                f"FROM read_csv('{path}',header=true,all_varchar=true)"
            ).fetchone()
        if expected is None:
            raise AssertionError("DuckDB no devolvió la suma de la semilla")
        _, rows = sql_impala(t, "SELECT SUM(monto) AS total FROM default.emu_mig_movimientos")
        actual = Decimal(rows[0][0])
        base.exige(abs(actual - Decimal(str(expected[0]))) <= Decimal("0.01"),
                   "suma de movimientos distinta a DuckDB")
        return f"suma movimientos: {actual}"

    e.paso("comparar suma de movimientos con DuckDB", comprobar_suma)


def _fuente_flow(dataset: str, label: str) -> dict[str, Any]:
    fields, _ = base.leer(DATOS / dataset)
    return {"dataset": dataset, "label": label, "fields": fields}


def _spec_flow(name: str, sources: list[dict[str, Any]], steps: list[dict[str, Any]],
               after: str) -> dict[str, Any]:
    return {
        "name": name,
        "space": base.ESPACIO,
        "sources": sources,
        "steps": steps,
        "target": {"label": "Destino", "file": f"{name}.csv", "after": after, "connection": "DataFiles"},
    }


def _build_flow(t: mcp.Tools, spec: dict[str, Any]) -> str:
    result = base.construir_con_espera(t, spec)
    if "INVALID" in result or "VALID" not in result:
        raise AssertionError("Data Flow no quedó VALID")
    return "build VALID"


def _reload_flow(t: mcp.Tools, name: str) -> str:
    result = t.app_reload(name, timeout=900)
    if "SUCCEEDED" not in result:
        raise AssertionError("recarga de Data Flow no terminó SUCCEEDED")
    return "recarga SUCCEEDED"


def _descartar_flow(t: mcp.Tools, name: str) -> str:
    base.descartar_si_existe(t, name)
    return "flujo previo descartado"


def _download_flow(t: mcp.Tools, name: str) -> tuple[list[str], list[list[str]]]:
    filename = f"{name}.csv"
    t.file_download(file=filename, space=base.ESPACIO)
    return base.leer(ROOT / "out" / "downloads" / filename)


def _run_flow(t: mcp.Tools, e: base.Escenario, spec: dict[str, Any]) -> bool:
    name = str(spec["name"])
    if e.paso("descartar flujo previo", lambda: _descartar_flow(t, name)) is None:
        return False
    if e.paso("construir Data Flow", lambda: _build_flow(t, spec)) != "build VALID":
        return False
    resultado = e.paso("recargar Data Flow", lambda: _reload_flow(t, name))
    return isinstance(resultado, str) and resultado == "recarga SUCCEEDED"


def mig_join_duplicados(t: mcp.Tools, e: base.Escenario) -> None:
    """Mide la expansión de filas por claves repetidas y una versión deduplicada."""
    if not impala_tiene("emu_mig_movimientos"):
        raise AssertionError("ejecuta antes mig_semilla")
    _requiere_archivo(t, "emu_mig_movimientos.csv", "mig_semilla")
    datos_migracion()

    def subir_clientes() -> str:
        result = subir(t, "emu_mig_clientes_dup.csv")
        _requiere_archivo(t, "emu_mig_clientes_dup.csv", "mig_join_duplicados")
        return result

    if e.paso("subir clientes con duplicados", subir_clientes) is None:
        return
    movs = _fuente_flow("emu_mig_movimientos.csv", "movs")
    clientes = _fuente_flow("emu_mig_clientes_dup.csv", "clientes")
    join_step = {
        "type": "join", "label": "Join clientes", "after": "movs", "feed": {"LOOKUP": "clientes"},
        "config": {"joinFunction": "LEFT_OUTER_JOIN", "conditions": [
            {"leftKey": "cliente_id", "rightKey": "cliente_id", "keepBothKeysInOutput": False},
        ]},
    }
    first = _spec_flow("emu_mig_df_join", [movs, clientes], [join_step], "Join clientes")
    if _run_flow(t, e, first):
        def comparar_expansion() -> str:
            _, rows = _download_flow(t, str(first["name"]))
            with duckdb.connect() as con:
                path_m = (DATOS / "emu_mig_movimientos.csv").as_posix()
                path_c = (DATOS / "emu_mig_clientes_dup.csv").as_posix()
                expected = con.execute(
                    f"SELECT COUNT(*) FROM read_csv('{path_m}',header=true,all_varchar=true) m "
                    f"LEFT JOIN read_csv('{path_c}',header=true,all_varchar=true) c USING (cliente_id)"
                ).fetchone()
            if expected is None:
                raise AssertionError("DuckDB no devolvió el conteo del join")
            base.exige(len(rows) == int(expected[0]), "el join no coincide con DuckDB")
            return f"{len(rows)} filas; esperado {expected[0]}"

        e.paso("comparar expansión del join", comparar_expansion)
    _, window = json.loads(
        (ROOT / "scripts" / "processor_battery_cases.json").read_text(encoding="utf-8")
    )["ventana_row_number"]
    window = json.loads(json.dumps(window))
    window["partitionByConfiguration"]["partitionByFieldList"] = ["cliente_id"]
    window["sortingConfiguration"]["sortBy"] = "cedula"
    filter_step = {
        "type": "filter", "label": "Una fila", "after": "Numerar",
        "config": {"logicalOpType": "ALL", "filters": [
            {"columnName": "w", "function": "EMPTY", "operator": "EQUAL", "compareWith": "VALUE",
             "value": "1", "columnToCompareWith": ""},
        ]},
    }
    dedup_steps = [
        {"type": "window", "label": "Numerar", "after": "clientes", "config": window},
        filter_step,
        {**join_step, "feed": {"LOOKUP": "Una fila"}},
    ]
    second = _spec_flow("emu_mig_df_join_dedup", [movs, clientes], dedup_steps, "Join clientes")
    if _run_flow(t, e, second):
        def comprobar_deduplicado() -> str:
            _, rows = _download_flow(t, str(second["name"]))
            base.exige(len(rows) == 20_000, "el join deduplicado no produjo 20000 filas")
            return f"{len(rows)} filas"

        e.paso("comprobar join deduplicado", comprobar_deduplicado)


def _spec_in(name: str, use_join: bool) -> dict[str, Any]:
    movs = _fuente_flow("emu_mig_movimientos.csv", "movs")
    if use_join:
        codes = _fuente_flow("emu_mig_codigos.csv", "codigos")
        step = {
            "type": "join", "label": "Filtrar códigos", "after": "movs", "feed": {"LOOKUP": "codigos"},
            "config": {"joinFunction": "INNER_JOIN", "conditions": [
                {"leftKey": "cod_producto", "rightKey": "cod_producto", "keepBothKeysInOutput": False},
            ]},
        }
        return _spec_flow(name, [movs, codes], [step], "Filtrar códigos")
    values = [str(10_000 + 2 * i) for i in range(150)]
    filters = [{"columnName": "cod_producto", "function": "EMPTY", "operator": "EQUAL", "compareWith": "VALUE",
                "value": value, "columnToCompareWith": ""} for value in values]
    step = {"type": "filter", "label": "Códigos permitidos", "after": "movs",
            "config": {"logicalOpType": "ANY", "filters": filters}}
    return _spec_flow(name, [movs], [step], "Códigos permitidos")


def mig_lista_in(t: mcp.Tools, e: base.Escenario) -> None:
    """Compara un filtro con 150 valores y un join con la misma tabla de códigos."""
    if not impala_tiene("emu_mig_movimientos"):
        raise AssertionError("ejecuta antes mig_semilla")
    _requiere_archivo(t, "emu_mig_movimientos.csv", "mig_semilla")
    _requiere_archivo(t, "emu_mig_codigos.csv", "mig_semilla")
    datos_migracion()
    with duckdb.connect() as con:
        path = (DATOS / "emu_mig_movimientos.csv").as_posix()
        expected = con.execute(
            f"SELECT COUNT(*) FROM read_csv('{path}',header=true,all_varchar=true) "
            "WHERE TRY_CAST(cod_producto AS INTEGER) IN "
            f"({','.join(str(10_000 + 2 * i) for i in range(150))})"
        ).fetchone()
    if expected is None:
        raise AssertionError("DuckDB no devolvió el conteo IN")
    for name, use_join in (("emu_mig_df_in_filtro", False), ("emu_mig_df_in_join", True)):
        spec = _spec_in(name, use_join)
        if _run_flow(t, e, spec):
            def comparar(name: str = name) -> str:
                _, rows = _download_flow(t, name)
                base.exige(len(rows) == int(expected[0]), "el filtro de códigos no coincide con DuckDB")
                return f"{len(rows)} filas"

            e.paso(f"comparar {name}", comparar)


def _flow_case_spec(name: str = "emu_mig_df_case") -> dict[str, Any]:
    source = _fuente_flow("emu_mig_movimientos.csv", "movs")
    calculate = {
        "type": "calculate-fields", "label": "Clasificar", "after": "movs",
        "config": {"calculateFields": [
            {"newColumnName": "rango",
             "expressionStatement": "If([monto] <= -1000, 'ALTO', If([monto] < 0, 'MEDIO', 'BAJO'))",
             "anchorColumn": "", "rightOfAnchor": False, "fieldReferences": []},
            {"newColumnName": "comercio_c",
             "expressionStatement": "If(Len(Trim([comercio])) = 0, 'SIN COMERCIO', [comercio])",
             "anchorColumn": "", "rightOfAnchor": False, "fieldReferences": []},
            {"newColumnName": "monto_txt", "expressionStatement": "Num([monto], '#,##0.00', '.', ',')",
             "anchorColumn": "", "rightOfAnchor": False, "fieldReferences": []},
        ]},
    }
    aggregate = {
        "type": "aggregate", "label": "Por rango", "after": "Clasificar",
        "config": {"groupBy": [{"fieldPath": "rango"}], "operations": [
            {"operation": "SUM", "fieldPaths": ["monto"], "delimiter": ",", "outputFieldPath": "total"},
            {"operation": "COUNT", "fieldPaths": ["mov_id"], "delimiter": ",", "outputFieldPath": "n"},
        ]},
    }
    return _spec_flow(name, [source], [calculate, aggregate], "Por rango")


def mig_case_when(t: mcp.Tools, e: base.Escenario) -> None:
    """Compara CASE/COALESCE/PUT con expresiones y agregación de Data Flow."""
    _requiere_archivo(t, "emu_mig_movimientos.csv", "mig_semilla")
    datos_migracion()
    spec = _flow_case_spec()
    e.paso("descartar flujo previo", lambda: _descartar_flow(t, spec["name"]))
    state = e.paso("construir flujo CASE", lambda: _build_flow(t, spec))
    if state != "build VALID":
        return
    state = e.paso("recargar Data Flow CASE", lambda: _reload_flow(t, spec["name"]))
    if state != "recarga SUCCEEDED":
        return

    def comparar_case() -> str:
        with duckdb.connect() as con:
            path = (DATOS / "emu_mig_movimientos.csv").as_posix()
            rows = con.execute(
                f"""SELECT CASE WHEN TRY_CAST(monto AS DOUBLE) <= -1000 THEN 'ALTO'
                                WHEN TRY_CAST(monto AS DOUBLE) < 0 THEN 'MEDIO' ELSE 'BAJO' END AS rango,
                           SUM(TRY_CAST(monto AS DOUBLE)), COUNT(*)
                    FROM read_csv('{path}', header=true, all_varchar=true) GROUP BY 1"""
            ).fetchall()
        expected = {str(r[0]): (float(r[1]), int(r[2])) for r in rows}
        columns, actual_rows = _download_flow(t, str(spec["name"]))
        actual = {
            row[columns.index("rango")]:
            (float(row[columns.index("total")]), int(float(row[columns.index("n")])))
            for row in actual_rows
        }
        base.exige(actual.keys() == expected.keys(), "Data Flow CASE devolvió rangos distintos")
        for name, (total, count) in expected.items():
            base.exige(actual[name][1] == count and abs(actual[name][0] - total) <= 0.01,
                       f"agregado CASE distinto para {name}")
        return f"{len(expected)} rangos verificados"

    e.paso("comparar agregados CASE con DuckDB", comparar_case)


def _impala_metrics(t: mcp.Tools, app: str, sql: str, fields: tuple[str, ...]) -> dict[str, float]:
    script = f"LIB CONNECT TO '{base.conexion_impala(t)}';\n[metricas]: SQL {sql};"
    _poner_script(t, app, script)
    base.recarga_ok(t, app, timeout=900)
    return {field: numero(t, app, f"Only([{field}])") for field in fields}


def mig_contrato_datos(t: mcp.Tools, e: base.Escenario) -> None:
    """Mide carga vacía, drift de esquema y cambio de columnas en una fuente Data Flow."""
    if not impala_tiene("emu_mig_clientes"):
        raise AssertionError("ejecuta antes mig_semilla")
    _requiere_archivo(t, "emu_mig_clientes.csv", "mig_semilla")
    try:
        t._app("emu_mig_df_case")
    except Exception as error:
        raise AssertionError("ejecuta antes mig_case_when") from error
    datos_migracion()
    for filename in ("emu_mig_clientes_vacio.csv", "emu_mig_clientes_pais.csv"):
        if e.paso(f"subir {filename}", partial(subir, t, filename)) is None:
            return
    connection = base.conexion_impala(t)
    empty_script = impala.reader_script(
        connection, "SELECT cliente_id FROM default.emu_mig_clientes WHERE 1 = 0",
        f"{LIBM}/emu_mig_vacio.csv",
    )
    def medir_lectura_vacia() -> str:
        _poner_script(t, "emu_mig_contrato_vacio", empty_script)
        result = t.app_reload("emu_mig_contrato_vacio", timeout=900)
        return redact.texto(result.splitlines()[0] if result else "sin estado")

    e.paso("medir recarga de lectura vacía", medir_lectura_vacia, reintentar=False)
    e.paso(
        "medir existencia de archivo vacío",
        lambda: f"archivo creado: {'emu_mig_vacio.csv' in t.file_list(space=base.ESPACIO, pattern='emu_mig_vacio.csv')}",
        reintentar=False,
    )

    replace_script = impala.writer_script(
        connection, "emu_mig_drift", f"{LIBM}/emu_mig_clientes.csv", mode="replace",
    )
    if e.paso("crear tabla drift con 500 filas",
              lambda: (_poner_script(t, "emu_mig_drift", replace_script),
                       base.recarga_ok(t, "emu_mig_drift", timeout=900))[1]) is None:
        return
    truncate_script = impala.writer_script(
        connection, "emu_mig_drift", f"{LIBM}/emu_mig_clientes_vacio.csv", mode="truncate",
    )

    def probar_truncate_vacio() -> str:
        _poner_script(t, "emu_mig_drift", truncate_script)
        result = t.app_reload("emu_mig_drift", timeout=900)
        base.exige("SUCCEEDED" in result, "truncate con fuente vacía no terminó SUCCEEDED")
        return "truncate vacío SUCCEEDED"

    e.paso("medir truncate con fuente vacía", probar_truncate_vacio, reintentar=False)
    metrics = _impala_metrics(t, "emu_mig_drift_check", "SELECT COUNT(*) AS filas FROM default.emu_mig_drift",
                              ("filas",))
    e.paso("verificar drift tras truncate", lambda:
           base.exige(metrics["filas"] == 0, "truncate vacío no dejó la tabla vacía"))

    append_script = impala.writer_script(
        connection, "emu_mig_drift", f"{LIBM}/emu_mig_clientes_pais.csv", mode="append",
    )

    def probar_append_drift() -> str:
        _poner_script(t, "emu_mig_drift", append_script)
        result = t.app_reload("emu_mig_drift", timeout=900)
        base.exige("FAILED" in result and "diagnostico:" in result,
                   "append con esquema distinto no produjo FAILED con diagnóstico")
        return "append rechazado con diagnóstico"

    e.paso("medir append con columna nueva", probar_append_drift, reintentar=False)
    metrics = _impala_metrics(t, "emu_mig_drift_check", "SELECT COUNT(*) AS filas FROM default.emu_mig_drift",
                              ("filas",))
    e.paso("verificar append fallido", lambda:
           base.exige(metrics["filas"] == 0, "append fallido cambió la tabla vacía"))

    replace_country = impala.writer_script(
        connection, "emu_mig_drift", f"{LIBM}/emu_mig_clientes_pais.csv", mode="replace",
    )
    if e.paso("reemplazar tabla con columna país",
              lambda: (_poner_script(t, "emu_mig_drift", replace_country),
                       base.recarga_ok(t, "emu_mig_drift", timeout=900))[1]) is None:
        return
    metrics = _impala_metrics(
        t, "emu_mig_drift_check",
        "SELECT COUNT(*) AS filas, COUNT(pais) AS con_pais FROM default.emu_mig_drift",
        ("filas", "con_pais"),
    )
    e.paso("verificar replace de esquema", lambda:
           base.exige(metrics["filas"] == 500 and metrics["con_pais"] == 500,
                      "replace con columna país no coincide"))

    with duckdb.connect() as con:
        source = (DATOS / "emu_mig_movimientos.csv").as_posix()
        _copy_determinista(
            con, f"SELECT * EXCLUDE (comercio) FROM read_csv('{source}',header=true,all_varchar=true)",
            "emu_mig_movimientos_sin_comercio.csv", DATOS,
        )

    def probar_dataflow_drift() -> str:
        t.file_upload(str(DATOS / "emu_mig_movimientos_sin_comercio.csv"), "emu_mig_movimientos.csv",
                      space=base.ESPACIO, overwrite=True)
        result = t.app_reload("emu_mig_df_case", timeout=900)
        return redact.texto(result)

    try:
        e.paso("medir Data Flow con columna ausente", probar_dataflow_drift, reintentar=False)
    finally:
        t.file_upload(str(DATOS / "emu_mig_movimientos.csv"), "emu_mig_movimientos.csv",
                      space=base.ESPACIO, overwrite=True)


def _script_cadena(conexion: str, paso: int, broken: bool = False) -> str:
    if paso == 1:
        sql = (
            "SQL DROP TABLE IF EXISTS default.emu_mig_stg_1 PURGE !EXECUTE_NON_SELECT_QUERY;\n"
            "SQL CREATE TABLE default.emu_mig_stg_1 STORED AS PARQUET AS "
            "SELECT * FROM default.emu_mig_movimientos WHERE estado = 'APROBADA' "
            "!EXECUTE_NON_SELECT_QUERY;"
        )
    elif paso == 2 and not broken:
        sql = (
            "SQL DROP TABLE IF EXISTS default.emu_mig_stg_2 PURGE !EXECUTE_NON_SELECT_QUERY;\n"
            "SQL CREATE TABLE default.emu_mig_stg_2 STORED AS PARQUET AS "
            "SELECT m.*, c.segmento FROM default.emu_mig_stg_1 m "
            "LEFT JOIN default.emu_mig_clientes c USING (cliente_id) !EXECUTE_NON_SELECT_QUERY;"
        )
    elif paso == 2:
        sql = (
            "SQL DROP TABLE IF EXISTS default.emu_mig_stg_2 PURGE !EXECUTE_NON_SELECT_QUERY;\n"
            "SQL CREATE TABLE default.emu_mig_stg_2 STORED AS PARQUET AS "
            "SELECT * FROM default.emu_mig_no_existe !EXECUTE_NON_SELECT_QUERY;"
        )
    else:
        sql = (
            "SQL DROP TABLE IF EXISTS default.emu_mig_final_cadena PURGE !EXECUTE_NON_SELECT_QUERY;\n"
            "SQL CREATE TABLE default.emu_mig_final_cadena STORED AS PARQUET AS "
            "SELECT segmento, tipo, SUM(monto) AS total, COUNT(*) AS n "
            "FROM default.emu_mig_stg_2 GROUP BY segmento, tipo !EXECUTE_NON_SELECT_QUERY;"
        )
        return (f"LIB CONNECT TO '{conexion}';\n{sql}\n"
                "[chk]: SQL SELECT COUNT(*) AS grupos, SUM(total) AS suma "
                "FROM default.emu_mig_final_cadena;")
    return f"LIB CONNECT TO '{conexion}';\n{sql}"


def mig_cadena_fallo(t: mcp.Tools, e: base.Escenario) -> None:
    """Verifica que una recarga fallida detiene el resto de la cadena de Automate."""
    if not impala_tiene("emu_mig_movimientos") or not impala_tiene("emu_mig_clientes"):
        raise AssertionError("ejecuta antes mig_semilla")
    conexion = base.conexion_impala(t)
    apps = ("emu_mig_paso1", "emu_mig_paso2", "emu_mig_paso3")
    scripts = [_script_cadena(conexion, n) for n in (1, 2, 3)]
    for app, script in zip(apps, scripts, strict=True):
        def preparar(app_name: str = app, app_script: str = script) -> str:
            return _poner_script(t, app_name, app_script)

        e.paso(f"preparar {app}", preparar, reintentar=False)

    automation = "emu_mig_auto_cadena"
    e.paso(
        "crear cadena",
        lambda: t.automation_create(automation, space=base.ESPACIO, reload_apps=list(apps)),
        reintentar=False,
    )
    auto_id = base.id_automatizacion(t, automation)
    if not auto_id:
        raise AssertionError("no se pudo resolver la automatización de cadena")

    def expected_groups() -> dict[tuple[str, str], tuple[Decimal, int]]:
        with duckdb.connect() as con:
            path_m = (DATOS / "emu_mig_movimientos.csv").as_posix()
            path_c = (DATOS / "emu_mig_clientes.csv").as_posix()
            rows = con.execute(
                f"""SELECT c.segmento, m.tipo, SUM(TRY_CAST(m.monto AS DECIMAL(18,2))), COUNT(*)
                    FROM read_csv('{path_m}',header=true,all_varchar=true) m
                    LEFT JOIN read_csv('{path_c}',header=true,all_varchar=true) c USING (cliente_id)
                    WHERE m.estado = 'APROBADA' GROUP BY c.segmento, m.tipo"""
            ).fetchall()
        return {(str(row[0]), str(row[1])): (Decimal(str(row[2])), int(row[3])) for row in rows}
    expected = expected_groups()

    if e.paso("ejecutar cadena inicial", lambda: base.correr(t, auto_id), reintentar=False) is None:
        base.descartar_automatizacion(t, automation)
        return

    def comparar_cadena() -> str:
        groups = numero(t, apps[2], "Only(grupos)")
        total = numero(t, apps[2], "Only(suma)")
        expected_total = sum((row[0] for row in expected.values()), Decimal(0))
        base.exige(groups == len(expected) and abs(total - float(expected_total)) <= 0.01,
                   "resumen de la cadena distinto a DuckDB")
        _, rows = sql_impala(t, "SELECT segmento, tipo, total, n FROM default.emu_mig_final_cadena")
        actual = {(row[0], row[1]): (Decimal(row[2]), int(float(row[3]))) for row in rows}
        base.exige(actual.keys() == expected.keys(), "grupos de la cadena distintos a DuckDB")
        for key, (expected_sum, expected_count) in expected.items():
            base.exige(actual[key][1] == expected_count
                       and abs(actual[key][0] - expected_sum) <= Decimal("0.01"),
                       f"resultado distinto para {key}")
        return f"{len(actual)} grupos comparados con DuckDB"

    e.paso("comparar cadena inicial", comparar_cadena)

    broken_reload_id = ""

    def probar_fallo() -> str:
        nonlocal broken_reload_id
        _poner_script(t, apps[1], _script_cadena(conexion, 2, broken=True))
        broken_reload_id = ultima_recarga(t, apps[2])
        result = t.automation_run(auto_id, wait=True, timeout=900)
        latest = ultima_recarga(t, apps[2])
        base.exige(latest == broken_reload_id, "el paso 3 se recargó después del error del paso 2")
        return f"{result.splitlines()[0].split()[0]}; paso 3 sin nueva recarga"

    try:
        e.paso("probar fallo y detener cadena", probar_fallo, reintentar=False)
    finally:
        _poner_script(t, apps[1], scripts[1])

    if e.paso("ejecutar cadena restaurada", lambda: base.correr(t, auto_id), reintentar=False) is None:
        base.descartar_automatizacion(t, automation)
        return
    e.paso("comparar cadena restaurada", comparar_cadena)
    base.descartar_automatizacion(t, automation)


def mig_flujo_completo(t: mcp.Tools, e: base.Escenario) -> None:
    """Ejecuta extracción, Data Flow y escritura automatizada de extremo a extremo."""
    if not impala_tiene("emu_mig_movimientos") or not impala_tiene("emu_mig_clientes"):
        raise AssertionError("ejecuta antes mig_semilla")
    _requiere_archivo(t, "emu_mig_clientes.csv", "mig_semilla")
    datos_migracion()
    connection = base.conexion_impala(t)
    extract_sql = (
        "SELECT mov_id, cliente_id, tipo, monto, ciudad, cod_producto "
        "FROM default.emu_mig_movimientos WHERE anio * 100 + mes = "
        "(SELECT MAX(anio * 100 + mes) FROM default.emu_mig_movimientos)"
    )
    extract_script = impala.reader_script(connection, extract_sql, f"{LIBM}/emu_mig_extrae.csv")
    if e.paso("extraer último mes", lambda: (_poner_script(t, "emu_mig_extrae", extract_script),
                                             base.recarga_ok(t, "emu_mig_extrae", timeout=1200))[1]) is None:
        return

    source_extract = {
        "dataset": "emu_mig_extrae.csv", "label": "extrae",
        "fields": ["mov_id", "cliente_id", "tipo", "monto", "ciudad", "cod_producto"],
    }
    source_clients = _fuente_flow("emu_mig_clientes.csv", "clientes")
    join = {
        "type": "join", "label": "Join clientes", "after": "extrae", "feed": {"LOOKUP": "clientes"},
        "config": {"joinFunction": "LEFT_OUTER_JOIN", "conditions": [
            {"leftKey": "cliente_id", "rightKey": "cliente_id", "keepBothKeysInOutput": False},
        ]},
    }
    calculate = {
        "type": "calculate-fields", "label": "Clasificar", "after": "Join clientes",
        "config": {"calculateFields": [
            {"newColumnName": "rango",
             "expressionStatement": "If([monto] <= -1000, 'ALTO', If([monto] < 0, 'MEDIO', 'BAJO'))",
             "anchorColumn": "", "rightOfAnchor": False, "fieldReferences": []},
        ]},
    }
    aggregate = {
        "type": "aggregate", "label": "Por segmento", "after": "Clasificar",
        "config": {"groupBy": [{"fieldPath": "segmento"}, {"fieldPath": "rango"}], "operations": [
            {"operation": "SUM", "fieldPaths": ["monto"], "delimiter": ",", "outputFieldPath": "total"},
            {"operation": "COUNT", "fieldPaths": ["mov_id"], "delimiter": ",", "outputFieldPath": "n"},
        ]},
    }
    spec = _spec_flow("emu_mig_df_final", [source_extract, source_clients], [join, calculate, aggregate],
                      "Por segmento")
    if not _run_flow(t, e, spec):
        return

    automation = "emu_mig_auto_final"
    try:
        created = e.paso(
            "crear automatización Data Flow → Impala",
            lambda: t.pipeline_create(
                "emu_mig_df_final", tables={"emu_mig_df_final": "emu_mig_final"},
                mode="replace", name=automation,
            ),
            reintentar=False,
        )
        if created is None:
            return
        automation_id = base.id_automatizacion(t, automation)
        if not automation_id:
            raise AssertionError("no se pudo resolver la automatización de escritura")
        if e.paso("ejecutar pipeline", lambda: base.correr(t, automation_id), reintentar=False) is None:
            return

        def comparar_tabla_final() -> str:
            with duckdb.connect() as con:
                path_m = (DATOS / "emu_mig_movimientos.csv").as_posix()
                path_c = (DATOS / "emu_mig_clientes.csv").as_posix()
                expected_rows = con.execute(
                    f"""SELECT c.segmento,
                               CASE WHEN TRY_CAST(m.monto AS DOUBLE) <= -1000 THEN 'ALTO'
                                    WHEN TRY_CAST(m.monto AS DOUBLE) < 0 THEN 'MEDIO'
                                    ELSE 'BAJO' END AS rango,
                               SUM(TRY_CAST(m.monto AS DECIMAL(18,2))), COUNT(*)
                        FROM read_csv('{path_m}',header=true,all_varchar=true) m
                        LEFT JOIN read_csv('{path_c}',header=true,all_varchar=true) c USING (cliente_id)
                        WHERE TRY_CAST(m.anio AS INTEGER) * 100 + TRY_CAST(m.mes AS INTEGER) = (
                            SELECT MAX(TRY_CAST(anio AS INTEGER) * 100 + TRY_CAST(mes AS INTEGER))
                            FROM read_csv('{path_m}',header=true,all_varchar=true)
                        )
                        GROUP BY c.segmento, rango"""
                ).fetchall()
            expected = {
                (str(row[0]), str(row[1])): (Decimal(str(row[2])), int(row[3]))
                for row in expected_rows
            }
            _, rows = sql_impala(t, "SELECT segmento, rango, total, n FROM default.emu_mig_final")
            actual = {
                (row[0], row[1]): (Decimal(row[2]), int(float(row[3])))
                for row in rows
            }
            base.exige(actual.keys() == expected.keys(), "grupos finales de Impala distintos a DuckDB")
            for key, (expected_total, expected_count) in expected.items():
                base.exige(actual[key][1] == expected_count
                           and abs(actual[key][0] - expected_total) <= Decimal("0.01"),
                           f"resultado final distinto para {key}")
            return f"{len(actual)} grupos; {sum(row[1] for row in actual.values())} filas"

        e.paso("comparar tabla final con DuckDB", comparar_tabla_final)
    finally:
        base.descartar_automatizacion(t, automation)

    parquet_script = impala.reader_script(connection, extract_sql, f"{LIBM}/emu_mig_extrae.parquet")
    e.paso("crear extracción Parquet (informativo)",
           lambda: (_poner_script(t, "emu_mig_extrae_pq", parquet_script),
                    base.recarga_ok(t, "emu_mig_extrae_pq", timeout=1200))[1],
           reintentar=False)
    parquet_source = {
        "dataset": "emu_mig_extrae.parquet", "label": "extrae",
        "fields": ["mov_id", "cliente_id", "tipo", "monto", "ciudad", "cod_producto"],
    }
    parquet_spec = _spec_flow("emu_mig_df_parquet", [parquet_source], [], "extrae")

    def medir_fuente_parquet() -> str:
        name = str(parquet_spec["name"])
        try:
            base.descartar_si_existe(t, name)
            build = base.construir_con_espera(t, parquet_spec)
            valid = "VALID" in build and "INVALID" not in build
            if not valid:
                failure = "build Parquet no VALID"
            else:
                reload_result = t.app_reload(name, timeout=900)
                if "SUCCEEDED" in reload_result:
                    return "fuente Parquet aceptada"
                failure = redact.texto(reload_result)
        except Exception as error:  # noqa: BLE001 - lectura informativa del formato de fuente
            failure = redact.texto(f"{type(error).__name__}: {error}")
        try:
            script = t.flow_script_get(name)
            text_format = bool(re.search(r"\(txt,\s*utf8", script, re.IGNORECASE))
        except mcp.Failed:
            text_format = False
        if text_format:
            return "C_TRIGGER: fuente Parquet serializada como txt/utf8"
        return f"fuente Parquet no disponible: {failure[:200]}"

    e.paso("medir fuente Parquet en Data Flow (informativo)", medir_fuente_parquet, reintentar=False)


def mig_volumen(t: mcp.Tools, e: base.Escenario) -> None:
    """Mide escritura por lote, CTAS de 2 M y lectura/flujo de 200 k filas."""
    missing_tables = [
        table for table in ("emu_mig_movimientos", "emu_mig_codigos")
        if not impala_tiene(table)
    ]
    if missing_tables:
        raise AssertionError(f"ejecuta antes mig_semilla; faltan: {', '.join(missing_tables)}")
    datos_migracion()
    if e.paso("subir fixture de 5000 movimientos",
              lambda: subir(t, "emu_mig_mov_5k.csv")) is None:
        return
    _requiere_archivo(t, "emu_mig_mov_5k.csv", "mig_semilla")
    connection = base.conexion_impala(t)
    for batch in (500, 2000):
        table = f"emu_mig_vol_w{batch}"
        script = impala.writer_script(
            connection, table, f"{LIBM}/emu_mig_mov_5k.csv", mode="replace", batch_rows=batch,
        )
        app = f"emu_mig_vol_write_{batch}"
        def escribir_lote(app_id: str = app, app_script: str = script) -> str:
            return _poner_y_recargar(t, app_id, app_script, timeout=1200)

        e.paso(f"escribir 5000 filas con lote {batch}", escribir_lote)
        metrics = _impala_metrics(t, "emu_mig_vol_check", f"SELECT COUNT(*) AS filas FROM default.{table}",
                                  ("filas",))

        def validar_lote(resultado: dict[str, float] = metrics) -> str:
            base.exige(resultado["filas"] == 5000, "la escritura por lote no produjo 5000 filas")
            return "5000 filas"

        e.paso(f"verificar {table}", validar_lote)

    script_ctas = (
        f"LIB CONNECT TO '{connection}';\n"
        "SQL DROP TABLE IF EXISTS default.emu_mig_vol_2m PURGE !EXECUTE_NON_SELECT_QUERY;\n"
        "SQL CREATE TABLE default.emu_mig_vol_2m STORED AS PARQUET AS "
        "SELECT m.*, r.n AS rep FROM default.emu_mig_movimientos m "
        "CROSS JOIN (SELECT row_number() OVER (ORDER BY cod_producto) AS n "
        "FROM default.emu_mig_codigos) r WHERE r.n <= 100 !EXECUTE_NON_SELECT_QUERY;"
    )
    def crear_ctas() -> str:
        return _poner_y_recargar(t, "emu_mig_vol_ctas", script_ctas, timeout=1800)

    e.paso("crear CTAS de 2 millones", crear_ctas)
    metrics = _impala_metrics(t, "emu_mig_vol_check", "SELECT COUNT(*) AS filas FROM default.emu_mig_vol_2m",
                              ("filas",))

    def validar_ctas(resultado: dict[str, float] = metrics) -> str:
        base.exige(resultado["filas"] == 2_000_000, "CTAS no produjo 2000000 filas")
        return "2000000 filas"

    e.paso("verificar CTAS de 2 millones", validar_ctas)

    query = "SELECT * FROM default.emu_mig_vol_2m WHERE rep <= 10"
    for fmt in ("csv", "parquet"):
        filename = f"emu_mig_vol_200k.{fmt}"
        reader = impala.reader_script(connection, query, f"{LIBM}/{filename}")
        app = f"emu_mig_vol_read_{fmt}"
        def leer_archivo(app_id: str = app, app_script: str = reader) -> str:
            return _poner_y_recargar(t, app_id, app_script, timeout=1800)

        e.paso(f"leer 200000 filas a {fmt}", leer_archivo)

        def validar_archivo(app_id: str = app, formato: str = fmt) -> str:
            base.exige(numero(t, app_id, "Count(rep)") == 200_000,
                       f"lectura {formato} distinta a 200000 filas")
            return "200000 filas"

        e.paso(f"verificar 200000 filas {fmt}", validar_archivo)
    def medir_tamanos() -> str:
        listing = t.file_list(space=base.ESPACIO, pattern="emu_mig_vol_200k*")
        wanted = {"emu_mig_vol_200k.csv", "emu_mig_vol_200k.parquet"}
        sizes = []
        for line in listing.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[1] in wanted:
                sizes.append(f"{parts[1]}: {parts[2]} {parts[3]}")
        base.exige(len(sizes) == 2, "no aparecen ambos archivos de 200000 filas")
        return "; ".join(sizes)

    e.paso("medir tamaños de CSV y Parquet", medir_tamanos, reintentar=False)

    base_fields, _ = base.leer(DATOS / "emu_mig_movimientos.csv")
    source = {"dataset": "emu_mig_vol_200k.csv", "label": "vol",
              "fields": [*base_fields, "rep"]}
    aggregate = {
        "type": "aggregate", "label": "Por ciudad y tipo", "after": "vol",
        "config": {"groupBy": [{"fieldPath": "ciudad"}, {"fieldPath": "tipo"}], "operations": [
            {"operation": "SUM", "fieldPaths": ["monto"], "delimiter": ",", "outputFieldPath": "total"},
        ]},
    }
    spec = _spec_flow("emu_mig_df_vol", [source], [aggregate], "Por ciudad y tipo")
    if not _run_flow(t, e, spec):
        return

    def comparar_flujo_volumen() -> str:
        columns, rows = _download_flow(t, str(spec["name"]))
        actual = {(r[columns.index("ciudad")], r[columns.index("tipo")]): Decimal(r[columns.index("total")])
                  for r in rows}
        with duckdb.connect() as con:
            path = (DATOS / "emu_mig_movimientos.csv").as_posix()
            expected_rows = con.execute(
                f"SELECT ciudad, tipo, SUM(TRY_CAST(monto AS DECIMAL(18,2))) * 10 "
                f"FROM read_csv('{path}',header=true,all_varchar=true) GROUP BY ciudad,tipo"
            ).fetchall()
        expected = {(str(r[0]), str(r[1])): Decimal(str(r[2])) for r in expected_rows}
        base.exige(actual.keys() == expected.keys(), "grupos de volumen distintos a DuckDB")
        for key, total in expected.items():
            base.exige(abs(actual[key] - total) <= Decimal("0.1"), f"suma de volumen distinta para {key}")
        return f"{len(rows)} grupos; totales multiplicados por 10"

    e.paso("comparar Data Flow de 200000 filas", comparar_flujo_volumen)


def _spec_unpivot() -> dict[str, Any]:
    source = {
        "dataset": "emu_mig_mensual_wide.csv", "label": "wide",
        "fields": ["cliente_id", "ene", "feb", "mar", "abr", "may", "jun",
                   "jul", "ago", "sep", "oct", "nov", "dic"],
    }
    step = {
        "type": "unpivot", "label": "Despivotar", "after": "wide",
        "config": {"unpivotColumns": ["ene", "feb", "mar", "abr", "may", "jun",
                                      "jul", "ago", "sep", "oct", "nov", "dic"],
                   "attributeColumn": "mes", "valueColumn": "monto"},
    }
    return _spec_flow("emu_mig_df_unpivot", [source], [step], "Despivotar")


def mig_transpose(t: mcp.Tools, e: base.Escenario) -> None:
    """Compara UNPIVOT del libro mensual y pivot por script del motor."""
    if not impala_tiene("emu_mig_movimientos"):
        raise AssertionError("ejecuta antes mig_semilla")
    if "emu_mig_mensual_wide.csv" not in t.file_list(
        space=base.ESPACIO, pattern="emu_mig_mensual_wide.csv"
    ):
        raise AssertionError("ejecuta antes mig_excel_usuario")
    datos_migracion()
    spec = _spec_unpivot()
    if _run_flow(t, e, spec):
        def comparar_unpivot() -> str:
            columns, rows = _download_flow(t, str(spec["name"]))
            count = len(rows)
            total = sum(
                Decimal(row[columns.index("monto")].strip().replace(",", ""))
                for row in rows if row[columns.index("monto")]
            )
            expected = _suma_xlsx(DATOS / "emu_mig_mensual.xlsx")
            base.exige(count in (719, 720), f"UNPIVOT devolvió {count} filas")
            base.exige(abs(total - expected) <= Decimal("0.01"), "suma de UNPIVOT distinta al XLSX")
            return f"{count} filas; suma {total}"

        e.paso("comparar UNPIVOT con XLSX", comparar_unpivot)

    with duckdb.connect() as con:
        path = (DATOS / "emu_mig_movimientos.csv").as_posix()
        types = [str(row[0]) for row in con.execute(
            f"SELECT DISTINCT tipo FROM read_csv('{path}',header=true,all_varchar=true) ORDER BY tipo"
        ).fetchall()]
        expected = {str(row[0]): float(row[1]) for row in con.execute(
            f"SELECT tipo, SUM(TRY_CAST(monto AS DOUBLE)) FROM read_csv('{path}',header=true,all_varchar=true) "
            "GROUP BY tipo"
        ).fetchall()}
    script = (
        f"Movs: LOAD mov_id, ciudad, tipo, monto FROM [{LIBM}/emu_mig_movimientos.csv] "
        "(txt, utf8, embedded labels, delimiter is ',', msq);\n"
        + t.script_pivot("Movs", ["ciudad"], "tipo", "monto", types)
    )
    def crear_pivot() -> str:
        return _poner_script(t, "emu_mig_pivot", script)

    def recargar_pivot() -> str:
        return base.recarga_ok(t, "emu_mig_pivot", timeout=900)

    if e.paso("crear pivot por script", crear_pivot) is None:
        return
    if e.paso("recargar pivot por script", recargar_pivot) is None:
        return
    for tipo, total in expected.items():
        def comparar_total(tipo_nombre: str = tipo, esperado: float = total) -> str:
            base.exige(abs(numero(t, "emu_mig_pivot", f"Sum([{tipo_nombre}])") - esperado) <= 0.01,
                       f"total pivot distinto para {tipo_nombre}")
            return "comparado con DuckDB"

        e.paso(f"comparar total pivot {tipo}", comparar_total)


def _spec_union(name: str, fallback: bool = False) -> dict[str, Any]:
    sources = [_fuente_flow("emu_mig_movimientos.csv", "movs"),
               _fuente_flow("emu_mig_mov_canal_b.csv", "canal_b")]
    steps: list[dict[str, Any]] = []
    previous = "movs"
    if fallback:
        fields, _ = base.leer(DATOS / "emu_mig_movimientos.csv")
        common = [field for field in fields if field in base.leer(DATOS / "emu_mig_mov_canal_b.csv")[0]]
        selectors = [{"path": field, "field": field, "output": "", "selected": True} for field in common]
        steps.extend([
            {"type": "field-selector", "label": "Campos comunes", "after": "movs",
             "config": {"selectors": selectors, "distinct": False}},
            {"type": "calculate-fields", "label": "Columna opcional", "after": "Campos comunes",
             "config": {"calculateFields": [
                 {"newColumnName": "cta_destino", "expressionStatement": "Null()", "anchorColumn": "",
                  "rightOfAnchor": False, "fieldReferences": []},
             ]}},
        ])
        previous = "Columna opcional"
    steps.append({
        "type": "union", "label": "Union", "after": previous, "feed": {"OPTIONAL": ["canal_b"]},
        "config": {"unionAll": True},
    })
    return _spec_flow(name, sources, steps, "Union")


def mig_union_esquemas(t: mcp.Tools, e: base.Escenario) -> None:
    """Mide UNION ALL de fuentes con distintos esquemas y la alineación explícita."""
    _requiere_archivo(t, "emu_mig_movimientos.csv", "mig_semilla")
    datos_migracion()
    e.paso("subir canal B", lambda: subir(t, "emu_mig_mov_canal_b.csv"))
    _requiere_archivo(t, "emu_mig_mov_canal_b.csv", "mig_union_esquemas")
    first = _spec_union("emu_mig_df_union")
    with duckdb.connect() as con:
        path_a = (DATOS / "emu_mig_movimientos.csv").as_posix()
        path_b = (DATOS / "emu_mig_mov_canal_b.csv").as_posix()
        expected_total = con.execute(
            f"SELECT SUM(TRY_CAST(monto AS DECIMAL(18,2))) FROM read_csv('{path_a}',header=true,all_varchar=true) "
            f"UNION ALL SELECT SUM(TRY_CAST(monto AS DECIMAL(18,2))) FROM read_csv('{path_b}',header=true,all_varchar=true)"
        ).fetchall()
    expected_sum = sum((Decimal(str(value[0])) for value in expected_total), Decimal(0))

    def validar_union(flow_name: str) -> tuple[bool, str]:
        try:
            columns, rows = _download_flow(t, flow_name)
            if not {"monto", "comercio", "cta_destino"}.issubset(columns):
                return False, "schema distinto"
            idx = {field: columns.index(field) for field in ("monto", "comercio", "cta_destino")}
            count_b = 0
            total = Decimal(0)
            for row in rows:
                amount = row[idx["monto"]]
                if amount:
                    total += Decimal(amount)
                if row[idx["cta_destino"]]:
                    count_b += 1
                    if row[idx["comercio"]]:
                        return False, "commerce no está vacío en canal B"
            if (len(rows) != 25_000 or count_b != 5_000
                    or abs(total - expected_sum) > Decimal("0.01")):
                return False, "filas, campos opcionales o suma distintos"
            return True, f"{len(rows)} filas; 5000 con cta_destino; suma {total}"
        except Exception as error:  # noqa: BLE001 - medir y activar el flujo alineado
            return False, type(error).__name__

    def estado_union(flow_name: str) -> str:
        valid, detail = validar_union(flow_name)
        return "UNION_OK" if valid else f"UNION_NO_COINCIDE: {detail}"

    def verificar_union(flow_name: str) -> str:
        valid, detail = validar_union(flow_name)
        base.exige(valid, f"UNION alineado no coincide: {detail}")
        return detail

    def intentar_union() -> str:
        try:
            _descartar_flow(t, str(first["name"]))
            build = base.construir_con_espera(t, first)
            if "VALID" not in build or "INVALID" in build:
                return "UNION inicial no VALID"
            result = t.app_reload(str(first["name"]), timeout=900)
            return "recarga SUCCEEDED" if "SUCCEEDED" in result else "recarga no SUCCEEDED"
        except Exception as error:  # noqa: BLE001 - el fallback es parte de la medición
            return f"UNION inicial no disponible ({type(error).__name__})"

    state = e.paso("medir UNION ALL inicial", intentar_union, reintentar=False)
    name = str(first["name"])
    if state == "recarga SUCCEEDED":
        def comparar_inicial() -> str:
            return estado_union(name)

        state = e.paso("medir salida UNION ALL inicial", comparar_inicial, reintentar=False)
    if state != "UNION_OK":
        second = _spec_union("emu_mig_df_union2", fallback=True)
        if not _run_flow(t, e, second):
            return
        name = str(second["name"])

    e.paso("comparar UNION final con DuckDB", lambda: verificar_union(name))




ESCENARIOS: dict[str, Any] = {
    "mig_semilla": mig_semilla,
    "mig_cadena_fallo": mig_cadena_fallo,
    "mig_contrato_datos": mig_contrato_datos,
    "mig_volumen": mig_volumen,
    "mig_flujo_completo": mig_flujo_completo,
    "mig_union_esquemas": mig_union_esquemas,
    "mig_join_duplicados": mig_join_duplicados,
    "mig_case_when": mig_case_when,
    "mig_lista_in": mig_lista_in,
    "mig_transpose": mig_transpose,
    "mig_archivo_sftp": mig_archivo_sftp,
    "mig_include_compartido": mig_include_compartido,
    "mig_excel_usuario": mig_excel_usuario,
    "mig_parametros_usuario": mig_parametros_usuario,
    "mig_programada": mig_programada,
    "mig_texto_especial": mig_texto_especial,
    "mig_otro_esquema": mig_otro_esquema,
    "mig_fechas_macro": mig_fechas_macro,
    "mig_ultima_ingesta": mig_ultima_ingesta,
    "mig_ctas_pushdown": mig_ctas_pushdown,
}

if __name__ == "__main__":
    raise SystemExit(main())
