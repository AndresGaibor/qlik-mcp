# 07. Limitaciones de la interfaz

dfemu maneja los Data Flows por API. Hay operaciones que Qlik Cloud solo permite desde el editor
(la interfaz). Esas operaciones están **desactivadas por defecto** y se activan con una variable de
entorno. No se borran: el código sigue en el repositorio y sus pruebas siguen corriendo.

## Qué queda desactivado

| Componente | Qué hace | Por qué necesita la interfaz | Cómo se reactiva | Alternativa por API |
|---|---|---|---|---|
| Herramientas `dfemu_ui`, `dfemu_ui_open`, `dfemu_ui_capture` (MCP) | Manejan el editor abierto en Chrome vía `playwright-cli` | Usan la sesión del navegador del usuario | `DFEMU_MCP_ALLOW_UI=1` | Las de flujos por API (`dfemu_flow_*`, `dfemu_app_*`) |
| `dfemu flow` (salvo `flow types`) y `dfemu ui` (CLI) | Control compacto de flujos y del editor | Igual que lo anterior | `DFEMU_ALLOW_UI=1` (o `DFEMU_MCP_ALLOW_UI=1`) | `dfemu validate`, `dfemu compare`, `dfemu flow types` (lee `processors.json`, no usa navegador) |
| `dfemu_flow_add_node` y `dfemu_flow_build` con `pivot` o `script` | Crean el nodo con su `schemaEntityId` | El `schemaEntityId` lo crea la interfaz al pulsar «Aplicar»; `POST v1/dataflows/{id}/actions/schema` responde 403 | `DFEMU_MCP_ALLOW_UI=1` | Para `script`, `dfemu_flow_from_script_template` clona un flujo que ya trae el nodo. Para `pivot` no hay alternativa por API medida |

Sin la variable, el MCP no anuncia las herramientas de interfaz en `tools/list` y las rechaza si se
llaman. `dfemu_ui_status` sigue visible porque solo lee el estado.

## Detalle por componente

### Pivot
- El nodo `pivot` entra por API y se configura, pero el servidor responde `INVALID` con
  `VALUE_MISSING_ON_REQUIRED_FIELD` en `/schemaEntityId`. Ese campo no se puede inventar (el intento da 500).
- No hay ningún flujo legible del espacio con un nodo `pivot` del que copiar el `schemaEntityId`.
- Para usarlo: crear el nodo desde la interfaz (`dfemu ui add "Pivotar" --on ...`, con la variable activa).

### Nodo `script`
- No se puede crear desde cero: el `schemaEntityId` lo crea la interfaz.
- La vía por API es clonar un flujo que ya tiene el nodo (`dfemu_flow_from_script_template`). El script nuevo
  debe declarar la tabla de salida registrada en el nodo, o el servidor da `VALID` y falla al ejecutar.
- El emulador no ejecuta `script`: se verifica con `dfemu translate --compare`.

### Asignar campos (`map-fields`)
- Entra por API. El validador exige la entrada `LOOKUP` conectada.
- Su semántica (`mapFrom`/`mapTo`) no está documentada por Qlik y no se emula por adivinarla. Para cerrarla
  hace falta capturar un nodo configurado en la interfaz y compararlo con la recarga.

### Import y export de `.dfw`
- Subir un grafo nuevo a un flujo nuevo exige fuentes y subflows que solo nacen en el editor. La vía que sí
  funciona es clonar un flujo y reemplazar su grafo (`dfemu validate --remote --apply`, `dfemu compare --push`).

### Fuentes de datasets nuevos
- `POST v1/data-sets` valida y registrar un dataset es factible, pero el **nodo fuente** (`entityId`) solo
  lo crea el editor.
- Un grafo nuevo solo puede reutilizar las fuentes del flujo base clonado. Para fuentes nuevas sin editor:
  copiar a un `emu_*` otro flujo del espacio que ya las tenga, o registrarlas desde el editor
  (`dfemu ui add "Conjuntos de datos" --tab Fuentes`).

### Descarga binaria de DataFiles
- No hay ruta REST de descarga: `v1/data-files/{id}/download` y similares dan 404, y `Accept: application/octet-stream`
  da 406. Esto no depende de la interfaz; se documenta aquí porque antes se pensó en el navegador.
- Sustituto: `dfemu_file_download` exporta **lo que lee el motor** (una app auxiliar recarga el archivo y
  se exporta por páginas). Es el contenido, no los bytes: el formato numérico y las fechas siguen las
  reglas de Qlik.

### Webhook *triggered* de Automate
- El disparador por webhook genera un token secreto que solo se muestra en la interfaz. dfemu no lo lee ni lo
  guarda. Para lanzar una automatización por API se usa `dfemu_automation_run` (run con `{"context":"api"}`,
  sin inputs).

### Creación de conexiones
- Crear o compartir una conexión la hace el usuario en la interfaz (o la deja ya creada). dfemu no crea
  credenciales. Si falta una conexión, la herramienta lo dice con `ACCION DEL USUARIO NECESARIA`.

### `EDITOR_PATH`
- La ruta del editor no está medida contra el tenant. No se usa por API.

## Cómo activarlo
- Terminal: `set DFEMU_ALLOW_UI=1` (Windows) o `export DFEMU_ALLOW_UI=1`, luego `dfemu ui ...` o `dfemu flow ...`.
- Servidor MCP: añadir `DFEMU_MCP_ALLOW_UI=1` al entorno del servidor. Con ella se anuncian las herramientas de
  interfaz y también se aceptan `pivot` y `script` en `dfemu_flow_add_node` y `dfemu_flow_build`.
- Requisitos: `playwright-cli` en el PATH y Chrome atado con la sesión del usuario (`python scripts/browser_setup.py`).
  Ver `docs/banco-de-pruebas/04-control-de-chrome.md`.
