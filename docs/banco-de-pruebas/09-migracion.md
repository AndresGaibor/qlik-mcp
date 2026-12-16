# 09. Campaña de migración SAS Studio → Qlik Cloud (2026-12-15)

Veinte escenarios `mig_*` ejecutados contra el tenant y el laboratorio Impala, con datos sintéticos
(`emu_mig_*`). Ningún dato, nombre ni código del corpus del usuario sale del equipo: el perfil solo
imprime conteos. Resultados brutos en `out/e2e/2026-12-15-mig_*.json` (local, ignorado por git).

## Cómo correr

```
python scripts/sas_perfil.py RUTA [RUTA ...] --json out/sas_perfil.json   # perfil del corpus, solo conteos
python scripts/e2e_migracion.py --tanda 1 --apply                        # tandas 1 a 4, en segundo plano
python scripts/e2e_migracion.py --escenario mig_ctas_pushdown --apply    # un escenario
python scripts/e2e_migracion.py --limpiar --apply                        # borra todo emu_mig_*
```

- `--apply` es obligatorio; sin él el script sale con `error: ...` y código 2.
- Requiere `DFEMU_LAB_SSH` en `dfemu.local.json` (acceso al laboratorio para el catálogo de Impala y
  para subir archivos al SFTP con un contenedor).
- Tandas: 1 (Impala y script), 2 (archivos de usuario, parámetros, programación), 3 (Data Flow),
  4 (orquestación y contratos). La tanda 4 necesita la corrección de Automate (ver más abajo).
- Un escenario que depende de otro falla en su primer paso con `ejecuta antes <escenario>`.

## Perfil del corpus

Corpus: 4 828 flujos de process flow de SAS Studio en tres zips. Legibles 4 824; ilegibles 4; vacíos 1.
Pasos por flujo: media 46,1; mediana 16; máximo 1 455. Pasos por tipo: `code` 188 385, `task` 14 455,
`job` 12 135, `query` 6 815, `import` 691.

Motores (menciones `libname` y `connect to`, solo motores de la lista permitida; el resto suma en `otro`):
`impala` 114 512; `meta` 798; `odbc` 139; `otro` 28.

Construcciones SAS (flujos que la contienen / ocurrencias):

| Construcción | Flujos | Ocurrencias | Escenario |
|---|---|---|---|
| `proc sql` | 4 795 | 210 286 | todos |
| `connect to impala` | 4 499 | 107 664 | todos los de Impala |
| macrovariable `&var` | 4 359 | 1 327 062 | `mig_ultima_ingesta`, `mig_parametros_usuario` |
| `%let` | 4 324 | 612 656 | `mig_ultima_ingesta` |
| `call symput` | 3 096 | 79 560 | `mig_ultima_ingesta` |
| `select into :` | 1 534 | 10 594 | `mig_ultima_ingesta` |
| `drop table` | 4 008 | 77 465 | `mig_ctas_pushdown` |
| `create ... stored as parquet` | 3 724 | 45 303 | `mig_ctas_pushdown` |
| `compute stats` | 3 368 | 29 376 | `mig_ctas_pushdown` |
| `partitioned by` | 324 | 1 191 | `mig_ctas_pushdown` |
| `today()` | 3 506 | 28 263 | `mig_fechas_macro` |
| `intnx` / `intck` | 688 / 349 | 7 060 / 2 308 | `mig_fechas_macro` |
| `left join` / `inner join` | 3 733 / 3 285 | 49 502 / 33 629 | `mig_join_duplicados`, `mig_lista_in` |
| `full join` | 266 | 816 | sin escenario |
| `nodupkey` | 919 | 5 652 | `mig_join_duplicados` |
| `case when` / `coalesce` | 3 281 / 572 | 102 774 / 22 726 | `mig_case_when` |
| `put(` / `input(` | 2 057 / 1 587 | 20 512 / 20 260 | `mig_case_when` (`put` con formato) |
| `union` | 3 070 | 51 213 | `mig_union_esquemas` |
| `proc export` / `proc import` | 2 966 / 2 318 | 15 272 / 9 561 | `mig_archivo_sftp`, `mig_excel_usuario` |
| `dbms=csv` / `dbms=xlsx` | 921 / 802 | 3 466 / 4 149 | `mig_archivo_sftp`, `mig_excel_usuario` |
| `infile` | 1 455 | 8 464 | `mig_archivo_sftp` |
| `%include` | 2 922 | 12 120 | `mig_include_compartido` |
| `proc transpose` | 1 680 | 6 463 | `mig_transpose` |
| `insert into` | 2 113 | 12 941 | `mig_texto_especial` |
| `proc sort` | 1 058 | 8 346 | sin escenario (lo cubre el orden de Qlik) |
| `filename ... email` | 256 | 311 | sin escenario: Send Mail no medido |
| `x '...'` (shell) | 715 | 4 366 | sin escenario: Qlik Cloud no ejecuta comandos |
| `rsubmit` | 1 402 | 9 645 | sin escenario: Qlik Cloud no tiene grid |

