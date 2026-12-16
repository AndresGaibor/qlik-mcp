# POC Data Flow → Impala automática

Generado por `scripts/guia_impala.py`. Una automatización por Data Flow: cada ejecución busca el flujo por nombre,
lee qué archivos escribe, lo recarga y escribe en Impala una tabla por archivo (CSV, Parquet o QVD) con los tipos
medidos, y deja un resumen con tiempos.

## 1. Qué resuelve
- El escritor iba a ~38 filas/s (un `Peek` por celda); ahora carga en bloque: 1111 filas/s con lote 1000.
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
Con el MCP: `dfemu_pipeline_create {flow, dry_run: true}` → sin `dry_run` → `dfemu_automation_run`.
A mano, los bloques en este orden:

| Bloque | Contenido |
|---|---|
| p_dataflow, p_mode, p_database, p_tables, p_app, p_summary | Variables; solo las cuatro primeras se tocan. |
| buscarDataflow | Raw API Request `GET v1/items`, query `resourceType=app`, `resourceSubType=dataflow-prep`, `name={ $.p_dataflow }`, `sort=+name`, `limit=100`. |
| si_dataflow | Condition `{ $.buscarDataflow.data[0].name }` = `{ $.p_dataflow }`; rama no: Output con el aviso. |
| DataflowApp | Variable `{ $.buscarDataflow.data[0].resourceId }`. |
| GetLoadScript | Get Load Script de `{ $.DataflowApp }`. |
| Archivos | Variable `{implode: {regexparseall: { $.GetLoadScript.qScript }, 'INTO \[(lib:.*?)\]'}, '|'}`. |
| HayArchivos / si_archivos | `{if: { $.Archivos } = '', 'no', 'si'}` y Condition `= si`; rama no: Output. |
| DoReloadDataflow / si_DoReloadDataflow | Do Reload del flujo y Condition `status = SUCCEEDED`. |
| Script / setLoadScript | Variable con el script genérico (`SET vFiles = '{ $.Archivos }'`...) y Set Load Script en `{ $.p_app }`. |
| DoReload / si_DoReload | Do Reload de la app escritora y Condition `status = SUCCEEDED`. |
| output | Archivos, base, modo, estado y ruta del resumen. |

