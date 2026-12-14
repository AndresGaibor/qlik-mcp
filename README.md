# qlik-mcp

Servidor MCP para que tu agente consulte Qlik Cloud, revise Data Flows, traduzca scripts a SQL y trabaje con apps y automatizaciones. También puedes emular flujos `.dfw` con DuckDB sin conectar un tenant. El paquete y el comando se llaman **`dfemu`**.

## Conectar un agente

Necesitas Git y Python 3.11 o superior. Desde una terminal:

```bash
git clone https://github.com/AndresGaibor/qlik-mcp.git
cd qlik-mcp
python -m venv .venv
```

En **PowerShell**:

```powershell
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m emulator mcp --list
(Resolve-Path .\.venv\Scripts\python.exe).Path
```

En **Linux o macOS**:

```bash
.venv/bin/python -m pip install -e .
.venv/bin/python -m emulator mcp --list
echo "$PWD/.venv/bin/python"
```

El último comando muestra la **ruta absoluta** que debes usar en lugar de `C:/ruta/qlik-mcp/.venv/Scripts/python.exe`. En JSON y TOML usa `/` también en Windows. El cliente arranca el servidor por stdio; no hay que abrir puertos ni dejar una terminal abierta.

### Claude Code, Claude Desktop, Cursor y Gemini CLI

Añade `dfemu` a `mcpServers` sin sustituir otros servidores. Usa `.mcp.json` en el proyecto para Claude Code, `claude_desktop_config.json` para Claude Desktop, `.cursor/mcp.json` para Cursor o `~/.gemini/settings.json` para Gemini CLI.

```json
{
  "mcpServers": {
    "dfemu": {
      "command": "C:/ruta/qlik-mcp/.venv/Scripts/python.exe",
      "args": ["-m", "emulator", "mcp"],
      "env": {
        "DFEMU_MCP_ALLOW_WRITE": "0",
        "DFEMU_MCP_ALLOW_EXECUTE": "0"
      }
    }
  }
}
```

### VS Code con GitHub Copilot

En `.vscode/mcp.json` usa el mismo JSON, cambia `mcpServers` por `servers` y añade `"type": "stdio"` dentro de `dfemu`, junto a `command`.

### Codex

En `~/.codex/config.toml`:

```toml
[mcp_servers.dfemu]
command = "C:/ruta/qlik-mcp/.venv/Scripts/python.exe"
args = ["-m", "emulator", "mcp"]

[mcp_servers.dfemu.env]
DFEMU_MCP_ALLOW_WRITE = "0"
DFEMU_MCP_ALLOW_EXECUTE = "0"
```

### Primera conversación

Reinicia el cliente y pídele, sin configurar credenciales:

> Ejecuta `dfemu_guide` con `mode: overview` y `dfemu_doctor` con `online: false`. Resume las tareas disponibles y qué falta para conectar Qlik. No escribas ni ejecutes nada en el tenant.

