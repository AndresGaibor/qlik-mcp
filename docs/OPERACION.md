# Operación

Guía para instalar, configurar, diagnosticar y actualizar `dfemu` fuera del repositorio. Las reglas
de seguridad están en [`SECURITY.md`](../SECURITY.md); lo medido contra Qlik, en
[`banco-de-pruebas/`](banco-de-pruebas/01-hallazgos-api-qlik.md).

## 1. Instalación

Requisitos: **Python 3.11 o superior** (3.12 recomendado; el mínimo lo fija DuckDB 2) y, para hablar
con el tenant, la CLI oficial `qlik` (la instala `dfemu setup` verificando su SHA-256).

**Con el instalador** (deja `dfemu` en `~/.dfemu` y configura los clientes MCP detectados):

```powershell
irm https://github.com/AndresGaibor/qlik-mcp/releases/latest/download/install.ps1 | iex   # Windows
```

```bash
curl -fsSL https://github.com/AndresGaibor/qlik-mcp/releases/latest/download/install.sh | sh   # Linux y macOS
```

Verifica el SHA-256 del wheel contra `checksums.txt` del release y no instala si no coincide. Variables y
detalle: [`INSTALACION-CLIENTES.md`](INSTALACION-CLIENTES.md).

**A mano**, con el wheel del release:

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install dfemu-1.0.0-py3-none-any.whl          # wheel del release
dfemu --version
dfemu doctor                                      # antes de tocar el tenant
dfemu mcp setup                                   # configura los clientes MCP detectados
```

Desde una copia del repositorio (desarrollo):

```bash
pip install -e .                                  # deja el comando `dfemu`
pip install -r requirements.txt -r requirements-dev.txt
python scripts/quality.py                         # ruff + mypy + pruebas
```

El paquete publica `py.typed`: si lo importa como biblioteca (`from emulator import runner`), su
verificador de tipos ve las anotaciones.

## 2. Configuración

`dfemu setup` (una vez) instala la CLI, crea el contexto de Qlik pidiendo la API key con `getpass` y
fija el espacio de pruebas y el flujo base en `dfemu.local.json` (ignorado por git). Todo lo demás se
puede definir por entorno, que es lo que gana en un despliegue.

| Variable | Por omisión | Para qué |
|---|---|---|
| `DFEMU_HOME` | el repositorio en una copia de trabajo; si no, `~/.dfemu` | carpeta de estado: `dfemu.local.json`, `.tools/qlik`, `out/` y `.dfemu-mcp/` |
| `DFEMU_SPACE_ID` | — (obligatoria para escribir) | espacio de pruebas; solo se escribe en objetos `emu_` |
| `DFEMU_BASE_APP` | marcador interno | app del flujo base que se clona y valida |
| `DFEMU_QLIK` | autodetección | ruta al `qlik.exe` firmado (Windows con control de aplicaciones) |
| `DFEMU_QLIK_CONTEXT` | contexto activo | otro contexto de la CLI sin activarlo |
| `DFEMU_RETRIES` | `2` | reintentos extra de lecturas transitorias |
| `DFEMU_RETRY_BACKOFF` | `0.5` | espera inicial (se duplica en cada reintento) |
| `DFEMU_BROWSER_SESSION` | `chrome` | sesión de `playwright-cli` para `dfemu ui` y `dfemu flow` |
| `DFEMU_CDP_PORT` | `9222` | puerto del Chrome con depuración remota (`flow capture cdp`) |
| `DFEMU_MCP_APPLY` | `1` | `0` deja todas las escrituras del MCP en simulacro |
| `DFEMU_MCP_ALLOW_WRITE` / `DFEMU_MCP_ALLOW_EXECUTE` / `DFEMU_MCP_ALLOW_DESTRUCTIVE` | `1` / `1` / `0` | permisos del servidor MCP |
| `DFEMU_MCP_ALLOW_UI` | `0` | `1` permite acciones sobre la pestaña de Chrome atada con `playwright-cli` |
| `DFEMU_MCP_FILTER` | vacío (todas) | herramientas que anuncia el servidor: `agent`, `all`, `prefijo_*` o nombres exactos; `dfemu mcp setup` escribe `agent` |
| `DFEMU_MCP_STATE_DIR` | `<DFEMU_HOME>/.dfemu-mcp` | carpeta de auditoría, conocimiento local y lotes |
| `S3_ENDPOINT`, `S3_KEY`, `S3_SECRET` | — | destino S3/MinIO real con `--s3` |

La política de escritura del MCP y de los módulos remotos vive en `dfemu.local.json` (ignorado por git):
`write_spaces` amplía los espacios permitidos y `write_prefixes` amplía los prefijos de nombres. Los prefijos y
espacios inválidos se ignoran con aviso; no hay comodines. Las conexiones y credenciales no se crean desde dfemu.

Nunca hay una variable con la API key: vive en el contexto de la CLI (`~/.qlik`).

## 3. Códigos de salida

| Código | Significado |
|---|---|
| `0` | todo correcto (o simulación completada sin `--apply`) |
| `1` | hay diferencias, faltan páginas del espejo, el `.dfw` no es válido o falla una comprobación de `doctor` |
| `2` | error de uso del CLI (argumentos) |
| `124` | timeout de la CLI de Qlik (`Bridge` lo reporta con ese código) |

Los comandos que escriben en el tenant **simulan** salvo `--apply`; una simulación sale con `0` y lo
dice en la salida. `dfemu compare` sale con `1` si hay diferencias: es el comando que se usa como
verificación automática.

## 4. Diagnóstico

```bash
dfemu doctor            # entorno local: Python, paquete, CLI, contexto, espacio, corpus, escritura
dfemu doctor --online   # ademas una lectura minima del tenant (credenciales y permisos)
```

`[FALTA]` rompe el uso y hace que el comando salga con `1`; `[aviso]` es opcional (por ejemplo, no
tener `playwright-cli` si no va a usar `dfemu ui`). El informe no imprime el host del tenant, ni ids,
ni la clave.

Cuando algo falla con el tenant, el orden de comprobación es: `dfemu doctor --online`, luego
`dfemu reload APP --apply` (deja el estado final y la línea útil del log), y después el apartado 10
del banco de pruebas, que recoge los códigos ya vistos (`RELOADS-010`, `GENERIC ABORTED`, 401/403,
tareas deshabilitadas).

## 5. Reintentos y errores transitorios

Las **lecturas** (`GET`) se reintentan hasta `DFEMU_RETRIES` veces cuando el fallo parece pasajero:
timeout (`rc=124`), 429, 5xx, `RELOADS-010`, `GENERIC ABORTED`, `ECONNRESET`. La espera empieza en
`DFEMU_RETRY_BACKOFF` y se duplica. Las **escrituras no se reintentan nunca**: repetir un `PUT` de
grafo o un `POST` de recarga podría duplicar el efecto, y el repositorio prefiere un error visible a
un estado raro. Si una escritura falla por algo transitorio, se relanza el comando.

## 6. Actualización

Con el instalador, vuelve a ejecutarlo: descarga el wheel más reciente, lo verifica y lo instala sobre el
entorno de `~/.dfemu`. A mano:

```bash
pip install --upgrade dfemu-<nueva>-py3-none-any.whl
dfemu --version
dfemu doctor
```

Si `doctor` dice `paquete: codigo X, instalado Y`, hay dos instalaciones mezcladas: reinstale el wheel
o desinstale la copia antigua. El `CHANGELOG.md` dice qué cambia entre versiones; los cambios que
rompen se marcan en `### Cambiado` / `### Eliminado`.

