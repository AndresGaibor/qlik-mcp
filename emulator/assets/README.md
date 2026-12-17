<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/logo-dark.svg">
  <img src="docs/media/logo-light.svg" alt="Qlik MCP" width="360">
</picture>

**Deja que tu asistente de IA consulte Qlik Cloud, construya Data Flows, traduzca scripts y emule flujos `.dfw` en local.**

[![Licencia MIT](https://img.shields.io/badge/licencia-MIT-green.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue)
![Windows · Linux · macOS](https://img.shields.io/badge/Windows%20%C2%B7%20Linux%20%C2%B7%20macOS-lightgrey)

[Instalar](#instalación) · [Desinstalar](#desinstalar-o-desactivar) · [Qué puedes pedirle](#qué-puedes-pedirle) · [Cómo funciona](#cómo-funciona) · [Seguridad](#seguridad) · [Documentación](#documentación)

</div>

**Qlik MCP** es un servidor [MCP](https://modelcontextprotocol.io/) local para Claude, GitHub Copilot, Cursor, Codex y Gemini. Su asistente lee Qlik Cloud, construye y edita Data Flows, valida y recarga apps de Qlik script, opera Automate y traduce scripts a SQL de DuckDB; también emula flujos `.dfw` sin conectar un tenant. El paquete y el comando se llaman **`dfemu`**.

Todo corre en tu equipo y todo lo que necesitas viene en esta carpeta: no hay que descargar nada del proyecto. La API key de Qlik se queda en el contexto de la CLI de Qlik (`~/.qlik`): ni el servidor ni esta carpeta la guardan.

## Instalación

Descomprime el zip en cualquier carpeta. Necesitas **Python 3.11 o superior** (y acceso a PyPI para que `pip` baje `duckdb`). Desde la carpeta del proyecto:

**Windows (PowerShell)**

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install\install.ps1
```

**Linux y macOS**

```bash
sh scripts/install/install.sh
```

El instalador crea un entorno en `~/.dfemu`, instala en él el código de esta carpeta (o un `.whl` que haya junto al script, comprobando su SHA-256 contra `checksums.txt` si existe) y configura los clientes MCP que detecte. Una vez instalado, la carpeta del zip ya no hace falta. Sin acceso a PyPI: `DFEMU_PIP_ARGS="--no-index --find-links <carpeta con las ruedas>"`.

Reinicia tu cliente y pídele:

> Ejecuta `dfemu_guide` con `mode: overview`.

Para **actualizar**, descomprime la versión nueva y vuelve a ejecutar el instalador.

<details>
<summary><b>Clientes que configura</b></summary>

| Cliente | `--client` | Verificación |
| --- | --- | --- |
| Claude Code | `claude-code` | Probado con el cliente real |
| Claude Desktop | `claude-desktop` | Formato según su documentación |
| GitHub Copilot (VS Code) | `vscode` | Formato según su documentación |
| GitHub Copilot CLI | `copilot` | Formato según su documentación |
| Cursor | `cursor` | Formato según su documentación |
| Codex CLI | `codex` | Formato según su documentación |
| Gemini CLI | `gemini` | Formato según su documentación |

```bash
dfemu mcp setup --dry-run                # ver qué haría, sin escribir nada
dfemu mcp setup --client cursor,vscode   # solo algunos clientes
dfemu mcp setup --read-only              # el servidor no escribe ni ejecuta en el tenant
dfemu mcp remove                         # quitar la entrada de los clientes
```

Solo se toca la entrada `dfemu`; el resto de tu configuración queda igual. La primera vez se guarda una copia `.bak-dfemu` y un JSON con comentarios (JSONC) no se edita. Configuración manual de cada cliente: [docs/INSTALACION-CLIENTES.md](docs/INSTALACION-CLIENTES.md).

</details>

<details>
<summary><b>Plugin de Claude Code</b></summary>

Con `dfemu` instalado y en el PATH, el plugin añade la skill que enseña a usar el servidor y lo registra. El marketplace es esta misma carpeta:

```
/plugin marketplace add <ruta a la carpeta del proyecto>
/plugin install qlik-mcp@qlik-mcp
```

> [!WARNING]
> Si el instalador ya registró `dfemu` en Claude Code, ejecuta antes `dfemu mcp remove --client claude-code` para no duplicarlo.

</details>

<details>
<summary><b>Conectar Qlik Cloud</b></summary>

Sin tenant ya funcionan la guía, la traducción de scripts, el emulador y la documentación. Para leer y escribir en Qlik Cloud:

```bash
dfemu setup               # CLI de Qlik 4.0.0 (SHA-256 verificado), API key con getpass y espacio de pruebas
dfemu doctor --online     # comprueba credenciales y permisos con una lectura mínima
```

`setup` instala la CLI oficial si falta, crea el contexto pidiendo la URL del tenant y la API key (se escribe sin mostrarse) y fija el espacio de pruebas y el flujo base en `dfemu.local.json`, que git ignora. Es repetible: lo que ya funciona se salta. Para generar la clave: Qlik Cloud, perfil, Configuración, Claves de API (el administrador debe haberlas habilitado).

**No pegues la API key en el chat ni en la configuración MCP.** Solo se escriben objetos `emu_*` del espacio de pruebas. En Windows con control de aplicaciones puede hacer falta un `qlik.exe` firmado: apartado 10 bis de [los hallazgos](docs/banco-de-pruebas/01-hallazgos-api-qlik.md).

</details>

<details>
<summary><b>Instalar a mano o desde el código</b></summary>

Con un wheel (`python -m build` lo genera en `dist/`):

```bash
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install dfemu-X.Y.Z-py3-none-any.whl
dfemu mcp setup
```

Desde el código, en la carpeta del proyecto:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e .
python -m emulator mcp setup
```

`python -m emulator` es el mismo CLI que `dfemu` (útil en Windows cuando el comando no está en el PATH). Fuera de la carpeta completa del proyecto, `dfemu_docs_search`, `dfemu_battery_*`, `dfemu_coverage` y `dfemu_docs_check` no están disponibles. `dfemu doctor` diagnostica el entorno; detalle en [docs/OPERACION.md](docs/OPERACION.md).

</details>

## Desinstalar o desactivar

Para quitar el servidor de los clientes sin borrar nada más:

```bash
dfemu mcp remove
```

Para desinstalar por completo (clientes, PATH y `~/.dfemu`), desde la carpeta del proyecto:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install\uninstall.ps1
```

```bash
sh scripts/install/uninstall.sh
```

Pide confirmación; `DFEMU_YES=1` la omite y `DFEMU_KEEP_STATE=1` conserva `dfemu.local.json`, `out/` y el estado del MCP. Solo borra una carpeta creada por el instalador. La API key sigue en el contexto de la CLI de Qlik (`~/.qlik`): revócala en Qlik Cloud si ya no la usas.

## Qué puedes pedirle

- «Lista los flujos visibles y dime cuáles puedo editar en el espacio de pruebas».
- «Construye un Data Flow `emu_ventas` que una `clientes` y `pedidos`, agregue por ciudad y escriba un QVD; valídalo y recárgalo».
- «Traduce este script de Qlik a SQL de DuckDB y explica qué no entiendes».
- «Revisa las últimas ejecuciones de esta automatización y explica el primer fallo sin relanzarla».

| Área | Qué hace el asistente |
| --- | --- |
| **Data Flow** | Construye, clona, edita, valida y recarga flujos; busca plantillas por processor. |
| **Qlik script** | Lee, copia, valida, recarga y consulta apps; genera pivotes; traduce a SQL de DuckDB. |
| **Automate** | Crea desde plantillas o secuencias de recargas, parametriza, ejecuta y consulta resultados. |
| **Archivos y conexiones** | Lista conexiones (sin secretos) y DataFiles; sube, previsualiza y descarga archivos `emu_`. |
| **Emulador local** | Ejecuta `.dfw` en DuckDB, compara contra el tenant y mide la cobertura del corpus. |

## Cómo funciona

```mermaid
flowchart LR
    C["Cliente MCP<br/>(Claude, Copilot, Cursor…)"] -- stdio --> M["dfemu mcp"]
    M --> Q["CLI qlik"] --> A["APIs de Qlik Cloud"]
    M --> E["Emulador DuckDB"] --> D[".dfw locales"]
```

El cliente arranca `dfemu mcp` por stdio (JSON-RPC, sin puertos). Las llamadas al tenant pasan por la CLI oficial de Qlik con el contexto del usuario; el emulador y el traductor trabajan en local.

`dfemu mcp setup` anuncia el preset `agent`: unas 40 herramientas de uso diario, en lugar de las ~80 del catálogo. Lo demás se alcanza con `dfemu_search` (buscar), `dfemu_describe` (esquema y permisos) y `dfemu_execute` (llamar por nombre con los mismos permisos que una llamada directa). Detalle en [docs/MCP.md](docs/MCP.md#presets-y-descubrimiento).

### Alcance y límites del control por API

El MCP funciona sin Chrome, CDP ni una pestaña abierta. Mantén `DFEMU_MCP_ALLOW_UI=0`.
**No hay un porcentaje global de control de Qlik**: la cobertura de pruebas de Python no mide las
funciones del producto. Estos son los límites conocidos y las alternativas disponibles.

| Área | Qué puede hacer el agente | Qué queda fuera |
|---|---|---|
| Data Flow | Construir, clonar, editar, validar y recargar flujos. Buscar plantillas con `dfemu_flow_list` y aplicar cambios al clon con `dfemu_flow_clone`. | Crear de cero los esquemas de Pivot y del nodo Script. No se encontró una plantilla Pivot en el espacio de pruebas. `map-fields` requiere `LOOKUP`; clonar un subflow no equivale a editar su receta interna. |
| Automate | Crear desde un workspace, una plantilla o una secuencia de recargas. Parametrizar, ejecutar y consultar el resultado. | No se han verificado todos los bloques y conectores. No crea conexiones ni credenciales. Una automatización puede terminar aunque falle una recarga interna. |
| Qlik Script | Leer, copiar, sustituir texto, validar, recargar y consultar resultados en el motor de Qlik. Generar un pivote con columnas conocidas mediante `dfemu_script_pivot`. | El pivote generado es código, no un nodo visual. Validar sintaxis no comprueba los datos. El traductor local a DuckDB no reproduce todo el motor ni ejecuta nodos Script. |

## Seguridad

El permiso lo aplica el servidor, no el asistente:

| Riesgo | Por defecto | Cómo cambiarlo |
| --- | --- | --- |
| Lectura y local | permitido | — |
| Escritura | permitida, solo `emu_*` | `DFEMU_MCP_ALLOW_WRITE=0` la bloquea |
| Ejecución (recargas, runs) | permitida con `confirm: true` | `DFEMU_MCP_ALLOW_EXECUTE=0` la bloquea |
| Borrado | **bloqueado** | `DFEMU_MCP_ALLOW_DESTRUCTIVE=1`, y aun así exige `confirm: true` |
| Control de Chrome | **bloqueado** | `DFEMU_MCP_ALLOW_UI=1` |

- Toda escritura se limita a objetos `emu_*` del espacio de pruebas; la política vive en `dfemu.local.json` (git la ignora). Las conexiones y credenciales nunca se crean desde el MCP.
- La auditoría (`.dfemu-mcp/audit.jsonl`) guarda herramienta, riesgo, resultado y duración, **nunca los argumentos**. Los errores salen sin el host del tenant, URLs ni claves.
- Si el instalador usa un `.whl`, verifica su SHA-256 contra `checksums.txt`; `dfemu mcp setup` solo toca su entrada.

Más en [SECURITY.md](SECURITY.md).

## Estado del proyecto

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

## Documentación

| Quieres… | Lee |
| --- | --- |
| Conectar tu cliente a mano o resolver un problema de instalación | [docs/INSTALACION-CLIENTES.md](docs/INSTALACION-CLIENTES.md) |
| Ver todas las herramientas, permisos, presets y recetas por API | [docs/MCP.md](docs/MCP.md) |
| Operar, configurar y actualizar `dfemu` | [docs/OPERACION.md](docs/OPERACION.md) |
| Saber qué se midió contra Qlik Cloud | [docs/banco-de-pruebas/01-hallazgos-api-qlik.md](docs/banco-de-pruebas/01-hallazgos-api-qlik.md) |
| Ver qué traduce el traductor de scripts | [docs/banco-de-pruebas/05-cobertura-script.md](docs/banco-de-pruebas/05-cobertura-script.md) |
| Conocer lo que la interfaz hace y la API no | [docs/banco-de-pruebas/07-limitaciones-ui.md](docs/banco-de-pruebas/07-limitaciones-ui.md) |
| Probar escenarios de Automate | [docs/banco-de-pruebas/08-automate.md](docs/banco-de-pruebas/08-automate.md) |
| Contribuir | [CONTRIBUTING.md](CONTRIBUTING.md) |
| Reportar una vulnerabilidad | [SECURITY.md](SECURITY.md) |
| Ver qué cambia entre versiones | [CHANGELOG.md](CHANGELOG.md) |

## Desarrollo

- Reglas, entorno y qué se espera de un cambio: [CONTRIBUTING.md](CONTRIBUTING.md).
- `python scripts/quality.py` es la puerta de calidad y es lo que corre el CI: `ruff check .` (defectos),
  `mypy` (tipos, estrictez gradual) y la suite. Con `--fast` se salta las pruebas y con `--fix` aplica los
  arreglos seguros de `ruff`. El utillaje se instala con `pip install -e .[dev]`.
- `python scripts/bundle_assets.py --check` comprueba que las copias de skills y docs que viajan en el wheel
  (`emulator/assets`) están al día; sin `--check` las actualiza.
- `python scripts/test_coverage.py --check --min 90` es lo que exige el CI (piso de 90 % de cobertura,
  `mypy` con `warn_return_any` y todo `emulator/*` anotado).
- `python scripts/test_coverage.py` corre las pruebas con `pytest-cov` y publica la cifra en este bloque:

<!-- tests:inicio -->
| cobertura de pruebas | valor |
| --- | --- |
| lineas de `emulator/` | 88.6 % |
| lineas cubiertas | 6390 de 7212 |
| modulos con menos cobertura | `__main__.py` (0.0 %), `__main__.py` (0.0 %), `batches.py` (34.2 %) |
<!-- tests:fin -->

## Licencia

MIT © 2026 Andres Gaibor.
