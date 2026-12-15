# 08. Automate y campaña de extremo a extremo

Medido el 2026-12-12 con `scripts/e2e_produccion.py` contra el espacio de pruebas (solo objetos `emu_*`).
Cada escenario escribe `out/e2e/<fecha>-<escenario>.json` (pasos, estado y duración). Las conexiones de
Impala, SFTP y Google Drive están en otro espacio ("Corp. Favorita"): en los scripts se escribe
`<conexion Impala>`, nunca el host.

```bash
python scripts/e2e_produccion.py --escenario archivos --apply     # uno o varios --escenario
python scripts/e2e_produccion.py --limpiar --apply                # borra los emu_prod_*
python -m emulator cleanup --apply --keep emu_demo_ --keep emu_e2e_
```

## Resultado por escenario

| Escenario | Qué demuestra | Resultado |
|---|---|---|
| `archivos` | subir CSV y Parquet a DataFiles, rechazar sobrescribir, descargar como CSV o Parquet | 2000×12 y 500×12; sumas iguales a DuckDB |
| `script` | app de script: `GROUP BY`, `ApplyMap`, `Crosstable`, `STORE` a csv/parquet/qvd | recarga `SUCCEEDED`; 3 salidas de 140 filas; un script roto da `FAILED` con diagnóstico |
| `dataflow`, `lote` | `dfemu_flow_build` con destino `DataFiles` y construcción en lote | comparado con el emulador local |
| `auto_script` | automatización `script_reload` que reescribe el script (parámetro `tipo`) y recarga | un archivo por tipo, filas = DuckDB |
| `auto_dataflow` | `dataflow_reload`; el grafo lo cambia `dfemu_flow_set_node` | el run termina `finished` y escribe `emu_demo_df_trx_param.csv` |
| `auto_retarget` | `dataflow_retarget`: Get Load Script → `regexreplace` → Set Load Script → Do Reload sobre la app del Data Flow | el CSV de salida aparece con el nombre nuevo (10 filas) |
| `impala_lectura` | `SQL SELECT ... LIMIT 1000` desde Impala y `STORE` a Parquet | 1000 filas × 6 columnas |
| `impala_escritura` | escribir 2000 filas en Impala con INSERT por lotes de 500 | `COUNT(*)` = 2000; la guarda con `CALL` hace fallar la recarga |
| `auto_impala` | `impala_writer`: Data Flow → archivo → Automate escribe la tabla | run `finished`; `set_params table=ventas` se rechaza sin tocar el tenant |
| `df_a_impala` | `dataflow_to_impala` con 2 destinos: recarga el Data Flow y escribe dos tablas; `mode_1`/`mode_2` cambian con `set_params` | `replace` 20 filas, `append` 40, `truncate` 20 (suma de las dos tablas) |
| `pipeline` | `dfemu_pipeline_create`: detecta lo que escribe el Data Flow, propone la tabla y crea la automatización; `dry_run` solo muestra el plan | la automatización recarga el flujo y la tabla queda con las 10 filas |
| `sftp_drive` | LOAD + STORE en SFTP, STORE + LOAD en Drive | 5000 filas por SFTP; 3 de vuelta desde Drive |
| `ui_off` | sin `DFEMU_MCP_ALLOW_UI`: 74 herramientas, ninguna de interfaz | `pivot` bloqueado con referencia a `07-limitaciones-ui.md`; `ui state` → código 2 |
| `diagnostico` | automatización rota (app inexistente) | run `failed` con error, debug y diagnóstico |

## Lo que Automate sí y no hace

- **Script**: plantilla `script_reload` = Set Load Script + Do Reload. Cada `{{k}}` del script es una variable
  `p_<k>`; `dfemu_automation_set_params` solo cambia esas variables y rechaza claves o valores no previstos.
- **Data Flow**: Automate **no** alcanza `v1/dataflows` ni `v1/dataflow-apps` (el Raw API responde 404
  `Unknown Service`; `v1/apps/{app}` sí), pero cada Data Flow tiene una app con su script Qlik y **ese sí se
  reescribe**: es el patrón de las automatizaciones de ELT del tenant (Get Load Script → `regexreplace` →
  Set Load Script → Do Reload). Plantilla `dataflow_retarget` (`app`, `from_file`, `file`): cambia el archivo
  de salida del `STORE` y recarga; medido con `emu_demo_df_trx` (la recarga `SUCCEEDED` y el CSV nuevo existe).
  El `regexreplace` de Automate solo admite patrones simples: con grupos de captura o `(?<=...)` devuelve
  `null` y Set Load Script falla con «Missing mandatory parameter "script"». Reemplaza toda aparición de
  `from_file.`, así que ese nombre debe ser exclusivo del destino. Cambiar el grafo (nodos, expresiones) sigue
  siendo `dfemu_flow_set_node`; `dataflow_reload` solo recarga. Una edición del script no es el grafo: si
  alguien abre el flujo en el editor, el script se regenera desde el grafo.
- **Do Reload** espera con `run_mode` vacío (valor por defecto «Wait for reload to complete»).
- **Impala**: plantilla `impala_writer` (`dfemu_impala_script` genera el script de lectura, escritura o borrado);
  la tabla debe llevar el prefijo `emu_`, la guarda del script y `policy.check_sql` lo exigen. El writer carga el
  archivo con Qlik, inspecciona cada campo con `IsNum`/`Num#`/`Frac` y genera `BIGINT`, `DOUBLE` o `STRING`;
  conserva como `STRING` los ceros a la izquierda, texto mixto y valores de más de 18 dígitos. Las fechas
  permanecen `STRING` para no adivinar el locale. `infer_types=False` conserva el modo anterior, todo `STRING`.
