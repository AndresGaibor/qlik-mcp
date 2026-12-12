"""Campana de extremo a extremo contra el tenant: archivos, script, Data Flow, lotes, Automate, Impala, SFTP/Drive.

Cada escenario usa las mismas herramientas que el MCP (`mcp.Tools`), no la CLI de texto, y escribe
`out/e2e/<fecha>-<escenario>.json` con `{escenario, pasos: [{paso, ok, ms, detalle}]}`. Todo lo que se imprime
pasa por `redact.texto`. Escribe en el tenant solo objetos `emu_*` y solo con `--apply`.

Uso: python scripts/e2e_produccion.py --escenario archivos [--escenario script ...] --apply
     python scripts/e2e_produccion.py --limpiar --apply        (borra los emu_prod_* de DataFiles y apps)
Las verificaciones de laboratorio por SSH solo corren si `DFEMU_LAB_SSH` esta definido (en dfemu.local.json o el entorno).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import duckdb  # noqa: E402

from emulator import console, jsonio, mcp, policy, redact  # noqa: E402

OUT = ROOT / "out" / "e2e"
DATOS = OUT / "datos"
ESPACIO = "Entrenamiento Dataflow"
TRX_CSV, TRX_PQ, CLI_PQ = "emu_prod_trx.csv", "emu_prod_trx.parquet", "emu_prod_clientes.parquet"
TRX_ROWS = 2000


class Escenario:
    """Registra los pasos de un escenario; un paso que lanza se anota como fallo y el escenario sigue."""

    def __init__(self, nombre: str) -> None:
        self.nombre = nombre
        self.pasos: list[dict[str, Any]] = []

    def paso(self, nombre: str, fn: Callable[[], Any], reintentar: bool = True) -> Any:
        t0 = time.time()
        intentos = 2 if reintentar else 1
        for i in range(intentos):
            try:
                res = fn()
                ok, detalle = True, res
                break
            except Exception as e:  # noqa: BLE001 - un paso que falla se anota y el escenario continua
                ok, res, detalle = False, None, f"{type(e).__name__}: {e}"
                if i + 1 < intentos and any(t in detalle for t in ("RELOADS-010", "GENERIC ABORTED")):
                    continue
                break
        ms = int((time.time() - t0) * 1000)
        texto = redact.texto(str(detalle))[:600]
        self.pasos.append({"paso": nombre, "ok": ok, "ms": ms, "detalle": texto})
        print(f"[{self.nombre}] {'ok ' if ok else 'FALLA'} {nombre} ({ms} ms) {texto.splitlines()[0] if texto else ''}")
        return res

    def guardar(self) -> bool:
        OUT.mkdir(parents=True, exist_ok=True)
        ruta = OUT / f"{date.today().isoformat()}-{self.nombre}.json"
        ruta.write_text(json.dumps({"escenario": self.nombre, "pasos": self.pasos}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
        todo = all(p["ok"] for p in self.pasos)
        print(f"[{self.nombre}] {'TODO OK' if todo else 'CON FALLOS'} -> {ruta.relative_to(ROOT)}")
        return todo


def exige(cond: object, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def lab(cmd: str) -> str:
    """Salida de un comando de solo lectura en el laboratorio por SSH (vacio si no hay `DFEMU_LAB_SSH`)."""
    host = os.environ.get("DFEMU_LAB_SSH") or _local().get("DFEMU_LAB_SSH", "")
    if not host:
        return ""
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", host, cmd], capture_output=True, text=True,
                       encoding="utf-8", timeout=60, check=False)
    return p.stdout


def _local() -> dict[str, Any]:
    try:
        return jsonio.read_object(str(policy.CONFIG))
    except (OSError, ValueError):
        return {}


def datos_locales() -> None:
    """Archivos deterministas: 2000 primeras filas de transacciones (csv y parquet) y clientes en parquet."""
    DATOS.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    src = (ROOT / "data" / "practica" / "transacciones.csv").as_posix()
    cli = (ROOT / "data" / "practica" / "clientes.csv").as_posix()
    base = f"SELECT * FROM read_csv('{src}', header=true, all_varchar=true) LIMIT {TRX_ROWS}"
    con.execute(f"COPY ({base}) TO '{(DATOS / TRX_CSV).as_posix()}' (HEADER, DELIMITER ',')")
    con.execute(f"COPY ({base}) TO '{(DATOS / TRX_PQ).as_posix()}' (FORMAT parquet)")
    con.execute(f"COPY (SELECT * FROM read_csv('{cli}', header=true, all_varchar=true)) "
                f"TO '{(DATOS / CLI_PQ).as_posix()}' (FORMAT parquet)")


def una_fila(con: duckdb.DuckDBPyConnection, sql: str) -> tuple[Any, ...]:
    fila = con.execute(sql).fetchone()
    if fila is None:
        raise AssertionError(f"consulta sin filas: {sql[:80]}")
    return fila


def leer(ruta: Path) -> tuple[list[str], list[list[str]]]:
    """Cabecera y filas (todo texto) de un csv o parquet descargado."""
    con = duckdb.connect()
    p = ruta.as_posix()
    rel = (con.execute(f"SELECT * FROM read_parquet('{p}')") if ruta.suffix == ".parquet"
           else con.execute(f"SELECT * FROM read_csv('{p}', header=true, all_varchar=true)"))
    cols = [d[0] for d in rel.description]
    return cols, [[("" if v is None else str(v)) for v in r] for r in rel.fetchall()]


def suma(filas: list[list[str]], cols: list[str], col: str) -> float:
    i = cols.index(col)
    total = 0.0
    for f in filas:
        try:
            total += float(f[i].strip().replace(",", ""))
        except ValueError:
            continue
    return round(total, 2)


# ----------------------------------------------------------------------------------------------- escenarios
def archivos(t: mcp.Tools, e: Escenario) -> None:
    datos_locales()
    esperado = {}
    for nombre in (TRX_CSV, TRX_PQ, CLI_PQ):
        cols, filas = leer(DATOS / nombre)
        esperado[nombre] = (len(filas), len(cols), suma(filas, cols, "monto") if "monto" in cols else None)
    exige(esperado[TRX_CSV][:2] == (TRX_ROWS, 12), f"datos locales inesperados {esperado[TRX_CSV]}")
    for nombre in (TRX_CSV, TRX_PQ, CLI_PQ):
        def subir(n: str = nombre) -> str:
            return t.file_upload(str(DATOS / n), n, overwrite=True)
        e.paso(f"subir {nombre}", subir)

    def listar() -> str:
        listado = t.file_list(pattern="emu_prod_*")
        exige(all(n in listado for n in (TRX_CSV, TRX_PQ, CLI_PQ)), "faltan archivos en el listado")
        exige("0 B" not in listado, "algun archivo con tamaño 0")
        return listado

    e.paso("file_list muestra los tres con tamaño", listar)

    def sin_overwrite() -> str:
        try:
            t.file_upload(str(DATOS / TRX_CSV), TRX_CSV, overwrite=False)
        except Exception as err:  # noqa: BLE001 - se espera un rechazo claro
            exige("overwrite" in str(err), f"mensaje poco claro: {err}")
            return f"rechazado: {err}"
        raise AssertionError("subió sin overwrite")

    e.paso("subir otra vez sin overwrite -> error claro", sin_overwrite, reintentar=False)
    e.paso("subir con overwrite", lambda: t.file_upload(str(DATOS / TRX_CSV), TRX_CSV, overwrite=True))
    for nombre in (TRX_CSV, TRX_PQ, CLI_PQ):
        for fmt in ("csv", "parquet"):
            def bajar(n: str = nombre, f: str = fmt) -> str:
                res = t.file_download(file=n, format=f)
                ruta = ROOT / "out" / "downloads" / f"{Path(n).stem}.{f}"
                cols, filas = leer(ruta)
                filas_e, cols_e, suma_e = esperado[n]
                exige(len(filas) == filas_e and len(cols) == cols_e, f"{len(filas)}x{len(cols)} != {filas_e}x{cols_e}")
                if suma_e is not None:
                    exige(abs(suma(filas, cols, "monto") - suma_e) < 0.011, f"SUM(monto) {suma(filas, cols, 'monto')} != {suma_e}")
                return res.splitlines()[0]
            e.paso(f"descargar {nombre} como {fmt} y comparar", bajar)


LIB = f"lib://{ESPACIO}:DataFiles"
SCRIPT_APP = "emu_prod_script"
SCRIPT_QVS = f"""// emu_prod_script: carga csv y parquet, join, agrupacion, ApplyMap, Crosstable y STORE en tres formatos
Trx:
LOAD transaccion_id, cliente_id, tipo, Num#(monto) AS monto
FROM [{LIB}/{TRX_CSV}] (txt, utf8, embedded labels, delimiter is ',', msq);

