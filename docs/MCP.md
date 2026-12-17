# Servidor MCP de dfemu

`dfemu mcp` expone el banco de pruebas a un asistente (Claude Code, Copilot, Cursor…) por
[stdio](https://modelcontextprotocol.io/): un mensaje JSON-RPC por línea, sin dependencias nuevas.
El asistente deja de adivinar rutas y comandos, y el servidor decide qué se puede hacer.

```
dfemu mcp --list     # herramientas, riesgo y para qué sirven
dfemu mcp            # servidor en stdio (lo arranca el cliente MCP)
```

## Registrarlo

```bash
dfemu mcp setup                      # configura los clientes detectados (ver INSTALACION-CLIENTES.md)
dfemu mcp setup --client cursor      # o solo los que indiques
dfemu mcp remove                     # quita la entrada dfemu de los clientes
```

La configuración manual de cada cliente está en [INSTALACION-CLIENTES.md](INSTALACION-CLIENTES.md). En Claude Code:

```bash
claude mcp add dfemu --scope user -e DFEMU_MCP_FILTER=agent -- <python> -m emulator mcp
```

El servidor guarda su estado en `DFEMU_HOME` (la copia de trabajo si lo ejecutas desde el repositorio; si no,
`~/.dfemu`), así que no hace falta fijar un directorio de trabajo.

El servidor hereda el entorno: usa el contexto de la CLI de Qlik y `dfemu.local.json`, igual que el
resto de comandos. Sin esos datos responde a las herramientas locales (guía, catálogo, traducción,
búsqueda en la documentación) y falla con un mensaje claro en las que hablan con el tenant.

## Reutilizar plantillas solo por API

No hace falta una sesión de navegador. Mantén `DFEMU_MCP_ALLOW_UI=0`. Estas operaciones no recargan
apps ni arrancan automatizaciones. Revisa los destinos heredados antes de ejecutar una copia.

- **Data Flow:** `dfemu_flow_list` con `{"processor":"pivot"}` consulta los grafos del espacio y señala
  si alguno no se pudo leer. Busca la etiqueta exacta con `dfemu_flow_get`. Usa `dfemu_flow_clone` con
  `{"base":"emu_base","name":"emu_copia","configs":{"Pivotar":{"aggregation":"SUM"}}}`.
  `configs` mezcla los ajustes de cada processor en el grafo del clon; conserva fuentes y referencias
  propias de la copia, hace backup y solo conserva la copia si devuelve `VALID` o si devuelve
  `UNCHANGED` y ya era `VALID` antes de aplicar los cambios. No crea esquemas.
  El ejemplo necesita una plantilla Pivot existente; no se ha verificado con un Pivot real.
  Para modificar el código de un nodo Script usa `dfemu_flow_from_script_template`.
- **Automate:** en `dfemu_automation_create`, usa `base` con el id de una automatización permitida por
  la política de escritura (por defecto `emu_*` en el espacio de pruebas) en lugar
  de `workspace` o `workspace_file`. Con `params: {"tipo":"ventas"}` ajustas `p_tipo` si existe.
  El workspace conserva las referencias de la plantilla; esto no crea conexiones ni credenciales.
- **Qlik Script:** `dfemu_app_create` con `{"base":"emu_base","name":"emu_copia",
  "replacements":{"emu_enero.qvd":"emu_febrero.qvd"}}` crea otra app a partir del script.
  Cada literal debe aparecer una sola vez y no solaparse con otro. La validación de sintaxis no
  comprueba que los archivos existan.

### Pivot sin un nodo visual

Llama a `dfemu_script_pivot` con estos argumentos:

```json
{
  "source": "Ventas",
  "dimensions": ["Ciudad"],
  "field": "Mes",
  "value": "Importe",
  "columns": ["Enero", "Febrero"],
  "aggregation": "Sum"
}
```

Devuelve un fragmento `LOAD ... RESIDENT ... GROUP BY` para colocar **después** de cargar `Ventas`.
Cada valor de `columns` da nombre a una columna. No descubre valores dinámicamente. Admite `Sum`,
`Count`, `Min`, `Max` y `Avg`. El generador no modifica el tenant. Valida el script completo con
`dfemu_script_validate` y comprueba los resultados después de recargar.

### Secuencia de recargas

En `dfemu_automation_create` usa `{"name":"emu_diaria","reload_apps":["emu_ventas","emu_resumen"]}`.
Es una alternativa a `base`, `params`, `workspace` y `workspace_file`. Antes de crear la cadena se
comprueban los permisos, SQL y `STORE` de cada app. Los ids quedan fijos: no se redirigen con `set_params`.
La comprobación corresponde al script de ese momento; si lo cambias, revisa los destinos antes de ejecutar.
Los bloques esperan la recarga anterior;
la creación no ejecuta la cadena. Revisa los destinos y lanza `dfemu_automation_run` con `confirm: true`.
El seguimiento usa el id de esa ejecución, no el último resultado de otra. Si vence el plazo, consulta
`dfemu_automation_runs` antes de reintentar: dejar de esperar no cancela la ejecución.

## Presets y descubrimiento

Un asistente con ~80 herramientas gasta contexto y, en Copilot, choca con el tope de herramientas.
`DFEMU_MCP_FILTER` acorta lo que anuncia `tools/list`:

| Valor | Anuncia |
| --- | --- |
| vacío | todas (por omisión) |
| `agent` | el conjunto de trabajo diario (lectura, flujos, apps, scripts, Automate y lotes); es lo que escribe `dfemu mcp setup` |
| `all` | todas |
| un prefijo con `*` | las que empiezan por él (por ejemplo `dfemu_task_*`) |
| nombres exactos | solo esas, separadas por comas |

Se pueden combinar (`agent,dfemu_task_*`). Siempre salen `dfemu_guide`, `dfemu_search`, `dfemu_describe` y
`dfemu_execute`: con ellas el asistente busca lo que el filtro oculta (`dfemu_search`), lee su esquema
(`dfemu_describe`) y lo llama por nombre (`dfemu_execute`). El filtro solo acorta la lista: una llamada directa
a una herramienta oculta se acepta igual.

`dfemu_execute` aplica los permisos de la herramienta interna, sin atajos: el mismo `confirm: true`, el mismo
`DFEMU_MCP_ALLOW_*`, la misma auditoría (con el nombre de la herramienta interna) y la misma firma de error.
No se anida ni se puede meter en un lote.

Cada herramienta lleva `title` y las anotaciones MCP de su riesgo:

| Riesgo | `readOnlyHint` | `destructiveHint` | `idempotentHint` | `openWorldHint` |
| --- | --- | --- | --- | --- |
| `read` | sí | no | sí | no |
| `local` | no | no | no | no |
| `write`, `execute`, `ui` | no | no | no | sí |
| `destructive` | no | sí | no | sí |

En `read`, `openWorldHint` va a propósito en `false`: con `true`, Copilot y Claude Desktop piden confirmación
en cada lectura. Instalado fuera del repositorio, `dfemu_docs_search`, `dfemu_battery_cases`,
`dfemu_battery_run`, `dfemu_coverage` y `dfemu_docs_check` no se anuncian y devuelven un error claro.

## Herramientas

La tabla se genera con `dfemu mcp --markdown` desde el registro. `dfemu mcp --list` muestra el catálogo local.
La primera llamada debería ser `dfemu_knowledge_search`, seguida de `dfemu_guide` y `dfemu_inventory`.

<!-- herramientas:inicio -->
| Herramienta | Riesgo | Para qué |
| --- | --- | --- |
| `dfemu_app_create` | write | Crea una app de Qlik script. Valida el script antes y no deja nada creado si falla. Usa script, path o base con replacements opcionales. |
| `dfemu_app_data_model` | read | Tablas y campos del modelo de una app (vía CLI). |
| `dfemu_app_eval` | read | Evalúa una expresión de Qlik en una app (vía CLI). |
| `dfemu_app_list` | read | Apps de script y dataflows visibles, con marca de escribible. |
| `dfemu_app_reload` | execute | Recarga una app (flujo o script) y sigue el estado hasta el final (exige confirm). |
| `dfemu_ask_user` | local | Pregunta al usuario en el chat (elicitación si el cliente la soporta). |
| `dfemu_automation_copy` | write | Duplica una automatizacion emu_ con otro nombre emu_. |
| `dfemu_automation_create` | write | Crea una automatizacion emu_. |
| `dfemu_automation_delete` | destructive | Borra una automatizacion emu_ (exige confirm y permiso). |
| `dfemu_automation_list` | read | Automatizaciones visibles, filtrables por nombre, con marca de escribible. |
| `dfemu_automation_run` | execute | Ejecuta una automatizacion emu_ (exige confirm). Con wait=false devuelve el id al instante; con wait=true sigue el estado hasta el final o hasta `timeout`. |
| `dfemu_automation_runs` | read | Ejecuciones de una automatizacion. |
| `dfemu_automation_set_enabled` | write | Habilita o deshabilita una automatizacion emu_. |
| `dfemu_automation_set_params` | write | Fija los parametros p_<clave> de una automatizacion emu_ creada desde plantilla. |
| `dfemu_automation_show` | read | Definicion completa de una automatizacion. |
| `dfemu_automation_stop` | execute | Para una ejecucion en curso (exige confirm). |
| `dfemu_automation_template` | write | Crea una automatizacion emu_ desde una plantilla (script_reload, dataflow_reload, dataflow_retarget, impala_writer, dataflow_to_impala). |
| `dfemu_automation_update` | write | Cambia nombre, descripcion o workspace de una automatizacion emu_. |
| `dfemu_batch_cancel` | local | Cancela un lote entre llamadas. |
| `dfemu_batch_list` | local | Ultimos lotes con su estado. |
| `dfemu_batch_retry` | write | Lanza un lote nuevo con lo fallido o no ejecutado de otro. |
| `dfemu_batch_start` | write | Lanza un lote de llamadas en segundo plano (1-5000) y devuelve su id. Pasa `calls` o `calls_file` (JSONL de {tool, args}). |
| `dfemu_batch_status` | local | Estado de un lote: recuentos y ultimas lineas fallidas. |
| `dfemu_battery_cases` | read | Casos de la bateria de processors. |
| `dfemu_battery_run` | execute | Mide un caso de la bateria contra el tenant (exige confirm). |
| `dfemu_compare` | execute | Compara el emulador con el tenant para un .dfw (exige confirm). |
| `dfemu_connection_list` | read | Conexiones existentes (sin secretos) y la referencia para usarlas. |
| `dfemu_connection_request` | local | Busca una conexión y, si no existe, guía al usuario para crearla. Nunca crea conexiones ni pide credenciales. |
| `dfemu_coverage` | read | Corre el emulador sobre los samples y resume qué ejecuta y qué no. |
| `dfemu_describe` | read | Riesgo, esquema de entrada y forma de llamar a una herramienta. |
| `dfemu_diagnose` | local | Diagnostica un error de Qlik o de dfemu: causa, arreglo, si hace falta preguntar al usuario y lo ya guardado que se parece. No registra nada. |
| `dfemu_docs_check` | read | Comprueba que la documentación de help.qlik.com esté completa (docsync --check). |
| `dfemu_docs_search` | read | Busca texto en la documentacion descargada de help.qlik.com. |
| `dfemu_doctor` | read | Diagnóstico de campo; `online=true` añade una lectura del tenant. |
| `dfemu_emulate` | read | Ejecuta un .dfw en el emulador local y resume lo escrito. |
| `dfemu_execute` | proxy | Llama a una herramienta por nombre con sus argumentos; aplica los mismos permisos y confirmaciones que la llamada directa. |
| `dfemu_file_download` | execute | Exporta un DataFile o una consulta a out/downloads por el motor (exige confirm). |
| `dfemu_file_list` | read | Archivos de DataFiles del espacio (filtro por carpeta o patrón). |
| `dfemu_file_preview` | local | Primeras filas de un QVD, CSV, TSV o Parquet; `to_csv` escribe el completo. |
| `dfemu_file_upload` | write | Sube un archivo local a DataFiles (solo objetos emu_). |
| `dfemu_flow_add_node` | write | Inserta un processor tras un nodo y sube el grafo (acepta el tipo o el nombre de la paleta). `feed` conecta entradas extra: {LOOKUP: 'filtro:REJECT'} (obligatoria en map-fields). |
| `dfemu_flow_add_source` | write | Registra un dataset del catalogo como fuente del flujo y añade su nodo (el datasetId y el qri salen de v1/items; el conector se copia de una fuente existente). |
| `dfemu_flow_backup` | read | Guarda el .dfw actual en out/backups y devuelve la ruta. |
| `dfemu_flow_build` | write | Construye un flujo declarativo (fuentes, pasos y destino) y sube el grafo una sola vez. Valida nombre, tipos y prefijos antes de tocar el tenant. |
| `dfemu_flow_clone` | write | Clona un flujo base en un flujo nuevo (escribible por la política). |
| `dfemu_flow_create` | write | Crea un flujo desde cero (app nueva, no copia): una fuente por dataset y un destino; la plantilla del destino se copia de `base` (shortcut). |
| `dfemu_flow_delete` | destructive | Borra un flujo emu_ (exige confirm y permiso). |
| `dfemu_flow_from_script_template` | write | Crea un flujo nuevo con nodo script: copia `base` con el script de `node` cambiado (vía de plantilla; el schemaEntityId no se crea por API). |
| `dfemu_flow_get` | read | Grafo de un flujo: resumen de nodos o el .dfw completo. |
| `dfemu_flow_list` | read | Flujos visibles (opcional un espacio) y cuales son escribibles por la política. |
| `dfemu_flow_push` | write | Sube un grafo a un clon emu_ del flujo base. |
| `dfemu_flow_remove_node` | write | Quita un nodo y reconecta sus aristas. |
| `dfemu_flow_restore` | write | Sube un grafo guardado (backup) a un flujo emu_. |
| `dfemu_flow_script_get` | read | Script de Qlik de los nodos script de un flujo (todos o `node`). |
| `dfemu_flow_script_set` | write | Cambia el script de un nodo script de un flujo. Valida antes de subir; `force=true` sube aunque el servidor dé errores. |
| `dfemu_flow_set_node` | write | Mezcla configuracion en un nodo existente. |
| `dfemu_guide` | read | Mapa de tareas: por donde empezar y en que orden usar el resto. |
| `dfemu_impala_script` | local | Genera el script Qlik para escribir (writer), leer (reader) o borrar (drop) una tabla de Impala. No lo ejecuta: pásalo a una app con dfemu_script_set. |
| `dfemu_inventory` | read | Inventario del espacio (o de todos): conexiones, flujos, apps y automatizaciones. |
| `dfemu_knowledge_add` | local | Guarda un error, receta, hallazgo o preferencia propios (local, sin tenant). |
| `dfemu_knowledge_promote` | local | Pasa entradas útiles a la skill qlik-aprendido, redactadas (revisar el diff antes de commitear). |
| `dfemu_knowledge_search` | local | Busca en el conocimiento propio y en la skill promovida. |
| `dfemu_pipeline_create` | write | Data Flow -> Impala sin esquema: la automatizacion lee en cada ejecucion los archivos que escribe el flujo (CSV, Parquet, QVD), crea una tabla por archivo con los tipos medidos y deja un resumen con tiempos. Modo por defecto replace. dry_run muestra el plan. |
| `dfemu_processor_definition` | read | Definición del servidor para un processor: configuración inicial y puertos. |
| `dfemu_processors` | read | Catalogo de processors y que casos tienen medidos. |
| `dfemu_script_get` | read | Script de Qlik actual de una app emu_. |
| `dfemu_script_pivot` | local | Genera un LOAD RESIDENT para pivotar columnas explícitas sin crear un nodo Pivot. |
| `dfemu_script_set` | write | Sube un script de Qlik a una app emu_. Valida antes de escribir: si el servidor da errores no sube nada, salvo `force=true`. |
| `dfemu_script_translate` | read | Traduce un script de Qlik a SQL de DuckDB. |
| `dfemu_script_validate` | read | Pide al servidor que valide un script (no escribe). |
| `dfemu_search` | read | Busca herramientas por palabras, también las que oculta DFEMU_MCP_FILTER. |
| `dfemu_status` | read | Que objetos emu_ hay ahora en el espacio de pruebas. |
| `dfemu_task_delete` | destructive | Borra una tarea de recarga (exige confirm y permiso). |
| `dfemu_task_list` | read | Tareas de recarga programadas de una app emu_. |
| `dfemu_task_schedule` | write | Programa una recarga con una regla RRULE. |
| `dfemu_task_set_enabled` | write | Habilita o deshabilita una tarea. |
| `dfemu_task_start` | execute | Arranca una tarea habilitada (exige confirm). |
| `dfemu_ui` | ui | Acción del editor de Data Flows, las mismas que `dfemu ui` (exige DFEMU_MCP_ALLOW_UI=1). |
| `dfemu_ui_capture` | ui | Captura de red del navegador: start, dump, cdp o adopt (exige DFEMU_MCP_ALLOW_UI=1). |
| `dfemu_ui_open` | ui | Abre un flujo en el editor de Qlik Cloud (exige DFEMU_MCP_ALLOW_UI=1). |
| `dfemu_ui_status` | read | Estado de la interfaz: flag, playwright-cli, sesión y app abierta. |
<!-- herramientas:fin -->



## Recursos y prompts

Además de herramientas, el servidor publica las dos capacidades que un cliente sabe usar:

- **Recursos** (`resources/list` y `resources/read`): los documentos que hacen falta para trabajar aquí —
  catálogo del MCP, hallazgos medidos de la API, cobertura de script, las skills y el README — como
  `dfemu://docs/mcp`, `dfemu://docs/hallazgos`, `dfemu://docs/cobertura-script`, `dfemu://skill/dfemu`,
  `dfemu://skill/qlik-cloud-mcp`, `dfemu://skill/qlik-aprendido`, `dfemu://knowledge/local`, `dfemu://readme`.
  Se truncan a 400 000 caracteres para no inflar el mensaje.
- **Prompts** (`prompts/list` y `prompts/get`): recetas listas para lanzar — `crear-dataflow`, `medir-processor`,
  `capturar-interfaz`, `recargar-app`, `crear-en-lote`, `usar-conexion`, `descargar-archivo`,
  `script-en-dataflow` y `cerrar-sesion`. Cada una dice la secuencia de herramientas y lo que **no** se puede hacer
  por API, para que el asistente no invente cuerpos.
- **Progreso** (`notifications/progress`): si la llamada trae `_meta.progressToken`, las herramientas largas
  (`dfemu_app_reload`, `dfemu_automation_run`, `dfemu_compare`) avisan del paso en el que están.

## Permisos

El permiso lo aplica el servidor, no el asistente:

| Riesgo | Por defecto | Cómo cambiarlo |
| --- | --- | --- |
| `local` | permitido; no toca tenant | — |
| `read` | permitido | — |
| `write` | permitido | `DFEMU_MCP_ALLOW_WRITE=0` |
| `execute` | permitido, con `confirm: true` | `DFEMU_MCP_ALLOW_EXECUTE=0` |
| `destructive` | **bloqueado** | `DFEMU_MCP_ALLOW_DESTRUCTIVE=1`, y aun así exige `confirm: true` |
| `ui` | **bloqueado** | `DFEMU_MCP_ALLOW_UI=1` y Chrome atado con `playwright-cli` |

Para enseñar el flujo sin escribir nada: `DFEMU_MCP_APPLY=0` convierte toda escritura en un simulacro que
responde qué petición habría hecho (el mismo `DryRun` del CLI).

Además, toda escritura se limita a los espacios y prefijos de `dfemu.local.json` (por defecto el sandbox y
`emu_*`): el nombre se comprueba en el servidor antes de tocar el tenant, así que un `dfemu_flow_push` con nombre
`produccion` se rechaza sin llamar a la API. Las conexiones y credenciales nunca se crean desde el MCP.
Es la misma regla de `CLAUDE.md`, aplicada aquí en código y con prueba propia.

## Qué garantiza, por área

| Área | Garantías del servidor |
|---|---|
| **Dataflow** (`dfemu_flow_*`) | Solo flujos `emu_*`; **copia en `out/backups/` antes de cada `PUT`** (la ruta vuelve en la respuesta); un processor que no está en el catálogo se rechaza sin llamar a la API; `flow_create` borra la app si falla a mitad, para no dejar un `emu_` a medias; `flow_push` valida en un clon y lo descarta. |
| **Qlik script** (`dfemu_script_*`) | `script_set` **valida antes de escribir**: si el servidor da errores no sube nada (con `force: true` sí, y lo dice). Ojo: `validatescript` comprueba sintaxis, no que los archivos existan — medido: `LOAD ;` da 0 errores y `( esto no es qlik` da 1; `script_get` corta a 40 000 caracteres para no inundar el contexto; la escritura exige el prefijo `emu_`. |
| **Automate** (`dfemu_automation_*`, `dfemu_task_*`) | Crear, habilitar y copiar exigen nombre `emu_*`; ejecutar, parar y arrancar exigen `confirm: true`; borrar exige además `DFEMU_MCP_ALLOW_DESTRUCTIVE=1`. `automation_run` acepta `wait: false` (devuelve el id al instante) y `timeout`; el `workspace` se puede pasar como objeto o archivo JSON. |
| **Conexiones y archivos** | Lista conexiones sin secretos y archivos de DataFiles; si la descarga requiere navegador devuelve `ACCION DEL USUARIO NECESARIA`. El MCP no crea conexiones ni credenciales. |
| **Conocimiento y lotes** | El conocimiento queda local y redactado al promoverse; los lotes validan todo antes de arrancar, auditan cada llamada, permiten pausa, cancelación y reintento, y nunca contienen herramientas UI anidadas. |
| **Interfaz** | Desactivada por defecto. Requiere `DFEMU_MCP_ALLOW_UI=1`, sesión `playwright-cli` y una app abierta escribible para acciones mutantes. |

En las tres áreas **los errores vuelven redactados** (`emulator/redact.py`): sin el host del tenant,
sin URL y sin nada con pinta de clave, aunque el `stderr` de la CLI de Qlik los traiga.

## Auditoría

Cada llamada deja una línea en `<DFEMU_HOME>/.dfemu-mcp/audit.jsonl` (ignorado por git) con fecha, herramienta,
riesgo, resultado y duración. **Nunca** los argumentos: un script o una ruta pueden llevar datos del
tenant. `DFEMU_MCP_STATE_DIR` cambia la carpeta.

## Skill del proyecto

El repo trae skills en `.agents/skills/dfemu/SKILL.md`, `.agents/skills/qlik-cloud-mcp/SKILL.md` y
`.agents/skills/qlik-aprendido/SKILL.md`. El mapa de tareas, la política MCP y el conocimiento medido están
separados para que el agente lea solo lo necesario: qué comando sirve para cada tarea, la regla de escribir solo en
los espacios/prefijos permitidos con `--apply`, el orden de intentos cuando la API no deja crear un nodo y cómo
comprobar que un cambio está medido.
`tests/test_skill.py` comprueba que su frontmatter es válido, que los comandos que documenta existen y que los
documentos que enlaza están en el repo, así que no se puede quedar desfasada en silencio.

Claude Code lee `.claude/skills/`: para usarla ahí, copia o enlaza la carpeta.

```bash
cp -r .agents/skills/dfemu .claude/skills/dfemu          # Linux/macOS
mklink /D .claude\skills\dfemu .agents\skills\dfemu     # Windows (cmd)
```

## Capturar lo que manda la interfaz

Hay cuerpos que la API no explica (`pivot`, `map-fields`, `subflow`, nodo `script`, `datasources`, import/export
de `.dfw`: responden `ADF-500` o un 500 sin detalle). Cuando haga falta uno, se graba de la pestaña abierta:

```bash
playwright-cli attach --cdp=chrome     # sesión `chrome` (o DFEMU_BROWSER_SESSION)
dfemu flow capture start               # instala el grabador en la pestaña de Qlik Cloud
# ... la acción en la interfaz ...
dfemu flow capture dump --only dataflows --save out/captures/pivot.json
```
Si `attach --cdp=chrome` no encuentra el Chrome del usuario, no se inventa una ruta de descarga: devuelve
`ACCION DEL USUARIO NECESARIA` para que el usuario deje la pestaña abierta o descargue el archivo desde el catálogo.

`dump` imprime método, ruta sin host, estado y tamaños; con `--save` guarda los cuerpos completos. Es la única
vía que queda para esos nodos, y por eso está a un comando en vez de en un script suelto.

## Límites conocidos

- `pivot` y el nodo `script` necesitan un esquema ya registrado. `map-fields` requiere conectar `LOOKUP`;
  para conservar un subflow clona su flujo base. Consulta los [límites medidos](banco-de-pruebas/07-limitaciones-ui.md).
- Las herramientas que hablan con el tenant dependen de la configuración de `dfemu setup`: sin
  contexto de la CLI de Qlik devuelven el error del Bridge tal cual, sin reintentos.
- `dfemu_battery_run` escribe objetos `emu_` temporales y los borra al terminar; cuesta una ejecución
  en Qlik Cloud por caso.

## Qué está probado

`tests/test_mcp.py` y las pruebas específicas de flow, conexiones, QVD, conocimiento, lotes y skills (sin tenant
ni red, con dobles donde hace falta): handshake `initialize`,
`tools/list` con esquemas válidos, notificaciones sin respuesta, JSON roto, errores de método
desconocido y herramienta desconocida, límite `emu_`, cada permiso por separado, que el clon se borra
siempre (`DELETE` presente), y que la auditoría no guarda argumentos. Además se arranca el servidor por
stdio (`python -m emulator.cli mcp`) con `initialize` y `dfemu_guide` reales.
