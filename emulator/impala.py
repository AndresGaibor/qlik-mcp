"""Scripts Qlik para leer y escribir Impala. Solo generan texto: el tenant lo ejecuta una app `emu_*`.

`writer_script` carga un archivo (CSV, TXT, Parquet o QVD, por la extensión) y lo escribe en una tabla de Impala;
`pipeline_writer_script` hace lo mismo con una lista de archivos (`vFiles`, separados por `|`) y deja un resumen por
archivo (filas, tipos, segundos) en un CSV. Los dos comparten el mismo generador (`_qlik`).

- Tipos: el script mide cada columna con Qlik y crea `BIGINT`, `DOUBLE`, `TIMESTAMP` (`YYYY-MM-DD[ hh:mm:ss]`) o
  `STRING` (lo demás: ceros a la izquierda, más de 18 dígitos, mezcla).
- Nombres: tablas y columnas se normalizan (`normaliza`: minúsculas, sin acentos, `[a-z0-9_]`); el script de Qlik
  y la función de Python aplican la misma regla.
- Modos (se deciden al ejecutar, `SET vMode`): `create` crea si no existe y falla antes de insertar si la tabla ya
  tiene filas; `replace` borra y crea; `truncate` crea si no existe y vacía; `append` crea si no existe e inserta.
- Carga en bloque: las filas se convierten en texto con un LOAD residente y `Concat` por lote (`vBatch` filas), sin
  bucle por celda. `SET Verbatim = 1` conserva los espacios de los extremos.
- Seguridad: solo se escriben tablas con prefijo permitido; el nombre va en `vTable` con una guarda en tiempo de
  ejecución que `policy.check_sql` verifica antes de subir el script.
Limitación: un valor del dato que contenga `$(` no se expande: el `$` se envía como `chr(36)`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import PurePosixPath

from . import policy

MODES = ("create", "replace", "append", "truncate")
BATCH_ROWS = 2000  # medido: 500 -> 909 filas/s, 1000 -> 1429, 2000 y 5000 -> 2000 (empatan: el menor)
MAX_BATCH_ROWS = 5000
FORMATOS_ESCRITOR = (".csv", ".txt", ".parquet", ".qvd")

_IDENTIFICADOR = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ETIQUETA = re.compile(r"[a-z_][a-z0-9_]*")
# Texto que se pega entre comillas simples o corchetes de Qlik: sin comillas, corchetes, `$`, `;` ni saltos de línea.
_TEXTO_SEGURO = re.compile(r"[^'\[\]$;\r\n]+")
_CONSULTA_LECTURA = re.compile(r"\s*(?:SELECT|WITH)\b", re.IGNORECASE)
_ACENTOS = str.maketrans("áéíóúñü", "aeiounu")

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


def normaliza(texto: str) -> str:
    """Nombre seguro de tabla o columna; gemela exacta de la SUB `<label>_normaliza` del script de Qlik."""
    limpio = re.sub(r"[^a-z0-9_]+", "_", texto.lower().translate(_ACENTOS)).strip("_")
    return limpio or "datos"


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


def check_target(destino: str) -> None:
    """Valida una ruta `lib://` segura cuyo archivo lleva un prefijo permitido."""
    _fuente(destino)
    _prefijo_de(PurePosixPath(destino).name)


def _fuente_escritor(fuente: str) -> None:
    _fuente(fuente)
    if PurePosixPath(fuente).suffix.lower() not in FORMATOS_ESCRITOR:
        raise ValueError(f"formato no soportado para escribir en Impala: {PurePosixPath(fuente).suffix or 'sin extensión'}")


def _consulta(sql: str) -> None:
    if not _CONSULTA_LECTURA.match(sql):
        raise ValueError("la consulta de lectura debe empezar por SELECT o WITH")
    if ";" in sql or "$" in sql:
        raise ValueError("la consulta no admite `;` ni `$` (Qlik los interpreta fuera de la sentencia)")


def serializa_tablas(tables: Mapping[str, str] | str) -> str:
    """`raiz=tabla|raiz=tabla` validado; acepta un mapa o el texto ya serializado. Vacío da `""`."""
    if isinstance(tables, str):
        pares = [p.partition("=") for p in tables.split("|") if p.strip()]
        if any(sep != "=" for _, sep, _ in pares):
            raise ValueError("tables debe ser `archivo=tabla|archivo=tabla`")
        items = [(r.strip(), t.strip()) for r, _, t in pares]
    else:
        items = [(str(r), str(t)) for r, t in tables.items()]
    for raiz, tabla in items:
        if not raiz or not _TEXTO_SEGURO.fullmatch(raiz) or "|" in raiz or "=" in raiz:
            raise ValueError("la raíz del archivo en tables no es válida (sin comillas, corchetes, `$`, `;`, `|` ni `=`)")
        _tabla(tabla)
    return "|".join(f"{r}={t}" for r, t in items)


def tabla_de_archivo(ruta: str, tablas: Mapping[str, str] | None = None) -> str:
    """Tabla a la que va `ruta`: la regla de la SUB `dfemu_nombre_tabla` (renombre, normalizar, prefijo)."""
    nombre = ruta.rsplit("/", 1)[-1]
    raiz = nombre.rpartition(".")[0] if "." in nombre else nombre
    valor = normaliza((tablas or {}).get(raiz) or raiz)
    prefijo = policy.load().prefixes[0]
    return valor if valor.startswith(prefijo) else prefijo + valor


# Medición de tipos por columna (probada en el tenant): agregados sobre la tabla de origen.
_AGREGADOS = (
    "Sum(If(Len(Trim([$(vF)])) = 0, 0, If(IsNum(Num#([$(vF)], '.', '')), 0, 1))) AS nn, "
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
    "Max(Len(Text([$(vF)]))) AS mx, Sum(If(Len(Trim([$(vF)])) > 0, 1, 0)) AS cnt"
)
_TIPO = (
    "If(Alt(Peek('cnt', 0, '{p}_t'), 0) = 0, 'STRING', "
    "If(Alt(Peek('nn', 0, '{p}_t'), 0) = 0 and Alt(Peek('lz', 0, '{p}_t'), 0) = 0, "
    "If(Alt(Peek('fr', 0, '{p}_t'), 0) > 0, 'DOUBLE', If(Peek('mx', 0, '{p}_t') > 18, 'STRING', 'BIGINT')), "
    "If(Alt(Peek('nt', 0, '{p}_t'), 0) = 0, 'TIMESTAMP', 'STRING')))"
)

_SESION = r"""// Sesion: texto y numeros estables para medir tipos
SET Verbatim = 1;
SET DecimalSep = '.';
SET ThousandSep = '';
SET DateFormat = 'YYYY-MM-DD';
SET TimestampFormat = 'YYYY-MM-DD hh:mm:ss';
// dfemu:mode vMode
IF Match('$(vMode)', 'create', 'replace', 'append', 'truncate') = 0 THEN
  TRACE dfemu: modo no valido $(vMode);
  CALL dfemu_modo_no_valido;
