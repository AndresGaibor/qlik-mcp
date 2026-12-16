"""Genera la guía de la POC Data Flow -> Impala (HTML autocontenido y su .md) desde el código del escritor.

Uso: python scripts/guia_impala.py [--descargas]
Escribe docs/banco-de-pruebas/10-poc-dataflow-impala.{html,md}; con --descargas copia el HTML a
~/Downloads/Guia_Qlik_DataFlow_Automate_Impala_v2.html. Los scripts salen de `impala.pipeline_writer_script` y
`impala.writer_script`; las cifras de `MEDIDAS` se copian a mano de `out/e2e/<fecha>-poc_impala*.json`.
"""
from __future__ import annotations

import argparse
from collections.abc import Sequence
import html
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from emulator import automate_templates as at  # noqa: E402
from emulator import impala  # noqa: E402

DOCS = ROOT / "docs" / "banco-de-pruebas"
CONEXION = "Laboratorio:Conexion_Impala"
FILES = "lib://Espacio:DataFiles/emu_ventas_detalle.parquet|lib://Espacio:DataFiles/emu_ventas_ciudad.csv"
RESUMEN = "lib://Espacio:DataFiles/emu_ventas_a_impala_resumen.csv"

# Medido con scripts/poc_dataflow_impala.py (2026-12-16): 20000 filas, 13 columnas, lote 1000 en el resumen.
MEDIDAS: dict[str, Any] = {
    "antes": 38, "detalle_fps": 1111, "detalle_total": 19.0, "detalle_tipos": 1.0, "detalle_escr": 18.0,
    "ciudad_total": 1.0, "run": 44.1, "recarga_flujo": 6.5,
    "lotes": {500: (22.0, 909), 1000: (14.0, 1429), 2000: (10.0, 2000), 5000: (10.0, 2000)},
}

BLOQUES = [
    ("p_dataflow, p_mode, p_database, p_tables, p_app, p_summary", "Variables; solo las cuatro primeras se tocan."),
    ("buscarDataflow", ("Raw API Request `GET v1/items`, query `resourceType=app`, `resourceSubType=dataflow-prep`, "
                        "`name={ $.p_dataflow }`, `sort=+name`, `limit=100`.")),
    ("si_dataflow", "Condition `{ $.buscarDataflow.data[0].name }` = `{ $.p_dataflow }`; rama no: Output con el aviso."),
    ("DataflowApp", "Variable `{ $.buscarDataflow.data[0].resourceId }`."),
    ("GetLoadScript", "Get Load Script de `{ $.DataflowApp }`."),
    ("Archivos", "Variable `" + at._ARCHIVOS + "`."),
    ("HayArchivos / si_archivos", "`{if: { $.Archivos } = '', 'no', 'si'}` y Condition `= si`; rama no: Output."),
    ("DoReloadDataflow / si_DoReloadDataflow", "Do Reload del flujo y Condition `status = SUCCEEDED`."),
    ("Script / setLoadScript", ("Variable con el script genérico (`SET vFiles = '{ $.Archivos }'`...) "
                                "y Set Load Script en `{ $.p_app }`.")),
    ("DoReload / si_DoReload", "Do Reload de la app escritora y Condition `status = SUCCEEDED`."),
    ("output", "Archivos, base, modo, estado y ruta del resumen."),
]

TIPOS = [("BIGINT", "todos los valores son enteros, sin ceros a la izquierda y hasta 18 dígitos"),
         ("DOUBLE", "numéricos con decimales"),
         ("TIMESTAMP", "`YYYY-MM-DD` o `YYYY-MM-DD hh:mm:ss` (también con `T`)"),
         ("STRING", "todo lo demás: ceros a la izquierda, mezclas, más de 18 dígitos, texto")]
MODOS = [("replace", "borra la tabla y la crea (por defecto; idempotente)"),
         ("append", "crea si no existe e inserta; con columnas nuevas falla: usa replace"),
         ("truncate", "crea si no existe, vacía e inserta"),
         ("create", "crea si no existe; si ya tiene filas, falla antes de insertar")]


def scripts() -> tuple[str, str]:
    pipe = impala.pipeline_writer_script(CONEXION, FILES, RESUMEN, tables={"emu_ventas_ciudad": "emu_ciudades"},
                                         dataflow="emu_ventas")
    simple = impala.writer_script(CONEXION, "emu_ventas_detalle", "lib://Espacio:DataFiles/emu_ventas_detalle.parquet",
                                  mode="replace")
    return pipe, simple


def tabla(cabeceras: list[str], filas: Sequence[tuple[object, ...]]) -> str:
    out = ["| " + " | ".join(cabeceras) + " |", "|" + "---|" * len(cabeceras)]
    out += ["| " + " | ".join(str(c) for c in f) + " |" for f in filas]
    return "\n".join(out)


