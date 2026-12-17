# Conectar Qlik MCP (`dfemu`) a un cliente MCP

Guía para dejar el servidor funcionando en Claude Code, Claude Desktop, GitHub Copilot (VS Code y CLI),
Cursor, Codex CLI y Gemini CLI. Todos usan el mismo servidor; solo cambia el archivo donde se declara.

## 1. Instalación rápida (recomendada)

Todo viene en la carpeta del proyecto (el zip descomprimido); no se descarga nada del proyecto. Solo necesitas
**Python 3.11 o superior** y acceso a PyPI para las dependencias (`duckdb`). Desde esa carpeta:

**Windows (PowerShell):**

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install\install.ps1
```

**Linux y macOS:**

```bash
sh scripts/install/install.sh
```

El instalador crea un entorno en `~/.dfemu/venv`, instala en él el código de la carpeta (o un `.whl` que haya
junto al script; si hay un `checksums.txt` al lado, comprueba el SHA-256 y no instala si no coincide), copia el
comando a `~/.dfemu/bin` (y lo añade al PATH en Windows) y ejecuta `dfemu mcp setup`, que **detecta tus
clientes y los configura**:

```bash
dfemu mcp setup --dry-run                   # ver qué haría, sin escribir nada
dfemu mcp setup                             # configurar todos los clientes detectados
dfemu mcp setup --client cursor,vscode      # solo algunos
dfemu mcp setup --read-only                 # el servidor no escribe ni ejecuta en el tenant
dfemu mcp remove                            # desactivar en los clientes
```

Clientes soportados: `claude-code`, `claude-desktop`, `vscode`, `copilot` (GitHub Copilot CLI y formato
nativo de Copilot), `cursor`, `gemini`, `codex`. `setup` no toca otros servidores que ya tengas: solo escribe la entrada
`dfemu`, guarda una copia `<archivo>.bak-dfemu` la primera vez, y si un archivo no es JSON válido (por ejemplo,
con comentarios) lo deja intacto y te lo dice. Reinicia el cliente después.

**Actualizar:** descomprime la versión nueva y vuelve a ejecutar el instalador. Cierra antes el cliente que
tenga el servidor abierto.
Para comprobar la versión: `dfemu --version`.

**Desinstalar:** `scripts/install/uninstall.ps1` o `uninstall.sh` (mismo modo de ejecución) quitan las entradas
de los clientes, el PATH y `~/.dfemu`. Solo borran una carpeta que lleve la marca del instalador
(`.dfemu-install`): un `DFEMU_HOME` apuntando a un repositorio no se toca. También puedes desactivar solo el
servidor con `dfemu mcp remove`.

**Variables del instalador:**

| Variable | Efecto |
| --- | --- |
| `DFEMU_WHEEL` | ruta a un `.whl` a instalar en lugar del código de la carpeta |
| `DFEMU_PIP_ARGS` | argumentos extra de `pip`, por ejemplo `--no-index --find-links <carpeta>` para instalar sin PyPI |
| `DFEMU_PYTHON` | intérprete a usar (por omisión, el primero que sea 3.11 o superior) |
| `DFEMU_HOME` | carpeta de instalación y de estado (por omisión `~/.dfemu`) |
| `DFEMU_NO_PATH=1` | no toca el PATH (Windows) |
| `DFEMU_NO_SETUP=1` | solo instala; no configura clientes |

### Alternativa: plugin de Claude Code

Con `dfemu` ya instalado y en el PATH, el plugin añade la skill que enseña a usar el MCP y registra el servidor.
El marketplace es la propia carpeta del proyecto:

```
/plugin marketplace add <ruta a la carpeta del proyecto>
/plugin install qlik-mcp@qlik-mcp
```

Si el instalador ya registró `dfemu` en Claude Code, ejecuta antes `dfemu mcp remove --client claude-code`
para no duplicarlo. En Windows el plugin necesita `dfemu` en el PATH.

## 2. Instalación desde el código

Para desarrollar o probar cambios:

```bash
cd <carpeta del proyecto>
python -m venv .venv
.venv/bin/python -m pip install -e .            # Windows: .venv\Scripts\python.exe
.venv/bin/python -m emulator mcp setup          # configura los clientes apuntando a este Python
```

Desde una copia de trabajo, el estado (`dfemu.local.json`, `.tools/qlik`, `out/`, `.dfemu-mcp/`) queda en el
propio repositorio. Instalado, queda en `~/.dfemu`. `DFEMU_HOME` lo cambia en ambos casos.

## 3. Configuración manual por cliente

Todos los bloques usan el Python del entorno (`C:/Users/<usuario>/.dfemu/venv/Scripts/python.exe` en Windows,
`~/.dfemu/venv/bin/python` en Linux y macOS), `-m emulator mcp` y `DFEMU_MCP_FILTER=agent`. En JSON y TOML usa
`/` también en Windows. Los formatos son los de cada cliente en el momento de escribir esto; si una versión
nueva cambia algo, manda su documentación.

### Claude Code

```bash
claude mcp add dfemu --scope user -e DFEMU_MCP_FILTER=agent -- <python> -m emulator mcp
```

Comprueba con `claude mcp list` (debe aparecer conectado) y dentro de la sesión con `/mcp`.

### Claude Desktop

Edita `claude_desktop_config.json` (Configuración, Desarrollador, Editar configuración):

- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "dfemu": {
      "command": "C:/Users/<usuario>/.dfemu/venv/Scripts/python.exe",
      "args": ["-m", "emulator", "mcp"],
      "env": { "DFEMU_MCP_FILTER": "agent" }
    }
  }
}
```