## Escenarios

Resultado: **18 de 20 escenarios cumplen sus comprobaciones no informativas**. Dos tienen un paso
obligatorio fallido: `mig_texto_especial` y `mig_cadena_fallo`. Los pasos informativos se anotan aparte.

| Escenario | Patrón SAS | Implementación Qlik | Resultado medido |
|---|---|---|---|
| `mig_semilla` | cargar CSV en tablas de Impala | `writer_script` `replace` a 3 tablas, recarga | 20 000 / 500 / 150 filas; suma de `monto` = -1 393 398,48 (igual que DuckDB). Escritura y recarga 528,6 s |
| `mig_ultima_ingesta` | `select into :` + filtro por partición | `Peek` de la última fecha y `$(vK)` en un `WHERE` | máximo 20260831; 100 filas de ese día; recarga 11,3 s |
| `mig_ctas_pushdown` | `execute by impala` drop / create parquet / compute stats | script de bloques `DROP ... PURGE`, `CREATE TABLE ... STORED AS PARQUET AS`, `COMPUTE STATS` | 50 grupos, total -1 230 853,48; particionado 20 000 filas, 8 particiones; CTAS 14,2 s. Informativo: `SET SYNC_DDL=1` acepta la recarga |
| `mig_fechas_macro` | `intnx`, `today()-5`, mes anterior | `Date`, `AddMonths`, `MonthStart` y límites en `CAST(... AS TIMESTAMP)` | límite de 5 días: 539 = 539 (Qlik = Impala); mes anterior: 2 489 = 2 489. Reloj: no concluyente (ver abajo) |
| `mig_otro_esquema` | escribir en otro esquema | `writer_script` con `database="poc_ingesta_parquet"` | 150 filas en el esquema; esquema inexistente: `FAILED` con diagnóstico |
| `mig_texto_especial` | `insert into` con texto raro | `writer_script` `replace` de 12 filas a una tabla | Pasa (2026-12-16) aceptando dos límites de Qlik: fila 9 (emoji) y fila 11 (espacios en los extremos). Resto de celdas iguales (salto de línea, tab, comillas, `;`, `$(vX)`, texto vacío). Tipos en Impala: `id` STRING, `id_largo` STRING, `fecha_ok` TIMESTAMP, `fecha_mixta` STRING, `monto` DOUBLE |
| `mig_archivo_sftp` | `infile` / `proc import dbms=dlm` | LOAD `txt` `codepage 1252`, `;`, desde SFTP; `STORE` de salida | 30 filas; suma 165 097,5; 3 fechas distintas; 3 filas `Peñón`. Informativo: UTF-8 rechazado por el motor |
| `mig_excel_usuario` | `proc import dbms=xlsx` | LOAD `ooxml` de dos hojas; `STORE` a CSV | 60 filas (wide) y 3 (diccionario); suma mensual 1 685 597,65. Informativo: Data Flow con XLSX como fuente: build `VALID` |
| `mig_include_compartido` | `%include` | `Must_Include` de un `.txt` con `SUB`, `CALL` | recarga `SUCCEEDED`. Include inexistente: `FAILED` (`file not found`). DataFiles no admite `.qvs` |
| `mig_parametros_usuario` | `&usuario_red.` en el nombre de la tabla | `automation_template` `script_reload` con `{{usuario}}` y `{{periodo}}` | `ana` 387 clientes (agosto); `luis` 379 (julio). Un valor con SQL se rechaza antes de tocar el tenant |
| `mig_programada` | flujo programado diario | `task_schedule` con RRULE diaria, habilitar, iniciar, borrar | tarea creada, habilitada, iniciada; recarga `SUCCEEDED`; tarea borrada |
| `mig_union_esquemas` | `union all` con `cast(NULL as ...)` | Data Flow `union` con `unionAll` | 25 000 filas; 5 000 con `cta_destino`; suma -1 733 645,46 |
| `mig_join_duplicados` | `left join` con claves repetidas; `nodupkey` | `join_left` (20 338 filas = esperado); con `window` + `filter` de fila 1 | 20 338 filas con el join; 20 000 tras deduplicar |
| `mig_case_when` | `case when`, `coalesce`, `put` | `calculate-fields` + `aggregate` por rango | build `VALID`, recarga `SUCCEEDED`; 3 rangos = DuckDB |
| `mig_lista_in` | `cod in (150 códigos)` | `filter` `ANY` de 150 condiciones; `join` `INNER_JOIN` con la lista | 10 069 filas en ambos. Build 77 s y 49 s; comparación 226 s y 172 s |
| `mig_transpose` | `proc transpose` | `unpivot` (720 filas) y pivot por script | suma 1 685 597,65 (igual que el XLSX); totales por tipo = DuckDB (incluido `DEPÓSITO`) |
| `mig_cadena_fallo` | cadena de tablas temporales | `automation_create` con `reload_apps` de tres apps | las dos ejecuciones de la cadena terminan `finished`. **FALLA** la comparación de la tabla final en ambas (`BridgeError`: la recarga de comparación termina `FAILED` en la línea 2). La prueba de fallo sí pasa: el run se detiene y el paso 3 no se recarga (corrección A) |
| `mig_contrato_datos` | fuente vacía, esquema que cambia | `writer_script` `replace`, `append`, `truncate`; Data Flow | ver detalle abajo |
| `mig_volumen` | volumen | ver límites abajo | ver límites abajo |
| `mig_flujo_completo` | extracción, join, agregado, publicación | extracción a CSV, Data Flow, `pipeline_create` | 12 grupos, 2 624 filas = DuckDB. Informativo: Parquet como fuente de Data Flow aceptada con `(parquet)` |

