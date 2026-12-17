---
name: qlik-cloud-mcp
description: Controlar Qlik Cloud con el MCP dfemu: crear dataflows en lote, automatizaciones, qlik script, conexiones y descargar qvd.
---

# qlik-cloud-mcp

## Arranque

Lee `dfemu://skill/qlik-cloud-mcp`. Antes de una tarea usa `dfemu_doctor`, `dfemu_guide`, `dfemu_knowledge_search` y `dfemu_inventory`. El API es el camino primero; la interfaz solo se usa cuando una herramienta la pide y `dfemu_ui_status` confirma que está activa.

## Política de escritura

Solo se escriben espacios de `write_spaces` y nombres con `emu_` más los prefijos de `write_prefixes` de `dfemu.local.json`. El sandbox y `emu_` siempre están incluidos. Para ampliar la lista, el usuario edita ese archivo; no se adivina ni se usa un comodín. Las conexiones y credenciales nunca se crean desde dfemu.

## API antes que interfaz

Usa `dfemu_flow_build`, `dfemu_flow_clone`, `dfemu_flow_add_node`, `dfemu_flow_set_node` y `dfemu_app_reload` por API. Para un nodo `script`, parte de una plantilla con `dfemu_flow_from_script_template`: el `schemaEntityId` nace en la interfaz y no se inventa. Si la interfaz está apagada, `dfemu_ui_status` lo dice; pide al usuario la acción concreta, no navegues a ciegas.

## Conexiones

Lista primero con `dfemu_connection_list`. Usa la referencia `lib://Espacio:DataFiles/` para archivos o `LIB CONNECT TO 'Espacio:Pg';` para otros conectores solo cuando la forma esté confirmada. Si falta una conexión, llama `dfemu_connection_request`; guía al usuario para crearla en Qlik Cloud y escribir las credenciales allí. Nunca pidas ni pegues credenciales en el chat.

## Archivos

`dfemu_file_list` lista solo DataFiles. Después usa `dfemu_file_download` y `dfemu_file_preview`; para QVD el lector local muestra columnas y filas, y puede escribir CSV. Drive, S3 y otros conectores no tienen listado de archivos en esta herramienta.

## Impala, SFTP y Drive

Los scripts de Impala los genera `dfemu_impala_script` (modos reader, writer y drop; tablas con prefijo `emu_`); luego `dfemu_script_set` y `dfemu_app_reload`. La conexión se cita como `LIB CONNECT TO '<Espacio>:<Conexión>'`, aunque esté en otro espacio. SFTP: `lib://<Espacio>:SFTP//upload/<archivo>`. Drive: `lib://<Espacio>:<Conexión>/<idCarpeta>/<archivo>`; ni SFTP ni Drive se limpian por API. Nunca escribas el host ni la IP en un script o doc.

## Automate

`dfemu_automation_template` crea la automatización (`script_reload`, `dataflow_reload`, `dataflow_retarget`, `impala_writer`, `dataflow_to_impala` con parámetros `dataflow`, `mode`, `database`, `tables`: detecta los archivos del flujo en cada ejecución; sin `targets` ni `mode_1`; recarga el Data Flow y escribe una tabla de Impala por archivo, `mode` = `create`/`replace`/`truncate`/`append`) y `dfemu_automation_set_params` cambia solo sus parámetros `p_<clave>`; luego `dfemu_automation_run`. Automate reescribe el script de una app, también el de un Data Flow (`dataflow_retarget` cambia el archivo de salida y recarga), pero **no** el grafo (su Raw API no ve `v1/dataflows`): para nodos y expresiones usa `dfemu_flow_set_node`. Un run fallido trae el error del bloque y `diagnostico:`.

Para llevar un Data Flow a Impala usa `dfemu_pipeline_create {flow}` (con `dry_run` primero): detecta los archivos que
escribe el flujo, propone una tabla por archivo y crea la automatización; los tipos se miden solos. Cambia `mode`
(`append`, `replace`, `truncate`, `create`) con `dfemu_automation_set_params`. No hay `merge` ni evolución de esquema.

## Archivos subidos

`dfemu_file_upload` sube CSV o Parquet a DataFiles (`emu_*`; no sobrescribe sin `overwrite`) y `dfemu_file_download` baja DataFiles, un `lib://` o el resultado de `connection`+`sql` como CSV o Parquet.

## Diagnóstico

Un error trae `firma:`, `diagnostico:` y `arreglo:`; usa `dfemu_diagnose` con el texto de un fallo antiguo. Si empieza por `ACCION DEL USUARIO NECESARIA`, transmite la pregunta y para.

## Script

Usa `dfemu_app_create` para una app de script, `dfemu_script_get`, `dfemu_script_set`, `dfemu_app_data_model` y `dfemu_app_eval` para leer y editar. Valida antes de subir y recarga con `dfemu_app_reload`.

## Lotes

Construye JSONL con llamadas `{"tool": "...", "args": {...}}`; usa `dfemu_batch_start` con `pause_ms` para respetar los límites del tenant, revisa `dfemu_batch_status` y usa `dfemu_batch_retry` solo con los fallos. No lances más de 500 llamadas sin avisar al usuario. No hay herramientas de interfaz dentro de un lote.

## Protocolo con el usuario

Una respuesta que empiece por `ACCION DEL USUARIO NECESARIA` se transmite tal cual y la operación se detiene. `dfemu_ask_user` sirve para decisiones no secretas. Pregunta al usuario para crear conexiones, ampliar la política, activar borrado o interfaz y ejecutar un clic en la interfaz; nunca para credenciales.

## Conocimiento

Busca antes con `dfemu_knowledge_search`. Cuando un error se resuelva, guarda una receta con `dfemu_knowledge_add` y `fixes=<firma>`. Al cerrar la sesión busca sin query y promueve lo útil con `dfemu_knowledge_promote`; avisa de que la skill cambió y no hagas commit o push sin petición.

Errores medidos frecuentes: `POTENTIAL_STALE_EXPRESSION`, `schemaEntityId`, `RELOADS-010` y `GENERIC ABORTED`; reintenta solo cuando la herramienta o la guía lo indique.
