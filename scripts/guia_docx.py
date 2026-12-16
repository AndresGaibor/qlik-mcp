"""Genera la guía manual (Word) Data Flow -> Impala, sin MCP ni dfemu: solo la interfaz de Qlik Cloud.

Uso: python scripts/guia_docx.py [--destino RUTA.docx]   (por omisión, ~/Downloads/Guia_Data_Flow_a_Impala_manual.docx)
El script Qlik del anexo sale de `impala.pipeline_writer_script` con valores de ejemplo; las cifras son las medidas en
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
from emulator import impala  # noqa: E402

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


SCRIPT_EJEMPLO = impala.pipeline_writer_script(
    "Espacio:Conexion_Impala",
    "lib://Espacio:DataFiles/emu_poc_detalle.parquet|lib://Espacio:DataFiles/emu_poc_ciudad.csv",
    "lib://Espacio:DataFiles/emu_poc_resumen.csv", mode="replace", database="default", tables="",
    dataflow="emu_poc_ventas")


def contenido() -> None:
    head("1. Qué hace y cómo funciona")
    para("Tienes un Data Flow que termina en uno o varios archivos (CSV, Parquet o QVD). Una **app escritora** de Qlik "
         "lee esos archivos y los carga en Impala. Una **automatización** de Qlik Automate recarga primero el Data "
         "Flow y después la app escritora, y se puede lanzar con un botón o por horario.")
    table(["Pieza", "Qué es", "Dónde se hace"], [
        ["Archivo de origen", "El CSV con los datos de partida", "Qlik Cloud, archivos de datos del espacio"],
        ["Data Flow", "Transforma y escribe los archivos de salida", "Qlik Cloud, Flujos de datos"],
        ["App escritora", "Una app con un script que lee los archivos y los inserta en Impala", "Editor de carga de datos"],
        ["Automatización", "Recarga el Data Flow y después la app escritora", "Qlik Automate"]], [3.4, 7.2, 5.4])
    head("Qué hace el script de la app escritora", 2)
    bullets(["Lee cada archivo y deduce el formato por la extensión (`csv`, `txt`, `parquet`, `qvd`).",
             ("Mide cada columna y elige el tipo: `BIGINT` (enteros de hasta 18 dígitos sin ceros a la izquierda), "
             "`DOUBLE` (decimales), `TIMESTAMP` (`AAAA-MM-DD` o `AAAA-MM-DD hh:mm:ss`) o `STRING` (todo lo demás)."),
             "Normaliza nombres de tabla y de columna: minúsculas, sin acentos, lo raro pasa a `_`.",
             "Crea la tabla según el modo, inserta en bloques de 2 000 filas y comprueba el recuento.",
             "Guarda un CSV de resumen con filas, columnas, tipos y segundos por archivo."])
    head("2. Antes de empezar")
    bullets(["Un tenant de Qlik Cloud y un **espacio** donde puedas crear apps, flujos de datos y automatizaciones.",
             ("Una **conexión de datos a Impala** en ese espacio (se crea una vez en Qlik; la creación es del "
             "administrador). Apunta su nombre exacto: se usa como `Espacio:NombreConexion`."),
             "Permiso para crear tablas y escribir en la base de Impala de destino (por omisión `default`).",
             "Un CSV de origen."])
    aviso("Sobre los nombres de menú:", "los pasos de interfaz de esta guía describen las acciones en términos generales "
          "de Qlik Cloud. Los nombres exactos de menús y botones cambian según la versión y el idioma del tenant, y "
          "esta guía no se ha comprobado pulsando la interfaz paso a paso. Lo que sí está medido son el script, los "
          "tiempos y el comportamiento de cada pieza.")

    head("3. Paso a paso")
    head("Paso 1. Subir el archivo de origen", 2)
    para("En el espacio, sube el CSV como **archivo de datos** (Añadir nuevo → Cargar archivo de datos, o desde el "
         "editor al elegir una fuente). Queda en la conexión `DataFiles` del espacio. Ejemplo de primeras filas:")
    code("transaccion_id,cuenta_id,cliente_id,fecha_ts,fecha_raw,tipo,monto,monto_texto,canal,ciudad,comercio,estado\n"
         "T000000001,A0000024,C000469,2026-05-20 00:08:51,2026-05-20 00:08:51,COMPRA,-38.75,38.75,ATM,Loja,SUPERMERCADO AKÍ,APROBADA")
    head("Paso 2. Crear el Data Flow", 2)
    N = ["Crea un **flujo de datos** nuevo en el espacio y ponle nombre, por ejemplo `emu_poc_ventas`.",
         "Añade como **fuente** el archivo subido y selecciona sus campos.",
         ("Añade los procesadores que necesites. El ejemplo usa *Calcular campos* (`monto_abs = Fabs(monto)`) y "
         "*Agregar* (agrupar por `ciudad`, sumar `monto_abs` como `total`)."),
         ("Añade uno o varios **destinos**: elige la conexión `DataFiles`, el nombre del archivo y el formato. En el "
         "ejemplo: `emu_poc_detalle.parquet` (formato Parquet) y `emu_poc_ciudad.csv` (CSV)."),
         "Ejecuta el flujo y comprueba que termina bien y que los archivos aparecen en los archivos de datos."]
    bullets(N, "List Number")
    aviso("Medido:", "el servidor rechazó un flujo en el que un mismo nodo alimentaba a dos ramas (estado REJECTED). En "
          "la prueba se resolvió con dos fuentes del mismo archivo, una para cada rama. Si el editor te pone el mismo "
          "problema, haz igual.")
    head("Paso 3. Crear la app escritora", 2)
    bullets(["Crea una **app nueva** en el espacio, por ejemplo `emu_poc_ventas_a_impala_app`.",
             "Abre el **Editor de carga de datos** y borra el script de ejemplo.",
             (f"Pega el **script completo del anexo** ({len(SCRIPT_EJEMPLO.splitlines())} líneas) y ajusta solo las variables de las primeras líneas (ver "
             "paso 4) y la conexión de la línea `LIB CONNECT TO`."),
             "Pulsa **Cargar datos**. Si termina bien, ya está cargado en Impala. Comprueba con las consultas del paso 7."],
            "List Number")
    head("Paso 4. Ajustar el script", 2)
    para("Todo lo que se cambia está en las primeras líneas del script; el resto no se toca:")
    table(["Línea", "Qué pones", "Ejemplo"], [
        ["`SET vDataflow`", "nombre del Data Flow (solo informa)", "`emu_poc_ventas`"],
        ["`SET vFiles`", "rutas `lib://` de los archivos que escribe el flujo, separadas por `|`", "`lib://Espacio:DataFiles/emu_poc_detalle.parquet|lib://Espacio:DataFiles/emu_poc_ciudad.csv`"],
        ["`SET vMode`", "`replace`, `append`, `truncate` o `create`", "`replace`"],
        ["`SET vDb`", "base de Impala que ya existe", "`default`"],
        ["`SET vTables`", "renombres opcionales `archivo=tabla`, separados por `|`; vacío = automático", "`emu_poc_detalle=emu_detalle_v2`"],
        ["`LET vBatch`", "filas por `INSERT` (2 000 va bien)", "`2000`"],
        ["`LIB CONNECT TO`", "tu conexión Impala, como `Espacio:NombreConexion`", "`'Espacio:Conexion_Impala'`"],
        ["`STORE [dfemu_resumen] INTO`", "ruta del CSV de resumen (en una de las funciones del script)", "`lib://Espacio:DataFiles/emu_poc_resumen.csv`"]],
        [3.6, 6.4, 6])
    head("Qué hace cada modo", 2)
    table(["Modo", "Qué hace"], [
        ["`replace`", "borra la tabla y la crea de nuevo; repetir no duplica filas"],
        ["`append`", "crea la tabla si no existe y añade filas; falla si el archivo trae columnas nuevas"],
        ["`truncate`", "crea si no existe, vacía e inserta"],
        ["`create`", "crea si no existe; si la tabla ya tiene filas, falla **antes** de insertar"]], [3, 13])
    aviso("Prefijo `emu_`:", "el script sale con una guarda que solo permite tablas que empiecen por `emu_` (líneas con "
          "`'emu_'` y el número `4`). Si usas otro prefijo, cambia las dos apariciones del texto y el `4` por la "
          "longitud del nuevo prefijo. Es una protección: no la quites sin pensar.")
    head("Paso 5. Crear la automatización", 2)
    para("En **Qlik Automate** crea una automatización nueva. La versión sencilla, la que recomienda esta guía "
         "para hacerlo a mano, lleva cuatro bloques:")
    table(["Orden", "Bloque", "Configuración"], [
        ["1", "Recargar el Data Flow (*Do Reload*)", "elige el Data Flow `emu_poc_ventas`"],
        ["2", "Condición", "el estado de la recarga anterior es igual a `SUCCEEDED`; si no, termina con un mensaje"],
        ["3", "Recargar la app (*Do Reload*)", "elige la app escritora `emu_poc_ventas_a_impala_app`"],
        ["4", "Condición + Salida", "estado igual a `SUCCEEDED`; la salida dice qué se cargó"]], [1.6, 5.4, 9])
    para("Después puedes pulsar **Run** o programarla. La lista de archivos va fija en `vFiles` del script; si el "
         "flujo cambia sus destinos, hay que editar esa línea.")
    callout("Variante avanzada (la lista de archivos se lee sola):",
            "la prueba automatizó también esto: la automatización busca el flujo por nombre, lee su script, extrae los "
            "archivos de sus `STORE` y se los pasa a la app escritora con un bloque *Set Load Script*. Así, si cambias "
            "un destino en el flujo, no hay que tocar nada. Es más delicada de montar a mano; los bloques están en el "
            "apartado 5.")
    head("Paso 6. Ejecutar y leer el resumen", 2)
    bullets(["Lanza la automatización. En la prueba, el run completo con dos destinos tardó **44,1 s**.",
             "Abre el CSV de resumen que indicaste en el script (en los archivos de datos). Una fila por archivo:"])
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
    head("Paso 7. Comprobar en Impala", 2)
    code("SELECT COUNT(*), SUM(monto) FROM default.emu_poc_detalle;   -- 20000 y la suma del origen\n"
         "DESCRIBE default.emu_poc_detalle;")
    para("En la prueba el recuento fue 20 000 y la suma de `monto` coincidió con la calculada aparte sobre el CSV.")

    head("4. Qué se midió")
    table(["Prueba", "Resultado"], [
        ["`replace` dos veces seguidas", "20 000 filas las dos veces: no duplica"],
        ["`append`", "40 000 filas"],
        ["`replace` otra vez", "vuelve a 20 000"],
        ["renombre con `vTables`", "aparece la tabla con el nombre nuevo, 20 000 filas"],
        ["`create` sobre una tabla con filas", "falla y no inserta: el recuento sigue en 20 000"],
        ["archivo con solo la cabecera", "la recarga termina bien y la tabla queda vacía"]], [8, 8])
    para("Antes, un escritor equivalente insertaba unas **38 filas por segundo**. Este carga en bloque. Para elegir el "
         "tamaño del lote se midió la escritura de las mismas 20 000 filas:")
    table(["Filas por INSERT", "Segundos", "Filas/s"],
          [["500", "22", "909"], ["1 000", "14", "1 429"], ["2 000", "10", "2 000"], ["5 000", "10", "2 000"]], [5, 5, 5])
    para("2 000 y 5 000 empatan; por eso el script usa 2 000. El reloj de Qlik cuenta en segundos enteros: son cifras "
         "aproximadas.")

    head("5. Variante avanzada: la lista de archivos se lee sola")
    para("Es la que usó la prueba. Son los bloques, en orden, de la automatización. No se montó a mano en el editor "
         "para esta guía: salen de la plantilla que se creó por API.")
    table(["Bloque", "Qué lleva"], [
        ["Variables", "`p_dataflow` (nombre del flujo), `p_mode`, `p_database`, `p_tables`, `p_app` (id de la app escritora), `p_summary` (ruta del CSV de resumen)"],
        ["Petición a la API de Qlik", "`GET v1/items` con parámetros `resourceType=app`, `resourceSubType=dataflow-prep`, `name={ $.p_dataflow }`, `sort=+name`, `limit=100`"],
        ["Condición", "el nombre devuelto es igual a `p_dataflow`; si no, salida con un aviso"],
        ["Variable `DataflowApp`", "el `resourceId` del primer resultado"],
        ["*Get Load Script*", "del Data Flow encontrado"],
        ["Variable `Archivos`", "`regexparseall` sobre el script con `INTO \\[(lib:.*?)\\]`, unido con `|`"],
        ["Condición", "la lista no está vacía; si no, salida con un aviso"],
        ["*Do Reload* + Condición", "recarga el Data Flow; continúa solo si `SUCCEEDED`"],
        ["Variable `Script` + *Set Load Script*", "el script del anexo con `SET vFiles = '{ $.Archivos }'` y los demás `SET` apuntando a las variables `p_`; se escribe en la app escritora"],
        ["*Do Reload* + Condición", "recarga la app escritora; continúa solo si `SUCCEEDED`"],
        ["Salida", "archivos, base, modo, estado y ruta del resumen"]], [4.6, 11.4])
    aviso("Medido en Automate:", "`regexparseall` falla si el grupo de captura contiene `lib://` o `[^\\]]`; por eso se usa "
          "`\\[(lib:.*?)\\]`. Y en Automate no hay un bloque de error: las ramas «no» terminan en una salida con el mensaje.")

    head("6. Límites")
    bullets(["**Sin `merge`.** No actualiza filas existentes.",
             "**`append` con columnas nuevas falla.** Usa `replace`.",
             "**Volumen:** se inserta con `INSERT ... VALUES`. Medido: 20 000 filas en 19 s. Para millones de filas no sirve.",
             "**Emojis fuera del plano básico** llegan como dos caracteres `\ufffd`; es un límite de la carga de Qlik.",
             "**Espacios al inicio o al final** de un texto se pierden al cargar; es un límite de Qlik.",
             "**Rutas con comilla simple** y campos con `]` en el nombre no se admiten.",
             "**`.xlsx` no se escribe:** solo CSV, TXT, Parquet y QVD.",
             "**Una ejecución a la vez** de la misma app escritora."])
    head("7. Si algo falla")
    table(["Qué ves", "Qué hacer"], [
        ["La recarga de la app escritora falla", "Abre su registro de recarga: las líneas que empiezan por `dfemu:` dicen qué archivo y por qué."],
        ["«formato … no soportado»", "El archivo no es csv, txt, parquet ni qvd; ese archivo se salta y queda anotado en el resumen."],
        ["«la tabla … no lleva el prefijo»", "La tabla no empieza por `emu_`. Renómbrala con `vTables` o cambia el prefijo en la guarda."],
        ["«dos archivos van a la tabla …»", "Dos archivos acaban con el mismo nombre normalizado. Renombra uno con `vTables`."],
        ["«ya tiene N filas y create no inserta»", "Es lo esperado en modo `create`. Usa `replace`, `append` o `truncate`."],
        ["El Data Flow no escribe archivos", "Añade al menos un destino a DataFiles y revisa `vFiles`."],
        ["Error de conexión o `GENERIC ABORTED` / `RELOADS-010`", "Son fallos transitorios del tenant: repite la ejecución."]], [5.6, 10.4])
    head("Anexo. Script completo de la app escritora")
    para("Pégalo entero en el editor de carga de datos de la app escritora y cambia solo lo del paso 4. Está "
         "generado con los valores de ejemplo de esta guía.")
    code(SCRIPT_EJEMPLO, size=7.5)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--destino", type=Path, default=Path.home() / "Downloads" / "Guia_Data_Flow_a_Impala_manual.docx")
    a = ap.parse_args()
    estilos()
    portada()
    contenido()
    pie()
    doc.save(a.destino)
    print(f"guia escrita: {a.destino.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