PqCheck:
LOAD Count(transaccion_id) AS n_pq, Sum(Num#(monto)) AS s_pq
FROM [{LIB}/{TRX_PQ}] (parquet);

LEFT JOIN (Trx)
LOAD cliente_id, ciudad AS ciudad_cli
FROM [{LIB}/{CLI_PQ}] (parquet);

MapTipo:
MAPPING LOAD * INLINE [
k, v
COMPRA, C
RETIRO, R
PAGO, P
];

Res:
LOAD ciudad_cli AS g_ciudad, tipo AS g_tipo, ApplyMap('MapTipo', tipo, 'otro') AS g_cod,
     Sum(monto) AS total, Count(transaccion_id) AS n
RESIDENT Trx
GROUP BY ciudad_cli, tipo;

Wide:
LOAD ciudad_cli AS w_ciudad,
     Sum(If(tipo = 'COMPRA', monto, 0)) AS COMPRA,
     Sum(If(tipo = 'RETIRO', monto, 0)) AS RETIRO,
     Sum(If(tipo = 'PAGO', monto, 0)) AS PAGO
RESIDENT Trx
GROUP BY ciudad_cli;

Largo:
CROSSTABLE (w_tipo, w_total, 1)
LOAD * RESIDENT Wide;
DROP TABLE Wide;

STORE Res INTO [{LIB}/emu_prod_res.csv] (txt);
STORE Res INTO [{LIB}/emu_prod_res.parquet] (parquet);
STORE Res INTO [{LIB}/emu_prod_res.qvd] (qvd);
"""
SCRIPT_ROTO = f"""Roto:
LOAD * FROM [{LIB}/emu_no_existe.csv] (txt, utf8, embedded labels, delimiter is ',', msq);
"""


def script(t: mcp.Tools, e: Escenario) -> None:
    datos_locales()
    con = duckdb.connect()
    trx = (DATOS / TRX_CSV).as_posix()
    cli = (DATOS / CLI_PQ).as_posix()
    esperado_suma = una_fila(con, f"SELECT round(sum(try_cast(monto AS DOUBLE)), 2) FROM read_csv('{trx}', header=true, all_varchar=true)")[0]
    grupos = una_fila(
        con, f"SELECT count(*), round(sum(s), 2) FROM (SELECT c.ciudad, t.tipo, sum(try_cast(t.monto AS DOUBLE)) s "
        f"FROM read_csv('{trx}', header=true, all_varchar=true) t LEFT JOIN read_parquet('{cli}') c USING (cliente_id) "
        f"GROUP BY c.ciudad, t.tipo)")
    e.paso("script_validate", lambda: t.script_validate(script=SCRIPT_QVS))

    def crear() -> str:
        try:
            t._app(SCRIPT_APP)
        except Exception:  # noqa: BLE001 - no existe: se crea
            return t.app_create(SCRIPT_APP, script=SCRIPT_QVS)
        return t.script_set(SCRIPT_APP, script=SCRIPT_QVS)

    e.paso("crear/actualizar emu_prod_script", crear)

    def recargar() -> str:
        r = t.app_reload(SCRIPT_APP, timeout=400)
        exige("SUCCEEDED" in r, r)
        return r

    e.paso("recarga SUCCEEDED", recargar, reintentar=True)

    def modelo() -> str:
        m = t.app_data_model(SCRIPT_APP)
        for tabla in ("Trx", "PqCheck", "Res", "Largo"):
            exige(tabla in m, f"falta la tabla {tabla}")
        return m[:200]

    e.paso("app_data_model lista las tablas", modelo)

    def evaluar() -> str:
        r = t.app_eval(SCRIPT_APP, "Sum(monto)")
        exige(str(esperado_suma).rstrip("0").rstrip(".") in r.replace(",", "") or f"{esperado_suma:.2f}" in r, f"{r} != {esperado_suma}")
        return r

    e.paso("app_eval Sum(monto) = DuckDB", evaluar)
    e.paso("app_eval parquet = csv", lambda: exige(
        abs(float(t.app_eval(SCRIPT_APP, "Only(s_pq)").split("qText")[-1].split('"')[2].replace(",", "")) - esperado_suma) < 0.011,
        "suma parquet distinta"))
    for ext in ("csv", "parquet", "qvd"):
        def bajar(x: str = ext) -> str:
            res = t.file_download(file=f"emu_prod_res.{x}", format="csv")
            cols, filas = leer(ROOT / "out" / "downloads" / "emu_prod_res.csv")
            exige(len(filas) == grupos[0], f"{len(filas)} filas != {grupos[0]}")
            exige(abs(suma(filas, cols, "total") - grupos[1]) < 0.02, f"total {suma(filas, cols, 'total')} != {grupos[1]}")
            return res.splitlines()[0]
        e.paso(f"descargar emu_prod_res.{ext} y comparar con DuckDB", bajar)

    def diagnostico() -> str:
        try:
            t.script_set(SCRIPT_APP, script=SCRIPT_ROTO)
            r = t.app_reload(SCRIPT_APP, timeout=300)
        finally:
            t.script_set(SCRIPT_APP, script=SCRIPT_QVS)
        exige("FAILED" in r, r)
        exige("diagnostico:" in r, "la respuesta no trae diagnostico")
        return r

    e.paso("script roto -> FAILED con diagnostico", diagnostico)


DF_NOMBRE = "emu_demo_df_trx"
DF_SALIDA = "emu_demo_df_trx_out.csv"


def descartar_si_existe(t: mcp.Tools, nombre: str) -> None:
    try:
        ref = t._flow(nombre)
    except Exception:  # noqa: BLE001 - no existe
        return
    t.remote(True).discard(ref.app_id)


def espec_flujo(nombre: str, salida: str, tipo: str = "COMPRA", dataset: str = TRX_CSV) -> dict[str, Any]:
    cols = leer(DATOS / TRX_CSV)[0]
    return {
        "name": nombre,
        "sources": [{"dataset": dataset, "label": "trx", "fields": cols}],
        "steps": [
            {"type": "filter", "label": "Solo tipo", "after": "trx",
             "config": {"logicalOpType": "ALL", "filters": [{"columnName": "tipo", "function": "EMPTY", "operator": "EQUAL",
                                                               "compareWith": "VALUE", "value": tipo, "columnToCompareWith": ""}]}},
            {"type": "calculate-fields", "label": "Monto abs", "after": "Solo tipo",
             "config": {"calculateFields": [{"newColumnName": "monto_abs", "expressionStatement": "Fabs(monto)",
                                              "anchorColumn": "", "rightOfAnchor": False, "fieldReferences": []}]}},
            {"type": "aggregate", "label": "Por ciudad", "after": "Monto abs",
             "config": {"groupBy": [{"fieldPath": "ciudad"}],
                        "operations": [{"operation": "SUM", "fieldPaths": ["monto_abs"], "delimiter": ",",
                                        "outputFieldPath": "total"}]}},
        ],
        "target": {"label": "Destino", "file": salida, "after": "Por ciudad", "connection": "DataFiles"},
    }


def construir_con_espera(t: mcp.Tools, spec: dict[str, Any]) -> str:
    """El catalogo de v1/items tarda en ver un archivo recien subido: reintenta cada 10 s hasta 2 min."""
    limite = time.time() + 120
    while True:
        try:
            return t.flow_build(spec)
        except Exception as err:  # solo se reintenta la espera del catalogo
            if "no hay un dataset" in str(err) and time.time() < limite:
                time.sleep(10)
                continue
            raise


def dataflow(t: mcp.Tools, e: Escenario) -> None:
    datos_locales()
    con = duckdb.connect()
    trx = (DATOS / TRX_CSV).as_posix()
    esperado = con.execute(
        f"SELECT ciudad, round(sum(abs(try_cast(monto AS DOUBLE))), 2) FROM read_csv('{trx}', header=true, all_varchar=true) "
        f"WHERE tipo = 'COMPRA' GROUP BY ciudad ORDER BY ciudad").fetchall()
    e.paso("asegurar emu_prod_trx.csv", lambda: t.file_upload(str(DATOS / TRX_CSV), TRX_CSV, overwrite=True))
    e.paso("descartar flujo previo", lambda: descartar_si_existe(t, DF_NOMBRE))

    def construir() -> str:
        r = construir_con_espera(t, espec_flujo(DF_NOMBRE, DF_SALIDA))
        exige("VALID" in r and "INVALID" not in r, r)
        return r

    e.paso("flow_build VALID", construir, reintentar=False)

    def recargar() -> str:
        r = t.app_reload(DF_NOMBRE, timeout=400)
        exige("SUCCEEDED" in r, r)
        return r

    e.paso("app_reload SUCCEEDED", recargar)

    def comprobar_salida() -> str:
        res = t.file_download(file=DF_SALIDA, format="csv")
        cols, filas = leer(ROOT / "out" / "downloads" / "emu_demo_df_trx_out.csv")
        exige(len(filas) == len(esperado), f"{len(filas)} filas != {len(esperado)}")
        por_ciudad = {f[cols.index("ciudad")]: float(f[cols.index("total")]) for f in filas}
        for ciudad, total in esperado:
            exige(abs(por_ciudad.get(ciudad, -1) - total) < 0.02, f"{ciudad}: {por_ciudad.get(ciudad)} != {total}")
        return res.splitlines()[0]

    e.paso("archivo de salida = DuckDB", comprobar_salida)

    def emulador() -> str:
        from emulator import builder, runner
        from emulator.compare import local_fingerprints

        f = builder.Flow(DF_NOMBRE)
        src = f.dataset("trx", TRX_CSV, leer(DATOS / TRX_CSV)[0])
        flt = f.proc("filter", "Solo tipo", {
            "logicalOpType": "ALL",
            "filters": [{"columnName": "tipo", "function": "EMPTY", "operator": "EQUAL",
                         "compareWith": "VALUE", "value": "COMPRA", "columnToCompareWith": ""}],
        })
        cal = f.proc("calculate-fields", "Monto abs", {
            "calculateFields": [{"newColumnName": "monto_abs", "expressionStatement": "Fabs(monto)",
                                 "anchorColumn": "", "rightOfAnchor": False, "fieldReferences": []}],
        })
        ag = f.proc("aggregate", "Por ciudad", {
            "groupBy": [{"fieldPath": "ciudad"}],
            "operations": [{"operation": "SUM", "fieldPaths": ["monto_abs"], "delimiter": ",",
                            "outputFieldPath": "total"}],
        })
        dst = f.target("Destino", DF_SALIDA)
        f.chain(src, flt, cal, ag, dst)
        outs = runner.run(f.dump(), str(DATOS), str(ROOT / "out" / "e2e"))
        fp = local_fingerprints([str(o["dest"]) for o in outs], head=10)
        return f"emulador: {len(outs)} destino(s), {fp}"

    e.paso("dfemu_emulate del grafo", emulador, reintentar=False)

    # medicion: destino parquet (el valor de `format` se descubre; si no hay forma valida queda como limite)
    def parquet() -> str:
        nombre = "emu_prod_df_pq"
        descartar_si_existe(t, nombre)
        construir_con_espera(t, espec_flujo(nombre, "emu_prod_df_pq_out.csv"))
        resultados = []
        for formato in ("parquet", "PARQUET", "avro", "orc"):
            try:
                r = t.flow_set_node(nombre, "Destino", {"settings": {"extension": "parquet", "format": formato}})
                resultados.append(f"format={formato}: {r.splitlines()[0]}")
            except Exception as err:  # noqa: BLE001 - se anota la respuesta del servidor
                resultados.append(f"format={formato}: {str(err).splitlines()[0][:160]}")
        return "\n".join(resultados)

    e.paso("medir destino parquet (informativo)", parquet, reintentar=False)


def esperar_lote(t: mcp.Tools, job: str, limite_s: float = 1200) -> str:
    fin = time.time() + limite_s
    while time.time() < fin:
        estado = t.batch_status(job, tail=5)
        if "en curso" not in estado.splitlines()[0]:
            return estado
        time.sleep(10)
    raise AssertionError(f"el lote {job} no terminó en {limite_s} s")


def lote(t: mcp.Tools, e: Escenario) -> None:
    datos_locales()
    srv = mcp.Server(tools=t)  # los lotes viven en un servidor: este deja `t.jobs` listo
    nombres = {"a": "COMPRA", "b": "RETIRO", "c": "PAGO"}
    e.paso("asegurar emu_prod_trx.csv", lambda: t.file_upload(str(DATOS / TRX_CSV), TRX_CSV, overwrite=True))
    for x in nombres:
        def descartar(x: str = x) -> None:
            descartar_si_existe(t, f"emu_prod_lote_{x}")
        e.paso(f"descartar emu_prod_lote_{x}", descartar)
    llamadas: list[dict[str, Any]] = [
        {"tool": "dfemu_flow_build", "args": {"spec": espec_flujo(f"emu_prod_lote_{x}", f"emu_prod_lote_{x}_out.csv", tipo)}}
        for x, tipo in nombres.items()]
    llamadas += [{"tool": "dfemu_app_reload", "args": {"app": f"emu_prod_lote_{x}", "timeout": 400, "confirm": True}}
                 for x in nombres]

    def lanzar_y_esperar() -> str:
        job = t.batch_start(calls=llamadas, pause_ms=2000).split(":")[0]
        estado = esperar_lote(t, job)
        exige("6/6" in estado and "ok 6" in estado and "fallidas 0" in estado, estado)
        return estado

    e.paso("lote de 6 llamadas: 6 ok", lanzar_y_esperar, reintentar=False)

    def salidas() -> str:
        listado = t.file_list(pattern="emu_prod_lote_*")
        for x in nombres:
            exige(f"emu_prod_lote_{x}_out.csv" in listado, f"falta la salida {x}")
        return listado

    e.paso("las tres salidas existen", salidas)

    def fallo_y_reintento() -> str:
        malo = espec_flujo("emu_prod_lote_malo", "emu_prod_lote_malo_out.csv", dataset="emu_prod_no_existe.csv")
        bueno = {"tool": "dfemu_app_reload", "args": {"app": "emu_prod_lote_a", "timeout": 400, "confirm": True}}
        job = t.batch_start(calls=[{"tool": "dfemu_flow_build", "args": {"spec": malo}}, bueno],
                            pause_ms=1000).split(":")[0]
        estado = esperar_lote(t, job)
        exige("ok 1" in estado and "fallidas 1" in estado, estado)
        reintento = t.batch_retry(job)
        job2 = reintento.split(":")[0]
        estado2 = esperar_lote(t, job2)
        exige("0/1" not in estado2 and "/1" in estado2, f"el reintento no lanzó una sola llamada: {estado2}")
        return f"{estado.splitlines()[0]} | reintento: {estado2.splitlines()[0]}"

    e.paso("fallo forzado: batch_retry reintenta solo la fallida", fallo_y_reintento, reintentar=False)
    srv.state_dir.mkdir(parents=True, exist_ok=True)


def id_automatizacion(t: mcp.Tools, nombre: str) -> str:
    for linea in t.automation_list(query=nombre).splitlines():
        if linea.startswith(f"- {nombre} ("):
            return linea.split("(", 1)[1].split(")", 1)[0]
    return ""


def descartar_automatizacion(t: mcp.Tools, nombre: str) -> None:
    previa = id_automatizacion(t, nombre)
    if previa:
        t.remote(True).discard_automation(previa)


def id_creado(texto: str) -> str:
    """Id entre parentesis de 'automatizacion creada: nombre (id) ...'."""
    return texto.split("(", 1)[1].split(")", 1)[0]


def correr(t: mcp.Tools, auto: str) -> str:
    r = t.automation_run(auto, wait=True, timeout=600)
    exige("finished" in r.splitlines()[0] and "failed" not in r.splitlines()[0] and "AVISO" not in r, r)
    return r


def app_demo(t: mcp.Tools, nombre: str, script_inicial: str) -> str:
    """Id de la app `nombre`; la crea con un script minimo si no existe."""
    try:
        return str(t._app(nombre).app_id)
    except Exception:  # noqa: BLE001 - no existe todavia
        t.app_create(nombre, script=script_inicial)
        return str(t._app(nombre).app_id)


AUTO_TEMPLATE = f"""Trx:
LOAD * FROM [{LIB}/{TRX_CSV}] (txt, utf8, embedded labels, delimiter is ',', msq) WHERE tipo = '{{{{tipo}}}}';
STORE Trx INTO [{LIB}/emu_prod_auto_{{{{tipo}}}}.csv] (txt);
"""


def auto_script(t: mcp.Tools, e: Escenario) -> None:
    datos_locales()
    e.paso("asegurar emu_prod_trx.csv", lambda: t.file_upload(str(DATOS / TRX_CSV), TRX_CSV, overwrite=True))
    app = e.paso("app emu_demo_auto_app", lambda: app_demo(t, "emu_demo_auto_app", "// emu_demo_auto_app"))
    e.paso("descartar automatizacion previa", lambda: descartar_automatizacion(t, "emu_demo_auto_script"))
    texto = e.paso("plantilla script_reload", lambda: t.automation_template(
        "script_reload", "emu_demo_auto_script", {"app": app, "tipo": "RETIRO"}, script_template=AUTO_TEMPLATE))
    auto = id_creado(texto) if texto else ""
    for tipo in ("RETIRO", "COMPRA"):
        if tipo != "RETIRO":
            def fijar(tipo: str = tipo) -> str:
                return t.automation_set_params(auto, {"tipo": tipo})
            e.paso(f"set_params tipo={tipo}", fijar)
        e.paso(f"automation_run ({tipo}) finished", lambda: correr(t, auto), reintentar=False)

        def verificar(tipo: str = tipo) -> str:
            exige(tipo in t.script_get("emu_demo_auto_app"), f"el script de la app no contiene {tipo}")
            listado = t.file_list(pattern=f"emu_prod_auto_{tipo}.csv")
            exige(f"emu_prod_auto_{tipo}.csv" in listado, f"falta el archivo de {tipo}")
            return listado

        e.paso(f"script de la app y archivo de {tipo}", verificar)


def auto_dataflow(t: mcp.Tools, e: Escenario) -> None:
    app = e.paso("app emu_demo_df_trx existe", lambda: str(t._flow(DF_NOMBRE).app_id))
    e.paso("descartar automatizacion previa", lambda: descartar_automatizacion(t, "emu_demo_auto_dataflow"))
    texto = e.paso("plantilla dataflow_reload", lambda: t.automation_template(
        "dataflow_reload", "emu_demo_auto_dataflow", {"app": app}))
    auto = id_creado(texto) if texto else ""
    # patron: dfemu cambia el grafo y la automatizacion recarga (Automate no llega a v1/dataflows)
    e.paso("dfemu cambia el fileName del destino", lambda: t.flow_set_node(
        DF_NOMBRE, "Destino", {"settings": {"fileName": "emu_demo_df_trx_param"}}))
    e.paso("automation_run finished", lambda: correr(t, auto), reintentar=False)

    def verificar() -> str:
        exige("emu_demo_df_trx_param" in t.flow_get(DF_NOMBRE, format="graph"), "el grafo no tiene el nuevo fileName")
        listado = t.file_list(pattern="emu_demo_df_trx_param*")
        exige("emu_demo_df_trx_param.csv" in listado, "falta el archivo de salida")
        return listado

    e.paso("grafo con nuevo fileName y archivo", verificar)


def auto_retarget(t: mcp.Tools, e: Escenario) -> None:
    """Automate reescribe el script de la app de un Data Flow (Get/Set Load Script) y recarga."""
    nuevo, viejo = "emu_demo_df_trx_retarget", "emu_demo_df_trx_out"
    app = e.paso("app emu_demo_df_trx existe", lambda: str(t._flow(DF_NOMBRE).app_id))
    e.paso("descartar automatizacion previa", lambda: descartar_automatizacion(t, "emu_prod_auto_retarget"))
    texto = e.paso("plantilla dataflow_retarget", lambda: t.automation_template(
        "dataflow_retarget", "emu_prod_auto_retarget", {"app": app, "from_file": viejo, "file": nuevo}))
    auto = id_creado(texto) if texto else ""
    e.paso("automation_run finished", lambda: correr(t, auto), reintentar=False)

    def verificar() -> str:
        res = t.file_download(file=f"{nuevo}.csv", format="csv")
        _cols, filas = leer(ROOT / "out" / "downloads" / f"{nuevo}.csv")
        exige(len(filas) == 10, f"{len(filas)} filas")
        return res.splitlines()[0]

    e.paso("el CSV con el nombre nuevo existe", verificar)

    def restaurar() -> str:
        cuerpo = t.script_get(DF_NOMBRE).split("\n\n", 1)[1].replace(f"{nuevo}.", f"{viejo}.")
        return t.script_set(DF_NOMBRE, script=cuerpo)

    e.paso("restaurar el script del flujo", restaurar)
    e.paso("borrar la automatizacion", lambda: descartar_automatizacion(t, "emu_prod_auto_retarget"))


ESPACIO_CONEXIONES = "Corp. Favorita"


def conexion_impala(t: mcp.Tools) -> str:
    """Referencia `Espacio:Nombre` de la unica conexion Impala; el nombre lleva una IP y no se imprime."""
    for c in t.remote(False).connections(None):
        if c.get("datasourceID") == "impala":
            nombres = {str(s["id"]): str(s["name"]) for s in t.remote(False).spaces()}
            return f"{nombres.get(str(c.get('space')), ESPACIO_CONEXIONES)}:{c['qName']}"
    raise AssertionError("no hay una conexion Impala visible")


def poner_script(t: mcp.Tools, app: str, texto: str) -> str:
    try:
        t._app(app)
    except Exception:  # noqa: BLE001 - no existe todavia
        return t.app_create(app, script=texto)
    return t.script_set(app, script=texto)


def recarga_ok(t: mcp.Tools, app: str, timeout: int = 600) -> str:
    r = t.app_reload(app, timeout=timeout)
    exige("SUCCEEDED" in r, r)
    return r


def impala_lectura(t: mcp.Tools, e: Escenario) -> None:
    from emulator import impala

    conexion = e.paso("conexion Impala visible", lambda: conexion_impala(t) and "ok")
    if not conexion:
        return
    ref = conexion_impala(t)
    destino = f"{LIB}/emu_prod_impala_ventas.parquet"
    sql = "SELECT * FROM default.test_automate LIMIT 1000"  # default.ventas y default.clientes estan vacias (medido)
    script_lectura = impala.reader_script(ref, sql, store_to=destino)
    e.paso("crear emu_prod_impala_read", lambda: poner_script(t, "emu_prod_impala_read", script_lectura))
    e.paso("recarga SUCCEEDED (referencia entre espacios)", lambda: recarga_ok(t, "emu_prod_impala_read"))

    def bajar() -> str:
        res = t.file_download(file="emu_prod_impala_ventas.parquet", format="csv")
        _cols, filas = leer(ROOT / "out" / "downloads" / "emu_prod_impala_ventas.csv")
        exige(len(filas) == 1000, f"{len(filas)} filas != 1000")
        return res.splitlines()[0]

    e.paso("el parquet existe y se descarga", bajar)


def impala_escritura(t: mcp.Tools, e: Escenario) -> None:
    from emulator import impala

    datos_locales()
    ref = conexion_impala(t)
    e.paso("asegurar emu_prod_trx.parquet", lambda: t.file_upload(str(DATOS / TRX_PQ), TRX_PQ, overwrite=True))
    # 2000 filas a una tabla de prueba
    w = impala.writer_script(ref, "emu_prod_trx", f"{LIB}/{TRX_PQ}", mode="replace", batch_rows=500)
    e.paso("crear emu_prod_impala_writer", lambda: poner_script(t, "emu_prod_impala_writer", w))
    e.paso("recarga SUCCEEDED", lambda: recarga_ok(t, "emu_prod_impala_writer", 900))

    def contar() -> str:
        r = t.app_eval("emu_prod_impala_writer", "Sum(filas)")
        exige("2000" in r.replace(",", ""), r)
        return r

    e.paso("Sum(filas) = 2000", contar)

    def laboratorio() -> str:
        catalogo = lab("curl -s localhost:25020/catalog?json")
        if not catalogo:
            return "sin DFEMU_LAB_SSH: verificacion de laboratorio omitida"
        exige("emu_prod_trx" in catalogo, "catalog?json no lista emu_prod_trx")
        consultas = lab("curl -s localhost:25000/queries?json")
        exige("INSERT INTO" in consultas, "queries?json no muestra INSERT INTO")
        return "catalogo lista emu_prod_trx; queries muestra INSERT INTO"

    e.paso("laboratorio SSH: tabla e INSERT", laboratorio, reintentar=False)

    # el demo definitivo: escribe el CSV de salida del Data Flow
    demo = impala.writer_script(ref, "emu_demo_trx", f"{LIB}/{DF_SALIDA}", mode="replace", batch_rows=500)
    e.paso("crear emu_demo_impala_writer", lambda: poner_script(t, "emu_demo_impala_writer", demo))
    e.paso("demo: recarga SUCCEEDED", lambda: recarga_ok(t, "emu_demo_impala_writer", 900))

    def guarda() -> str:
        # la misma guarda del writer, sin SQL: con una tabla sin prefijo la recarga debe FALLAR
        texto = ("// dfemu:guard-table vTable\nSET vTable = 'ventas';\n"
                 "IF Left('$(vTable)', 4) <> 'emu_' THEN\n  TRACE dfemu: tabla no permitida;\n"
                 "  CALL dfemu_tabla_no_permitida;\nEND IF\n")
        poner_script(t, "emu_prod_guarda", texto)
        r = t.app_reload("emu_prod_guarda", timeout=300)
        exige("FAILED" in r, f"la guarda CALL no hizo fallar la recarga: {r}")
        return r

    e.paso("la guarda CALL hace fallar la recarga", guarda)


def auto_impala(t: mcp.Tools, e: Escenario) -> None:
    ref = conexion_impala(t)
    e.paso("app emu_demo_impala_writer existe", lambda: str(t._app("emu_demo_impala_writer").app_id))
    e.paso("descartar automatizacion previa", lambda: descartar_automatizacion(t, "emu_demo_auto_impala"))
    app_auto = e.paso("app emu_demo_auto_impala_app", lambda: app_demo(t, "emu_demo_auto_impala_app", "// emu_demo_auto_impala_app"))
    texto = e.paso("plantilla impala_writer", lambda: t.automation_template(
        "impala_writer", "emu_demo_auto_impala",
        {"app": app_auto, "connection": ref, "mode": "replace", "table": "emu_demo_auto_trx",
         "source": f"{LIB}/{DF_SALIDA}"}))
    auto = id_creado(texto) if texto else ""
    e.paso("automation_run finished", lambda: correr(t, auto), reintentar=False)

    def tabla() -> str:
        catalogo = lab("curl -s localhost:25020/catalog?json")
        if not catalogo:
            return "sin DFEMU_LAB_SSH: verificacion de laboratorio omitida"
        exige("emu_demo_auto_trx" in catalogo, "catalog?json no lista emu_demo_auto_trx")
        return "catalogo lista emu_demo_auto_trx"

    e.paso("tabla nueva en el catalogo de Impala", tabla, reintentar=False)

    def rechazo() -> str:
        try:
            t.automation_set_params(auto, {"table": "ventas"})
        except Exception as err:  # noqa: BLE001 - se espera SafetyError
            exige("prefijo" in str(err), str(err))
            return f"rechazado: {err}"
        raise AssertionError("table=ventas fue aceptada")

    e.paso("set_params table=ventas -> rechazado sin tocar el tenant", rechazo, reintentar=False)


def df_a_impala(t: mcp.Tools, e: Escenario) -> None:
    """Data Flow -> archivo -> Impala desde una sola automatizacion; el modo se elige con set_params."""
    ref = conexion_impala(t)
    tabla = "emu_demo_pipe_trx"
    app_df = e.paso("app del Data Flow emu_demo_df_trx", lambda: str(t._flow(DF_NOMBRE).app_id))
    app_w = e.paso("app escritora emu_demo_pipeline_writer", lambda: app_demo(t, "emu_demo_pipeline_writer", "// emu_demo_pipeline_writer"))
    e.paso("descartar automatizacion previa", lambda: descartar_automatizacion(t, "emu_demo_auto_df_impala"))
    destinos = json.dumps([{"table": tabla, "source": f"{LIB}/{DF_SALIDA}", "mode": "replace"},
                           {"table": tabla + "_b", "source": f"{LIB}/{DF_SALIDA}", "mode": "replace", "database": "default"}])
    texto = e.paso("plantilla dataflow_to_impala (2 destinos)", lambda: t.automation_template(
        "dataflow_to_impala", "emu_demo_auto_df_impala",
        {"app": app_w, "dataflow_app": app_df, "connection": ref, "targets": destinos}))
    auto = id_creado(texto) if texto else ""

    def filas() -> int:
        r = t.app_eval("emu_demo_pipeline_writer", "Sum(filas)")  # suma de las dos tablas (mismo [dfemu_check])
        m = re.search(r'"qNum":\s*([0-9.]+)', r)
        exige(m is not None, f"sin resultado: {r[:200]}")
        return int(float(m.group(1))) if m else -1

    def ejecutar(modo: str, esperado: int) -> None:
        def fijar() -> str:
            return str(t.automation_set_params(auto, {"mode_1": modo, "mode_2": modo}))

        def comprobar() -> str:
            n = filas()
            exige(n == esperado, f"{n} filas, se esperaban {esperado}")
            return f"{n} filas"

        e.paso(f"set_params mode_1/mode_2={modo}", fijar, reintentar=False)
        e.paso(f"automation_run {modo}", lambda: correr(t, auto), reintentar=False)
        e.paso(f"{modo}: filas = {esperado}", comprobar, reintentar=False)

    for modo, esperado in (("replace", 20), ("append", 40), ("truncate", 20)):
        ejecutar(modo, esperado)

    def rechazo() -> str:
        try:
            t.automation_set_params(auto, {"mode_2": "upsert"})
        except Exception as err:  # noqa: BLE001 - se espera ValueError
            return f"rechazado: {err}"
        raise AssertionError("mode=upsert fue aceptado")

    e.paso("mode=upsert rechazado", rechazo, reintentar=False)


def pipeline(t: mcp.Tools, e: Escenario) -> None:
    """dfemu_pipeline_create: del Data Flow a Impala sin declarar tablas, tipos ni rutas."""
    ref = e.paso("conexion Impala visible", lambda: conexion_impala(t) and "ok")
    if not ref:
        return
    nombre = "emu_demo_auto_pipeline"
    e.paso("descartar automatizacion previa", lambda: descartar_automatizacion(t, nombre))
    plan = e.paso("dry_run: plan sin crear nada", lambda: t.pipeline_create(DF_NOMBRE, dry_run=True, name=nombre))
    e.paso("el plan propone la tabla del archivo de salida", lambda: exige("emu_demo_df_trx_out" in str(plan), str(plan)))
    texto = e.paso("pipeline_create", lambda: t.pipeline_create(DF_NOMBRE, mode="replace", name=nombre))
    auto = id_creado(str(texto).split("(", 1)[0] + "(" + str(texto).split("(", 1)[1]) if texto else ""
    e.paso("automation_run: recarga el flujo y escribe la tabla", lambda: correr(t, auto), reintentar=False)

    def filas() -> str:
        w = f"{nombre}_app"
        r = t.app_eval(w, "Sum(filas)")
        m = re.search(r'"qNum":\s*([0-9.]+)', r)
        exige(m is not None and int(float(m.group(1))) == 10, r[:200])
        return "10 filas en emu_demo_df_trx_out"

    e.paso("la tabla tiene las 10 filas del flujo", filas, reintentar=False)


def sftp_drive(t: mcp.Tools, e: Escenario) -> None:
    sftp = f"lib://{ESPACIO_CONEXIONES}:SFTP//upload"  # medido: la ruta lleva `//upload/`; sin ella, `Resource not found`
    leer_sftp = (f"[dfemu_sftp]: LOAD * FROM [{sftp}/test_automate.csv] (txt, utf8, embedded labels, delimiter is ',', msq);\n"
                 f"STORE dfemu_sftp INTO [{sftp}/emu_prod_sftp.csv] (txt);\n")
    e.paso("crear emu_prod_sftp", lambda: poner_script(t, "emu_prod_sftp", leer_sftp))
    e.paso("recarga SUCCEEDED (LOAD + STORE en SFTP)", lambda: recarga_ok(t, "emu_prod_sftp", 600))

    def en_servidor() -> str:
        listado = lab("docker run --rm -v /srv/sftp/sftpqlik/upload:/u:ro --entrypoint ls postgres:16-alpine -la /u")
        if not listado:
            return "sin DFEMU_LAB_SSH: verificacion de laboratorio omitida"
        exige("emu_prod_sftp.csv" in listado, "el STORE no dejo emu_prod_sftp.csv en el servidor")
        return "emu_prod_sftp.csv existe en el servidor"

    e.paso("laboratorio SSH: existe emu_prod_sftp.csv", en_servidor, reintentar=False)

    def bajar() -> str:
        res = t.file_download(lib=f"{sftp}/emu_prod_sftp.csv", format="csv")
        _c, filas = leer(ROOT / "out" / "downloads" / "emu_prod_sftp.csv")
        exige(len(filas) == 5000, f"{len(filas)} filas != 5000 (las de test_automate)")
        return res.splitlines()[0]

    e.paso("descargar el CSV del SFTP con file_download lib=", bajar)

    def carpeta_drive() -> str:
        for linea in t.script_get("emu_e2e_calidad").splitlines():
            if "GDDestino/" in linea:
                return linea.split("GDDestino/")[1].split("/")[0]
        raise AssertionError("la plantilla emu_e2e_calidad no tiene destino en GDDestino")

    carpeta = e.paso("carpeta de Drive de la plantilla", carpeta_drive)
    if not carpeta:
        return
    drive = f"lib://{ESPACIO}:GDDestino/{carpeta}/emu_prod_drive_probe.csv"
    texto = ("[dfemu_d]: LOAD * INLINE [\nid, nombre\n1, uno\n2, dos\n3, tres\n];\n"
             f"STORE dfemu_d INTO [{drive}] (txt);\nDROP TABLE dfemu_d;\n"
             f"[dfemu_vuelta]: LOAD * FROM [{drive}] (txt, utf8, embedded labels, delimiter is ',', msq);\n")
    e.paso("crear emu_prod_drive", lambda: poner_script(t, "emu_prod_drive", texto))
    e.paso("recarga SUCCEEDED (STORE + LOAD en Drive)", lambda: recarga_ok(t, "emu_prod_drive", 600))

    def filas_drive() -> str:
        r = t.app_eval("emu_prod_drive", "Count(id)")
        exige('"qText": "3"' in r, r)
        return "3 filas leidas de vuelta"

    e.paso("filas iguales al volver a leer", filas_drive)


def ui_off(t: mcp.Tools, e: Escenario) -> None:
    srv = mcp.Server(env={k: v for k, v in os.environ.items() if k != "DFEMU_MCP_ALLOW_UI"})

    def sin_ui() -> str:
        nombres = [x["name"] for x in srv.list_tools()]
        ui = [n for n in nombres if n.startswith("dfemu_ui") and n != "dfemu_ui_status"]
        exige(not ui, f"hay herramientas ui sin DFEMU_MCP_ALLOW_UI: {ui}")
        return f"{len(nombres)} herramientas, ninguna ui"

    e.paso("tools/list sin herramientas ui", sin_ui)

    def pivot() -> str:
        try:
            srv.tools.flow_add_node(DF_NOMBRE, "pivot", "Destino")
        except Exception as err:  # noqa: BLE001 - se espera el bloqueo
            exige("07-limitaciones-ui" in str(err), str(err))
            return "bloqueado con referencia a 07-limitaciones-ui.md"
        raise AssertionError("flow_add_node pivot fue aceptado")

    e.paso("flow_add_node pivot bloqueado", pivot, reintentar=False)

    def cli() -> str:
        env = {k: v for k, v in os.environ.items() if k != "DFEMU_ALLOW_UI"}
        p = subprocess.run([sys.executable, "-m", "emulator", "ui", "state"], capture_output=True, text=True,
                           cwd=ROOT, env=env, check=False)
        exige(p.returncode == 2, f"rc={p.returncode}")
        return "rc 2"

    e.paso("ui state -> codigo 2", cli, reintentar=False)


def diagnostico(t: mcp.Tools, e: Escenario) -> None:
    e.paso("descartar automatizacion previa", lambda: descartar_automatizacion(t, "emu_prod_auto_roto"))
    texto = e.paso("crear emu_prod_auto_roto", lambda: t.automation_template(
        "script_reload", "emu_prod_auto_roto", {"app": "00000000-0000-0000-0000-000000000000"},
        script_template="TRACE roto;"))
    auto = id_creado(texto) if texto else ""

    def roto() -> str:
        r = t.automation_run(auto)
        exige("failed" in r.lower(), r)
        exige("diagnostico" in r.lower() or "debug" in r.lower(), f"sin diagnostico ni debug: {r}")
        return r.splitlines()[0]

    e.paso("run failed con error, debug y diagnostico", roto, reintentar=False)
    e.paso("borrar la automatizacion", lambda: descartar_automatizacion(t, "emu_prod_auto_roto"))


ESCENARIOS: dict[str, Callable[[mcp.Tools, Escenario], None]] = {
    "sftp_drive": sftp_drive, "ui_off": ui_off, "diagnostico": diagnostico,
    "archivos": archivos, "script": script, "dataflow": dataflow, "lote": lote,
    "auto_script": auto_script, "auto_dataflow": auto_dataflow, "auto_retarget": auto_retarget, "impala_lectura": impala_lectura,
    "impala_escritura": impala_escritura, "auto_impala": auto_impala, "df_a_impala": df_a_impala, "pipeline": pipeline}


def limpiar(t: mcp.Tools) -> None:
    remote = t.remote(True)
    flows, files, autos = remote.list_emu()
    for f in flows:
        if f.name.startswith("emu_prod_"):
            remote.discard(f.app_id)
            print("borrada app", redact.texto(f.name))
    # emu_prod_trx.csv es la fuente de los flujos demo (emu_demo_*): se conserva
    propios = [n for n in files if n.startswith("emu_prod_") and n != TRX_CSV]
    if propios:
        remote.discard_files(propios)
        print("borrados archivos:", ", ".join(propios))
    for a in autos:
        if a["name"].startswith("emu_prod_"):
            remote.discard_automation(a["id"])
            print("borrada automatizacion", a["name"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--escenario", action="append", choices=sorted(ESCENARIOS), default=[])
    ap.add_argument("--apply", action="store_true", help="obligatorio: la campana escribe en el tenant")
    ap.add_argument("--limpiar", action="store_true")
    a = ap.parse_args(argv)
    if not a.apply:
        print("error: la campana escribe en el tenant; repite con --apply", file=sys.stderr)
        return 2
    console.utf8_stdout()
    t = mcp.Tools()
    if a.limpiar:
        limpiar(t)
        return 0
    bien = True
    for nombre in a.escenario:
        e = Escenario(nombre)
        try:
            ESCENARIOS[nombre](t, e)
        except Exception as err:  # noqa: BLE001 - se anota y se sigue con el siguiente escenario
            e.pasos.append({"paso": "escenario", "ok": False, "ms": 0, "detalle": redact.texto(f"{type(err).__name__}: {err}")})
        bien = e.guardar() and bien
    return 0 if bien else 1


if __name__ == "__main__":
    sys.exit(main())