## 7. Publicar una versión (mantenedores)

1. Suba la versión en `emulator/_version.py` (único sitio) y anote el cambio en `CHANGELOG.md` bajo
   el nuevo `## [X.Y.Z] - fecha`.
2. `python scripts/quality.py` en verde; `python scripts/test_coverage.py` deja el README al día y
   `python scripts/test_coverage.py --check --min 90` es la puerta que corre el CI (falla si la
   cobertura baja del piso de 90 %).
3. `python scripts/bundle_assets.py` copia al paquete las skills y docs que sirve el MCP (y la skill del
   plugin de Claude Code); `--check` es lo que corre `tests/test_assets.py`.
4. `python -m build && python -m twine check dist/*` (o deje que lo haga el CI del release).
5. Etiquete y empuje la etiqueta: `git tag vX.Y.Z && git push origin vX.Y.Z`.

El workflow `release.yml` comprueba que la etiqueta coincide con `_version.py`, construye sdist y
wheel, los prueba en un entorno limpio, publica el release de GitHub con las notas del CHANGELOG, el
wheel, los instaladores (`install.ps1`, `install.sh`, `uninstall.ps1`, `uninstall.sh`) y `checksums.txt`, y
—solo si el repositorio define `PUBLISH_TO_PYPI=true`— sube a PyPI solo el sdist y el wheel con *trusted publishing*.