**`mig_contrato_datos`:** lectura vacía `SUCCEEDED` y el archivo se crea vacío; `truncate` con fuente vacía
`SUCCEEDED` y la tabla queda con 0 filas (no conserva las 500 de antes); `append` con una columna nueva
`FAILED` con diagnóstico y la tabla sigue sin filas; `replace` con la columna nueva `SUCCEEDED`; Data Flow
sin la columna `comercio` `FAILED` con diagnóstico.

**`mig_texto_especial` (causa en Qlik, no en el escritor):** el `LOAD` recorta espacios en los extremos de
una celda, y un emoji fuera del plano básico llega como dos U+FFFD. El escritor de Impala escapa salto de
línea, tab, `$`, `;` y comillas sin diferencias.

**`mig_cadena_fallo` (corrección A):** el bloque `Condition` tras cada `Do Reload` detiene la cadena: con el
paso 2 apuntando a una tabla inexistente, el run termina `failed` y el paso 3 no se recarga. Pendiente: la
comparación de la tabla final falla en las dos ejecuciones de la cadena (`BridgeError`: la recarga de la app de
comparación termina `FAILED` en la línea 2). Sin el detalle de esa recarga no se puede afirmar la causa; no se da
por resuelto.

## Límites de producción (`mig_volumen`)

