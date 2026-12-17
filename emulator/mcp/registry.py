"""Registro de herramientas del MCP: riesgo, resumen, esquema y metodo."""
from __future__ import annotations

from .guide import GUIDE


def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}

_S = {"type": "string"}

_B = {"type": "boolean"}

_I = {"type": "integer"}

REGISTRY: dict[str, tuple[str, str, dict, str]] = {
    "dfemu_guide": ("read", "Mapa de tareas: por donde empezar y en que orden usar el resto.", _schema(
        {"mode": {"type": "string", "enum": list(GUIDE), "default": "overview"}}), "guide"),
    "dfemu_search": ("read", "Busca herramientas por palabras, también las que oculta DFEMU_MCP_FILTER.",
                     _schema({"query": _S, "limit": _I}, ["query"]), "tool_search"),
    "dfemu_describe": ("read", "Riesgo, esquema de entrada y forma de llamar a una herramienta.",
                       _schema({"name": _S}, ["name"]), "tool_describe"),
    "dfemu_execute": ("proxy", ("Llama a una herramienta por nombre con sus argumentos; aplica los mismos permisos "
                                "y confirmaciones que la llamada directa."),
                      _schema({"name": _S, "arguments": {"type": "object"}, "confirm": _B}, ["name"]), ""),
    "dfemu_status": ("read", "Que objetos emu_ hay ahora en el espacio de pruebas.", _schema({}), "status"),
    "dfemu_flow_list": ("read", "Flujos visibles (opcional un espacio) y cuales son escribibles por la política.",
                        _schema({"space": _S, "processor": {"type": "string", "description":
                            "Busca plantillas con este tipo de processor; lee cada grafo del espacio."}}), "flow_list"),
    "dfemu_flow_build": ("write", ("Construye un flujo declarativo (fuentes, pasos y destino) y sube el grafo una sola "
                                   "vez. Valida nombre, tipos y prefijos antes de tocar el tenant."), _schema(
        {"spec": {"type": "object"}, "spec_file": _S}), "flow_build"),
    "dfemu_flow_get": ("read", "Grafo de un flujo: resumen de nodos o el .dfw completo.", _schema(
        {"flow": _S, "format": {"type": "string", "enum": ["summary", "graph"], "default": "summary"}},
        ["flow"]), "flow_get"),
    "dfemu_processors": ("read", "Catalogo de processors y que casos tienen medidos.", _schema({}), "processors"),
    "dfemu_script_pivot": ("local", "Genera un LOAD RESIDENT para pivotar columnas explícitas sin crear un nodo Pivot.",
                           _schema({"source": _S, "dimensions": {"type": "array", "items": _S, "minItems": 1},
                                    "field": _S, "value": _S, "columns": {"type": "array", "items": _S, "minItems": 1},
                                    "aggregation": {"type": "string", "default": "Sum",
                                                    "description": "Sum, Count, Min, Max o Avg."}},
                                   ["source", "dimensions", "field", "value", "columns"]), "script_pivot"),
    "dfemu_script_translate": ("read", "Traduce un script de Qlik a SQL de DuckDB.", _schema(
        {"qvs": _S, "path": _S}), "script_translate"),
    "dfemu_docs_search": ("read", "Busca texto en la documentacion descargada de help.qlik.com.", _schema(
        {"query": _S, "limit": _I}, ["query"]), "docs_search"),
    "dfemu_battery_cases": ("read", "Casos de la bateria de processors.", _schema({}), "battery_cases"),
    "dfemu_flow_push": ("write", "Sube un grafo a un clon emu_ del flujo base.", _schema(
        {"base": _S, "name": _S, "graph": {"type": "object"}, "graph_file": _S}, ["base", "name"]), "flow_push"),
    "dfemu_automation_create": ("write", "Crea una automatizacion emu_.", _schema(
        {"name": _S, "description": _S, "space": _S, "workspace": {"type": "object"}, "workspace_file": _S,
         "base": {"type": "string", "description": "Automatización plantilla en lugar de workspace."},
         "reload_apps": {"type": "array", "items": _S, "minItems": 1, "uniqueItems": True,
                         "description": "Secuencia de apps o flujos permitidos, por nombre o id. No inicia la ejecución."},
         "params": {"type": "object", "additionalProperties": _S,
                    "description": "Parámetros de texto de la plantilla, sin el prefijo p_."}},
        ["name"]), "automation_create"),
    "dfemu_automation_set_enabled": ("write", "Habilita o deshabilita una automatizacion emu_.", _schema(
        {"automation": _S, "enabled": _B}, ["automation"]), "automation_set_enabled"),
    "dfemu_automation_template": ("write",
                                  "Crea una automatizacion emu_ desde una plantilla (script_reload, dataflow_reload, dataflow_retarget, impala_writer, dataflow_to_impala).",
                                  _schema({"template": {"type": "string",
                                                        "enum": ["script_reload", "dataflow_reload", "dataflow_retarget", "impala_writer", "dataflow_to_impala"]},
                                           "name": _S, "space": _S, "params": {"type": "object"},
                                           "script_template": _S}, ["template", "name", "params"]),
                                  "automation_template"),
    "dfemu_pipeline_create": ("write",
                              ("Data Flow -> Impala sin esquema: la automatizacion lee en cada ejecucion los archivos que "
                               "escribe el flujo (CSV, Parquet, QVD), crea una tabla por archivo con los tipos medidos y deja "
                               "un resumen con tiempos. Modo por defecto replace. dry_run muestra el plan."),
                              _schema({"flow": _S, "tables": {"type": ["string", "object"]},
                                       "mode": {"type": "string", "enum": ["replace", "create", "append", "truncate"]},
                                       "database": _S, "connection": _S, "name": _S, "run": _B, "dry_run": _B},
                                      ["flow"]), "pipeline_create"),
    "dfemu_automation_set_params": ("write",
                                    "Fija los parametros p_<clave> de una automatizacion emu_ creada desde plantilla.",
                                    _schema({"automation": _S, "params": {"type": "object"}},
                                            ["automation", "params"]), "automation_set_params"),
    "dfemu_automation_runs": ("read", "Ejecuciones de una automatizacion.", _schema(
        {"automation": _S}, ["automation"]), "automation_runs"),
    "dfemu_automation_run": ("execute",
                             ("Ejecuta una automatizacion emu_ (exige confirm). Con wait=false devuelve el id al "
                              "instante; con wait=true sigue el estado hasta el final o hasta `timeout`."),
                             _schema({"automation": _S, "context": _S, "wait": _B,
                                      "timeout": {"type": "number", "default": 300}, "confirm": _B},
                                     ["automation"]), "automation_run"),
    "dfemu_battery_run": ("execute", "Mide un caso de la bateria contra el tenant (exige confirm).", _schema(
        {"case": _S, "confirm": _B}, ["case"]), "battery_run"),
    # ----- edicion de grafos (API) -----
    "dfemu_flow_clone": ("write", "Clona un flujo base en un flujo nuevo (escribible por la política).", _schema(
        {"base": _S, "name": _S, "space": _S, "configs": {"type": "object", "minProperties": 1,
         "additionalProperties": {"type": "object", "minProperties": 1},
         "description": "Configuración parcial por etiqueta o id de processor del clon. Exige VALID o UNCHANGED sobre VALID."}},
        ["base", "name"]), "flow_clone"),
    "dfemu_flow_add_node": ("write",
                            ("Inserta un processor tras un nodo y sube el grafo (acepta el tipo o el nombre de la paleta). "
                             "`feed` conecta entradas extra: {LOOKUP: 'filtro:REJECT'} (obligatoria en map-fields)."),
                            _schema({"flow": _S, "type": _S, "after": _S, "config": {"type": "object"}, "label": _S,
                                     "feed": {"type": "object"}},
                                    ["flow", "type", "after"]), "flow_add_node"),
    "dfemu_flow_create": ("write",
                          ("Crea un flujo desde cero (app nueva, no copia): una fuente por dataset y un "
                           "destino; la plantilla del destino se copia de `base` (shortcut)."),
                           _schema({"name": _S, "datasets": _S, "base": _S, "label": _S, "space": _S},
                                   ["name", "datasets"]), "flow_create"),
    "dfemu_flow_add_source": ("write",
                              ("Registra un dataset del catalogo como fuente del flujo y añade su nodo "
                               "(el datasetId y el qri salen de v1/items; el conector se copia de una fuente existente)."),
                              _schema({"flow": _S, "dataset": _S, "label": _S, "to": _S, "fields": _S},
                                      ["flow", "dataset"]), "flow_add_source"),
    "dfemu_flow_set_node": ("write", "Mezcla configuracion en un nodo existente.", _schema(
        {"flow": _S, "node": _S, "config": {"type": "object"}, "label": _S}, ["flow", "node"]), "flow_set_node"),
    "dfemu_flow_remove_node": ("write", "Quita un nodo y reconecta sus aristas.", _schema(
        {"flow": _S, "node": _S}, ["flow", "node"]), "flow_remove_node"),
    "dfemu_flow_backup": ("read", "Guarda el .dfw actual en out/backups y devuelve la ruta.", _schema(
        {"flow": _S}, ["flow"]), "flow_backup"),
    "dfemu_flow_restore": ("write", "Sube un grafo guardado (backup) a un flujo emu_.", _schema(
        {"flow": _S, "file": _S}, ["flow", "file"]), "flow_restore"),
    "dfemu_processor_definition": ("read", "Definición del servidor para un processor: configuración inicial y puertos.",
                                   _schema({"component": _S}, ["component"]), "processor_definition"),
    # ----- Qlik script -----
    "dfemu_script_get": ("read", "Script de Qlik actual de una app emu_.", _schema({"app": _S}, ["app"]), "script_get"),
    "dfemu_script_set": ("write",
                         ("Sube un script de Qlik a una app emu_. Valida antes de escribir: si el servidor da errores "
                          "no sube nada, salvo `force=true`."),
                         _schema({"app": _S, "script": _S, "path": _S, "force": _B}, ["app"]), "script_set"),
    "dfemu_script_validate": ("read", "Pide al servidor que valide un script (no escribe).", _schema(
        {"script": _S, "path": _S}), "script_validate"),
    # ----- automatizaciones -----
    "dfemu_automation_show": ("read", "Definicion completa de una automatizacion.", _schema(
        {"automation": _S}, ["automation"]), "automation_show"),
    "dfemu_automation_update": ("write", "Cambia nombre, descripcion o workspace de una automatizacion emu_.", _schema(
        {"automation": _S, "name": _S, "description": _S, "workspace": {"type": "object"}, "workspace_file": _S},
        ["automation"]), "automation_update"),
    "dfemu_automation_copy": ("write", "Duplica una automatizacion emu_ con otro nombre emu_.", _schema(
        {"automation": _S, "name": _S}, ["automation", "name"]), "automation_copy"),
    "dfemu_automation_stop": ("execute", "Para una ejecucion en curso (exige confirm).", _schema(
        {"automation": _S, "run_id": _S, "confirm": _B}, ["automation", "run_id"]), "automation_stop"),
    # ----- tareas de recarga -----
    "dfemu_task_list": ("read", "Tareas de recarga programadas de una app emu_.", _schema({"app": _S}, ["app"]), "task_list"),
    "dfemu_task_schedule": ("write", "Programa una recarga con una regla RRULE.", _schema(
        {"app": _S, "name": _S, "recurrence": _S, "timezone": _S, "enabled": _B},
        ["app", "name", "recurrence"]), "task_schedule"),
    "dfemu_task_start": ("execute", "Arranca una tarea habilitada (exige confirm).", _schema(
        {"task": _S, "confirm": _B}, ["task"]), "task_start"),
    "dfemu_task_set_enabled": ("write", "Habilita o deshabilita una tarea.", _schema(
        {"task": _S, "enabled": _B}, ["task"]), "task_set_enabled"),
    "dfemu_task_delete": ("destructive", "Borra una tarea de recarga (exige confirm y permiso).", _schema(
        {"task": _S, "confirm": _B}, ["task"]), "task_delete"),
    # ----- emulador local -----
    "dfemu_emulate": ("read", "Ejecuta un .dfw en el emulador local y resume lo escrito.", _schema(
        {"file": _S, "data_dir": _S, "head": _I}, ["file"]), "emulate"),
    # ----- diagnostico -----
    "dfemu_coverage": ("read", "Corre el emulador sobre los samples y resume qué ejecuta y qué no.", _schema(
        {"stub": _B}), "coverage"),
    "dfemu_docs_check": ("read", "Comprueba que la documentación de help.qlik.com esté completa (docsync --check).",
                         _schema({}), "docs_check"),
    "dfemu_compare": ("execute", "Compara el emulador con el tenant para un .dfw (exige confirm).", _schema(
        {"file": _S, "data_dir": _S, "head": _I, "app": _S, "base": _S, "confirm": _B}, ["file"]), "compare"),
    "dfemu_app_reload": ("execute", "Recarga una app (flujo o script) y sigue el estado hasta el final (exige confirm).",
                         _schema({"app": _S, "timeout": {"type": "number", "default": 180}, "wait": _B,
                                  "confirm": _B}, ["app"]), "app_reload"),
    "dfemu_flow_script_get": ("read", "Script de Qlik de los nodos script de un flujo (todos o `node`).", _schema(
        {"flow": _S, "node": _S}, ["flow"]), "flow_script_get"),
    "dfemu_flow_script_set": ("write", ("Cambia el script de un nodo script de un flujo. Valida antes de subir; "
                                        "`force=true` sube aunque el servidor dé errores."), _schema(
        {"flow": _S, "node": _S, "script": _S, "force": _B}, ["flow", "node", "script"]), "flow_script_set"),
    "dfemu_flow_from_script_template": ("write", ("Crea un flujo nuevo con nodo script: copia `base` con el script de "
                                                  "`node` cambiado (vía de plantilla; el schemaEntityId no se crea por API)."),
                                        _schema({"base": _S, "name": _S, "source": _S, "node": _S, "script": _S,
                                                 "target_file": _S, "space": _S},
                                                ["base", "name", "source", "node", "script", "target_file"]),
                                        "flow_from_script_template"),
    "dfemu_app_list": ("read", "Apps de script y dataflows visibles, con marca de escribible.", _schema(
        {"space": _S, "query": _S}), "app_list"),
    "dfemu_app_create": ("write", ("Crea una app de Qlik script. Valida el script antes y no deja nada creado si falla. "
                                   "Usa script, path o base con replacements opcionales."), _schema(
        {"name": _S, "space": _S, "script": _S, "path": _S, "base": _S,
         "replacements": {"type": "object", "additionalProperties": _S}}, ["name"]), "app_create"),
    "dfemu_app_data_model": ("read", "Tablas y campos del modelo de una app (vía CLI).", _schema(
        {"app": _S}, ["app"]), "app_data_model"),
    "dfemu_app_eval": ("read", "Evalúa una expresión de Qlik en una app (vía CLI).", _schema(
        {"app": _S, "expression": _S}, ["app", "expression"]), "app_eval"),
    "dfemu_automation_list": ("read", "Automatizaciones visibles, filtrables por nombre, con marca de escribible.",
                              _schema({"query": _S}), "automation_list"),
    "dfemu_connection_list": ("read", "Conexiones existentes (sin secretos) y la referencia para usarlas.", _schema(
        {"space": _S, "type": _S, "query": _S}), "connection_list"),
    "dfemu_connection_request": ("local", ("Busca una conexión y, si no existe, guía al usuario para crearla. "
                                           "Nunca crea conexiones ni pide credenciales."), _schema(
        {"connector": _S, "purpose": _S, "space": _S, "suggested_name": _S}, ["connector", "purpose"]),
        "connection_request"),
    "dfemu_file_list": ("read", "Archivos de DataFiles del espacio (filtro por carpeta o patrón).", _schema(
        {"space": _S, "folder": _S, "pattern": _S, "limit": _I}), "file_list"),
    "dfemu_file_download": ("execute", "Exporta un DataFile o una consulta a out/downloads por el motor (exige confirm).",
                            _schema({"file": _S, "space": _S, "folder": _S, "lib": _S, "connection": _S, "sql": _S,
                                     "format": {"type": "string", "enum": ["csv", "parquet"], "default": "csv"},
                                     "max_rows": _I, "confirm": _B}), "file_download"),
    "dfemu_file_upload": ("write", "Sube un archivo local a DataFiles (solo objetos emu_).", _schema(
        {"path": _S, "name": _S, "space": _S, "overwrite": _B}, ["path"]), "file_upload"),
    "dfemu_file_preview": ("local", ("Primeras filas de un QVD, CSV, TSV o Parquet; `to_csv` escribe el completo."),
                           _schema({"path": _S, "rows": _I, "to_csv": _B}, ["path"]), "file_preview"),
    "dfemu_impala_script": ("local", ("Genera el script Qlik para escribir (writer), leer (reader) o borrar (drop) una "
                                      "tabla de Impala. No lo ejecuta: pásalo a una app con dfemu_script_set."), _schema(
        {"kind": {"type": "string", "enum": ["writer", "reader", "drop"]}, "connection": _S, "table": _S, "source": _S,
         "sql": _S, "store_to": _S, "mode": {"type": "string", "enum": ["create", "replace", "append", "truncate"]},
         "database": _S, "batch_rows": _I}, ["kind", "connection"]), "impala_script"),
    "dfemu_knowledge_add": ("local", "Guarda un error, receta, hallazgo o preferencia propios (local, sin tenant).", _schema(
        {"kind": {"type": "string", "enum": ["error", "receta", "hallazgo", "objeto", "preferencia"]},
         "topic": _S, "title": _S, "body": _S, "tags": {"type": "array", "items": {"type": "string"}}, "fixes": _S},
        ["kind", "topic", "title", "body"]), "knowledge_add"),
    "dfemu_knowledge_search": ("local", "Busca en el conocimiento propio y en la skill promovida.", _schema(
        {"query": _S, "kind": _S, "topic": _S, "limit": _I}), "knowledge_search"),
    "dfemu_knowledge_promote": ("local", ("Pasa entradas útiles a la skill qlik-aprendido, redactadas "
                                          "(revisar el diff antes de commitear)."), _schema(
        {"ids": {"type": "array", "items": {"type": "string"}}}, ["ids"]), "knowledge_promote"),
    "dfemu_diagnose": ("local", ("Diagnostica un error de Qlik o de dfemu: causa, arreglo, si hace falta preguntar "
                                 "al usuario y lo ya guardado que se parece. No registra nada."), _schema(
        {"error": _S, "tool": _S}, ["error"]), "diagnose_error"),
    "dfemu_inventory": ("read", "Inventario del espacio (o de todos): conexiones, flujos, apps y automatizaciones.",
                        _schema({"space": _S}), "inventory"),
    "dfemu_doctor": ("read", "Diagnóstico de campo; `online=true` añade una lectura del tenant.", _schema(
        {"online": _B}), "doctor"),
    "dfemu_ask_user": ("local", "Pregunta al usuario en el chat (elicitación si el cliente la soporta).", _schema(
        {"question": _S, "options": {"type": "array", "items": {"type": "string"}}}, ["question"]), "ask_question"),
    "dfemu_ui_status": ("read", "Estado de la interfaz: flag, playwright-cli, sesión y app abierta.", _schema(
        {}), "ui_status"),
    "dfemu_ui": ("ui", "Acción del editor de Data Flows, las mismas que `dfemu ui` (exige DFEMU_MCP_ALLOW_UI=1).",
                 _schema({"command": {"type": "array", "items": {"type": "string"}}}, ["command"]), "ui"),
    "dfemu_ui_open": ("ui", "Abre un flujo en el editor de Qlik Cloud (exige DFEMU_MCP_ALLOW_UI=1).", _schema(
        {"flow": _S}, ["flow"]), "ui_open"),
    "dfemu_ui_capture": ("ui", "Captura de red del navegador: start, dump, cdp o adopt (exige DFEMU_MCP_ALLOW_UI=1).",
                         _schema({"action": {"type": "string", "enum": ["start", "dump", "cdp", "adopt"]},
                                  "only": _S, "out": _S}, ["action"]), "ui_capture"),
    "dfemu_flow_delete": ("destructive", "Borra un flujo emu_ (exige confirm y permiso).", _schema(
        {"flow": _S, "confirm": _B}, ["flow"]), "flow_delete"),
    "dfemu_automation_delete": ("destructive", "Borra una automatizacion emu_ (exige confirm y permiso).", _schema(
        {"automation": _S, "confirm": _B}, ["automation"]), "automation_delete"),
    # ----- lotes -----
    "dfemu_batch_start": ("write", ("Lanza un lote de llamadas en segundo plano (1-5000) y devuelve su id. "
                                    "Pasa `calls` o `calls_file` (JSONL de {tool, args})."), _schema(
        {"calls": {"type": "array", "items": {"type": "object"}}, "calls_file": _S, "stop_on_error": _B,
         "pause_ms": _I}), "batch_start"),
    "dfemu_batch_status": ("local", "Estado de un lote: recuentos y ultimas lineas fallidas.", _schema(
        {"job": _S, "tail": _I}, ["job"]), "batch_status"),
    "dfemu_batch_cancel": ("local", "Cancela un lote entre llamadas.", _schema({"job": _S}, ["job"]), "batch_cancel"),
    "dfemu_batch_retry": ("write", "Lanza un lote nuevo con lo fallido o no ejecutado de otro.", _schema(
        {"job": _S}, ["job"]), "batch_retry"),
    "dfemu_batch_list": ("local", "Ultimos lotes con su estado.", _schema({}), "batch_list"),
}