## 8. Límites conocidos

- Impala, SFTP y Google Drive están en otro espacio: la app `emu_*` los usa con `LIB CONNECT TO '<Espacio>:<Conexión>'` o `lib://<Espacio>:<Conexión>/...`. El SFTP exige `//upload/` en la ruta (`docs/banco-de-pruebas/08-automate.md`).
- Lo escrito en Google Drive o en el SFTP no se puede borrar por API: usar nombres fijos con prefijo `emu_`.
- Las herramientas de interfaz están desactivadas salvo `DFEMU_MCP_ALLOW_UI=1` (`07-limitaciones-ui.md`).
- `DFEMU_LAB_SSH` en `dfemu.local.json` (host SSH de un laboratorio propio, opcional) permite que `scripts/e2e_produccion.py` compruebe tablas y archivos de solo lectura.
- El emulador no ejecuta nodos `script` ni `pivot`/`map-fields` sin datos medidos: ver el handoff.
- `dfemu compare` compara huellas (recuento, distintos, suma y primeras filas), no fila a fila.
- La batería contra el tenant escribe y tarda: va por tandas de 6 a 12 casos.
- `dfemu ui` depende de la pestaña del editor abierta en el Chrome del usuario.
- Instalado fuera del repositorio, `dfemu_docs_search`, `dfemu_battery_cases`, `dfemu_battery_run`,
  `dfemu_coverage` y `dfemu_docs_check` no están disponibles: necesitan `scripts/` y el espejo de `docs/`.

## 9. Orquestación

`dfemu task` programa, encadena, arranca y borra tareas de recarga con la API `scheduling` de Qlik. Solo actúa sobre apps `emu_` del espacio de pruebas, y una tarea no arranca si su script escribe en un archivo que no sea `emu_`. Ejemplo:

```
dfemu task schedule APP --name emu_diaria --recurrence "RRULE:FREQ=DAILY;BYHOUR=3;BYMINUTE=0;BYSECOND=0" --timezone America/Bogota --enable --apply
dfemu task chain OTRA_APP --name emu_despues --after ID_TAREA --on succeeded --enable --apply
dfemu task runs ID_TAREA
dfemu task enable ID_TAREA --apply   # una tarea deshabilitada no se puede arrancar
```

Sin `--apply` solo simula. Detalles y trampas (tareas deshabilitadas, destinos de Google Drive) en el apartado 10 ter del documento de hallazgos.

`dfemu reload APP` recarga una app `emu_` (acepta el id o el nombre del flujo) y sigue el estado `QUEUED → RELOADING → SUCCEEDED/FAILED`, mostrando la línea útil del log cuando falla. Igual que el resto, simula sin `--apply`.
