"""Scripts Qlik para leer y escribir Impala. Solo generan texto: el tenant lo ejecuta una app `emu_*`.

`writer_script` carga un archivo y lo escribe en una tabla de Impala por lotes de INSERT. Todas las columnas son
STRING: la escritura no adivina tipos (un CAST posterior es del consumidor). Una tabla `emu_*` es la única que se
escribe; con `table_var=True` el nombre queda en `SET vTable = '...';` y el script se guarda a sí mismo con una guarda
de prefijo en tiempo de ejecución, que `policy.check_sql` verifica antes de subirlo.
Limitación: un valor del dato que contenga `$(` se expandiría al ejecutar el `INSERT`.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from . import policy

MODES = ("create", "replace", "append", "truncate")
MAX_BATCH_ROWS = 5000

_IDENTIFICADOR = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Texto que se pega entre comillas simples o corchetes de Qlik: sin comillas, corchetes, `$`, `;` ni saltos de línea.
_TEXTO_SEGURO = re.compile(r"[^'\[\]$;\r\n]+")
_CONSULTA_LECTURA = re.compile(r"\s*(?:SELECT|WITH)\b", re.IGNORECASE)

_LOAD = {
    ".csv": "txt, utf8, embedded labels, delimiter is ',', msq",
    ".txt": "txt, utf8, embedded labels, delimiter is ',', msq",
    ".parquet": "parquet",
    ".qvd": "qvd",
    ".xlsx": "ooxml, embedded labels",
}
_STORE = {
    ".csv": "txt, delimiter is ','",
    ".txt": "txt, delimiter is ','",
    ".parquet": "parquet",
    ".qvd": "qvd",
}


def load_format(path: str) -> str:
    """Cláusula de formato de `LOAD * FROM [ruta] (…)` según la extensión de `path`."""
    ext = PurePosixPath(path).suffix.lower()
    if ext not in _LOAD:
        raise ValueError(f"formato no soportado para cargar: {ext or 'sin extensión'}")
    return _LOAD[ext]


def _store_format(path: str) -> str:
    ext = PurePosixPath(path).suffix.lower()
    if ext not in _STORE:
        raise ValueError(f"formato no soportado para guardar: {ext or 'sin extensión'}")
    return _STORE[ext]


def _prefijo_de(nombre: str) -> str:
    """Primer prefijo permitido con el que empieza `nombre`; ValueError si ninguno."""
    prefijos = policy.load().prefixes
    for prefijo in prefijos:
        if nombre.startswith(prefijo):
            return prefijo
    raise ValueError(f"la tabla debe empezar por {', '.join(prefijos)}")


def _tabla(tabla: str) -> None:
    if not _IDENTIFICADOR.fullmatch(tabla):
        raise ValueError("el nombre de la tabla solo admite letras, dígitos y `_`")
    _prefijo_de(tabla)


def _base(base: str) -> None:
    if not _IDENTIFICADOR.fullmatch(base):
        raise ValueError("el nombre de la base de datos solo admite letras, dígitos y `_`")


def check_database(base: str) -> None:
    """Valida el nombre de un esquema (base de datos) de Impala."""
    _base(base)


def check_source(fuente: str) -> None:
    """Valida una ruta `lib://` usable como fuente del escritor."""
    _fuente(fuente)


def _conexion(conexion: str) -> None:
    if not _TEXTO_SEGURO.fullmatch(conexion):
        raise ValueError("el nombre de la conexión tiene caracteres que Qlik interpreta (comillas, corchetes, `$`, `;`)")


def _fuente(fuente: str) -> None:
    if not fuente.startswith("lib://") or not _TEXTO_SEGURO.fullmatch(fuente):
        raise ValueError("la fuente debe ser una ruta lib:// sin comillas, corchetes, `$` ni `;`")


def _destino(destino: str) -> None:
    _fuente(destino)
    _prefijo_de(PurePosixPath(destino).name)


def _consulta(sql: str) -> None:
    if not _CONSULTA_LECTURA.match(sql):
        raise ValueError("la consulta de lectura debe empezar por SELECT o WITH")
    if ";" in sql or "$" in sql:
        raise ValueError("la consulta no admite `;` ni `$` (Qlik los interpreta fuera de la sentencia)")


def writer_script(
    connection: str,
    table: str,
    source: str,
    mode: str = "create",
    database: str = "default",
    batch_rows: int = 500,
    table_var: bool = False,
    infer_types: bool = True,
    mode_var: bool = False,
    database_var: bool = False,
    label: str = "dfemu",
) -> str:
    """Script que carga `source` y lo escribe en `database.table` de Impala en lotes de `batch_rows` filas.

    `infer_types=True`: el script mide cada columna con Qlik (`IsNum`, `Frac`, ceros a la izquierda, longitud) y
    crea `BIGINT`, `DOUBLE` o `STRING`; los números se insertan sin comillas. Con `False` todo es `STRING`.
    Las fechas se dejan como `STRING` (el formato depende del locale del script).

    `mode`: `create` (la tabla no debe existir), `replace` (la borra y la crea), `append` (solo INSERT) o
    `truncate` (la crea si no existe, la vacía e inserta).
    `mode_var=True` deja el modo en `SET vMode = '<mode>';` y el script decide al ejecutarse: crea la tabla si no
    existe en todos los modos, `replace` la borra antes y `truncate` la vacía antes de insertar; así una
    automatización cambia solo ese literal (`set_params mode=...`).
    `label` renombra las tablas internas (`<label>_src`, `<label>_types`, `<label>_t`): varios escritores en un
    mismo script necesitan etiquetas distintas (medido: reutilizar las del bloque anterior hace fallar la recarga).
    `database_var=True` deja el esquema en `SET vDb = '<database>';` (parámetro configurable de la automatización).
    `table_var=True` deja el nombre en `SET vTable = '<table>';` con la guarda de prefijo, para que una
    automatización reemplace ese literal sin tocar el resto.
    """
    _tabla(table)
    _base(database)
    _conexion(connection)
    _fuente(source)
    if mode not in MODES:
        raise ValueError(f"modo no válido: {mode} (usa {', '.join(MODES)})")
    if not 1 <= batch_rows <= MAX_BATCH_ROWS:
        raise ValueError(f"batch_rows debe estar entre 1 y {MAX_BATCH_ROWS}")

    prefijo = _prefijo_de(table)
    objeto = f"`{'$(vDb)' if database_var else database}`.`{'$(vTable)' if table_var else table}`"
    lineas = ["// dfemu:impala-writer v1"]
    if database_var:
        lineas.append(f"SET vDb = '{database}';")
    if table_var:
        lineas += [
            "// dfemu:guard-table vTable",
            f"SET vTable = '{table}';",
            f"IF Left('$(vTable)', {len(prefijo)}) <> '{prefijo}' THEN",
            f"  TRACE dfemu: la tabla $(vTable) no lleva el prefijo {prefijo};",
            "  CALL dfemu_tabla_no_permitida;",
            "END IF",
        ]
    if mode_var:
        lineas += [
            "// dfemu:mode vMode",
            f"SET vMode = '{mode}';",
            "IF Match('$(vMode)', 'create', 'replace', 'append', 'truncate') = 0 THEN",
            "  TRACE dfemu: modo no valido $(vMode);",
            "  CALL dfemu_modo_no_valido;",
            "END IF",
        ]
    lineas += [
        f"LET vBatch = {batch_rows};",
        f"[dfemu_src]: LOAD * FROM [{source}] ({load_format(source)});",
        f"LIB CONNECT TO '{connection}';",
        "LET vCols = '';",
        "[dfemu_types]: LOAD null() AS t AUTOGENERATE 0;",
        "FOR i = 1 TO NoOfFields('dfemu_src')",
        "  LET vF = FieldName(i, 'dfemu_src');",
    ]
    if infer_types:
        lineas += [
            ("  [dfemu_t]: LOAD Sum(If(Len(Trim([$(vF)])) = 0, 0, If(IsNum(Num#([$(vF)], '.', '')), 0, 1))) AS nn, "
             "Sum(If(IsNum(Num#([$(vF)], '.', '')) and Frac(Num#([$(vF)], '.', '')) <> 0, 1, 0)) AS fr, "
             "Sum(If(IsNum(Num#([$(vF)], '.', '')) and Len(Text([$(vF)])) > 1 and Left(Text([$(vF)]), 1) = '0' "
             "and Mid(Text([$(vF)]), 2, 1) <> '.', 1, 0)) AS lz, "
             "Sum(If(Len(Trim([$(vF)])) = 0, 0, If("
             "(IsNum(Timestamp#(Replace(Text([$(vF)]), 'T', ' '), 'YYYY-MM-DD hh:mm:ss')) "
             "and Timestamp(Timestamp#(Replace(Text([$(vF)]), 'T', ' '), 'YYYY-MM-DD hh:mm:ss'), "
             "'YYYY-MM-DD hh:mm:ss') = Replace(Text([$(vF)]), 'T', ' ')) "
             "or (IsNum(Timestamp#(Text([$(vF)]), 'YYYY-MM-DD')) "
             "and Date(Timestamp#(Text([$(vF)]), 'YYYY-MM-DD'), 'YYYY-MM-DD') = Text([$(vF)])), "
             "0, 1))) AS nt, "
             "Max(Len(Text([$(vF)]))) AS mx, Sum(If(Len(Trim([$(vF)])) > 0, 1, 0)) AS cnt RESIDENT dfemu_src;"),
            ("  LET vType = If(Alt(Peek('cnt', 0, 'dfemu_t'), 0) = 0, 'STRING', "
             "If(Alt(Peek('nn', 0, 'dfemu_t'), 0) = 0 and Alt(Peek('lz', 0, 'dfemu_t'), 0) = 0, "
             "If(Alt(Peek('fr', 0, 'dfemu_t'), 0) > 0, 'DOUBLE', If(Peek('mx', 0, 'dfemu_t') > 18, 'STRING', 'BIGINT')), "
             "If(Alt(Peek('nt', 0, 'dfemu_t'), 0) = 0, 'TIMESTAMP', 'STRING')));"),
            "  DROP TABLE dfemu_t;",
        ]
    else:
        lineas.append("  LET vType = 'STRING';")
    lineas += [
        "  CONCATENATE ([dfemu_types]) LOAD '$(vType)' AS t AUTOGENERATE 1;",
        "  LET vCols = vCols & If(i > 1, ', ') & '`' & vF & '` ' & vType;",
        "NEXT i",
    ]
    if mode_var:
        lineas += [
            "IF '$(vMode)' = 'replace' THEN",
            f"  SQL DROP TABLE IF EXISTS {objeto} !EXECUTE_NON_SELECT_QUERY;",
            "END IF",
            f"SQL CREATE TABLE IF NOT EXISTS {objeto} ($(vCols)) STORED AS PARQUET !EXECUTE_NON_SELECT_QUERY;",
            "IF '$(vMode)' = 'truncate' THEN",
            f"  SQL TRUNCATE TABLE {objeto} !EXECUTE_NON_SELECT_QUERY;",
            "END IF",
        ]
    else:
        if mode == "replace":
            lineas.append(f"SQL DROP TABLE IF EXISTS {objeto} !EXECUTE_NON_SELECT_QUERY;")
        if mode == "create":
            lineas.append(f"SQL CREATE TABLE {objeto} ($(vCols)) STORED AS PARQUET !EXECUTE_NON_SELECT_QUERY;")
        if mode in ("replace", "truncate"):
            lineas.append(f"SQL CREATE TABLE IF NOT EXISTS {objeto} ($(vCols)) STORED AS PARQUET !EXECUTE_NON_SELECT_QUERY;")
        if mode == "truncate":
            lineas.append(f"SQL TRUNCATE TABLE {objeto} !EXECUTE_NON_SELECT_QUERY;")
    lineas += [
        "LET vRows = NoOfRows('dfemu_src');",
        "LET vAntes = 0;",
    ]
    if mode_var:
        lineas += [
            "IF '$(vMode)' = 'append' THEN",
            f"  [dfemu_before]: SQL SELECT COUNT(*) AS antes FROM {objeto};",
            "  LET vAntes = Peek('antes', 0, 'dfemu_before');",
            "  DROP TABLE dfemu_before;",
            "END IF",
        ]
    elif mode == "append":
        lineas += [
            f"[dfemu_before]: SQL SELECT COUNT(*) AS antes FROM {objeto};",
            "LET vAntes = Peek('antes', 0, 'dfemu_before');",
            "DROP TABLE dfemu_before;",
        ]
    lineas += [
        "FOR vStart = 0 TO vRows - 1 STEP vBatch",
        "  LET vValues = '';",
        "  FOR r = vStart TO RangeMin(vStart + vBatch, vRows) - 1",
        "    LET vRow = '';",
        "    FOR i = 1 TO NoOfFields('dfemu_src')",
        "      LET vVal = Peek(FieldName(i, 'dfemu_src'), r, 'dfemu_src');",
        "      LET vTy = Peek('t', i - 1, 'dfemu_types');",
        "      LET vTs = If(vTy = 'TIMESTAMP', Alt(Timestamp#(Replace(vVal, 'T', ' '), 'YYYY-MM-DD hh:mm:ss'), Timestamp#(vVal, 'YYYY-MM-DD')), 0);",
        ("      LET vEscaped = 'concat(' & chr(39) & "
         "Replace(Replace(Replace(Replace(Replace(Replace(vVal, chr(39), chr(39) & ', chr(39), ' & chr(39)), "
         "chr(92), chr(39) & ', chr(92), ' & chr(39)), "
         "'$', chr(39) & ', chr(36), ' & chr(39)), "
         "chr(10), chr(39) & ', chr(10), ' & chr(39)), "
         "chr(13), chr(39) & ', chr(13), ' & chr(39)), "
         "chr(9), chr(39) & ', chr(9), ' & chr(39)) "
         "& chr(39) & ', ' & chr(39) & chr(39) & ')';"),
        ("      LET vRow = vRow & If(i > 1, ', ') & If(IsNull(vVal) or Len(vVal) = 0, 'NULL', "
         "If(vTy = 'STRING', vEscaped, "
         "If(vTy = 'TIMESTAMP', 'CAST(' & chr(39) & Timestamp(vTs, 'YYYY-MM-DD hh:mm:ss') & chr(39) & ' AS TIMESTAMP)', "
         "If(vTy = 'BIGINT', Num(Num#(vVal, '.', ''), '0', '.', ''), "
         "Num(Num#(vVal, '.', ''), '0.##############', '.', '')))));"),
        "    NEXT i",
        "    LET vValues = vValues & If(r > vStart, ', ') & '(' & vRow & ')';",
        "  NEXT r",
        f"  SQL INSERT INTO {objeto} VALUES $(vValues) !EXECUTE_NON_SELECT_QUERY;",
        "NEXT vStart",
        f"[dfemu_check]: SQL SELECT COUNT(*) AS filas FROM {objeto};",
        "LET vTotal = Peek('filas', -1, 'dfemu_check');",
        "IF vTotal <> vAntes + vRows THEN",
        "  TRACE dfemu: verificacion fallida en $(vTable): $(vTotal) filas, esperadas $(vAntes) + $(vRows);",
        "  CALL dfemu_verificacion_fallida;",
        "END IF",
        "DROP TABLE dfemu_src;",
        "DROP TABLE dfemu_types;",
    ]
    texto = "\n".join(lineas) + "\n"
    if label != "dfemu":
        if not _IDENTIFICADOR.fullmatch(label):
            raise ValueError("`label` solo admite letras, dígitos y `_`")
        texto = re.sub(r"\bdfemu_(src|types|t)\b", lambda m: f"{label}_{m.group(1)}", texto)
    return texto


def reader_script(connection: str, sql: str, store_to: str = "") -> str:
    """Script que ejecuta una consulta SELECT/WITH en Impala y, si `store_to`, la guarda en un archivo `emu_*`."""
    _conexion(connection)
    _consulta(sql)
    lineas = [f"LIB CONNECT TO '{connection}';", f"[dfemu_lectura]: SQL {sql};"]
    if store_to:
        _destino(store_to)
        lineas.append(f"STORE dfemu_lectura INTO [{store_to}] ({_store_format(store_to)});")
    return "\n".join(lineas) + "\n"


def drop_script(connection: str, table: str, database: str = "default") -> str:
    """Script que borra `database.table` de Impala. Solo tablas con prefijo permitido."""
    _conexion(connection)
    _tabla(table)
    _base(database)
    return (
        f"LIB CONNECT TO '{connection}';\n"
        f"SQL DROP TABLE IF EXISTS `{database}`.`{table}` !EXECUTE_NON_SELECT_QUERY;\n"
    )