## 4. Script genérico (app escritora)
```qlik
// dfemu:impala-pipeline v2
// Parametros: la automatizacion los cambia en cada ejecucion; el resto no se toca
SET vDataflow = 'emu_ventas';
SET vFiles = 'lib://Espacio:DataFiles/emu_ventas_detalle.parquet|lib://Espacio:DataFiles/emu_ventas_ciudad.csv';
SET vMode = 'replace';
SET vDb = 'default';
SET vTables = 'emu_ventas_ciudad=emu_ciudades';
LET vBatch = 2000;
// Sesion: texto y numeros estables para medir tipos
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
SUB dfemu_normaliza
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
SUB dfemu_guarda_resumen
  STORE [dfemu_resumen] INTO [lib://Espacio:DataFiles/emu_ventas_a_impala_resumen.csv] (txt);
END SUB
SUB dfemu_escribe
  // dfemu:guard-table vTable
  IF Left('$(vTable)', 4) <> 'emu_' THEN
    TRACE dfemu: la tabla $(vTable) no lleva el prefijo emu_;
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
    CONCATENATE ([dfemu_resumen]) LOAD '$(vDataflow)' AS dataflow, '$(vFile)' AS archivo, '$(vExt)' AS formato, '$(vDb)' AS base, '$(vTable)' AS tabla, '$(vMode)' AS modo, 'omitido: formato no soportado' AS estado, Timestamp($(vT0), 'YYYY-MM-DD hh:mm:ss') AS inicio AUTOGENERATE 1;
    CALL dfemu_guarda_resumen
  END IF
  EXIT SUB WHEN Len(vFmt) = 0;
  [dfemu_src]:
  NoConcatenate LOAD * FROM [$(vFile)] ($(vFmt));
  LET vT1 = Num(Now(1));
  LET vRows = NoOfRows('dfemu_src');
  LET vNCols = NoOfFields('dfemu_src');
  LET vCols = '';
  LET vVistas = '|';
  FOR i = 1 TO vNCols
    LET vF = FieldName(i, 'dfemu_src');
    [dfemu_t]:
    NoConcatenate LOAD Sum(If(Len(Trim([$(vF)])) = 0, 0, If(IsNum(Num#([$(vF)], '.', '')), 0, 1))) AS nn, Sum(If(IsNum(Num#([$(vF)], '.', '')) and Frac(Num#([$(vF)], '.', '')) <> 0, 1, 0)) AS fr, Sum(If(IsNum(Num#([$(vF)], '.', '')) and Len(Text([$(vF)])) > 1 and Left(Text([$(vF)]), 1) = '0' and Mid(Text([$(vF)]), 2, 1) <> '.', 1, 0)) AS lz, Sum(If(Len(Trim([$(vF)])) = 0, 0, If((IsNum(Timestamp#(Replace(Text([$(vF)]), 'T', ' '), 'YYYY-MM-DD hh:mm:ss')) and Timestamp(Timestamp#(Replace(Text([$(vF)]), 'T', ' '), 'YYYY-MM-DD hh:mm:ss'), 'YYYY-MM-DD hh:mm:ss') = Replace(Text([$(vF)]), 'T', ' ')) or (IsNum(Timestamp#(Text([$(vF)]), 'YYYY-MM-DD')) and Date(Timestamp#(Text([$(vF)]), 'YYYY-MM-DD'), 'YYYY-MM-DD') = Text([$(vF)])), 0, 1))) AS nt, Max(Len(Text([$(vF)]))) AS mx, Sum(If(Len(Trim([$(vF)])) > 0, 1, 0)) AS cnt RESIDENT dfemu_src;
    LET vType = If(Alt(Peek('cnt', 0, 'dfemu_t'), 0) = 0, 'STRING', If(Alt(Peek('nn', 0, 'dfemu_t'), 0) = 0 and Alt(Peek('lz', 0, 'dfemu_t'), 0) = 0, If(Alt(Peek('fr', 0, 'dfemu_t'), 0) > 0, 'DOUBLE', If(Peek('mx', 0, 'dfemu_t') > 18, 'STRING', 'BIGINT')), If(Alt(Peek('nt', 0, 'dfemu_t'), 0) = 0, 'TIMESTAMP', 'STRING')));
    DROP TABLE dfemu_t;
    LET vNIn = vF;
    CALL dfemu_normaliza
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
  [dfemu_antes]:
  SQL SELECT COUNT(*) AS dfemu_antes_n FROM `$(vDb)`.`$(vTable)`;
  LET vAntes = Alt(Peek('dfemu_antes_n', 0, 'dfemu_antes'), 0);
  DROP TABLE dfemu_antes;
  IF '$(vMode)' = 'create' and vAntes > 0 THEN
    TRACE dfemu: $(vDb).$(vTable) ya tiene $(vAntes) filas y create no inserta, usa append o replace;
    CALL dfemu_tabla_con_datos;
  END IF
  [dfemu_filas]:
  NoConcatenate LOAD Floor((RecNo() - 1) / $(vBatch)) AS dfemu_lote, '(' & $(vExprAll) & ')' AS dfemu_fila RESIDENT dfemu_src;
  DROP TABLE dfemu_src;
  [dfemu_lotes]:
  NoConcatenate LOAD dfemu_lote, Concat(dfemu_fila, ', ') AS dfemu_valores RESIDENT dfemu_filas GROUP BY dfemu_lote;
  IF Not IsNull(TableNumber('dfemu_filas')) THEN
    DROP TABLE dfemu_filas;
  END IF
  LET vLotes = Alt(NoOfRows('dfemu_lotes'), 0);
  FOR vL = 0 TO vLotes - 1
    LET vValues = Peek('dfemu_valores', vL, 'dfemu_lotes');
    SQL INSERT INTO `$(vDb)`.`$(vTable)` VALUES $(vValues) !EXECUTE_NON_SELECT_QUERY;
  NEXT vL
  IF Not IsNull(TableNumber('dfemu_lotes')) THEN
    DROP TABLE dfemu_lotes;
  END IF
  [dfemu_despues]:
  SQL SELECT COUNT(*) AS dfemu_despues_n FROM `$(vDb)`.`$(vTable)`;
  LET vTotal = Alt(Peek('dfemu_despues_n', 0, 'dfemu_despues'), 0);
  DROP TABLE dfemu_despues;
  LET vT3 = Num(Now(1));
  LET vSegLectura = Round((vT1 - vT0) * 86400, 0.1);
  LET vSegTipos = Round((vT2 - vT1) * 86400, 0.1);
  LET vSegEscritura = Round((vT3 - vT2) * 86400, 0.1);
  LET vSegTotal = Round((vT3 - vT0) * 86400, 0.1);
  LET vFps = If(vSegEscritura > 0, Round(vRows / vSegEscritura), vRows);
  CONCATENATE ([dfemu_resumen]) LOAD '$(vDataflow)' AS dataflow, '$(vFile)' AS archivo, '$(vExt)' AS formato, '$(vDb)' AS base, '$(vTable)' AS tabla, '$(vMode)' AS modo, $(vRows) AS filas_archivo, $(vAntes) AS filas_antes, $(vTotal) AS filas_tabla, $(vNCols) AS columnas, '$(vCols)' AS esquema, $(vLotes) AS lotes, $(vSegLectura) AS seg_lectura, $(vSegTipos) AS seg_tipos, $(vSegEscritura) AS seg_escritura, $(vSegTotal) AS seg_total, $(vFps) AS filas_por_seg, If($(vTotal) = $(vAntes) + $(vRows), 'ok', 'verificacion fallida') AS estado, Timestamp($(vT0), 'YYYY-MM-DD hh:mm:ss') AS inicio AUTOGENERATE 1;
  CALL dfemu_guarda_resumen
  TRACE dfemu-resumen: $(vName) -> $(vDb).$(vTable) con $(vRows) filas, $(vNCols) columnas, $(vSegTotal) s;
  IF vTotal <> vAntes + vRows THEN
    TRACE dfemu: verificacion fallida en $(vTable) con $(vTotal) filas, esperadas $(vAntes) + $(vRows);
    CALL dfemu_verificacion_fallida;
  END IF
END SUB
LIB CONNECT TO 'Laboratorio:Conexion_Impala';
[dfemu_resumen]:
NoConcatenate LOAD '' AS dataflow, '' AS archivo, '' AS formato, '' AS base, '' AS tabla, '' AS modo, 0 AS filas_archivo, 0 AS filas_antes, 0 AS filas_tabla, 0 AS columnas, '' AS esquema, 0 AS lotes, 0 AS seg_lectura, 0 AS seg_tipos, 0 AS seg_escritura, 0 AS seg_total, 0 AS filas_por_seg, '' AS estado, '' AS inicio AUTOGENERATE 0;
[dfemu_archivos]:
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
  LET vTable = 'emu_' & If(Left(vNOut, 4) = 'emu_', Mid(vNOut, 4 + 1), vNOut);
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
```