# Herramientas que necesitan una copia del repositorio (scripts/, docs/ espejo, corpus): el wheel no las lleva.
REPO_ONLY = frozenset({"dfemu_docs_search", "dfemu_battery_cases", "dfemu_battery_run", "dfemu_coverage",
                       "dfemu_docs_check"})

# Anotaciones MCP por riesgo. `read` lleva openWorldHint False a proposito: con True, Copilot y Claude Desktop
# piden confirmacion en cada lectura.
ANNOTATIONS: dict[str, dict[str, bool]] = {
    "read": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    "local": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    "write": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True},
    "execute": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True},
    "destructive": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
    "ui": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True},
    "proxy": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True},
}


def tool_title(description: str) -> str:
    """Titulo corto: el texto de la descripcion hasta el primer `. `, `:` o `(`."""
    corte = len(description)
    for marca in (". ", ":", "("):
        pos = description.find(marca)
        if pos != -1:
            corte = min(corte, pos)
    return description[:corte].strip().rstrip(".").strip()[:60]


ALWAYS = ("dfemu_guide", "dfemu_search", "dfemu_describe", "dfemu_execute")

PRESETS: dict[str, frozenset[str]] = {
    "agent": frozenset({
        *ALWAYS,
        "dfemu_knowledge_search", "dfemu_knowledge_add", "dfemu_diagnose", "dfemu_doctor", "dfemu_inventory",
        "dfemu_status",
        "dfemu_flow_list", "dfemu_flow_get", "dfemu_flow_clone", "dfemu_flow_build", "dfemu_flow_add_node",
        "dfemu_flow_set_node", "dfemu_flow_backup", "dfemu_flow_restore",
        "dfemu_app_list", "dfemu_app_create", "dfemu_app_reload", "dfemu_app_data_model", "dfemu_app_eval",
        "dfemu_script_get", "dfemu_script_set", "dfemu_script_validate", "dfemu_script_translate",
        "dfemu_automation_list", "dfemu_automation_template", "dfemu_automation_run", "dfemu_automation_runs",
        "dfemu_connection_list", "dfemu_file_list", "dfemu_emulate", "dfemu_ask_user", "dfemu_batch_start",
        "dfemu_batch_status",
    }),
}


