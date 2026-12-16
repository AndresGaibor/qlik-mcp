"""POC Data Flow -> Impala automatica: dos archivos de salida (Parquet y CSV), tiempos y regresiones del escritor.

Construye `emu_poc_ventas` (una fuente, dos destinos), crea con `dfemu_pipeline_create` la automatizacion
`emu_poc_ventas_a_impala` y la ejecuta en varios modos. Escribe `out/e2e/<fecha>-poc_impala.json` (pasos y tiempos) y
`out/e2e/<fecha>-poc_impala_medidas.json` (cifras para la guia). Escribe en el tenant solo `emu_poc_*` y con --apply.

Uso: python scripts/poc_dataflow_impala.py --apply
     python scripts/poc_dataflow_impala.py --limpiar --apply
Todo lo impreso pasa por redact.texto; no se imprimen ids.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import duckdb  # noqa: E402
import e2e_produccion as base  # noqa: E402
from e2e_migracion import _borrar_apps, numero, sql_impala  # noqa: E402

from emulator import console, impala, mcp, pipeline, redact  # noqa: E402

FLOW = "emu_poc_ventas"
SRC = "emu_poc_trx.csv"
DET = "emu_poc_detalle.parquet"
CIU = "emu_poc_ciudad.csv"
AUTO = "emu_poc_ventas_a_impala"
RESUMEN = f"{AUTO}_resumen.csv"
FILAS = 20000
LOTES = (500, 1000, 2000, 5000)
MEDIDAS: dict[str, Any] = {"lotes": {}}


def fixture() -> tuple[Path, float, int]:
    """CSV de 20000 filas y, de DuckDB, la suma de `monto` y las ciudades distintas."""
    base.DATOS.mkdir(parents=True, exist_ok=True)
    destino = base.DATOS / SRC
    origen = (ROOT / "data" / "practica" / "transacciones.csv").as_posix()
    con = duckdb.connect()
    con.execute(f"COPY (SELECT * FROM read_csv('{origen}', header=true, all_varchar=true) LIMIT {FILAS}) "
                f"TO '{destino.as_posix()}' (HEADER, DELIMITER ',')")
    fila = base.una_fila(con, f"SELECT SUM(TRY_CAST(monto AS DOUBLE)), COUNT(DISTINCT ciudad) "
                              f"FROM read_csv('{destino.as_posix()}', header=true, all_varchar=true)")
    return destino, float(fila[0]), int(fila[1])


def cuenta(t: mcp.Tools, tabla: str) -> int:
    _, filas = sql_impala(t, f"SELECT COUNT(*) AS n FROM default.{tabla}")
    return int(float(filas[0][0]))


def resumen(t: mcp.Tools) -> list[dict[str, str]]:
    texto = t.file_download(file=RESUMEN)
    nombre = re.search(r"-> out/downloads/(\S+)", texto)
    base.exige(nombre is not None, texto)
    ruta = ROOT / "out" / "downloads" / (nombre.group(1) if nombre else "")
    cols, filas = base.leer(ruta)
    return [dict(zip(cols, f, strict=True)) for f in filas]


def correr_medido(t: mcp.Tools, auto: str) -> tuple[str, float]:
    t0 = time.monotonic()
    r = base.correr(t, auto)
    return r, round(time.monotonic() - t0, 1)


def poc(t: mcp.Tools, e: base.Escenario) -> None:
    ref = base.conexion_impala(t)
    destino, suma_duck, ciudades = fixture()
    cols = base.leer(destino)[0]
    e.paso("subir fixture de 20000 filas", lambda: t.file_upload(str(destino), SRC, overwrite=True))

    def descartar() -> str:
        base.descartar_si_existe(t, FLOW)
        base.descartar_automatizacion(t, AUTO)
        _borrar_apps(t, f"{AUTO}_app")
        return "descartado lo anterior"

    e.paso("descartar lo anterior", descartar)

    def spec(fan_out: bool = True) -> dict[str, Any]:
        calc = {"calculateFields": [{"newColumnName": "monto_abs", "expressionStatement": "Fabs(monto)",
                                     "anchorColumn": "", "rightOfAnchor": False, "fieldReferences": []}]}
        agg = {"groupBy": [{"fieldPath": "ciudad"}],
               "operations": [{"operation": "SUM", "fieldPaths": ["monto_abs"], "delimiter": ",",
                               "outputFieldPath": "total"}]}
        fuentes = [{"dataset": SRC, "label": "trx", "fields": cols}]
        pasos = [{"type": "calculate-fields", "label": "Monto abs", "after": "trx", "config": calc}]
        origen_agg = "Monto abs"
        if not fan_out:
            fuentes.append({"dataset": SRC, "label": "trx2", "fields": cols})
            pasos.append({"type": "calculate-fields", "label": "Monto abs 2", "after": "trx2", "config": calc})
            origen_agg = "Monto abs 2"
        pasos.append({"type": "aggregate", "label": "Por ciudad", "after": origen_agg, "config": agg})
        return {"name": FLOW, "sources": fuentes, "steps": pasos, "targets": [
            {"label": "Detalle", "file": DET, "after": "Monto abs", "connection": "DataFiles"},
            {"label": "Resumen ciudad", "file": CIU, "after": "Por ciudad", "connection": "DataFiles"}]}

    def construir() -> str:
        for fan_out in (True, False):
            try:
                r = base.construir_con_espera(t, spec(fan_out))
                base.exige(" VALID" in r.replace("-> ", " ") and "INVALID" not in r, r)
            except Exception as err:  # se prueba la variante sin fan-out
                if not fan_out:
                    raise
                MEDIDAS["fan_out"] = f"rechazado: {str(err)[:160]}"
                base.descartar_si_existe(t, FLOW)
                continue
            MEDIDAS.setdefault("fan_out", "aceptado" if fan_out else "rechazado: se usan dos fuentes")
            return r
        raise AssertionError("no se pudo construir")

    e.paso("construir el flujo con dos destinos", construir, reintentar=False)

    def recarga_flujo() -> str:
        t0 = time.monotonic()
        r = t.app_reload(FLOW, timeout=600)
        base.exige("SUCCEEDED" in r, r)
        MEDIDAS["recarga_dataflow_s"] = round(time.monotonic() - t0, 1)
        script = str(t.bridge(False).script_get(t._flow(FLOW).app_id))
        rutas = pipeline.stores(script)
        base.exige(len(rutas) == 2, f"{len(rutas)} destinos")
        base.exige(re.search(r"INTO \[[^\]]*emu_poc_detalle\.parquet\] \(parquet\)", script) is not None,
                   "el STORE del parquet no lleva (parquet)")
        return f"SUCCEEDED en {MEDIDAS['recarga_dataflow_s']} s; 2 destinos"

    e.paso("recargar el flujo: dos STORE, uno parquet", recarga_flujo, reintentar=False)

    def dry() -> str:
        r = t.pipeline_create(FLOW, dry_run=True)
        base.exige("emu_poc_detalle" in r and "emu_poc_ciudad" in r and "replace" in r, r)
        return r.splitlines()[0][:120]

    e.paso("pipeline_create dry_run", dry)
    texto = e.paso("pipeline_create", lambda: t.pipeline_create(FLOW), reintentar=False)
    auto = base.id_creado(str(texto)) if texto else ""
    base.exige(bool(auto), "sin automatizacion")

    def run1() -> str:
        _, seg = correr_medido(t, auto)
        MEDIDAS["run_completo_s"] = seg
        return f"run completo en {seg} s"

    e.paso("run completo (replace)", run1, reintentar=False)

    def comprobar_resumen() -> str:
        filas = resumen(t)
        base.exige(len(filas) == 2, f"{len(filas)} filas de resumen")
        for f in filas:
            base.exige(f["estado"] == "ok" and f["filas_tabla"] == f["filas_archivo"], str(f)[:200])
        por_tabla = {f["tabla"]: f for f in filas}
        base.exige(int(float(por_tabla["emu_poc_detalle"]["filas_archivo"])) == FILAS, "detalle != 20000")
        base.exige(int(float(por_tabla["emu_poc_ciudad"]["filas_archivo"])) == ciudades, "ciudad != DISTINCT")
        MEDIDAS["resumen"] = [{k: f[k] for k in ("archivo", "tabla", "formato", "filas_archivo", "columnas", "lotes",
                                                 "seg_lectura", "seg_tipos", "seg_escritura", "seg_total",
                                                 "filas_por_seg", "esquema")} for f in filas]
        for f in MEDIDAS["resumen"]:
            f["archivo"] = f["archivo"].rsplit("/", 1)[-1]
        return json.dumps({k: [f["tabla"], f["seg_total"], f["filas_por_seg"]] for k, f in enumerate(MEDIDAS["resumen"])})

    e.paso("resumen: 2 filas ok y filas_tabla = filas_archivo", comprobar_resumen, reintentar=False)

    def en_impala() -> str:
        _, fila = sql_impala(t, "SELECT COUNT(*) AS n, SUM(monto) AS s FROM default.emu_poc_detalle")
        base.exige(int(float(fila[0][0])) == FILAS and abs(float(fila[0][1]) - suma_duck) <= 0.01, str(fila))
        _, d = sql_impala(t, "DESCRIBE default.emu_poc_detalle")
        tipos = {r[0]: r[1] for r in d}
        base.exige(tipos.get("monto") == "double" and tipos.get("monto_abs") == "double", str(tipos))
        _, c = sql_impala(t, "DESCRIBE default.emu_poc_ciudad")
        MEDIDAS["tipos_detalle"] = tipos
        MEDIDAS["tipos_ciudad"] = {r[0]: r[1] for r in c}
        base.exige(MEDIDAS["tipos_ciudad"].get("ciudad") == "string" and MEDIDAS["tipos_ciudad"].get("total") == "double",
                   str(MEDIDAS["tipos_ciudad"]))
        return f"20000 filas, suma coincide; tipos {tipos}"

    e.paso("Impala: filas, suma y tipos", en_impala, reintentar=False)

    def idempotente() -> str:
        correr_medido(t, auto)
        n = cuenta(t, "emu_poc_detalle")
        base.exige(n == FILAS, str(n))
        return f"{n} filas tras repetir replace"

    e.paso("repetir replace: idempotente", idempotente, reintentar=False)

    def modo(valor: str, esperado: int) -> str:
        t.automation_set_params(auto, {"mode": valor})
        correr_medido(t, auto)
        n = cuenta(t, "emu_poc_detalle")
        base.exige(n == esperado, f"{n} != {esperado}")
        return f"{valor}: {n} filas"

    e.paso("append: 40000", lambda: modo("append", 2 * FILAS), reintentar=False)
    e.paso("replace otra vez: 20000", lambda: modo("replace", FILAS), reintentar=False)

    def renombre() -> str:
        t.automation_set_params(auto, {"tables": "emu_poc_detalle=emu_poc_detalle_v2"})
        correr_medido(t, auto)
        n = cuenta(t, "emu_poc_detalle_v2")
        t.automation_set_params(auto, {"tables": ""})
        base.exige(n == FILAS, str(n))
        return f"emu_poc_detalle_v2 con {n} filas"

    e.paso("renombre con tables", renombre, reintentar=False)

    def cambia_destino() -> str:
        t.flow_set_node(FLOW, "Resumen ciudad", {"settings": {"fileName": "emu_poc_ciudad_v2"}})
        try:
            correr_medido(t, auto)
            n = cuenta(t, "emu_poc_ciudad_v2")
        finally:
            t.flow_set_node(FLOW, "Resumen ciudad", {"settings": {"fileName": "emu_poc_ciudad"}})
        base.exige(n == ciudades, f"{n} != {ciudades}")
        return f"emu_poc_ciudad_v2 con {n} filas sin tocar la automatizacion"

    e.paso("el flujo cambia de destino: se detecta en la ejecucion", cambia_destino, reintentar=False)

    def rechazos() -> str:
        for params, pista in (({"dataflow": "ventas"}, "prefijo"), ({"tables": "x=ventas"}, "prefijo"),
                              ({"mode": "upsert"}, "modo")):
            try:
                t.automation_set_params(auto, params)
            except Exception as err:  # noqa: BLE001 - se espera el rechazo
                base.exige(pista in str(err), str(err))
            else:
                raise AssertionError(f"{params} fue aceptado")
        return "dataflow, tables y mode invalidos rechazados"

    e.paso("rechazos sin tocar el tenant", rechazos, reintentar=False)

    e.paso("tamano de lote", lambda: paso_lotes(t, ref), reintentar=False)
    e.paso("archivo vacio y modo create", lambda: paso_vacio_create(t, ref), reintentar=False)


def paso_lotes(t: mcp.Tools, ref: str) -> str:
    for n in LOTES:
        script = impala.writer_script(ref, f"emu_poc_lote_{n}", f"{base.LIB}/{DET}", mode="replace", batch_rows=n)
        base.poner_script(t, "emu_poc_lote", script)
        base.recarga_ok(t, "emu_poc_lote", 1800)
        seg = numero(t, "emu_poc_lote", "Sum(seg_escritura)")
        MEDIDAS["lotes"][str(n)] = {"seg": seg, "filas_por_seg": round(FILAS / seg) if seg else None}
    return json.dumps(MEDIDAS["lotes"])


def paso_vacio_create(t: mcp.Tools, ref: str) -> str:
    vacio = base.DATOS / "emu_poc_vacio.csv"
    vacio.write_text("id,texto\n", encoding="utf-8")
    t.file_upload(str(vacio), "emu_poc_vacio.csv", overwrite=True)
    s = impala.writer_script(ref, "emu_poc_vacio", f"{base.LIB}/emu_poc_vacio.csv", mode="replace")
    base.poner_script(t, "emu_poc_vacio", s)
    r0 = t.app_reload("emu_poc_vacio", timeout=600)
    MEDIDAS["archivo_vacio"] = "SUCCEEDED" if "SUCCEEDED" in r0 else "FAILED"
    c = impala.writer_script(ref, "emu_poc_detalle", f"{base.LIB}/{DET}", mode="create")
    base.poner_script(t, "emu_poc_create", c)
    r1 = t.app_reload("emu_poc_create", timeout=600)
    base.exige("FAILED" in r1, "create sobre una tabla con filas no fallo")
    n = cuenta(t, "emu_poc_detalle")
    base.exige(n == FILAS, f"create cambio la tabla: {n}")
    return f"archivo vacio: {MEDIDAS['archivo_vacio']}; create falla antes de insertar ({n} filas)"


def limpiar(t: mcp.Tools) -> None:
    ref = base.conexion_impala(t)
    tablas = ["emu_poc_detalle", "emu_poc_ciudad", "emu_poc_detalle_v2", "emu_poc_ciudad_v2", "emu_poc_vacio",
              *(f"emu_poc_lote_{n}" for n in LOTES)]
    drops = "\n".join(line for tabla in tablas for line in impala.drop_script(ref, tabla).splitlines()
                      if not line.startswith("LIB CONNECT"))
    base.poner_script(t, "emu_poc_limpieza", f"LIB CONNECT TO '{ref}';\n{drops}\n")
    base.recarga_ok(t, "emu_poc_limpieza", 1800)
    remote = t.remote(True)
    flows, files, autos = remote.list_emu()
    for f in flows:
        if f.name.startswith("emu_poc_"):
            remote.discard(f.app_id)
    for a in autos:
        if a["name"].startswith("emu_poc_"):
            remote.discard_automation(a["id"])
    propios = [n for n in files if n.startswith("emu_poc_")]
    if propios:
        remote.discard_files(propios)
    while _borrar_apps_poc(t):
        pass
    print("limpieza hecha")


def _borrar_apps_poc(t: mcp.Tools) -> int:
    response = t.bridge(True).get("v1/items", {"resourceType": "app", "name": "emu_poc_", "limit": 100})
    items = response.get("data", []) if isinstance(response, dict) else response
    objetivo = [str(i["resourceId"]) for i in items if str(i.get("name", "")).startswith("emu_poc_")]
    for app_id in objetivo:
        t.remote(True).discard(app_id)
    return len(objetivo)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="obligatorio: la POC escribe en el tenant")
    ap.add_argument("--limpiar", action="store_true")
    ap.add_argument("--solo", choices=("lotes", "vacio"), help="repite solo ese paso (necesita la POC ya construida)")
    a = ap.parse_args(argv)
    if not a.apply:
        print("error: la POC escribe en el tenant; repite con --apply", file=sys.stderr)
        return 2
    console.utf8_stdout()
    t = mcp.Tools()
    if a.limpiar:
        limpiar(t)
        return 0
    e = base.Escenario("poc_impala" + (f"_{a.solo}" if a.solo else ""))
    try:
        if a.solo:
            ref = base.conexion_impala(t)
            paso = paso_lotes if a.solo == "lotes" else paso_vacio_create
            e.paso(a.solo, lambda: paso(t, ref), reintentar=False)
        else:
            poc(t, e)
    except Exception as err:  # noqa: BLE001 - se anota y se guarda lo medido
        e.pasos.append({"paso": "escenario", "ok": False, "ms": 0, "detalle": redact.texto(f"{type(err).__name__}: {err}")})
    medidas = base.OUT / f"{date.today().isoformat()}-poc_impala_medidas.json"
    if a.solo and medidas.exists():
        MEDIDAS.update({**json.loads(medidas.read_text(encoding="utf-8")), **{k: v for k, v in MEDIDAS.items() if v}})
    medidas.write_text(json.dumps(MEDIDAS, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if e.guardar() else 1


if __name__ == "__main__":
    sys.exit(main())