END IF
IF Len('$(vDb)') = 0 or Len(KeepChar(Lower('$(vDb)'), 'abcdefghijklmnopqrstuvwxyz0123456789_')) <> Len('$(vDb)') THEN
  TRACE dfemu: base de datos no valida $(vDb);
  CALL dfemu_base_no_valida;
END IF
SUB {p}_normaliza
  LET vNTmp = Lower(vNIn);
  LET vNTmp = Replace(Replace(Replace(Replace(Replace(Replace(Replace(vNTmp, 'á', 'a'), 'é', 'e'), 'í', 'i'), 'ó', 'o'), 'ú', 'u'), 'ñ', 'n'), 'ü', 'u');
  LET vNOut = '';
  LET vNSep = 0;
  FOR vNk = 1 TO Len(vNTmp)
    LET vNc = Mid(vNTmp, vNk, 1);
    IF Index('abcdefghijklmnopqrstuvwxyz0123456789_', vNc) > 0 THEN
      LET vNOut = vNOut & vNc;
      LET vNSep = 0;
    ELSEIF vNSep = 0 THEN
      LET vNOut = vNOut & '_';
      LET vNSep = 1;
    END IF
  NEXT vNk
  DO WHILE Left(vNOut, 1) = '_'
    LET vNOut = Mid(vNOut, 2);
  LOOP
  DO WHILE Len(vNOut) > 0 and Right(vNOut, 1) = '_'
    LET vNOut = Left(vNOut, Len(vNOut) - 1);
  LOOP
  IF Len(vNOut) = 0 THEN
    LET vNOut = 'datos';
  END IF
END SUB
SUB {p}_guarda_resumen
  @RESUMEN@
