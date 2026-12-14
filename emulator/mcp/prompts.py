"""Prompts (recetas) que el cliente MCP ofrece como comando."""
from __future__ import annotations

from .core import Failed

PROMPTS = {
    "crear-dataflow": ("Crear un Data Flow emu_ y dejarlo valido", ["base", "objetivo"]),
    "medir-processor": ("Medir un processor contra el tenant y dejar evidencia", ["processor"]),
    "capturar-interfaz": ("Capturar el cuerpo que solo manda la interfaz", ["accion"]),
    "recargar-app": ("Recargar una app emu_ y seguir el estado", ["app"]),
    "crear-en-lote": ("Crear muchos Data Flows o apps en lote, con reintentos", ["objetivo"]),
    "usar-conexion": ("Usar una conexión existente sin crear ni pedir credenciales", ["connector"]),
    "descargar-archivo": ("Listar, descargar y previsualizar un archivo de DataFiles", ["archivo"]),
    "script-en-dataflow": ("Poner Qlik script en un nodo script de un Data Flow", ["flujo"]),
    "cerrar-sesion": ("Promover el conocimiento útil a la skill y avisar de los cambios", []),
}


def prompt_text(name: str, args: dict) -> str:
    """Receta concreta; los argumentos son pistas, no obligatorios."""
    base = args.get("base") or "emu_e2e_calidad"
    if name == "crear-dataflow":
        return (
            f"Quiero un Data Flow para: {args.get('objetivo') or 'describir el objetivo'}.\n\n"
            f"1. `dfemu_flow_clone` con base `{base}` y un nombre `emu_*` nuevo.\n"
            "2. `dfemu_processors` para saber que processors estan medidos; no uses uno sin caso sin avisar.\n"
            "3. `dfemu_flow_get` del clon (format=summary) para ver los nodos y sus ids.\n"
            "4. `dfemu_flow_add_node` / `dfemu_flow_set_node` con la configuracion de cada nodo.\n"
            "5. `dfemu_app_reload` (confirm=true) para recargar y leer el estado final.\n"
            "6. `subflow`, `map-fields` y processors medidos se crean con `dfemu_flow_add_node`; el nodo `script`\n"
            "   se obtiene con `dfemu_flow_from_script_template`, porque su `schemaEntityId` solo lo crea la interfaz.\n"
            "   Para `pivot`, fuentes (`datasources`) y cualquier schema que el servidor no exponga, usa la receta\n"
            "   `capturar-interfaz` en vez de inventar el cuerpo.\n"
            "Todo queda en objetos emu_ y auditado; borra el clon con `dfemu_flow_delete` cuando termines."
        )
    if name == "medir-processor":
        return (
            f"Procesador a medir: {args.get('processor') or 'el que corresponda'}.\n\n"
            "1. `dfemu_battery_cases` para ver si ya hay un caso.\n"
            "2. Si falta, crea el caso en `scripts/processor_battery_cases.json` (fuente -> processor -> destino).\n"
            "3. `dfemu_battery_run` (confirm=true) y compara: solo vale si el emulador y el tenant coinciden.\n"
            "4. Si el servidor no acepta el enum o la configuracion, manda `{}` o un valor invalido y lee el error:\n"
            "   los mensajes `Cannot deserialize ... Enum class` y `VALUE_MISSING_ON_REQUIRED_FIELD` listan lo valido.\n"
            "5. Documenta en el apartado 12 de `docs/banco-de-pruebas/01-hallazgos-api-qlik.md` y regenera la cobertura\n"
            "   con `python scripts/processor_coverage.py --readme`."
        )
    if name == "capturar-interfaz":
        return (
            f"Accion a capturar: {args.get('accion') or 'añadir un pivot, importar un .dfw, crear una fuente'}.\n\n"
            "1. Pide al usuario que deje la pestaña de Qlik Cloud abierta en el editor del flujo.\n"
            "2. `dfemu flow capture start` (CLI; instala el grabador en la pestaña).\n"
            "3. El usuario hace la accion en la interfaz.\n"
            "4. `dfemu flow capture dump --only dataflows --save out/captures/<nombre>.json`.\n"
            "5. Con ese JSON: añade el caso al catalogo o a la bateria, documenta el hallazgo y, si el servidor lo\n"
            "   acepta tal cual, envuelvelo en una herramienta nueva del MCP."
        )
    if name == "recargar-app":
        return (
            f"App: {args.get('app') or 'emu_e2e_calidad'}.\n\n"
            "1. `dfemu_status` para confirmar que existe y es emu_.\n"
            "2. `dfemu_app_reload` con app y confirm=true (o `dfemu reload <app> --apply`).\n"
            "3. Lee el estado: QUEUED / RELOADING / SUCCEEDED / FAILED. Si falla, la linea util del log dice por que\n"
            "   (destino inexistente, script con error...). No reintentes a ciegas: los errores de destino se arreglan\n"
            "   en el nodo destino."
        )
    if name == "crear-en-lote":
        return (
            f"Lote para: {args.get('objetivo') or 'describir los objetos'}.\n\n"
            "1. Escribe las llamadas en out/lotes/<nombre>.jsonl: una línea por llamada, "
            '`{"tool": "dfemu_flow_build", "args": {...}}`. Las de riesgo execute o destructive llevan '
            "`confirm: true` en sus args.\n"
            "2. `dfemu_batch_start` con `calls_file` (y `pause_ms` si el tenant limita).\n"
            "3. `dfemu_batch_status` hasta `done` y revisa las líneas fallidas.\n"
            "4. `dfemu_batch_retry` solo de las fallidas, tras corregir la causa.\n"
            "No lances más de 500 llamadas sin avisar al usuario."
        )
    if name == "usar-conexion":
        return (
            f"Conexión para: {args.get('connector') or 'el conector que necesites'}.\n\n"
            "1. `dfemu_connection_list` (filtra por tipo, espacio o nombre).\n"
            "2. Usa el campo `reference` tal cual en el script o nodo.\n"
            "3. Si no existe, `dfemu_connection_request`. Nunca pidas ni pegues credenciales en el chat: "
            "la conexión la crea el usuario en Qlik Cloud."
        )
    if name == "descargar-archivo":
        return (
            f"Archivo: {args.get('archivo') or 'el que corresponda'}.\n\n"
            "1. `dfemu_file_list` con pattern o folder.\n"
            "2. `dfemu_file_download` con el nombre (`confirm=true`; recarga el motor de una app auxiliar).\n"
            "3. `dfemu_file_preview` con la ruta descargada; `to_csv=true` escribe el completo.\n"
            "Si una respuesta empieza por ACCION DEL USUARIO NECESARIA, transmítela tal cual."
        )
    if name == "script-en-dataflow":
        return (
            f"Flujo: {args.get('flujo') or 'el que corresponda'}.\n\n"
            "1. `dfemu_flow_from_script_template` crea el flujo con nodo script (el schemaEntityId no se crea por API).\n"
            "2. `dfemu_flow_script_get` lee el script y `dfemu_flow_script_set` lo cambia (valida antes de subir).\n"
            "3. `dfemu_app_reload` con confirm=true y lee el estado. El emulador no ejecuta script: verifica con "
            "`dfemu translate --compare`."
        )
    if name == "cerrar-sesion":
        return (
            "1. `dfemu_knowledge_search` sin query para ver lo guardado.\n"
            "2. `dfemu_knowledge_promote` con los ids útiles (salen redactados).\n"
            "3. Avisa al usuario: hay cambios en .agents/skills/qlik-aprendido/SKILL.md sin commitear. "
            "No hagas commit ni push sin que lo pida."
        )
    raise Failed(f"prompt desconocido `{name}`")