def markdown() -> str:
    pipe, simple = scripts()
    m = MEDIDAS
    lotes = tabla(["Filas por INSERT", "Segundos (20 000 filas)", "Filas/s"],
                  [(n, s, f) for n, (s, f) in m["lotes"].items()])
    return f"""# POC Data Flow → Impala automática

Generado por `scripts/guia_impala.py`. Una automatización por Data Flow: cada ejecución busca el flujo por nombre,
lee qué archivos escribe, lo recarga y escribe en Impala una tabla por archivo (CSV, Parquet o QVD) con los tipos
medidos, y deja un resumen con tiempos.

## 1. Qué resuelve
- El escritor iba a ~{m["antes"]} filas/s (un `Peek` por celda); ahora carga en bloque: {m["detalle_fps"]} filas/s con lote 1000.
- La lista de archivos ya no se fija al crear: se lee del flujo en cada ejecución.
- `create` falla antes de insertar si la tabla ya tiene filas.
- Nombres de tabla y columna normalizados (`Ventas Mensuales` → `ventas_mensuales`).
- `dfemu_pipeline_create` exige política (`emu_`) también sobre el Data Flow que recarga.
- `dfemu_flow_build` admite varios destinos y Parquet/QVD.

## 2. Para el usuario funcional
1. En el Data Flow, añade destinos en DataFiles (CSV o Parquet, uno o varios).
2. Abre la automatización `<flujo>_a_impala` y cambia solo `p_dataflow`, `p_mode`, `p_database` y `p_tables`
   (`archivo=tabla|archivo=tabla`, vacío = automático). Pulsa Run o prográmala.
3. Lee el Output y el CSV `<automatización>_resumen.csv` (filas, tipos y segundos por archivo).

Comprobación: `SELECT COUNT(*) FROM default.emu_ventas_detalle;` y `DESCRIBE default.emu_ventas_detalle;`.

## 3. Montaje
Con el MCP: `dfemu_pipeline_create {{flow, dry_run: true}}` → sin `dry_run` → `dfemu_automation_run`.
A mano, los bloques en este orden:

{tabla(["Bloque", "Contenido"], BLOQUES)}

## 4. Script genérico (app escritora)
```qlik
{pipe}```

El escritor de un solo archivo (`dfemu_impala_script kind=writer`) usa el mismo generador:
`SET vFile = 'lib://Espacio:DataFiles/emu_ventas_detalle.parquet'`, formato literal en el `LOAD`.

## 5. Tipos
{tabla(["Tipo", "Cuándo"], TIPOS)}

## 6. Modos
{tabla(["Modo", "Qué hace"], MODOS)}

## 7. Resultados medidos (20 000 filas, 13 columnas, Parquet + CSV)
- Recarga del Data Flow: {m["recarga_flujo"]} s. Run completo de la automatización: {m["run"]} s.
- `emu_ventas_detalle`: lectura 0 s, tipos {m["detalle_tipos"]} s, escritura {m["detalle_escr"]} s, total {m["detalle_total"]} s.
- Antes: ~{m["antes"]} filas/s; después: {m["detalle_fps"]} filas/s con lote 1000 (≈{m["detalle_fps"] // m["antes"]}×).

{lotes}

Lote por defecto: 2000 (empata con 5000; se elige el menor). Resolución del reloj de Qlik: 1 s.

## 8. Límites
Sin `merge`; `append` con columnas nuevas falla (usa `replace`); un emoji fuera del plano básico llega como dos U+FFFD;
`SET Verbatim = 1` no conserva los espacios de los extremos en el `LOAD`; el nombre del Data Flow debe ser único;
rutas con `'` y campos con `]` no se admiten; una ejecución a la vez por automatización (la app escritora es
compartida); `.xlsx` no se escribe; Automate no tiene bloque Error medido, las ramas «no» terminan en Output.
En Automate `regexparseall` falla con `lib://` o `[^\\]` dentro del grupo: se usa `INTO \\[(lib:.*?)\\]`.

## 9. Problemas frecuentes
- «No hay un Data Flow llamado…»: `p_dataflow` no coincide exactamente.
- «dos archivos van a la misma tabla»: renombra uno con `p_tables`.
- Recarga escritora `FAILED`: abre su registro; las líneas `dfemu:` dicen archivo y causa.

## 10. Replicar la POC
Requisitos: CLI `qlik` con contexto, `dfemu.local.json`, conexión Impala visible, `DFEMU_LAB_SSH` opcional.
`python scripts/poc_dataflow_impala.py --apply` (resultados en `out/e2e/`); limpieza: `--limpiar --apply`.
Escritor simple de ejemplo ({len(simple.splitlines())} líneas) con `dfemu_impala_script`.
"""


