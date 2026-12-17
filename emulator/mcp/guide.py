"""Mapa de tareas (`GUIDE`) que entrega `dfemu_guide`."""
from __future__ import annotations

GUIDE = {
    "overview": (
        "dfemu es el banco de pruebas de los Data Flows de Qlik Cloud: emulador local (DuckDB), traductor de\n"
        "script y comparador contra el tenant. Con este servidor MCP puedes, en orden:\n"
        "Orden de trabajo: 1. `dfemu_knowledge_search` (lo ya aprendido); 2. `dfemu_inventory` (espacios, flujos,\n"
        "apps y automatizaciones); 3. la herramienta de la zona (`dfemu_flow_*`, `dfemu_app_*`, `dfemu_automation_*`,\n"
        "`dfemu_connection_*`, `dfemu_file_*`, `dfemu_batch_*`); 4. `dfemu_knowledge_add` al aprender algo nuevo.\n"
        "Escritura solo en los espacios y prefijos de dfemu.local.json (por defecto sandbox y emu_). Las conexiones\n"
        "no se crean desde aqui. La interfaz web es opcional (DFEMU_MCP_ALLOW_UI=1). Modos: dataflow, script,\n"
        "automate, conexiones, impala, archivos, lotes, conocimiento, interfaz, usuario, docs, battery.\n"
        "Si una herramienta no aparece (DFEMU_MCP_FILTER=agent), usa `dfemu_search`, `dfemu_describe` y "
        "`dfemu_execute`."
    ),
    "dataflow": (
        "Ciclo de un Data Flow:\n"
        "- `dfemu_flow_build` construye un flujo entero desde una spec (fuentes, pasos y destino) y sube el grafo\n"
        "  con un solo PUT; `dfemu_flow_create` es la version de una fuente. Ambos validan la politica antes.\n"
        "- Sin navegador: busca una plantilla con `dfemu_flow_list` (processor, space). `dfemu_flow_clone`\n"
        "  con configs={etiqueta: configuracion} adapta la copia. Exige VALID o UNCHANGED sobre VALID. No recarga.\n"
        "- `dfemu_flow_get` / `dfemu_flow_list` leen el grafo y los flujos visibles; `dfemu_flow_add_node`,\n"
        "  `dfemu_flow_set_node`, `dfemu_flow_add_source` y `dfemu_flow_remove_node` editan el grafo de un flujo escribible.\n"
        "- `dfemu_app_reload` recarga un flujo o app escribible (exige confirm=true) y devuelve el resumen.\n"
        "- nodo `script` dentro del flujo: `dfemu_flow_script_get` lee el script; `dfemu_flow_script_set` lo valida\n"
        "  con el servidor antes de subirlo. El nodo no se crea desde cero (su schemaEntityId solo lo crea la\n"
        "  interfaz): `dfemu_flow_from_script_template` clona una plantilla con nodo script y cambia su script.\n"
        "- `subflow` queda VALID; `map-fields` exige la entrada LOOKUP conectada; `pivot` y `script` piden el\n"
        "  schemaEntityId de la interfaz. Lo que no este medido en `dfemu_processors`, no lo afirmes."
    ),
    "script": (
        "Qlik script:\n"
        "- `dfemu_script_translate` traduce un script de Qlik a SQL de DuckDB y explica que no entiende.\n"
        "- `dfemu_script_pivot` genera un LOAD RESIDENT con columnas explícitas. No crea un nodo Pivot.\n"
        "- `dfemu_app_create` crea una app de script (valida el script antes; si falla, no crea nada).\n"
        "  Con base y replacements={literal: nuevo} reutiliza el script de una app sin editar el original.\n"
        "- `dfemu_script_get` / `dfemu_script_set` / `dfemu_script_validate` leen y escriben el script de una app\n"
        "  o flujo. El validador del servidor es de sintaxis, no de datos: un script que valida puede fallar al recargar.\n"
        "- `dfemu_app_data_model` (tablas) y `dfemu_app_eval` (expresion) leen una app ya cargada.\n"
        "- el inventario de constructs del corpus esta en docs/banco-de-pruebas/05-cobertura-script.md."
    ),
    "automate": (
        "Qlik Automate (ruta vigente `workflows/automations`; la CLI antepone `/api`):\n"
        "- `dfemu_automation_list` lista las automatizaciones visibles (marca las escribibles).\n"
        "- antes de crear una, lee una existente con `dfemu_automation_show` y copia su forma de `workspace`.\n"
        "- `dfemu_automation_create` / `dfemu_automation_update` aceptan `workspace` como objeto o `workspace_file`.\n"
        "  Para crear desde otra automatizacion usa `dfemu_automation_create` con base y params sin prefijo p_.\n"
        "  Para encadenar recargas usa reload_apps con nombres o ids en orden, sin base ni workspace.\n"
        "- `dfemu_automation_template` crea una automatizacion desde `script_reload`, `dataflow_reload`, `dataflow_retarget`, `impala_writer` o `dataflow_to_impala`.\n"
        "  `dataflow_to_impala` detecta los archivos del Data Flow en cada ejecucion; sus parametros son `dataflow`, `mode`, `database` y `tables`.\n"
        "- un run no recibe inputs: fija los parametros `p_<clave>` con `dfemu_automation_set_params` y luego `dfemu_automation_run`.\n"
        "- `dfemu_automation_copy` y `dfemu_automation_delete` solo sobre objetos escribibles.\n"
        "- `dfemu_task_schedule` programa una tarea; una tarea deshabilitada no se puede arrancar."
    ),
    "docs": (
        "Documentacion: `dfemu_docs_search` busca texto en el corpus descargado de help.qlik.com\n"
        "(docs/, docs/Automate/). `python scripts/docsync.py --check` comprueba que no falte ninguna pagina;\n"
        "`--pull` la vuelve a descargar y actualiza docs/manifest.json con su sha256."
    ),
    "conexiones": (
        "Conexiones: solo se usan, nunca se crean desde dfemu.\n"
        "- `dfemu_connection_list {space?, type?, query?}` lista las existentes con su `reference` (sin secretos).\n"
        "- usa esa `reference` tal cual (`lib://Espacio:DataFiles/` o `LIB CONNECT TO 'Espacio:Nombre';`).\n"
        "- si falta una, `dfemu_connection_request` guia al usuario: las credenciales las escribe el en la interfaz;\n"
        "  nunca las pidas ni las pegues en el chat. Luego verifica con `dfemu_connection_list`.\n"
        "- la forma de referencia de conexiones personales y de base de datos aun no esta medida: registrala con\n"
        "  `dfemu_knowledge_add` la primera vez que la uses."
    ),
    "impala": (
        "Impala por script (escribir y leer sin escribir Qlik a mano):\n"
        "- la conexion la crea el usuario: `dfemu_connection_list` busca su `reference` y, si no existe,\n"
        "  `dfemu_connection_request` guia al usuario. Nunca la inventes.\n"
        "- `dfemu_impala_script {kind: writer, connection, table, source, mode, batch_rows}` genera el script que\n"
        "  carga un archivo lib:// y lo escribe en una tabla `emu_*` (todas las columnas STRING, por lotes).\n"
        "  Pasalo a una app con `dfemu_app_create` o `dfemu_script_set` y recargala con `dfemu_app_reload`.\n"
        "- `kind: reader {connection, sql, store_to?}` ejecuta un SELECT o WITH; `store_to` guarda el resultado en\n"
        "  un archivo lib:// `emu_*`. `kind: drop {connection, table}` borra una tabla `emu_*`.\n"
        "- la tabla lleva un prefijo permitido (emu_ por defecto). El script se comprueba con `policy.check_sql`\n"
        "  antes de subirse; una tabla por variable (Automate) lleva guarda en tiempo de ejecucion."
    ),
    "archivos": (
        "Archivos (DataFiles del espacio):\n"
        "- `dfemu_file_list {space?, folder?, pattern?}` lista; solo la conexion DataFiles tiene listado por API.\n"
        "- `dfemu_file_download {file? | lib? | connection+sql?, format?, max_rows?, confirm=true}` exporta a\n"
        "  out/downloads/ (csv o parquet). La API no da los bytes de un DataFile: el motor recarga una app\n"
        "  auxiliar `emu_dl_export` y exporta lo que lee (formatos numéricos y fechas son los de Qlik). Límite\n"
        "  de filas: DFEMU_MAX_EXPORT_ROWS (200000).\n"
        "- `dfemu_file_upload {path, name?, space?, overwrite?}` sube un CSV, Parquet, QVD, TXT o JSON a DataFiles.\n"
        "  Sin `overwrite` no reemplaza un archivo existente.\n"
        "- `dfemu_file_preview {path, rows?, to_csv?}` muestra columnas y filas de un .qvd, .csv, .tsv o .parquet.\n"
        "  El emulador no lee QVD como fuente: solo se previsualiza."
    ),
    "lotes": (
        "Lotes en segundo plano (cientos de objetos):\n"
        "- `dfemu_batch_start {calls | calls_file, stop_on_error?, pause_ms?}` valida todo antes de arrancar\n"
        "  (1-5000 llamadas; herramientas `execute`/`destructive` exigen confirm=true en sus args).\n"
        "- `dfemu_batch_status {job}` cuenta ok/fallos; `dfemu_batch_retry {job}` relanza solo lo fallido;\n"
        "  `dfemu_batch_cancel {job}` para entre llamadas; `dfemu_batch_list` muestra los ultimos.\n"
        "- no lances mas de 500 sin avisar al usuario; deja `pause_ms` para no saturar el tenant.\n"
        "- los lotes no pueden usar la interfaz ni lanzar otros lotes."
    ),
    "conocimiento": (
        "Conocimiento propio: se guarda local (.dfemu-mcp/knowledge/, ignorado por git).\n"
        "- `dfemu_knowledge_search {query?, kind?, topic?}` antes de empezar; sin query, las ultimas entradas.\n"
        "- `dfemu_knowledge_add {kind, topic, title, body, fixes?}` al aprender algo; `fixes=<firma>` cuando un\n"
        "  error recurrente ya tiene solucion (la firma sale en el texto del error).\n"
        "- `dfemu_knowledge_promote {ids}` pasa a la skill qlik-aprendido, redactado. Revisa el diff; no commitees\n"
        "  ni hagas push sin que el usuario lo pida."
    ),
    "interfaz": (
        "Interfaz web (opcional, apagada por defecto: DFEMU_MCP_ALLOW_UI=1 y Chrome atado con playwright-cli).\n"
        "- `dfemu_ui_status` dice si esta activa, si hay sesion y que flujo esta abierto (sin host).\n"
        "- `dfemu_ui {command}` ejecuta una accion de uictl; las que cambian el flujo se niegan si la app no es escribible.\n"
        "- `dfemu_ui_open {flow}` navega al flujo; si no se puede, pide al usuario que lo abra.\n"
        "- la API va siempre primero: usa la interfaz solo si la herramienta lo pide."
    ),
    "usuario": (
        "Cuando parar y preguntar (la respuesta `ACCION DEL USUARIO NECESARIA` se transmite tal cual):\n"
        "- crear una conexion, cambiar credenciales o escribir fuera de write_spaces/write_prefixes;\n"
        "- activar borrado o la interfaz; una accion de un clic en la interfaz;\n"
        "- una decision de diseño: usa `dfemu_ask_user {question, options?}`.\n"
        "Nunca se piden credenciales ni se pegan en el chat."
    ),
    "battery": (
        "Bateria de processors: cada caso es fuente -> processor(es) -> destino, se ejecuta en el emulador y en\n"
        "el tenant, y se comparan contenido y las primeras filas. `dfemu_battery_cases` lista los casos;\n"
        "`dfemu_battery_run` mide uno contra el tenant (exige `confirm=true` y escribe objetos emu_ temporales)."
    ),
}