El escritor de un solo archivo (`dfemu_impala_script kind=writer`) usa el mismo generador:
`SET vFile = 'lib://Espacio:DataFiles/emu_ventas_detalle.parquet'`, formato literal en el `LOAD`.

## 5. Tipos
| Tipo | Cuándo |
|---|---|
| BIGINT | todos los valores son enteros, sin ceros a la izquierda y hasta 18 dígitos |
| DOUBLE | numéricos con decimales |
| TIMESTAMP | `YYYY-MM-DD` o `YYYY-MM-DD hh:mm:ss` (también con `T`) |
| STRING | todo lo demás: ceros a la izquierda, mezclas, más de 18 dígitos, texto |

## 6. Modos
| Modo | Qué hace |
|---|---|
| replace | borra la tabla y la crea (por defecto; idempotente) |
| append | crea si no existe e inserta; con columnas nuevas falla: usa replace |
| truncate | crea si no existe, vacía e inserta |
| create | crea si no existe; si ya tiene filas, falla antes de insertar |

## 7. Resultados medidos (20 000 filas, 13 columnas, Parquet + CSV)
- Recarga del Data Flow: 6.5 s. Run completo de la automatización: 44.1 s.
- `emu_ventas_detalle`: lectura 0 s, tipos 1.0 s, escritura 18.0 s, total 19.0 s.
- Antes: ~38 filas/s; después: 1111 filas/s con lote 1000 (≈29×).

| Filas por INSERT | Segundos (20 000 filas) | Filas/s |
|---|---|---|
| 500 | 22.0 | 909 |
| 1000 | 14.0 | 1429 |
| 2000 | 10.0 | 2000 |
| 5000 | 10.0 | 2000 |

Lote por defecto: 2000 (empata con 5000; se elige el menor). Resolución del reloj de Qlik: 1 s.

## 8. Límites
Sin `merge`; `append` con columnas nuevas falla (usa `replace`); un emoji fuera del plano básico llega como dos U+FFFD;
`SET Verbatim = 1` no conserva los espacios de los extremos en el `LOAD`; el nombre del Data Flow debe ser único;
rutas con `'` y campos con `]` no se admiten; una ejecución a la vez por automatización (la app escritora es
compartida); `.xlsx` no se escribe; Automate no tiene bloque Error medido, las ramas «no» terminan en Output.
En Automate `regexparseall` falla con `lib://` o `[^\]` dentro del grupo: se usa `INTO \[(lib:.*?)\]`.

## 9. Problemas frecuentes
- «No hay un Data Flow llamado…»: `p_dataflow` no coincide exactamente.
- «dos archivos van a la misma tabla»: renombra uno con `p_tables`.
- Recarga escritora `FAILED`: abre su registro; las líneas `dfemu:` dicen archivo y causa.

## 10. Replicar la POC
Requisitos: CLI `qlik` con contexto, `dfemu.local.json`, conexión Impala visible, `DFEMU_LAB_SSH` opcional.
`python scripts/poc_dataflow_impala.py --apply` (resultados en `out/e2e/`); limpieza: `--limpiar --apply`.
Escritor simple de ejemplo (157 líneas) con `dfemu_impala_script`.
