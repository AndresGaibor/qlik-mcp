# Guía desde cero: Data Flow de Qlik → Impala automático

Para quien parte sin nada. Resultado: un Data Flow cuyo resultado (CSV, Parquet o QVD) se carga en Impala, una
tabla por archivo, con una automatización que se lanza con un botón o por horario. Detalle técnico y medidas:
`10-poc-dataflow-impala.md`.

## Cómo funciona (en 30 segundos)

1. El Data Flow escribe uno o más archivos en DataFiles (sus nodos destino).
2. Una **automatización** (Qlik Automate) hace, en cada ejecución: busca el Data Flow por nombre → lee su script y
   extrae los archivos que escribe → lo recarga → pone en una **app escritora** un script genérico → la recarga.
3. Ese script lee cada archivo, deduce los tipos (`BIGINT`, `DOUBLE`, `TIMESTAMP`, `STRING`), normaliza nombres
   (`Ventas Mensuales` → `ventas_mensuales`), crea la tabla en Impala según el modo, inserta en bloques de 2 000
   filas, verifica `COUNT(*)` y deja un CSV de resumen con filas y segundos por archivo.

Como la lista de archivos se lee en cada ejecución, si añades o cambias un destino en el flujo no hay que tocar
la automatización.

## ¿Ya se puede usar?

Sí, con estas condiciones (medidas, no supuestas):

- Hoy funciona para objetos que **empiezan por `emu_`** y viven en el espacio permitido: el Data Flow, los
  archivos de salida, las tablas de Impala y la app escritora. Es la política de seguridad del repo. Para otros
  prefijos o espacios se amplía `write_prefixes` / `write_spaces` en `dfemu.local.json` (ver `docs/OPERACION.md`).
- Necesita una conexión Impala ya creada en el espacio (dfemu nunca crea conexiones) y que la base exista
  (`default` por omisión).
- Medido: 20 000 filas en ~19 s (≈1 100–2 000 filas/s). Sirve para cargas de decenas de miles de filas, no de
  millones: se insertan por `INSERT ... VALUES`.
- No hay `merge`/upsert. `append` falla si el archivo trae columnas nuevas (usa `replace`).
- Una ejecución a la vez por automatización (la app escritora es compartida).

## Paso 0. Preparar el entorno (una vez)

```bash
pip install -e .            # desde el repo; deja el comando dfemu
dfemu setup                 # CLI de Qlik, contexto con API key (getpass) y espacio de pruebas
dfemu doctor --online       # diagnóstico; debe salir sin errores
```

Comprueba que la conexión Impala existe en el espacio (si no, créala desde Qlik: dfemu no crea conexiones). Si usas el MCP, monta el servidor
`dfemu` (`python -m emulator.cli mcp`); las herramientas de abajo son `dfemu_*`.

## Paso 1. Subir los datos de origen

`dfemu_file_upload` con el CSV de entrada y un nombre `emu_...csv` (queda en DataFiles del espacio).

## Paso 2. Construir el Data Flow con sus destinos

`dfemu_flow_build` con una especificación. Ejemplo (una fuente, dos destinos: Parquet y CSV):

```json
{
  "name": "emu_ventas",
  "sources": [{"dataset": "emu_trx.csv", "label": "trx", "fields": ["id", "ciudad", "monto"]},
              {"dataset": "emu_trx.csv", "label": "trx2", "fields": ["id", "ciudad", "monto"]}],
  "steps": [
    {"type": "calculate-fields", "label": "Monto abs", "after": "trx",
     "config": {"calculateFields": [{"newColumnName": "monto_abs", "expressionStatement": "Fabs(monto)",
                "anchorColumn": "", "rightOfAnchor": false, "fieldReferences": []}]}},
    {"type": "calculate-fields", "label": "Monto abs 2", "after": "trx2",
     "config": {"calculateFields": [{"newColumnName": "monto_abs", "expressionStatement": "Fabs(monto)",
                "anchorColumn": "", "rightOfAnchor": false, "fieldReferences": []}]}},
    {"type": "aggregate", "label": "Por ciudad", "after": "Monto abs 2",
     "config": {"groupBy": [{"fieldPath": "ciudad"}],
                "operations": [{"operation": "SUM", "fieldPaths": ["monto_abs"], "delimiter": ",",
                                "outputFieldPath": "total"}]}}
  ],
  "targets": [
    {"label": "Detalle", "file": "emu_detalle.parquet", "after": "Monto abs", "connection": "DataFiles"},
    {"label": "Resumen ciudad", "file": "emu_ciudad.csv", "after": "Por ciudad", "connection": "DataFiles"}
  ]
}
```

