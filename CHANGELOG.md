# Changelog

Todo lo que cambia de cara a quien usa el paquete se anota aquí. Formato:
[Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y
[versionado semántico](https://semver.org/lang/es/): `MAYOR.MENOR.PARCHE`.

## [Sin publicar]

### Añadido
- Instaladores `scripts/install/install.ps1` / `install.sh` (y `uninstall.*`): Python 3.11+, entorno en `~/.dfemu`; instalan el código de la carpeta del proyecto o un `.whl` local (SHA-256 verificado si hay `checksums.txt`). No descargan nada del proyecto.
- `dfemu mcp setup` / `dfemu mcp remove`: configuran Claude Code, Claude Desktop, VS Code, Copilot CLI, Cursor, Codex y Gemini tocando solo la entrada `dfemu`.
- Presets y descubrimiento: `DFEMU_MCP_FILTER` (`agent`, `all`, prefijos, nombres) y las herramientas `dfemu_search`, `dfemu_describe` y `dfemu_execute`.
- Las herramientas del MCP llevan `title` y anotaciones por riesgo (`readOnlyHint`, `destructiveHint`, …).
- Plugin de Claude Code (`qlik-mcp`) con marketplace local (la propia carpeta del proyecto); logos.
- POC Data Flow → Impala automática (`docs/banco-de-pruebas/10-poc-dataflow-impala.md`, `scripts/poc_dataflow_impala.py`, guía con `scripts/guia_impala.py`): `dfemu_pipeline_create` busca el flujo por nombre y lee en cada ejecución los archivos que escribe (CSV, Parquet, QVD); resumen con tiempos por archivo.
- `dfemu_flow_build` admite `targets` (varios destinos) y destinos Parquet/QVD en DataFiles.

### Cambiado
- El estado vive en `DFEMU_HOME` (la copia de trabajo si se ejecuta desde el repositorio; si no, `~/.dfemu`) y no en `site-packages`. Los documentos y skills que sirve el MCP viajan dentro del wheel (`emulator/assets`); las herramientas que necesitan el repositorio (`dfemu_docs_search`, `dfemu_battery_*`, `dfemu_coverage`, `dfemu_docs_check`) lo dicen al instalarse fuera de él.
- Escritor de Impala con carga en bloque (≈1 400-2 000 filas/s frente a ≈38), nombres de tabla y columna normalizados, `TIMESTAMP` inferido y modo decidido al ejecutar. `create` falla antes de insertar si la tabla tiene filas. Lote por defecto 2000.
- `dataflow_to_impala` cambia de parámetros (`dataflow`, `mode`, `database`, `tables`); desaparecen `targets`, `table_n`, `mode_n`, `dataflow_app`. `writer_script` ya no admite `table_var`, `infer_types`, `mode_var` ni `database_var`. `pipeline_create` usa `replace` por omisión y exige política sobre el Data Flow que recarga.
- La política admite `LET vTable = '<prefijo>' & expresión` con la guarda de prefijo.

## [1.1.0] - 2026-12-15

### Añadido
- Campaña de migración SAS Studio → Qlik Cloud (`scripts/e2e_migracion.py`, 20 escenarios) y perfil del corpus (`scripts/sas_perfil.py`); ver `docs/banco-de-pruebas/09-migracion.md`.
- Fuentes Parquet/QVD en Data Flow (`formatSpec` por extensión); subida de `.xlsx` a DataFiles.

### Cambiado
- `reload_apps` y `dataflow_to_impala` cortan la cadena con un bloque `Condition` si una recarga no termina `SUCCEEDED` (`Throw Error On Failed Reload` no detiene el run).
- Parámetros libres de Automate restringidos a `[\w.:/-]*`; `script_reload` y `aplica_params` pasan `policy.check_sql`.
- Escritor de Impala escapa con fragmentos `chr`; el export de tablas anchas ya no pierde filas.

### Corregido
- `task_list` y `task_schedule` resolvían apps como flujos.
- `redact.texto` oculta IPs de host.

## [1.0.0] - 2026-11-28

Primera versión pensada para instalarse y usarse fuera del repositorio.

### Añadido

- **Paquete instalable**: `pip install dfemu-1.0.0-py3-none-any.whl` deja el comando `dfemu`, el
  catálogo `processors.json` y el marcador `py.typed` (tipos publicados).
- **`dfemu doctor [--online]`**: comprueba Python, paquete, CLI de Qlik, contexto, espacio de
  pruebas, flujo base, corpus, escritura en `out/` y sesión de navegador. Separa lo que **falta**
  (código de salida 1) de lo que es un aviso, y nunca imprime la API key, el host del tenant ni ids.
- **Reintentos de lecturas transitorias** en `Bridge`: solo `GET`, solo ante timeout, 429/5xx o los
  códigos medidos (`RELOADS-010`, `GENERIC ABORTED`). Las escrituras **nunca** se reintentan.
  Ajustable con `DFEMU_RETRIES` y `DFEMU_RETRY_BACKOFF`.
- **Release por etiqueta**: `.github/workflows/release.yml` construye sdist+wheel, comprueba que la
  etiqueta coincide con la versión, valida los metadatos, prueba el wheel en un entorno limpio y
  publica el release con las notas del CHANGELOG.
- **Puerta de calidad en CI**: `ruff`, `mypy` y la suite en la matriz 3.11/3.12 × ubuntu/windows,
  más un trabajo que instala el wheel y lo ejecuta. Cobertura con piso (`--min 85`).
- `SECURITY.md` con el modelo de seguridad y cómo reportar un fallo; `docs/OPERACION.md` con
  instalación, variables, códigos de salida, diagnóstico y actualización.

### Cambiado

- La versión vive en un solo sitio, `emulator/_version.py`; `pyproject.toml` la lee de ahí y el
  servidor MCP ya no lleva una copia a mano.
- `dfemu compare`, `dfemu cleanup` y `dfemu pull` devuelven 0 al terminar bien (antes
  devolvían `None`, así que el código de salida se quedaba en 0 aunque hubiera diferencias).

### Corregido

- **El MCP no publica secretos.** Los errores que devuelve al asistente pasan por
  `emulator/redact.py`: sin host del tenant, sin URL y sin claves (antes viajaba el `stderr` de la
  CLI de Qlik tal cual).
- **El MCP guarda copia antes de escribir un grafo** en `out/backups/` y la nombra en la respuesta
  (`dfemu_flow_set_node` y compañía podían dejar un flujo roto sin vuelta atrás).
- **`dfemu_script_set` valida el script antes de subirlo**: si el servidor da errores no escribe
  nada, salvo `force: true`. `dfemu_script_get` corta a 40 000 caracteres.
- **Un processor fuera del catálogo se rechaza en el MCP** antes de llamar al tenant, y
  `dfemu_flow_create` borra la app si falla a mitad en vez de dejar un `emu_` a medias.
- **`dfemu validate` avisa cuando el patrón no existe** (antes salía 0 sin decir nada) y
  `dfemu reload NOMBRE` ya no manda el nombre al tenant como si fuera un id de app.
- **El MCP acepta ids de app con guiones** (el tenant de pruebas usa UUID): `_flow` los resuelve
  leyendo el flujo, sin depender de un listado que se corta en 100. Antes `flow_clone`/`task_list`
  con ese id decían «no existe un flujo».
- Medido contra el tenant: `validatescript` filtra sintaxis (`LOAD ;` = 0 errores, `( esto no es
  qlik` = 1), así que el cerrojo de `dfemu_script_set` no sustituye a recargar la app.
- `dfemu flow show` acepta el id de app que promete su `--help`; un `.dfw` que no es un objeto se
  rechaza con el nombre del archivo.
- `dfemu_script_set --path` fallaba con `TypeError` en Python 3.11 y 3.12
  (`Path.read_text(newline=...)` solo existe desde 3.13).
- Un processor sin entrada conectada generaba SQL con un `None` dentro; ahora falla con
  `Unsupported` y el motivo.
- `compare._close` y `runner._write` no contemplaban `None` en los agregados de una columna vacía.
- Nombres de variable que pisaban funciones del módulo en `runner.py` y `script.py`.

### Notas

- 782 pruebas, 92,1 % de cobertura de `emulator/` (piso de 90 % en el CI), `mypy` sin avisos con
  `warn_return_any` y todo `emulator/*` con `disallow_untyped_defs`.
- Los `.dfw` de `samples/` son ejemplos desidentificados: no se suben a un tenant.