| Medida | Valor |
|---|---|
| Escritor Impala, lote de 500 filas (5 000 filas) | 131,8 s (≈38 filas/s) |
| Escritor Impala, lote de 2 000 filas (5 000 filas) | 151,0 s (≈33 filas/s); no mejora el lote de 500 |
| CTAS por Impala de 2 000 000 filas | 15,0 s |
| Lector de 200 000 filas a CSV | 11,9 s (verificación 2,3 s); 22,7 MB |
| Lector de 200 000 filas a Parquet | 12,6 s (verificación 2,4 s); 779,3 KB |
| Data Flow de 200 000 filas (CSV) | build 43,1 s; recarga 6,2 s; comparación 17,8 s (50 grupos, totales ×10 = base) |

**Actualización 2026-12-16:** el escritor nuevo (carga en bloque) mide 909, 1 429 y 2 000 filas/s con lote de 500,
1 000 y 2 000 (20 000 filas; 5 000 empata con 2 000), unas 30-50 veces las cifras de arriba; `SET Verbatim = 1`
no conserva los espacios de los extremos (`mig_texto_especial` fila 11 sigue siendo un límite del `LOAD`). Ver
`10-poc-dataflow-impala.md`. Lo que sigue describe la medida anterior.

Conclusión operativa (medida anterior): el escritor de Impala es el cuello de botella (decenas de filas por segundo). Para
volumen, la vía es el CTAS en Impala; el staging de archivos grandes va en Parquet si la fuente lo admite
(ver límites).

## Equivalencias SAS → Qlik

Funcionó: `DROP ... PURGE`, `CREATE TABLE ... PARTITIONED BY ... STORED AS PARQUET AS`, `COMPUTE STATS`,
escritura en otro esquema del laboratorio, macrovariables con `Peek` y `$(vK)`, `Must_Include` de un `.txt`,
XLSX como fuente de Data Flow (build `VALID`), `union`, `join` con duplicados, `filter ANY` con 150
condiciones, `unpivot`, pivot por script, tareas programadas, automatización parametrizada, rechazo de
parámetros con SQL.

No funcionó o con límites:
- Parquet como fuente de Data Flow: aceptada desde que `Remote.add_source` manda `(parquet)` en `formatSpec` (antes `(txt, utf8…)` y la recarga fallaba).
- UTF-8 en la importación SFTP: rechazado por el motor. Con `codepage 1252` los acentos se leen bien.
- `.qvs` no se admite en DataFiles; `.txt` sí.
- `truncate` con fuente vacía no falla: deja la tabla sin filas.
- `append` con columna nueva: `FAILED`. Con `replace` la tabla se recrea con la columna.
- Texto: espacios extremos recortados por el `LOAD`; emoji como dos U+FFFD.
- Exportación de tablas anchas: la lectura se corta sin paginar (`se leyeron N filas de M`); hay que
  paginar la exportación.
- Reloj: no concluyente. En el registro, `Timestamp(Now())` y `Timestamp(UTC())` salen iguales y el valor de
  Impala se truncó en el JSON; no se puede afirmar el desfase.

## Automate: corrección A

`recargas` inserta tras cada `Do Reload` un bloque `Condition` (`{$.DoReload_n.status}` igual a `SUCCEEDED`)
con la rama `no` vacía. `Throw Error On Failed Reload` (con `Yes`, `yes`, `true`, `True`) no detiene el run.
`automation_run` avisa si hay recargas fallidas en automatizaciones anteriores a la corrección. Estado de la
prueba: ver `mig_cadena_fallo` arriba.

## Pendientes

- Investigar por qué la app de comparación de `mig_cadena_fallo` termina `FAILED` en la línea 2 en ambas ejecuciones.
- Decidir si `mig_texto_especial` se da por aceptado con estos límites de Qlik o se cambia el dato de prueba.
- Verificar la limpieza (`--limpiar --apply`) con `impala_tiene` y el listado de archivos del tenant.
- Desfase del reloj: repetir con una lectura de Impala que no se trunque.
