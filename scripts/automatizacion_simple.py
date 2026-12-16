"""Automatización "Data Flow -> Impala" para usuarios funcionales: se importa en Qlik Automate y se elige el Data Flow
y la app escritora en listas desplegables, sin escribir nombres ni ids.

Parte de la plantilla `dataflow_to_impala` (la probada) y le quita la búsqueda por nombre: el flujo y la app se eligen en
los bloques. La conexión y el resumen pasan a ser las variables `p_connection` y `p_summary`.

Uso:
  python scripts/automatizacion_simple.py --json RUTA.json      # archivo para importar en Automate (sin elegir)
  python scripts/automatizacion_simple.py --probar FLUJO APP --apply   # la crea en el tenant con esas elecciones,
                                                                     # la ejecuta, comprueba el resumen y la borra
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from emulator import automate_templates as at  # noqa: E402

CONEXION = "Espacio:Conexion_Impala"
RESUMEN = "lib://Espacio:DataFiles/emu_resumen_impala.csv"
QUITAR = {"p_dataflow", "p_app", "buscarDataflow", "si_dataflow", "DataflowApp"}


def pasos(flujo: str = "", app: str = "") -> list[at.Bloque]:
    """Pasos de la plantilla sin la búsqueda por nombre; `flujo` y `app` son las elecciones (ids) de los bloques."""
    base = at.plantilla("dataflow_to_impala", {"app": "a" * 24, "dataflow": "emu_x", "connection": CONEXION,
                                                 "summary": RESUMEN})
    salida: list[at.Bloque] = []
    for b in base:
        if b["name"] in QUITAR:
            continue
        t = json.dumps(b, ensure_ascii=False)
        for viejo, nuevo in (("{ $.DataflowApp }", flujo), ("{ $.p_app }", app),
                             ("SET vDataflow = '{ $.p_dataflow }';", "SET vDataflow = '';"),
                             ("{ $.p_dataflow }", "el Data Flow elegido"),
                             (f"LIB CONNECT TO '{CONEXION}'", "LIB CONNECT TO '{ $.p_connection }'"),
                             (f"INTO [{RESUMEN}]", "INTO [{ $.p_summary }]")):
            t = t.replace(viejo, nuevo)
        salida.append(json.loads(t))
    k = next(i for i, b in enumerate(salida) if b["name"] == "p_summary")
    salida.insert(k + 1, at.variable("p_connection", CONEXION, "Conexión Impala: Espacio:NombreConexion"))
    nombres = {b["name"] for b in salida}
    if QUITAR & nombres:
        raise ValueError(f"quedan bloques de la búsqueda: {QUITAR & nombres}")
    texto = json.dumps(salida, ensure_ascii=False)
    for resto in ("$.DataflowApp", "$.p_app", "$.p_dataflow"):
        if resto in texto:
            raise ValueError(f"quedó una referencia a {resto}")
    return salida


def probar(flujo: str, app: str, apply: bool) -> int:
    import e2e_produccion as base

    from emulator import automate, mcp, pipeline, redact

    if not apply:
        print("error: --probar escribe en el tenant; repite con --apply", file=sys.stderr)
        return 2
    t = mcp.Tools()
    remote = t.remote(False)
    espacios = {str(s["id"]): str(s["name"]) for s in remote.spaces()}
    conexion = pipeline.impala_connection(remote.connections(None), espacios, "")
    space_id = remote.space_id("")
    flujo_id = str(t._flow(flujo).app_id)
    app_id = str(t._app(app).app_id)
    nombre = "emu_poc_simple"
    resumen = f"lib://{espacios.get(space_id, '')}:DataFiles/{nombre}_resumen.csv"
    pasos_ok = pasos(flujo_id, app_id)
    for b in pasos_ok:
        if b["name"] == "p_connection":
            b["operations"][0]["value"] = conexion
        if b["name"] == "p_summary":
            b["operations"][0]["value"] = resumen
    base.descartar_automatizacion(t, nombre)
    a = automate.new(t.bridge(True), nombre, at.build_workspace(pasos_ok), "", space_id)
    try:
        print(redact.texto(str(base.correr(t, str(a["id"])))))
        texto = t.file_download(file=f"{nombre}_resumen.csv")
        import re
        ruta = re.search(r"-> out/downloads/(\S+)", texto)
        base.exige(ruta is not None, texto)
        cols, filas = base.leer(ROOT / "out" / "downloads" / (ruta.group(1) if ruta else ""))
        for f in filas:
            d = dict(zip(cols, f, strict=True))
            print(d["tabla"], d["filas_tabla"], d["estado"])
            base.exige(d["estado"] == "ok", str(d))
    finally:
        base.descartar_automatizacion(t, nombre)
        t.remote(True).discard_files([f"{nombre}_resumen.csv"])
    print("prueba terminada y limpiada")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", type=Path, help="escribe el archivo para importar en Automate")
    ap.add_argument("--probar", nargs=2, metavar=("FLUJO", "APP"))
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    if a.json:
        a.json.write_text(json.dumps(at.build_workspace(pasos()), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"escrito {a.json.name}")
    if a.probar:
        return probar(a.probar[0], a.probar[1], a.apply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
