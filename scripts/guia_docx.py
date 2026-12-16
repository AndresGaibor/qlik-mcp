"""Genera la guía manual (Word) Data Flow -> Impala, sin MCP ni dfemu: solo la interfaz de Qlik Cloud.

El script de Impala vive en una variable de la automatización y no se edita: se configura con variables `p_`.

Uso: python scripts/guia_docx.py [--destino RUTA.docx]   (por omisión, ~/Downloads/Guia_Data_Flow_a_Impala_manual.docx)
El script del anexo sale de la plantilla `dataflow_to_impala` (la misma que se probó en el tenant); las cifras son las medidas en
la POC (`docs/banco-de-pruebas/10-poc-dataflow-impala.md`). Solo depende de python-docx.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import automatizacion_simple  # noqa: E402

VERDE = RGBColor(0x0A, 0x5C, 0x3A)
doc = Document()


def estilos() -> None:
    for s in doc.sections:
        s.left_margin = s.right_margin = Cm(2.2)
        s.top_margin = s.bottom_margin = Cm(2.0)
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    doc.styles["Normal"].paragraph_format.space_after = Pt(6)
    for n, sz in (("Heading 1", 18), ("Heading 2", 14), ("Heading 3", 12)):
        st = doc.styles[n]
        st.font.name, st.font.size, st.font.bold, st.font.color.rgb = "Calibri", Pt(sz), True, VERDE
        st.paragraph_format.space_before, st.paragraph_format.space_after = Pt(14), Pt(6)


def shade(cell, color: str) -> None:
    s = OxmlElement("w:shd")
    s.set(qn("w:val"), "clear")
    s.set(qn("w:fill"), color)
    cell._tc.get_or_add_tcPr().append(s)


def borders(cell, left: str | None = None, color: str = "999999") -> None:
    b = OxmlElement("w:tcBorders")
    for side in ("top", "left", "bottom", "right"):
        e = OxmlElement(f"w:{side}")
        grueso = side == "left" and left
        e.set(qn("w:val"), "single")
        e.set(qn("w:color"), left if grueso and left else color)
        e.set(qn("w:sz"), "24" if grueso else "4")
        b.append(e)
    cell._tc.get_or_add_tcPr().append(b)


def runs(p, text: str, size: float | None = None) -> None:
    for part in re.split(r"(`[^`]+`|\*\*[^*]+\*\*)", text):
        if not part:
            continue
        if part.startswith("`"):
            r = p.add_run(part[1:-1])
            r.font.name, r.font.size = "Consolas", Pt(9.5)
            r.font.color.rgb = RGBColor(0x8A, 0x1C, 0x1C)
            continue
        r = p.add_run(part[2:-2].replace("`", "") if part.startswith("**") else part)
        r.bold = part.startswith("**")
        if size:
            r.font.size = Pt(size)


def para(text: str) -> None:
    runs(doc.add_paragraph(), text)


def head(text: str, n: int = 1) -> None:
    doc.add_heading(text, n)


def bullets(items: Sequence[str], style: str = "List Bullet") -> None:
    for t in items:
        runs(doc.add_paragraph(style=style), t)


def gap() -> None:
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def callout(titulo: str, texto: str, color: str = "0A5C3A", fondo: str = "E8F3EC") -> None:
    c = doc.add_table(rows=1, cols=1).cell(0, 0)
    shade(c, fondo)
    borders(c, left=color, color=fondo)
    c.text = ""
    p = c.paragraphs[0]
    r = p.add_run(titulo + "  ")
    r.bold = True
    r.font.color.rgb = RGBColor.from_string(color)
    runs(p, texto)
    gap()


def aviso(titulo: str, texto: str) -> None:
    callout(titulo, texto, "B45F06", "FDF1E3")


def code(texto: str, size: float = 8.5) -> None:
    c = doc.add_table(rows=1, cols=1).cell(0, 0)
    shade(c, "F4F4F4")
    borders(c)
    c.text = ""
    p = c.paragraphs[0]
    lineas = texto.strip("\n").split("\n")
    for k, ln in enumerate(lineas):
        r = p.add_run(ln)
        r.font.name, r.font.size = "Consolas", Pt(size)
        if k < len(lineas) - 1:
            r.add_break()
    gap()


def table(cab: Sequence[str], filas: Sequence[Sequence[object]], anchos: Sequence[float] | None = None) -> None:
    t = doc.add_table(rows=1 + len(filas), cols=len(cab))
    t.style = "Table Grid"
    for j, h in enumerate(cab):
        c = t.cell(0, j)
        c.text = ""
        shade(c, "0A5C3A")
        r = c.paragraphs[0].add_run(h)
        r.bold, r.font.size = True, Pt(10)
        r.font.color.rgb = RGBColor(255, 255, 255)
    for i, f in enumerate(filas, 1):
        for j, v in enumerate(f):
            c = t.cell(i, j)
            c.text = ""
            runs(c.paragraphs[0], str(v), size=10)
            if i % 2 == 0:
                shade(c, "F3F7F4")
    if anchos:
        t.autofit = False
        for j, w in enumerate(anchos):
            t.columns[j].width = Cm(w)
        for row in t.rows:
            for j, w in enumerate(anchos):
                row.cells[j].width = Cm(w)
    gap()


def campo(run, instruccion: str) -> None:
    for tipo, txt in (("begin", None), (None, instruccion), ("separate", None), ("end", None)):
        if tipo:
            e = OxmlElement("w:fldChar")
            e.set(qn("w:fldCharType"), tipo)
        else:
            e = OxmlElement("w:instrText")
            e.set(qn("xml:space"), "preserve")
            e.text = txt
        run._r.append(e)


def portada() -> None:
    for _ in range(5):
        doc.add_paragraph()
    r = doc.add_paragraph().add_run("Del Data Flow de Qlik\na Impala, automático")
    r.font.size, r.bold, r.font.color.rgb = Pt(34), True, VERDE
    r = doc.add_paragraph().add_run("Guía manual, desde la interfaz de Qlik Cloud")
    r.font.size, r.font.color.rgb = Pt(15), RGBColor(0x55, 0x55, 0x55)
    doc.add_paragraph()
    callout("En una frase:", "construyes un Data Flow que escribe archivos y una automatización de Qlik los carga en "
            "Impala, una tabla por archivo, con los tipos deducidos y un resumen de filas y tiempos. "
            "No hace falta ninguna herramienta aparte: solo Qlik Cloud y un script que se pega una vez.")
    for _ in range(5):
        doc.add_paragraph()
    para("Las cifras son de una prueba real (20 000 filas, 13 columnas, Parquet y CSV) hecha en un tenant de Qlik Cloud "
         "en diciembre de 2026.")
    doc.add_page_break()
    head("Contenido")
    campo(doc.add_paragraph().add_run(), 'TOC \\o "1-2" \\h \\z \\u')
    para("(En Word: clic derecho sobre esta línea → Actualizar campo, para ver el índice.)")
    doc.add_page_break()


def pie() -> None:
    p = doc.sections[0].footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run("Data Flow de Qlik → Impala · página ").font.size = Pt(9)
    r = p.add_run()
    r.font.size = Pt(9)
    campo(r, "PAGE")


def script_automate() -> str:
    """Valor de la variable `Script` de la automatización que se entrega (la plantilla probada, sin editar)."""
    bloque = next(b for b in automatizacion_simple.pasos() if b["name"] == "Script")
    return str(bloque["operations"][0]["value"])


SCRIPT = script_automate()


def contenido() -> None:
    head("1. Qué hace y cómo funciona")
    para("Tienes un Data Flow que termina en uno o varios archivos (CSV, Parquet o QVD). Una **automatización** de "
         "Qlik Automate hace todo lo demás, y se lanza con un botón o por horario. **El script no se edita nunca**: "
         "va dentro de la automatización y se configura solo con variables.")
    table(["Pieza", "Qué es", "Dónde se hace"], [
        ["Archivo de origen", "El CSV con los datos de partida", "Qlik Cloud, archivos de datos del espacio"],
        ["Data Flow", "Transforma y escribe los archivos de salida", "Qlik Cloud, flujos de datos"],
        ["App escritora", "Una app **vacía**: Automate le pone el script en cada ejecución", "Qlik Cloud, apps"],
        ["Automatización", "Se importa de un archivo ya hecho; eliges el flujo y la app en listas y rellenas 5 variables", "Qlik Automate"]], [3.4, 7.2, 5.4])
    head("Qué pasa en cada ejecución", 2)
    table(["Paso", "Qué hace"], [
        ["1", "Lee el script del Data Flow que elegiste y extrae los archivos que escribe (sus destinos). Si cambias un destino, lo detecta solo."],
        ["2", "Recarga el Data Flow. Si falla, se detiene y lo dice."],
        ["3", "Escribe en la app escritora el script genérico con tus variables y la recarga."],
        ["4", "El script lee cada archivo, deduce los tipos, crea la tabla según el modo, inserta por lotes y comprueba el recuento."],
        ["5", "Deja un CSV de resumen: filas, columnas, tipos y segundos por archivo."]], [1.5, 14.5])
    head("Tipos y nombres que deduce", 2)
    bullets(["`BIGINT`: enteros de hasta 18 dígitos sin ceros a la izquierda.",
             "`DOUBLE`: decimales. `TIMESTAMP`: `AAAA-MM-DD` o `AAAA-MM-DD hh:mm:ss`. `STRING`: todo lo demás.",
             "Nombres de tabla y de columna normalizados: minúsculas, sin acentos, lo raro pasa a `_`."])
    head("2. Antes de empezar")
    bullets(["Un tenant de Qlik Cloud y un **espacio** donde puedas crear apps, flujos de datos y automatizaciones.",
             ("Una **conexión de datos a Impala** en ese espacio. Apunta su nombre exacto: se escribe "
             "`Espacio:NombreConexion`."),
             "Permiso para crear tablas y escribir en la base de Impala de destino (por omisión `default`).",
             "Un CSV de origen."])
    aviso("Sobre los nombres de menú:", "los pasos de interfaz describen las acciones en términos generales de Qlik "
          "Cloud. Los nombres exactos de menús y botones cambian con la versión y el idioma del tenant, y esta guía no "
          "se ha comprobado pulsando la interfaz paso a paso. Lo medido son el script, los tiempos y el comportamiento "
          "de cada bloque de Automate.")

    head("3. Paso a paso")
    head("Paso 1. Subir el archivo de origen", 2)
    para("En el espacio, sube el CSV como **archivo de datos**. Queda en la conexión `DataFiles` del espacio. "
         "Primeras filas del ejemplo:")
    code("transaccion_id,cuenta_id,cliente_id,fecha_ts,fecha_raw,tipo,monto,monto_texto,canal,ciudad,comercio,estado\n"
         "T000000001,A0000024,C000469,2026-05-20 00:08:51,2026-05-20 00:08:51,COMPRA,-38.75,38.75,ATM,Loja,SUPERMERCADO AKÍ,APROBADA")
    head("Paso 2. Crear el Data Flow", 2)
    bullets(["Crea un **flujo de datos** nuevo en el espacio y ponle nombre, por ejemplo `emu_poc_ventas`.",
             "Añade como **fuente** el archivo subido.",
             ("Añade los procesadores que necesites. El ejemplo usa *Calcular campos* (`monto_abs = Fabs(monto)`) y "
             "*Agregar* (agrupar por `ciudad`, sumar `monto_abs` como `total`)."),
             ("Añade uno o varios **destinos**: conexión `DataFiles`, nombre del archivo y formato. En el ejemplo: "
             "`emu_poc_detalle.parquet` (Parquet) y `emu_poc_ciudad.csv` (CSV)."),
             "Ejecuta el flujo y comprueba que termina bien y que los archivos aparecen en los archivos de datos."],
            "List Number")
    aviso("Medido:", "el servidor rechazó un flujo en el que un mismo nodo alimentaba a dos ramas (REJECTED). En la "
          "prueba se resolvió con dos fuentes del mismo archivo, una para cada rama.")
    head("Paso 3. Crear la app escritora (vacía)", 2)
    para("Crea una **app nueva** en el espacio, por ejemplo `emu_poc_ventas_a_impala_app`, y **no le pongas nada**. "
         "Automate le escribe el script en cada ejecución.")
    head("Paso 4. Importar la automatización", 2)
    para("Junto a esta guía va el archivo `Automatizacion_DataFlow_a_Impala.json`. Ya trae todos los bloques y el "
         "script: no hay que construir nada.")
    bullets(["En **Qlik Automate**, crea una automatización nueva (en blanco).",
             ("Haz **clic derecho** en el lienzo vacío y elige la opción de **importar / cargar el espacio de trabajo** "
             "(la que complementa a *Download workspace*, que es la de exportar). Selecciona el archivo `.json`."),
             "Aparece la automatización completa. Ponle un nombre, por ejemplo `emu_poc_ventas_a_impala`."],
            "List Number")
    aviso("Sin medir:", "el archivo se creó con el mismo formato con el que la API crea automatizaciones y la "
          "automatización resultante se ejecutó en el tenant, pero la **importación desde el editor** no se probó. "
          "Qlik documenta que se importa y exporta con clic derecho en el lienzo. Si no te deja importar, usa el "
          "Anexo A para montarla a mano.")
    head("Paso 5. Elegir el Data Flow y la app (en listas)", 2)
    para("Hay cuatro bloques con una lista desplegable. **Eliges de la lista; no escribes nombres ni ids.**")
    table(["Bloque", "Qué eliges"], [
        ["**Get Load Script**", "tu **Data Flow**"],
        ["**Do Reload** (el primero, `DoReloadDataflow`)", "el **mismo Data Flow**"],
        ["**Set Load Script**", "la **app escritora** del paso 3"],
        ["**Do Reload** (el segundo, `DoReload`)", "la **misma app escritora**"]], [7, 9])
    callout("Regla simple:", "el Data Flow se elige en los dos primeros bloques y la app, en los dos últimos. "
            "Siempre el mismo en cada pareja. Para usar otro flujo, cambia solo esas dos listas.")
    head("Paso 6. Rellenar las variables", 2)
    para("Están al principio de la automatización. Son las únicas cosas que escribes:")
    table(["Variable", "Qué poner", "Ejemplo"], [
        ["`p_mode`", "qué hacer con la tabla: `replace` (borrar y volver a cargar), `append` (añadir), `truncate` (vaciar y cargar) o `create` (solo si está vacía)", "`replace`"],
        ["`p_database`", "base de Impala donde se crean las tablas", "`default`"],
        ["`p_tables`", "normalmente vacío. Solo si quieres otro nombre para una tabla: `archivo=tabla`", "(vacío)"],
        ["`p_connection`", "tu conexión Impala, como `Espacio:NombreConexion`", "`Espacio:Conexion_Impala`"],
        ["`p_summary`", "dónde guardar el CSV de resumen (misma conexión `DataFiles`; el archivo empieza por `emu_`)", "`lib://Espacio:DataFiles/emu_resumen_impala.csv`"]],
        [3, 8.4, 4.6])
    callout("Medido:", "esta versión (sin búsqueda por nombre, con el flujo y la app elegidos y con `p_connection` y "
            "`p_summary` como variables) se ejecutó en el tenant con el Data Flow y la app de la prueba: terminó sin "
            "avisos, las dos tablas quedaron con 20 000 y 10 filas (`estado = ok`) y el resumen se guardó en la ruta de "
            "`p_summary`.")
    callout("Prefijo `emu_`:", "el script solo permite crear tablas que empiecen por `emu_`, y el resumen también debe "
            "empezar por `emu_`. Si necesitas otro prefijo, es un ajuste técnico del script (Anexo B): pídelo a quien "
            "mantiene la herramienta.")
    head("Paso 5. Ejecutar y leer el resumen", 2)
    bullets(["Pulsa **Run** (o programa la automatización). En la prueba, el run completo con dos destinos tardó **44,1 s**.",
             "Abre el CSV de resumen que indica `p_summary`. Una fila por archivo:"])
    table(["Archivo", "Tabla", "Filas", "Cols", "Lotes", "Tipos (s)", "Escritura (s)", "Total (s)", "Filas/s", "Estado"], [
        ["emu_poc_detalle.parquet", "emu_poc_detalle", "20 000", "13", "20", "1", "18", "19", "1 111", "ok"],
        ["emu_poc_ciudad.csv", "emu_poc_ciudad", "10", "2", "1", "0", "1", "1", "10", "ok"]],
        [3.4, 2.6, 1.3, 1, 1.1, 1.4, 1.7, 1.4, 1.3, 1])
    para("`estado = ok` quiere decir que las filas de la tabla son las anteriores más las del archivo. Los tipos "
         "deducidos de la tabla de detalle (columna `esquema` del resumen):")
    code("transaccion_id STRING, cuenta_id STRING, cliente_id STRING, fecha_ts TIMESTAMP, fecha_raw DOUBLE,\n"
         "tipo STRING, monto DOUBLE, monto_texto DOUBLE, canal STRING, ciudad STRING, comercio STRING,\n"
         "estado STRING, monto_abs DOUBLE")
    aviso("Cosa que sorprende:", "`fecha_raw` llegó como DOUBLE y no como fecha, porque el flujo la escribió como número "
          "de fecha de Qlik. No se investigó más. Si la necesitas como fecha, conviértela en el flujo antes de escribirla.")
    head("Paso 6. Comprobar en Impala", 2)
    code("SELECT COUNT(*), SUM(monto) FROM default.emu_poc_detalle;   -- 20000 y la suma del origen\n"
         "DESCRIBE default.emu_poc_detalle;")
    para("En la prueba el recuento fue 20 000 y la suma de `monto` coincidió con la calculada aparte sobre el CSV.")
    head("Cambiar el comportamiento", 2)
    para("Cambias variables (o la lista de un bloque) y vuelves a pulsar Run:")
    table(["Variable", "Valores", "Efecto"], [
        ["`p_mode`", "`replace`", "borra la tabla y la crea de nuevo; repetir no duplica filas"],
        ["`p_mode`", "`append`", "crea si no existe y añade filas; falla si el archivo trae columnas nuevas"],
        ["`p_mode`", "`truncate`", "crea si no existe, vacía e inserta"],
        ["`p_mode`", "`create`", "crea si no existe; si la tabla ya tiene filas, falla **antes** de insertar"],
        ["`p_database`", "otra base existente", "esquema destino"],
        ["`p_tables`", "`emu_poc_detalle=emu_detalle_v2`", "renombra la tabla de un archivo (clave: nombre del archivo sin extensión); varios con `|`"],
        ["listas de los bloques", "otro Data Flow u otra app", "apunta la automatización a otro flujo (cambia los dos bloques de cada pareja)"]], [3, 5.4, 7.6])

    head("4. Qué se midió")
    table(["Prueba", "Resultado"], [
        ["`replace` dos veces seguidas", "20 000 filas las dos veces: no duplica"],
        ["`append`", "40 000 filas"],
        ["`replace` otra vez", "vuelve a 20 000"],
        ["renombre con `p_tables`", "aparece la tabla con el nombre nuevo, 20 000 filas"],
        ["cambiar el destino del flujo sin tocar la automatización", "se detecta en la ejecución siguiente: aparece la tabla nueva"],
        ["`create` sobre una tabla con filas", "falla y no inserta: el recuento sigue en 20 000"],
        ["archivo con solo la cabecera", "la recarga termina bien y la tabla queda vacía"]], [8, 8])
    para("Antes, un escritor equivalente insertaba unas **38 filas por segundo**. Este carga en bloque. Para elegir el "
         "tamaño del lote se midió la escritura de las mismas 20 000 filas:")
    table(["Filas por INSERT", "Segundos", "Filas/s"],
          [["500", "22", "909"], ["1 000", "14", "1 429"], ["2 000", "10", "2 000"], ["5 000", "10", "2 000"]], [5, 5, 5])
    para("2 000 y 5 000 empatan; por eso el script usa 2 000. El reloj de Qlik cuenta en segundos enteros: son cifras "
         "aproximadas.")

    head("5. Límites")
    bullets(["**Sin `merge`.** No actualiza filas existentes.",
             "**`append` con columnas nuevas falla.** Usa `replace`.",
             "**Volumen:** se inserta con `INSERT ... VALUES`. Medido: 20 000 filas en 19 s. Para millones de filas no sirve.",
             "**Elige el mismo Data Flow en sus dos bloques** (y la misma app en los suyos): si no, recarga uno y lee el script de otro.",
             "**Emojis fuera del plano básico** llegan como dos caracteres `\ufffd`; es un límite de la carga de Qlik.",
             "**Espacios al inicio o al final** de un texto se pierden al cargar; es un límite de Qlik.",
             "**Rutas con comilla simple** y campos con `]` en el nombre no se admiten.",
             "**`.xlsx` no se escribe:** solo CSV, TXT, Parquet y QVD.",
             "**Una ejecución a la vez** de la misma automatización: la app escritora es compartida."])
    head("6. Si algo falla")
    table(["Qué ves", "Qué hacer"], [
        ["«no escribe archivos»", "El flujo no tiene destinos a DataFiles. Añade al menos uno."],
        ["«Falló la recarga del Data Flow»", "Abre el flujo y revisa su registro de recarga. No se escribe nada en Impala."],
        ["«Falló la escritura en Impala»", "Abre el registro de recarga de la app escritora: las líneas que empiezan por `dfemu:` dicen qué archivo y por qué."],
        ["«formato … no soportado»", "Ese archivo no es csv, txt, parquet ni qvd; se salta y queda anotado en el resumen."],
        ["«la tabla … no lleva el prefijo»", "La tabla no empieza por `emu_`. Renómbrala con `p_tables`."],
        ["«dos archivos van a la tabla …»", "Dos archivos acaban con el mismo nombre normalizado. Renombra uno con `p_tables`."],
        ["«ya tiene N filas y create no inserta»", "Es lo esperado en modo `create`. Usa `replace`, `append` o `truncate`."],
        ["Error de red o `GENERIC ABORTED` / `RELOADS-010`", "Son fallos transitorios del tenant: repite la ejecución."]], [5.6, 10.4])
    head("Anexo A. Montarla a mano (solo si no puedes importar)")
    para("Son los bloques de la automatización entregada, en orden. Los nombres de los bloques importan: las fórmulas "
         "se refieren a ellos.")
    table(["#", "Bloque de Automate", "Configuración"], [
        ["1", "Variables (5)", "`p_mode`, `p_database`, `p_tables`, `p_connection`, `p_summary`, con *Set value*"],
        ["2", "Qlik Cloud Services - Get Load Script", "elige tu Data Flow. Nómbralo `GetLoadScript`"],
        ["3", "Variable `Archivos`", "`{implode: {regexparseall: { $.GetLoadScript.qScript }, 'INTO \\[(lib:.*?)\\]'}, '|'}`"],
        ["4", "Variable `HayArchivos`", "`{if: { $.Archivos } = '', 'no', 'si'}`"],
        ["5", "Condition", "`{ $.HayArchivos }` igual a `si`. Si no: Output «El Data Flow no escribe archivos» y termina"],
        ["6", "Qlik Cloud Services - Do Reload", "elige el **mismo** Data Flow. Nómbralo `DoReloadDataflow`"],
        ["7", "Condition", "`{ $.DoReloadDataflow.status }` igual a `SUCCEEDED`. Si no: Output «Falló la recarga del Data Flow» y termina"],
        ["8", "Variable `Script`", "pega el **script del Anexo B**, tal cual"],
        ["9", "Qlik Cloud Services - Set Load Script", "elige tu app escritora; script: `{ $.Script }`"],
        ["10", "Qlik Cloud Services - Do Reload", "elige la **misma** app. Nómbralo `DoReload`"],
        ["11", "Condition + Output", "`{ $.DoReload.status }` igual a `SUCCEEDED`; el Output dice qué se cargó. Si no: Output «Falló la escritura en Impala, revisa el registro de la app»"]],
        [0.8, 5.2, 10])
    aviso("Medido en Automate:", "`regexparseall` falla si el grupo de captura contiene `lib://` o `[^\\]]`; por eso se usa "
          "`\\[(lib:.*?)\\]`. Y no hay bloque de error: las ramas «no» terminan en un Output con el mensaje.")
    head("Anexo B. Script de la variable Script")
    para("Va dentro del archivo importado; solo se pega a mano en el Anexo A. No lo cambies: las marcas "
         "`{ $.p_... }` y `{ $.Archivos }` las sustituye Automate en cada ejecución.")
    code(SCRIPT, size=7.5)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--destino", type=Path, default=Path.home() / "Downloads" / "Guia_Data_Flow_a_Impala_manual.docx")
    a = ap.parse_args()
    estilos()
    portada()
    contenido()
    pie()
    doc.save(a.destino)
    json_destino = a.destino.parent / "Automatizacion_DataFlow_a_Impala.json"
    automatizacion_simple.main(["--json", str(json_destino)])
    print(f"guia escrita: {a.destino.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