Si aparece el mapa de tareas, el servidor responde. Si no aparece `dfemu`, comprueba la ruta de Python y repite `mcp --list` con ese intérprete. Para conectar Qlik, activa el entorno (`.\.venv\Scripts\Activate.ps1` o `source .venv/bin/activate`), sigue [Primeros pasos](#primeros-pasos) y comprueba `dfemu doctor --online`. Usa la misma cuenta del sistema que ejecuta el cliente. **No pegues la API key en el chat ni en la configuración MCP.**

Puedes guardar esta instrucción en las reglas de tu agente:

> Lee `dfemu://skill/qlik-cloud-mcp` si tienes acceso a recursos MCP. Consulta `dfemu_guide` y busca antecedentes con `dfemu_knowledge_search`. Para tareas remotas, revisa `dfemu_inventory` antes de elegir objetos. Prefiere la API. Presenta el plan y pide autorización antes de modificar, recargar o borrar.

Ejemplos con el tenant conectado:

- «Lista los flujos visibles y dime cuáles puedo editar en el espacio de pruebas».
- «Revisa las últimas ejecuciones de esta automatización y explica el primer fallo sin relanzarla».

**Permisos:** los ejemplos bloquean escrituras y ejecuciones. El servidor las permite por defecto si omites esas variables. Para habilitar una categoría, cambia solo su valor a `"1"` y reinicia el cliente. Las ejecuciones requieren `confirm: true`. El borrado y el control de Chrome están desactivados por defecto. Trabaja con objetos `emu_*` del espacio de pruebas. Consulta [permisos y simulación](docs/OPERACION.md) y el [catálogo MCP](docs/MCP.md).

Para **actualizar**, ejecuta `git pull --ff-only` y repite la instalación en el entorno. Para **desactivar**, elimina solo la entrada `dfemu` y su configuración de entorno, y reinicia el cliente.

## Primeros pasos

Requisitos: Python 3.11 o superior (se prueba con 3.12; el mínimo lo fija DuckDB 2). Para solo emular y traducir en local no hace falta tenant; para comparar contra Qlik Cloud hace falta una API key.

```
pip install -e .          # instala el comando `dfemu` (o: pip install -r requirements.txt y usar python -m emulator.cli)
dfemu setup
```

Todo lo que aparece abajo como `python -m emulator.cli X` también se puede escribir `dfemu X` o `python -m emulator X` (útil en Windows cuando el comando no está en el PATH). El proyecto se instala en modo editable: las rutas (`data/`, `samples/`, `dfemu.local.json`) son las de este repositorio.

`setup` deja todo listo y pide solo lo que falta:

1. **CLI de Qlik.** Si no hay una `qlik` que funcione, ofrece descargar la versión 4.0.0 oficial de `github.com/qlik-oss/qlik-cli` en `.tools/qlik/`, verificando su SHA-256 contra el archivo de checksums del release. Con `--yes` no pregunta. En Windows con una política de control de aplicaciones puede hacer falta un `qlik.exe` firmado: ver el apartado 10 bis de `docs/banco-de-pruebas/01-hallazgos-api-qlik.md`.
2. **Contexto y API key.** Si la CLI no autentica, pide la URL del tenant y la API key (se escribe sin mostrarse) y crea el contexto. Para generar la clave: Qlik Cloud, perfil, Configuración, Claves de API (el administrador debe haberlas habilitado). La clave **solo se guarda en el contexto de la CLI** (carpeta `.qlik` de tu usuario), nunca en este repositorio; mientras corre `qlik context create` es visible en la lista de procesos de tu equipo. Si se filtra, revócala en el tenant y ejecuta `setup` otra vez.
3. **Espacio y flujo base.** Lista los espacios y los flujos del tenant para que elijas dónde puede escribir el banco de pruebas (solo objetos `emu_`) y qué flujo se clona. Se guarda en `dfemu.local.json`, que git ignora. Se pueden pasar `--space` y `--base-app` para no preguntar.

Ejecutarlo de nuevo es seguro: lo que ya funciona se salta.

Después, `python -m emulator.cli --help` lista los comandos; los que escriben en el tenant simulan salvo que se pase `--apply`. Las pruebas locales (`python -m pytest`) no necesitan tenant ni red.

- Para crear un cliente OAuth (opcional, solo si se quiere probar `import`/`export` de `.dfw`): `docs/banco-de-pruebas/02-guia-oauth.md`.

## Instalarlo fuera del repositorio

El release adjunta el wheel, así que no hace falta clonar nada para usarlo:

```
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install dfemu-1.0.0-py3-none-any.whl         # el .whl del release
dfemu --version
dfemu doctor                                     # entorno: Python, paquete, CLI, contexto, espacio, corpus
```

`doctor` sale con `1` si falta algo que rompe el uso y nombra cómo arreglarlo; `--online` añade una lectura mínima del tenant. El paquete publica `py.typed`, así que también se puede importar (`from emulator import runner`). Versión, actualización, variables de entorno, códigos de salida y qué hacer cuando el tenant falla: [docs/OPERACION.md](docs/OPERACION.md). Cómo reportar un problema de seguridad: [SECURITY.md](SECURITY.md).

## Orquestación

`python -m emulator.cli task` programa, encadena, arranca y borra tareas de recarga con la API `scheduling` de Qlik. Solo actúa sobre apps `emu_` del espacio de pruebas, y una tarea no arranca si su script escribe en un archivo que no sea `emu_`. Ejemplo:

```
python -m emulator.cli task schedule APP --name emu_diaria --recurrence "RRULE:FREQ=DAILY;BYHOUR=3;BYMINUTE=0;BYSECOND=0" --timezone America/Bogota --enable --apply
python -m emulator.cli task chain OTRA_APP --name emu_despues --after ID_TAREA --on succeeded --enable --apply
python -m emulator.cli task runs ID_TAREA
python -m emulator.cli task enable ID_TAREA --apply   # una tarea deshabilitada no se puede arrancar
```

Sin `--apply` solo simula. Detalles y trampas (tareas deshabilitadas, destinos de Google Drive) en el apartado 10 ter del documento de hallazgos.

`python -m emulator.cli reload APP` recarga una app `emu_` (acepta el id o el nombre del flujo) y sigue el estado `QUEUED → RELOADING → SUCCEEDED/FAILED`, mostrando la linea util del log cuando falla. Igual que el resto, simula sin `--apply`.

## Alcance y límites del control por API

El MCP funciona sin Chrome, CDP ni una pestaña abierta. Mantén `DFEMU_MCP_ALLOW_UI=0`.
**No hay un porcentaje global de control de Qlik**: la cobertura de pruebas de Python no mide las
funciones del producto. Estos son los límites conocidos y las alternativas disponibles.

| Área | Qué puede hacer el agente | Qué queda fuera |
|---|---|---|
| Data Flow | Construir, clonar, editar, validar y recargar flujos. Buscar plantillas con `dfemu_flow_list` y aplicar cambios al clon con `dfemu_flow_clone`. | Crear de cero los esquemas de Pivot y del nodo Script. No se encontró una plantilla Pivot en el espacio de pruebas. `map-fields` requiere `LOOKUP`; clonar un subflow no equivale a editar su receta interna. |
| Automate | Crear desde un workspace, una plantilla o una secuencia de recargas. Parametrizar, ejecutar y consultar el resultado. | No se han verificado todos los bloques y conectores. No crea conexiones ni credenciales. Una automatización puede terminar aunque falle una recarga interna. |
| Qlik Script | Leer, copiar, sustituir texto, validar, recargar y consultar resultados en el motor de Qlik. Generar un pivote con columnas conocidas mediante `dfemu_script_pivot`. | El pivote generado es código, no un nodo visual. Validar sintaxis no comprueba los datos. El traductor local a DuckDB no reproduce todo el motor ni ejecuta nodos Script. |

### Qué se ha medido

La [batería de procesadores](scripts/processor_coverage.py) contiene casos para **20 de 24 tipos
(83,3 %)**. Cuenta tipos con al menos un caso, no variantes ni ejecuciones exitosas. Faltan casos
para `pivot`, `script`, `map-fields` y `subflow`. Reproduce el inventario con
`python scripts/processor_coverage.py`. `dfemu coverage` mide otra cosa: qué ejemplos `.dfw` ejecuta
el emulador local. Con `--stub` sustituye fuentes externas por datos sintéticos sin tipos reales.

**Prueba en Qlik Cloud:** una automatización creada por API y copiada desde su workspace recargó dos
apps con un pivote generado por script. Se comprobaron las sumas de ambas apps en el motor, no solo el
estado de Automate. El caso usa `Sum` y dos columnas de texto explícitas.

- [Recetas por API y plantillas](docs/MCP.md#reutilizar-plantillas-solo-por-api)
- [Mediciones del tenant](docs/banco-de-pruebas/01-hallazgos-api-qlik.md) y [escenarios de extremo a extremo](docs/banco-de-pruebas/08-automate.md)
- [Cobertura del traductor](docs/banco-de-pruebas/05-cobertura-script.md) y [límites del editor frente a la API](docs/banco-de-pruebas/07-limitaciones-ui.md)

Las recargas en el tenant tienen coste. Las pruebas locales no necesitan una cuenta de Qlik.

## Desarrollo

- Reglas, entorno y qué se espera de un cambio: [CONTRIBUTING.md](CONTRIBUTING.md).
- `python scripts/quality.py` es la puerta de calidad y es lo que corre el CI: `ruff check .` (defectos),
  `mypy` (tipos, estrictez gradual) y la suite. Con `--fast` se salta las pruebas y con `--fix` aplica los
  arreglos seguros de `ruff`. El utillaje se instala con `pip install -e .[dev]`.
- `python scripts/test_coverage.py --check --min 90` es lo que exige el CI (piso de 90 % de cobertura,
  `mypy` con `warn_return_any` y todo `emulator/*` anotado).
- `python scripts/test_coverage.py` corre las pruebas con `pytest-cov` y publica la cifra en el bloque
  `<!-- tests:inicio -->
| cobertura de pruebas | valor |
| --- | --- |
| lineas de `emulator/` | 92.1 % |
| lineas cubiertas | 3763 de 4085 |
| modulos con menos cobertura | `__main__.py` (0.0 %), `__init__.py` (80.0 %), `setup.py` (85.3 %) |
<!-- tests:fin -->
