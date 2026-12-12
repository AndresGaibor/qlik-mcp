---
name: qlik-aprendido
description: Conocimiento medido y promovido por los agentes que usan el MCP dfemu: errores con su solución, recetas y hallazgos de Qlik Cloud. Load before creating Data Flows, apps, automations or using connections through dfemu.
metadata:
  version: 1.0.0
  scope: project
---

# Qlik aprendido

Esta skill la alimentan los agentes que usan el servidor MCP `dfemu`. Lo que aprenden (errores con su firma,
recetas, hallazgos y objetos del espacio) se guarda primero en local, en `.dfemu-mcp/knowledge/`, y se promueve
aquí con `dfemu_knowledge_promote`: el texto pasa por `redact.publicable`, así que no lleva host, ids, UUID ni
correos. Cada viñeta indica el tipo y las veces que se ha visto. Revisa el diff antes de commitear; no se hace
push sin que el usuario lo pida.

Antes de crear un Data Flow, una app, una automatización o de usar una conexión por dfemu, busca aquí y en
`dfemu_knowledge_search`: un error ya resuelto se arregla con la receta que ya existe.

Formato de cada viñeta: `- **titulo** (kind, visto N veces[, arregla <firma>]): cuerpo`. La firma (10 hex) es la que muestra un error (`firma:`); así `dfemu_diagnose` y `solution` la encuentran.

## dataflow

(sin entradas)

## script
- **Un script válido puede fallar al recargar** (receta, visto 1 veces): El validador del servidor solo comprueba la sintaxis. Tras dfemu_script_set, recargar con dfemu_app_reload; un FAILED trae el error del motor y el diagnóstico de dfemu.


## automate
- **Automate no edita el grafo de un Data Flow** (receta, visto 1 veces): El Raw API de Automate da 404 `Unknown Service` en `v1/dataflows` y `v1/dataflow-apps`. Para cambiar el archivo de salida de un flujo desde Automate: plantilla `dataflow_retarget` (Get Load Script → regexreplace → Set Load Script → Do Reload sobre la app del flujo; `regexreplace` solo admite patrones simples). Para cambiar nodos o expresiones: dfemu_flow_set_node y la plantilla `dataflow_reload` (Do Reload con espera). Para un script sí funciona la plantilla `script_reload` (Set Load Script + Do Reload).
- **Do Reload espera con run_mode vacío** (receta, visto 1 veces): En el bloque Do Reload el valor por defecto (run_mode vacío) ya es «Wait for reload to complete». Una automatización que reescribe el script o un parámetro y recarga debe esperar antes de leer el resultado.


## conexiones
- **SFTP: la ruta lleva //upload/** (receta, visto 1 veces): Con el conector SFTP la ruta de archivos es `lib://<Espacio>:SFTP//upload/<archivo>`. Sin `//upload/` la recarga falla con `Resource not found. (Connector error: Not found)`. LOAD y STORE funcionan; el STORE deja el archivo en el servidor y no hay API para borrarlo.
- **Google Drive: STORE y LOAD con id de carpeta** (receta, visto 1 veces): `STORE t INTO [lib://<Espacio>:<ConexionDrive>/<idCarpeta>/<archivo>.csv] (txt)` y volver a leer con `LOAD ... (txt, utf8, embedded labels, delimiter is ',', msq)` en el mismo script funciona. El id de carpeta se lee del STORE de un flujo plantilla; Drive no se limpia por API: usar un nombre fijo que se sobrescribe.
- **Impala desde otro espacio: LIB CONNECT TO 'Espacio:Conexion'** (receta, visto 1 veces): Una app del espacio de pruebas lee y escribe Impala con `LIB CONNECT TO '<Espacio de la conexion>:<Nombre>'` sin ampliar `write_spaces`. Se genera con dfemu_impala_script (reader/writer/drop); escribe solo tablas con prefijo `emu_`. Comprobar las tablas origen: `default.ventas` y `default.clientes` estaban vacías.


## archivos
- **Destino de un flujo en DataFiles** (receta, visto 1 veces): dfemu_flow_build acepta `target.connection: "DataFiles"`: construye el destino sin `$datasourceId` y deja el CSV en el espacio, descargable con dfemu_file_download. Evita Drive, que no se limpia.


## ui

(sin entradas)

## lotes

(sin entradas)

## general

(sin entradas)