CSS = """body{font:15px/1.55 system-ui,sans-serif;max-width:980px;margin:2rem auto;padding:0 1rem;color:#1d2433}
h1,h2{color:#0a5c3a}pre{background:#0f1a14;color:#d7f5e3;padding:1rem;overflow:auto;border-radius:6px;font-size:12px}
table{border-collapse:collapse;margin:.8rem 0}td,th{border:1px solid #c9d3cc;padding:.3rem .6rem;text-align:left}
button{margin:.2rem .4rem .6rem 0;padding:.3rem .8rem;border:1px solid #0a5c3a;background:#fff;border-radius:4px;cursor:pointer}
@media print{button{display:none}pre{white-space:pre-wrap}}"""

JS = """function copiar(id){navigator.clipboard.writeText(document.getElementById(id).innerText)}
function bajar(id,n){const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([document.getElementById(id).innerText],{type:'text/plain'}));a.download=n;a.click()}
const D={replace:'DROP + CREATE + INSERT. Repetir no duplica.',append:'CREATE IF NOT EXISTS + INSERT. Acumula filas.',truncate:'CREATE IF NOT EXISTS + TRUNCATE + INSERT.',create:'CREATE IF NOT EXISTS; si la tabla ya tiene filas falla ANTES de insertar.'};
function modo(){const f=+document.getElementById('f').value||0,m=document.getElementById('m').value,p=+document.getElementById('p').value||0;
let r=m==='append'?p+f:(m==='create'&&p>0?p+' (falla, no inserta)':f);document.getElementById('o').textContent=D[m]+' Filas tras la ejecucion: '+r}"""

SVG = ('<svg viewBox="0 0 880 90" width="100%" role="img" aria-label="Flujo">'
       + "".join(f'<rect x="{10 + i * 220}" y="15" width="200" height="60" rx="8" fill="none" stroke="currentColor"/>'
                 f'<text x="{110 + i * 220}" y="50" text-anchor="middle" font-size="14" fill="currentColor">{t}</text>'
                 for i, t in enumerate(["1 Buscar el flujo", "2 Leer sus archivos", "3 Recargar el flujo", "4 Escribir en Impala"]))
       + "</svg>")


def md_a_html(md: str) -> str:
    """Conversión mínima: títulos, listas, tablas, bloques de código, `código` y párrafos."""
    out: list[str] = []
    lineas = md.split("\n")
    i = 0
    n_code = 0
    while i < len(lineas):
        ln = lineas[i]
        if ln.startswith("```"):
            i += 1
            buf = []
            while not lineas[i].startswith("```"):
                buf.append(lineas[i])
                i += 1
            n_code += 1
            cid = f"c{n_code}"
            out.append(f'<button onclick="copiar(\'{cid}\')">Copiar</button>'
                       f'<button onclick="bajar(\'{cid}\',\'dfemu_impala.qvs\')">Descargar .qvs</button>'
                       f'<pre id="{cid}">{html.escape(chr(10).join(buf))}</pre>')
        elif ln.startswith("|"):
            filas = []
            while i < len(lineas) and lineas[i].startswith("|"):
                filas.append([c.strip() for c in lineas[i].strip("|").split("|")])
                i += 1
            i -= 1
            cab, cuerpo = filas[0], filas[2:]
            t = "<tr>" + "".join(f"<th>{inline(c)}</th>" for c in cab) + "</tr>"
            t += "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in f) + "</tr>" for f in cuerpo)
            out.append(f"<table>{t}</table>")
        elif ln.startswith("## "):
            out.append(f"<h2>{inline(ln[3:])}</h2>")
            if ln[3:].startswith("1."):
                out.append(SVG)
            if ln[3:].startswith("6."):
                out.append('<p>Simulador: filas del archivo <input id="f" type="number" value="20000" oninput="modo()"> '
                           'filas previas <input id="p" type="number" value="0" oninput="modo()"> modo '
                           '<select id="m" onchange="modo()"><option>replace</option><option>append</option>'
                           '<option>truncate</option><option>create</option></select></p><p id="o"></p>')
        elif ln.startswith("# "):
            out.append(f"<h1>{inline(ln[2:])}</h1>")
        elif ln.strip():
            out.append(f"<p>{inline(ln)}</p>")
        i += 1
    return "\n".join(out)


def inline(t: str) -> str:
    partes = html.escape(t).split("`")
    return "".join(f"<code>{p}</code>" if k % 2 else p for k, p in enumerate(partes))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--descargas", action="store_true")
    a = ap.parse_args()
    md = markdown()
    (DOCS / "10-poc-dataflow-impala.md").write_text(md, encoding="utf-8")
    pagina = (f'<!doctype html><html lang="es"><meta charset="utf-8"><title>Data Flow a Impala</title>'
              f"<style>{CSS}</style><body>{md_a_html(md)}<script>{JS};modo()</script></body></html>")
    destino = DOCS / "10-poc-dataflow-impala.html"
    destino.write_text(pagina, encoding="utf-8")
    if a.descargas:
        shutil.copyfile(destino, Path.home() / "Downloads" / "Guia_Qlik_DataFlow_Automate_Impala_v2.html")
    print("guia escrita")
    return 0


if __name__ == "__main__":
    sys.exit(main())