### GitHub Copilot en VS Code

Archivo `mcp.json` de usuario (`%APPDATA%\Code\User\mcp.json` en Windows, `~/Library/Application
Support/Code/User/mcp.json` en macOS, `~/.config/Code/User/mcp.json` en Linux). La clave es `servers` y la
entrada lleva `"type": "stdio"`:

```json
{
  "servers": {
    "dfemu": {
      "type": "stdio",
      "command": "C:/Users/<usuario>/.dfemu/venv/Scripts/python.exe",
      "args": ["-m", "emulator", "mcp"],
      "env": { "DFEMU_MCP_FILTER": "agent" }
    }
  }
}
```

Usa el **modo Agent** del chat. En cuentas de empresa, el administrador debe tener activa la política
**MCP servers in Copilot**; sin ella el servidor no se carga.

### GitHub Copilot CLI

`~/.copilot/mcp-config.json` (o `$COPILOT_HOME/mcp-config.json`), con `type: local` y `tools: ["*"]`:

```json
{
  "mcpServers": {
    "dfemu": {
      "type": "local",
      "tools": ["*"],
      "command": "C:/Users/<usuario>/.dfemu/venv/Scripts/python.exe",
      "args": ["-m", "emulator", "mcp"],
      "env": { "DFEMU_MCP_FILTER": "agent" }
    }
  }
}
```

### Cursor

`~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "dfemu": {
      "command": "C:/Users/<usuario>/.dfemu/venv/Scripts/python.exe",
      "args": ["-m", "emulator", "mcp"],
      "env": { "DFEMU_MCP_FILTER": "agent" }
    }
  }
}
```

### Codex CLI

`~/.codex/config.toml`:

```toml
[mcp_servers.dfemu]
command = "C:/Users/<usuario>/.dfemu/venv/Scripts/python.exe"
args = ["-m", "emulator", "mcp"]

[mcp_servers.dfemu.env]
DFEMU_MCP_FILTER = "agent"
```

### Gemini CLI

`~/.gemini/settings.json`, con el mismo bloque `mcpServers` que Cursor.

## 4. Comprobar que funciona

1. Reinicia el cliente y pídele: «Ejecuta `dfemu_guide` con `mode: overview`».
2. Pídele `dfemu_doctor` (sin `online`): resume qué falta para conectar Qlik Cloud.
3. En una terminal: `dfemu mcp --list` muestra las herramientas con su riesgo.
4. Para conectar el tenant: `dfemu setup` (pide la API key sin mostrarla) y `dfemu doctor --online`.

Qué se ha comprobado con cada cliente:

| Cliente | Verificación |
| --- | --- |
| Claude Code | Probado con el cliente real |
| Claude Desktop | Formato según su documentación |
| GitHub Copilot (VS Code) | Formato según su documentación |
| GitHub Copilot CLI | Formato según su documentación |
| Cursor | Formato según su documentación |
| Codex CLI | Formato según su documentación |
| Gemini CLI | Formato según su documentación |

«Probado con el cliente real»: `dfemu mcp setup --client claude-code` registró el servidor y `claude mcp get dfemu`
lo mostró conectado; `remove` lo quitó. «Formato según su documentación»: `setup` escribe el archivo que describe el
cliente y las pruebas lo comprueban, pero no se ha abierto el cliente real.

## 5. Permisos y modo solo lectura

`dfemu mcp setup --read-only` escribe `DFEMU_MCP_ALLOW_WRITE=0` y `DFEMU_MCP_ALLOW_EXECUTE=0` en el entorno del
servidor: lee el tenant, traduce y emula, pero no escribe ni ejecuta. Para habilitar una categoría, cambia solo
su valor a `"1"` y reinicia el cliente. El borrado (`DFEMU_MCP_ALLOW_DESTRUCTIVE`) y el control de Chrome
(`DFEMU_MCP_ALLOW_UI`) están desactivados por defecto. Toda escritura se limita a objetos `emu_*` del espacio
de pruebas. Detalle en [MCP.md](MCP.md#permisos).

## 6. Problemas frecuentes

- **«Hace falta Python 3.11 o superior».** Instálalo (`winget install Python.Python.3.12` o python.org) y repite;
  o apunta el instalador con `DFEMU_PYTHON`. El acceso directo de la Microsoft Store no cuenta.
- **`setup` dice «no es JSON válido (¿tiene comentarios?)».** El archivo del cliente tiene comentarios (JSONC) y
  no se edita. Quita los comentarios o pega a mano el bloque de la sección 3.
- **«Failed to parse message».** Algo escribió en stdout además del protocolo. El servidor solo escribe JSON-RPC;
  comprueba que el `command` apunta al Python del entorno y no a un script que imprima.
- **Copilot muestra demasiadas herramientas.** Usa `DFEMU_MCP_FILTER=agent` (lo que escribe `setup`): quedan unas
  40, y `dfemu_search`, `dfemu_describe` y `dfemu_execute` alcanzan el resto.
- **`dfemu_coverage`, `dfemu_docs_search`… «necesita una copia del repositorio».** Usan `scripts/` y el espejo de
  `docs/`, que el wheel no lleva. Ejecuta `dfemu` desde la carpeta completa del proyecto (sección 2).
- **El cliente no encuentra el servidor tras actualizar.** Reinicia el cliente; si sigue, `dfemu mcp setup`
  vuelve a escribir la entrada.