END SUB
SUB {p}_escribe
  // dfemu:guard-table vTable
  IF Left('$(vTable)', {L}) <> '{P}' THEN
    TRACE dfemu: la tabla $(vTable) no lleva el prefijo {P};
    CALL dfemu_tabla_no_permitida;
  END IF
  IF Len(KeepChar(Lower('$(vTable)'), 'abcdefghijklmnopqrstuvwxyz0123456789_')) <> Len('$(vTable)') THEN
    TRACE dfemu: nombre de tabla no valido $(vTable);
    CALL dfemu_tabla_no_permitida;
  END IF
  LET vT0 = Num(Now(1));
  LET vName = SubField(vFile, '/', -1);
  LET vExt = Lower(SubField(vName, '.', -1));
  LET vFmt = Pick(Match(vExt, 'csv', 'txt', 'parquet', 'qvd'), 'txt, utf8, embedded labels, delimiter is ' & chr(39) & ',' & chr(39) & ', msq', 'txt, utf8, embedded labels, delimiter is ' & chr(39) & ',' & chr(39) & ', msq', 'parquet', 'qvd');
  IF Len(vFmt) = 0 THEN
    TRACE dfemu: $(vName) omitido, formato $(vExt) no soportado;
    CONCATENATE ([{p}_resumen]) LOAD '$(vDataflow)' AS dataflow, '$(vFile)' AS archivo, '$(vExt)' AS formato, '$(vDb)' AS base, '$(vTable)' AS tabla, '$(vMode)' AS modo, 'omitido: formato no soportado' AS estado, Timestamp($(vT0), 'YYYY-MM-DD hh:mm:ss') AS inicio AUTOGENERATE 1;
    CALL {p}_guarda_resumen
  END IF
  EXIT SUB WHEN Len(vFmt) = 0;
  [{p}_src]:
  NoConcatenate LOAD * FROM [$(vFile)] (@FORMATO@);
  LET vT1 = Num(Now(1));
  LET vRows = NoOfRows('{p}_src');
  LET vNCols = NoOfFields('{p}_src');
  LET vCols = '';
  LET vVistas = '|';
  FOR i = 1 TO vNCols
    LET vF = FieldName(i, '{p}_src');
    [{p}_t]:
    NoConcatenate LOAD @AGREGADOS@ RESIDENT {p}_src;
    LET vType = @TIPO@;
    DROP TABLE {p}_t;
    LET vNIn = vF;
    CALL {p}_normaliza
    LET vC = If(Index(vVistas, '|' & vNOut & '|') > 0, vNOut & '_' & i, vNOut);
    LET vVistas = vVistas & vC & '|';
    LET vCols = vCols & If(i > 1, ', ', '') & '`' & vC & '` ' & vType;
    IF vType = 'STRING' THEN
      SET vE = If(Len(Text([$(vF)])) = 0, 'NULL', If(FindOneOf(Text([$(vF)]), chr(39) & chr(92) & chr(36) & chr(10) & chr(13) & chr(9)) = 0, chr(39) & Text([$(vF)]) & chr(39), 'concat(' & chr(39) & Replace(Replace(Replace(Replace(Replace(Replace(Text([$(vF)]), chr(39), chr(39) & ', chr(39), ' & chr(39)), chr(92), chr(39) & ', chr(92), ' & chr(39)), chr(36), chr(39) & ', chr(36), ' & chr(39)), chr(10), chr(39) & ', chr(10), ' & chr(39)), chr(13), chr(39) & ', chr(13), ' & chr(39)), chr(9), chr(39) & ', chr(9), ' & chr(39)) & chr(39) & ', ' & chr(39) & chr(39) & ')'));
    ELSEIF vType = 'TIMESTAMP' THEN
      SET vE = If(Len(Text([$(vF)])) = 0, 'NULL', 'CAST(' & chr(39) & Timestamp(Alt(Timestamp#(Replace(Text([$(vF)]), 'T', ' '), 'YYYY-MM-DD hh:mm:ss'), Timestamp#(Text([$(vF)]), 'YYYY-MM-DD')), 'YYYY-MM-DD hh:mm:ss') & chr(39) & ' AS TIMESTAMP)');
    ELSEIF vType = 'BIGINT' THEN
      SET vE = If(Len(Text([$(vF)])) = 0, 'NULL', Num(Num#(Text([$(vF)]), '.', ''), '0', '.', ''));
    ELSE
      SET vE = If(Len(Text([$(vF)])) = 0, 'NULL', Num(Num#(Text([$(vF)]), '.', ''), '0.##############', '.', ''));
    END IF
    IF i = 1 THEN
      SET vExprAll = $(vE);
    ELSE
      SET vExprAll = $(vExprAll) & ', ' & $(vE);
    END IF
  NEXT i
  LET vT2 = Num(Now(1));
  IF '$(vMode)' = 'replace' THEN
    SQL DROP TABLE IF EXISTS `$(vDb)`.`$(vTable)` !EXECUTE_NON_SELECT_QUERY;
  END IF
  SQL CREATE TABLE IF NOT EXISTS `$(vDb)`.`$(vTable)` ($(vCols)) STORED AS PARQUET !EXECUTE_NON_SELECT_QUERY;
  IF '$(vMode)' = 'truncate' THEN
    SQL TRUNCATE TABLE `$(vDb)`.`$(vTable)` !EXECUTE_NON_SELECT_QUERY;
  END IF
  [{p}_antes]:
  SQL SELECT COUNT(*) AS {p}_antes_n FROM `$(vDb)`.`$(vTable)`;
  LET vAntes = Alt(Peek('{p}_antes_n', 0, '{p}_antes'), 0);
  DROP TABLE {p}_antes;
  IF '$(vMode)' = 'create' and vAntes > 0 THEN
    TRACE dfemu: $(vDb).$(vTable) ya tiene $(vAntes) filas y create no inserta, usa append o replace;
    CALL dfemu_tabla_con_datos;
  END IF
  [{p}_filas]:
  NoConcatenate LOAD Floor((RecNo() - 1) / $(vBatch)) AS {p}_lote, '(' & $(vExprAll) & ')' AS {p}_fila RESIDENT {p}_src;
  DROP TABLE {p}_src;
  [{p}_lotes]:
  NoConcatenate LOAD {p}_lote, Concat({p}_fila, ', ') AS {p}_valores RESIDENT {p}_filas GROUP BY {p}_lote;
  IF Not IsNull(TableNumber('{p}_filas')) THEN
    DROP TABLE {p}_filas;
  END IF
  LET vLotes = Alt(NoOfRows('{p}_lotes'), 0);
  FOR vL = 0 TO vLotes - 1
    LET vValues = Peek('{p}_valores', vL, '{p}_lotes');
    SQL INSERT INTO `$(vDb)`.`$(vTable)` VALUES $(vValues) !EXECUTE_NON_SELECT_QUERY;
  NEXT vL
  IF Not IsNull(TableNumber('{p}_lotes')) THEN
    DROP TABLE {p}_lotes;
  END IF
  [{p}_despues]:
  SQL SELECT COUNT(*) AS {p}_despues_n FROM `$(vDb)`.`$(vTable)`;
  LET vTotal = Alt(Peek('{p}_despues_n', 0, '{p}_despues'), 0);
  DROP TABLE {p}_despues;
  LET vT3 = Num(Now(1));
  LET vSegLectura = Round((vT1 - vT0) * 86400, 0.1);
  LET vSegTipos = Round((vT2 - vT1) * 86400, 0.1);
  LET vSegEscritura = Round((vT3 - vT2) * 86400, 0.1);
  LET vSegTotal = Round((vT3 - vT0) * 86400, 0.1);
  LET vFps = If(vSegEscritura > 0, Round(vRows / vSegEscritura), vRows);
  CONCATENATE ([{p}_resumen]) LOAD '$(vDataflow)' AS dataflow, '$(vFile)' AS archivo, '$(vExt)' AS formato, '$(vDb)' AS base, '$(vTable)' AS tabla, '$(vMode)' AS modo, $(vRows) AS filas_archivo, $(vAntes) AS filas_antes, $(vTotal) AS filas_tabla, $(vNCols) AS columnas, '$(vCols)' AS esquema, $(vLotes) AS lotes, $(vSegLectura) AS seg_lectura, $(vSegTipos) AS seg_tipos, $(vSegEscritura) AS seg_escritura, $(vSegTotal) AS seg_total, $(vFps) AS filas_por_seg, If($(vTotal) = $(vAntes) + $(vRows), 'ok', 'verificacion fallida') AS estado, Timestamp($(vT0), 'YYYY-MM-DD hh:mm:ss') AS inicio AUTOGENERATE 1;
  CALL {p}_guarda_resumen
  TRACE dfemu-resumen: $(vName) -> $(vDb).$(vTable) con $(vRows) filas, $(vNCols) columnas, $(vSegTotal) s;
  IF vTotal <> vAntes + vRows THEN
    TRACE dfemu: verificacion fallida en $(vTable) con $(vTotal) filas, esperadas $(vAntes) + $(vRows);
    CALL dfemu_verificacion_fallida;
  END IF
END SUB
"""

_INICIO_RESUMEN = (
    "[{p}_resumen]:\n"
    "NoConcatenate LOAD '' AS dataflow, '' AS archivo, '' AS formato, '' AS base, '' AS tabla, '' AS modo, "
    "0 AS filas_archivo, 0 AS filas_antes, 0 AS filas_tabla, 0 AS columnas, '' AS esquema, 0 AS lotes, "
    "0 AS seg_lectura, 0 AS seg_tipos, 0 AS seg_escritura, 0 AS seg_total, 0 AS filas_por_seg, '' AS estado, "
    "'' AS inicio AUTOGENERATE 0;\n"
)

_BUCLE_ARCHIVOS = r"""[dfemu_archivos]:
NoConcatenate LOAD DISTINCT archivo WHERE Len(archivo) > 0;
LOAD Trim(SubField('$(vFiles)', '|')) AS archivo AUTOGENERATE 1;
IF Alt(NoOfRows('dfemu_archivos'), 0) = 0 THEN
  TRACE dfemu: el Data Flow $(vDataflow) no escribe archivos;
  CALL dfemu_sin_archivos;
END IF
SUB dfemu_nombre_tabla
  LET vName = SubField(vFile, '/', -1);
  LET vStemRaw = If(Index(vName, '.') > 0, Left(vName, Index(vName, '.', -1) - 1), vName);
  LET vOverride = TextBetween('|' & vTables & '|', '|' & vStemRaw & '=', '|');
  LET vNIn = If(Len(vOverride) > 0, vOverride, vStemRaw);
  CALL dfemu_normaliza
  LET vTable = '{P}' & If(Left(vNOut, {L}) = '{P}', Mid(vNOut, {L} + 1), vNOut);
END SUB
LET vTablasVistas = '|';
FOR vI = 0 TO NoOfRows('dfemu_archivos') - 1
  LET vFile = Peek('archivo', vI, 'dfemu_archivos');
  CALL dfemu_nombre_tabla
  IF Index(vTablasVistas, '|$(vTable)|') > 0 THEN
    TRACE dfemu: dos archivos van a la tabla $(vTable), renombra uno con p_tables;
    CALL dfemu_tabla_repetida;
  END IF
  LET vTablasVistas = vTablasVistas & '$(vTable)' & '|';
NEXT vI
FOR vI = 0 TO NoOfRows('dfemu_archivos') - 1
  LET vFile = Peek('archivo', vI, 'dfemu_archivos');
  CALL dfemu_nombre_tabla
  CALL dfemu_escribe
NEXT vI
DROP TABLE dfemu_archivos;
"""


def _qlik(p: str, prefijo: str, guarda_resumen: str, formato: str = "$(vFmt)") -> str:
    """Sesión, guardas y SUBs comunes; `p` es la etiqueta de las tablas internas y de las SUB.

    `formato` es la cláusula de formato del LOAD: el validador del servidor exige un literal, así que el escritor
    simple (que se sube con `dfemu_script_set`) lo fija; el del pipeline lo deduce por archivo (`$(vFmt)`).
    """
    texto = _SESION.replace("@RESUMEN@", guarda_resumen).replace("@FORMATO@", formato)
    texto = texto.replace("@AGREGADOS@", _AGREGADOS).replace("@TIPO@", _TIPO)
    return texto.replace("{p}", p).replace("{P}", prefijo).replace("{L}", str(len(prefijo)))


def _comprobar_politica(texto: str) -> str:
    policy.check_sql(texto)
    return texto


def writer_script(
    connection: str,
    table: str,
    source: str,
    mode: str = "create",
    database: str = "default",
    batch_rows: int = BATCH_ROWS,
    label: str = "dfemu",
) -> str:
    """Script que carga `source` (csv, txt, parquet o qvd) y lo escribe en `database.table` de Impala.

    El modo se decide al ejecutar (`SET vMode`): `create` falla antes de insertar si la tabla ya tiene filas,
    `replace` la borra y crea, `truncate` la vacía, `append` solo inserta. `label` (minúsculas) renombra las
    tablas internas y las SUB: varios escritores en un mismo script necesitan etiquetas distintas.
    Con la etiqueta por omisión, el resumen queda en la tabla `dfemu_resumen` de la app.
    """
    _tabla(table)
    _base(database)
    _conexion(connection)
    _fuente_escritor(source)
    if mode not in MODES:
        raise ValueError(f"modo no válido: {mode} (usa {', '.join(MODES)})")
    if not 1 <= batch_rows <= MAX_BATCH_ROWS:
        raise ValueError(f"batch_rows debe estar entre 1 y {MAX_BATCH_ROWS}")
    if not _ETIQUETA.fullmatch(label):
        raise ValueError("`label` solo admite minúsculas, dígitos y `_`")
    prefijo = policy.load().prefixes[0]
    cabecera = (
        "// dfemu:impala-writer v2\n"
        "SET vDataflow = '';\n"
        f"SET vDb = '{database}';\n"
        f"SET vTable = '{table}';\n"
        f"SET vMode = '{mode}';\n"
        f"LET vBatch = {batch_rows};\n"
        f"SET vFile = '{source}';\n"
    )
    cuerpo = _qlik(label, prefijo, f"TRACE dfemu: resumen en la tabla {label}_resumen;", load_format(source))
    cola = f"LIB CONNECT TO '{connection}';\n" + _INICIO_RESUMEN.replace("{p}", label) + f"CALL {label}_escribe\n"
    return _comprobar_politica(cabecera + cuerpo + cola)


def pipeline_writer_script(
    connection: str,
    files: str,
    summary: str,
    mode: str = "replace",
    database: str = "default",
    tables: Mapping[str, str] | str = "",
    dataflow: str = "",
    batch_rows: int = BATCH_ROWS,
) -> str:
    """Script genérico: escribe en Impala cada archivo de `files` (rutas `lib://` separadas por `|`).

    Una tabla por archivo (`tabla_de_archivo`, con renombres `tables`), tipos medidos al ejecutar y una fila de
    resumen por archivo (filas, tipos, segundos) guardada en el CSV `summary` después de cada uno.
    """
    _base(database)
    _conexion(connection)
    if mode not in MODES:
        raise ValueError(f"modo no válido: {mode} (usa {', '.join(MODES)})")
    if not 1 <= batch_rows <= MAX_BATCH_ROWS:
        raise ValueError(f"batch_rows debe estar entre 1 y {MAX_BATCH_ROWS}")
    rutas = [r.strip() for r in files.split("|") if r.strip()]
    if not rutas:
        raise ValueError("files no puede estar vacío")
    for ruta in rutas:
        _fuente_escritor(ruta)
    check_target(summary)
    if PurePosixPath(summary).suffix.lower() != ".csv":
        raise ValueError("el resumen debe ser un archivo .csv")
    serializadas = serializa_tablas(tables)
    renombres = dict(p.split("=", 1) for p in serializadas.split("|")) if serializadas else {}
    if dataflow and not _TEXTO_SEGURO.fullmatch(dataflow):
        raise ValueError("el nombre del Data Flow tiene caracteres que Qlik interpreta (comillas, corchetes, `$`, `;`)")
    vistas: set[str] = set()
    for ruta in rutas:
        destino = tabla_de_archivo(ruta, renombres)
        if destino in vistas:
            raise ValueError(f"dos archivos van a la misma tabla `{destino}`: renombra con `tables`")
        vistas.add(destino)
    prefijo = policy.load().prefixes[0]
    cabecera = (
        "// dfemu:impala-pipeline v2\n"
        "// Parametros: la automatizacion los cambia en cada ejecucion; el resto no se toca\n"
        f"SET vDataflow = '{dataflow}';\n"
        f"SET vFiles = '{'|'.join(rutas)}';\n"
        f"SET vMode = '{mode}';\n"
        f"SET vDb = '{database}';\n"
        f"SET vTables = '{serializadas}';\n"
        f"LET vBatch = {batch_rows};\n"
    )
    cuerpo = _qlik("dfemu", prefijo, f"STORE [dfemu_resumen] INTO [{summary}] (txt);")
    cola = (
        f"LIB CONNECT TO '{connection}';\n"
        + _INICIO_RESUMEN.replace("{p}", "dfemu")
        + _BUCLE_ARCHIVOS.replace("{P}", prefijo).replace("{L}", str(len(prefijo)))
    )
    return _comprobar_politica(cabecera + cuerpo + cola)


def reader_script(connection: str, sql: str, store_to: str = "") -> str:
    """Script que ejecuta una consulta SELECT/WITH en Impala y, si `store_to`, la guarda en un archivo `emu_*`."""
    _conexion(connection)
    _consulta(sql)
    lineas = [f"LIB CONNECT TO '{connection}';", f"[dfemu_lectura]: SQL {sql};"]
    if store_to:
        check_target(store_to)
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