def visible(filtro: str) -> frozenset[str]:
    """Nombres que `tools/list` anuncia para un `DFEMU_MCP_FILTER`. Vacio: todas (lo de siempre).

    Admite presets (`agent`, `all`), prefijos con `*` y nombres exactos, separados por comas. Las herramientas
    de `ALWAYS` salen siempre: sin ellas el asistente no podria buscar lo oculto."""
    if not filtro.strip():
        return frozenset(REGISTRY)
    elegidas: set[str] = set(ALWAYS)
    for crudo in filtro.split(","):
        token = crudo.strip().lower()
        if not token:
            continue
        if token == "all":
            elegidas.update(REGISTRY)
        elif token in PRESETS:
            elegidas.update(PRESETS[token])
        elif token.endswith("*"):
            elegidas.update(n for n in REGISTRY if n.startswith(token[:-1]))
        elif token in REGISTRY:
            elegidas.add(token)
    return frozenset(elegidas)

DOCS_INI, DOCS_FIN = "<!-- herramientas:inicio -->", "<!-- herramientas:fin -->"


def markdown_table() -> str:
    """Tabla del catalogo para docs/MCP.md: una fila por herramienta, generada del registro."""
    rows = [DOCS_INI, "| Herramienta | Riesgo | Para qué |", "| --- | --- | --- |"]
    rows += [f"| `{n}` | {r} | {d} |" for n, (r, d, _s, _m) in sorted(REGISTRY.items())]
    rows.append(DOCS_FIN)
    return chr(10).join(rows)