Reglas medidas: el formato se deduce de la extensión (`.csv`, `.txt`, `.parquet`, `.qvd`); Parquet y QVD exigen
`connection: "DataFiles"`; el servidor **no acepta que un nodo alimente a dos** (por eso `trx` y `trx2`). El
resultado debe decir `VALID`. Luego `dfemu_app_reload` del flujo para comprobar que carga.

## Paso 3. Ver qué haría la automatización (sin crear nada)

`dfemu_pipeline_create {"flow": "emu_ventas", "dry_run": true}`. Debe listar:

```
- emu_detalle.parquet -> default.emu_detalle (replace)
- emu_ciudad.csv -> default.emu_ciudad (replace)
```

## Paso 4. Crear la automatización

`dfemu_pipeline_create {"flow": "emu_ventas"}`. Crea `emu_ventas_a_impala` (automatización) y
`emu_ventas_a_impala_app` (app escritora). Opciones: `mode`, `database`, `tables` (renombres), `connection`
(si hay varias conexiones Impala), `run: true` (la lanza y mide el tiempo).

## Paso 5. Ejecutar y comprobar

- `dfemu_automation_run` con el id (o botón Run en Qlik Automate, o programarla allí).
- Resumen por archivo: `dfemu_file_download file=emu_ventas_a_impala_resumen.csv`. Columnas: `archivo`, `tabla`,
  `filas_archivo`, `filas_tabla`, `esquema`, `seg_lectura`, `seg_tipos`, `seg_escritura`, `filas_por_seg`,
  `estado` (`ok` si `filas_tabla = filas_antes + filas_archivo`).
- En Impala: `SELECT COUNT(*) FROM default.emu_detalle;` y `DESCRIBE default.emu_detalle;`.

## Paso 6. Cambiar el comportamiento sin recrear

`dfemu_automation_set_params` sobre la automatización:

| Parámetro | Valores | Efecto |
|---|---|---|
| `mode` | `replace` (defecto), `append`, `truncate`, `create` | `replace` borra y crea; `append` acumula; `truncate` vacía e inserta; `create` falla antes de insertar si la tabla ya tiene filas |
| `database` | base existente | esquema destino |
| `tables` | `emu_detalle=emu_detalle_v2\|archivo=tabla` | renombra la tabla de un archivo (clave = nombre del archivo sin extensión) |
| `dataflow` | nombre `emu_...` | apunta a otro Data Flow |

Valores no válidos (`mode=upsert`, tablas sin `emu_`) se rechazan sin tocar el tenant.

## Hacerlo a mano (sin MCP)

En Qlik Automate, crear una automatización con estos bloques, en este orden (nombres exactos de la POC):
variables `p_dataflow`, `p_mode`, `p_database`, `p_tables`, `p_app`, `p_summary` → Raw API Request
`GET v1/items` con query `resourceType=app`, `resourceSubType=dataflow-prep`, `name={ $.p_dataflow }` →
condición (¿existe?) → Get Load Script del flujo → variable `Archivos` con `regexparseall` sobre
`INTO \[(lib:.*?)\]` unido por `|` → condición (¿hay archivos?) → Do Reload del flujo → condición
(`SUCCEEDED`) → Set Load Script en la app escritora (script de `10-poc-dataflow-impala.md`, §5) → Do Reload →
condición → Output. Es más fiable crearla con `dfemu_pipeline_create`.

## Problemas frecuentes

| Síntoma | Causa y arreglo |
|---|---|
| «No hay un Data Flow llamado…» | `p_dataflow` no coincide exactamente con el nombre |
| «no escribe archivos» | el flujo no tiene nodos destino a DataFiles |
| «dos archivos van a la misma tabla» | renombra uno con `tables` |
| Recarga de la escritora `FAILED` | abrir su registro: las líneas `dfemu:` dicen archivo y causa |
| `create` falla con filas | es lo esperado: usa `replace`, `append` o `truncate` |
| `append` falla con columnas nuevas | usa `replace` |
| Emoji de otro plano llega como `��` | límite del `LOAD` de Qlik, no del escritor |

## Limpiar

Los objetos son `emu_*`; se borran con `dfemu cleanup --apply` (o, para la POC,
`python scripts/poc_dataflow_impala.py --limpiar --apply`).