- **Data Flow → Impala configurable**: plantilla `dataflow_to_impala`. El usuario arma el flujo sin pensar en
  Impala; la automatización lo recarga y escribe lo que salió en una o varias tablas. Un destino:
  `table`, `source` (archivo `lib://` que escribe el flujo), `mode`, `database` (esquema, `default` por omisión).
  Varios destinos: `targets` = JSON `[{"table":..,"source":..,"mode":..,"database":..}]`; las variables quedan
  numeradas (`table_1`, `mode_2`, `database_2`, ...) y `dfemu_automation_set_params` cambia cada una antes de
  lanzar. Modos: `create` (crea si no existe e inserta), `replace` (borra y crea), `truncate` (crea si no existe,
  vacía e inserta), `append` (crea si no existe e inserta). Cada destino lleva su propio bloque con tablas internas
  `dfemu_<n>_*`: medido, reutilizar las del bloque anterior hace fallar la recarga. La tabla debe llevar `emu_`;
  el esquema debe existir (no se crea) y solo admite letras, dígitos y `_`. Medido con dos tablas en `default`;
  otro esquema (`poc_ingesta_parquet`) probado el 2026-12-15: 150 filas; esquema inexistente: `FAILED` con
  diagnóstico. Medido: `Do Reload` no falla el run si la recarga termina
  `FAILED`, y `Throw Error On Failed Reload` no lo cambia. `recargas` añade tras cada Do Reload un bloque
  `Condition` (`{$.DoReload_n.status}` igual a `SUCCEEDED`) con la rama `no` vacía; `dfemu_automation_run`
  avisa de las recargas fallidas en automatizaciones anteriores. La prueba de corte (`mig_cadena_fallo`) confirma
  que la cadena se detiene; la comparación final de esa prueba sigue fallando: ver `09-migracion.md`.
- **Lo más sencillo: `dfemu_pipeline_create {flow}`.** El usuario no da esquema, tipos, rutas ni conexión: lee los
  `STORE ... INTO [lib://...]` del flujo, propone una tabla `emu_<archivo>` por archivo (minúsculas, sin acentos),
  usa la única conexión Impala visible (con varias pide `connection`) y crea la automatización `<flujo>_a_impala`
  con su app escritora. `tables` (nombre o `{archivo: tabla}`), `mode`, `database` y `name` son opcionales;
  `dry_run` solo muestra el plan; `run` la ejecuta. Los tipos los mide el escritor al ejecutarse (`BIGINT`,
  `DOUBLE`, `TIMESTAMP` para `YYYY-MM-DD[ hh:mm:ss]`, el resto `STRING`; los enteros se insertan sin decimales).
  Al terminar, el escritor compara `COUNT(*)` con las filas esperadas y hace fallar la recarga si no coinciden.
  **No disponible** (probado y rechazado en el tenant): evolución de esquema con `ALTER TABLE ADD COLUMNS` y `merge`
  por clave; si el archivo cambia de columnas, usa `replace`. Medido: dos `[x]: SQL SELECT ... AS filas` con el
  mismo campo se concatenan en Qlik, y un `Peek` sobre la tabla "temporal" falla (usar un campo distinto).
- Un run no admite entradas (`POST workflows/automations/{id}/runs` con `{"context":"api"}`): los parámetros
  se fijan antes con `set_params`. La documentación REST oficial confirma que el body de `POST
  /api/workflows/automations/{id}/runs` solo contiene `context: "api"`; los valores dinámicos deben vivir
  en variables/bloques de la automatización o en la app/script que se recarga
  ([Automations REST](https://qlik.dev/apis/rest/workflows/automations)).
- `GET .../runs/{runId}/debug` devuelve los errores del bloque; `automation_run` los añade a la respuesta.

## Conectores medidos

- **SFTP**: la ruta es `lib://<Espacio>:SFTP//upload/<archivo>`. Sin `//upload/` toda recarga falla con
  `Resource not found. (Connector error: Not found)`. LOAD y STORE funcionan. El archivo escrito queda en el
  servidor (`emu_prod_sftp.csv`) y no hay API para borrarlo.
- **Google Drive**: `STORE` y `LOAD` con `lib://<Espacio>:<Conexion>/<idCarpeta>/<archivo>.csv`; no hay API
  para listar ni borrar. Se usa un nombre fijo (`emu_prod_drive_probe.csv`) que se sobrescribe.
- **Impala**: la referencia `LIB CONNECT TO '<Espacio>:<Conexion>'` desde el espacio de pruebas funciona sin
  ampliar `write_spaces`. `default.ventas` y `default.clientes` están vacías; `default.test_automate` tiene
  5000 filas.
- Verificación de laboratorio (solo lectura, con `DFEMU_LAB_SSH` en `dfemu.local.json`): `/catalog?json` lista
  las tablas y `/queries?json` los `INSERT`. No se usa `impala-shell`.

## Estado final del tenant

Quedan `emu_demo_df_trx` (más `emu_demo_df_trx_out.csv` y `emu_demo_df_trx_param.csv`, y su fuente `emu_prod_trx.csv`:
no la borres), `emu_demo_pipeline_writer` con `emu_demo_auto_df_impala` (tablas `emu_demo_pipe_trx` y `_b`), `emu_demo_impala_writer`,
`emu_demo_auto_impala_app`, las automatizaciones `emu_demo_auto_script`, `emu_demo_auto_dataflow` y
`emu_demo_auto_impala`, y las plantillas `emu_e2e_*`. Archivos que no se pueden limpiar por API:
`emu_prod_sftp.csv` en el SFTP y `emu_prod_drive_probe.csv` en Drive.
