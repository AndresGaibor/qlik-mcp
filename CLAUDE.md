# dataflow-local: reglas del proyecto

Banco de pruebas para los Data Flows de Qlik Cloud (emulador, comparador, traductor de scripts). Lo medido contra el tenant está en `docs/banco-de-pruebas/01-hallazgos-api-qlik.md`; empezar por ahí, no repetir pruebas ya hechas. El punto de partida de una sesión nueva (estado, pendientes y entorno) está en `docs/banco-de-pruebas/06-handoff.md`.

## Seguridad (repositorio público)
- El tenant solo se escribe a través de `Bridge` y solo sobre objetos `emu_*` del espacio de pruebas. Nada que no empiece por `emu_` se modifica ni se borra. Las escrituras exigen `--apply`; sin él, simulan.
- Nunca imprimir ni guardar credenciales. No usar `qlik ... --verbose` (imprime el token). La API key vive solo en el contexto de la CLI; los secretos se piden con `getpass`, no por el chat ni por línea de comandos.
- Antes de cada `push`, buscar en lo que sale: claves/JWT, el host del tenant y los ids del espacio y de los flujos. **No se hace `push` sin que el usuario lo pida**; se commitea en local y se pregunta.
- `out/`, `dfemu.local.json`, `connections.local.json` y `.tools/` están ignorados por git y pueden contener datos reales. Los `samples/*.dfw` están desidentificados y no se pueden subir al tenant.

## Cómo trabajar
- Primero la prueba, luego el código. Comportamiento de Qlik: **medirlo en el tenant antes de afirmarlo**, y documentarlo en el apartado 9 quater. Una conclusión sacada de datos que ya venían ordenados fue falsa una vez (orden del `JOIN`).
- Si falta algo en el tenant, hacerlo por API o con el JSON del grafo; no pedirle al usuario que lo cree en la interfaz.
- La batería contra el tenant (`scripts/processor_battery.py`) escribe en el tenant y tarda: lanzarla por tandas de 6 a 12 casos y en segundo plano. Si el sistema la corta por memoria, limpiar (`dfemu cleanup --apply`) y no relanzarla sin que se pida. Errores transitorios del tenant (`RELOADS-010`, `GENERIC ABORTED`): reintentar el caso.
- Windows: la CLI de Qlik funciona con el binario firmado (ver `dfemu setup` y 10 bis); Git Bash no puede ejecutar el acceso directo de Chocolatey. Al escribir archivos con barras invertidas o saltos de línea dentro de cadenas, usar las herramientas de edición, no `python - <<EOF` con `\\n`: el escapado los corrompe.

## Calidad (lo que corre el CI, en un comando)

- `python scripts/quality.py` = `ruff check .` + `mypy` + la suite. Con `--fast`, solo lo estático. El utillaje se instala con `pip install -e .[dev]` (o `pip install -r requirements-dev.txt`).
- **Antes de dar algo por bueno**, las tres cosas en verde. `ruff` (config en `pyproject.toml`) busca defectos, no estilo: except ciego, `subprocess` sin `check`, archivo sin cerrar, `zip` de largos distintos, nombres que pisan funciones del módulo. `mypy` va en estrictez gradual (`check_untyped_defs`, `strict_equality`): lo que ya se puede exigir hoy, sin reescribir el emulador.
- Un error de tipo no es ruido: `Path.read_text(newline=...)` solo existe desde Python 3.13 y el repo soporta 3.11 y 3.12, así que `dfemu_script_set --path` reventaba (arreglado con `mcp._read_script`, con su regresión en `tests/test_mcp_edit.py`).
- El paquete `emulator/` está anotado del todo: ahí `disallow_untyped_defs` es obligatorio (`[[tool.mypy.overrides]]`), así que un `def` nuevo sin tipos falla el CI. Al añadir código, anótalo; si una firma no se puede tipar todavía, se deja fuera del override y se explica por qué en el propio módulo. `scripts/` va a su ritmo.
- Antes de anotar un parámetro, mirar lo que hace el cuerpo: `warn_unreachable` ya está activo y un `None` que se comprueba dentro (`if a is None`) demuestra que el tipo correcto era `float | None`, no `float`.
- La salida de texto del CLI va por `emulator/console.py` (`utf8_stdout()`), no por `sys.stdout.reconfigure` repartido por los módulos.
- **JSON que entra** (un `.dfw`, un volcado del navegador, la respuesta de la CLI) se lee con `emulator/jsonio.py`: comprueba la forma en el borde y devuelve ya tipado. `json.load` suelto devuelve `Any` y el error aparece tres funciones después.
- `warn_return_any` está activo: si una función promete `str`, no puede devolver `Any`. `disallow_untyped_defs` cubre todo `emulator/*` (`module = ["emulator.*"]`), así que un módulo nuevo queda exigido sin tocar la configuración.
- Todo mensaje que pueda traer el host, una URL o una clave pasa por `emulator/redact.py`
  (`redact.texto`), tanto en el CLI como en las respuestas del MCP: el `stderr` de la CLI de Qlik
  los trae y un error no es motivo para publicar el tenant.
- Una herramienta del MCP que escriba un grafo **guarda copia en `out/backups/` antes del `PUT`**
  (`Tools._backup`) y, si crea una app, la borra cuando falla el resto. `dfemu_script_set` valida
  con el servidor antes de subir: escribir sin validar deja la app rota.
- `python -m emulator` es el mismo CLI que `dfemu` (en Windows sin PATH es la vía corta). Los errores de entrada salen como `error: ...` con código 2 desde `cli.main`, no como traza.
- Reglas nuevas de `ruff` se añaden solo si hay código que las cumple; si algo no se puede cumplir (un `except` que debe ser ciego), se justifica con `# noqa: <regla> - motivo`.
- Para dudas de API de una librería (mypy, ruff, DuckDB, Playwright) se consulta la documentación con el MCP `context7` (`claude mcp list`), en vez de improvisar la configuración.

## Empaquetado y release

- **La versión vive en un solo sitio**: `emulator/_version.py`. `pyproject.toml` la lee (`dynamic = ["version"]`), `mcp.SERVER` la publica y `tests/test_release.py` comprueba que no se duplique. Al subir de versión, tocar ese archivo y añadir la sección en `CHANGELOG.md` (`scripts/changelog.py` la extrae para las notas del release).
- `dfemu doctor` es el diagnóstico de campo (Python, paquete, CLI, contexto, espacio, corpus, escritura; `--online` añade una lectura del tenant). Cuando alguien reporta un fallo, pedir esa salida antes de tocar código: nunca imprime el host ni la clave (`doctor._sin_host`).
- Una etiqueta `v*` dispara `.github/workflows/release.yml`: comprueba que la etiqueta coincide con `_version.py`, construye, prueba el wheel en un entorno limpio y crea el release con las notas. **Crear la etiqueta requiere que el usuario lo pida**, igual que un `push`.
- `python scripts/test_coverage.py --check --min 90` es la puerta de cobertura (92,1 % medido); el CI la corre en cada push, junto con `ruff` y `mypy`.
- El paquete no tiene dependencias de ejecución salvo DuckDB; el utillaje (ruff, mypy) va en el extra `dev` y en `requirements-dev.txt`. Dependabot (`dependabot.yml`) los mantiene al día semanalmente.
- Instalarlo fuera del repo (`pip install dfemu-X-py3-none-any.whl`) debe seguir funcionando: el wheel lleva `processors.json` y `py.typed` (lo verifica el job `wheel`). Lo que se documenta para el usuario final está en `docs/OPERACION.md` y `SECURITY.md`.

## Recetas aprendidas (detalle en los documentos)
- **`calculate-fields` por API**: un nodo nuevo sale `INVALID` (`POTENTIAL_STALE_EXPRESSION`); un `PUT` idéntico lo limpia y cada nivel encadenado necesita uno más. `Remote.push_graph` ya lo hace (tope `MAX_STALE_PUTS`).
- **Nodo `script`**: no se puede crear desde cero (el `schemaEntityId` lo crea la interfaz con rutas `POST` bloqueadas). Se reutiliza el de una copia con `dfemu script-node`; el script nuevo debe declarar la tabla de salida registrada en el nodo, o el servidor da `VALID` y falla al ejecutar. El emulador no ejecuta `script`: se verifica con `dfemu translate --compare`.
- **Descubrir la configuración JSON de un processor**: con `{}` el servidor responde `VALUE_MISSING_ON_REQUIRED_FIELD` con `parameters.attributePath`; rellenar y repetir. Ignora las claves desconocidas, pero un enum inválido lista sus valores. `unpivot` se crea así. Mejor aún: crear el nodo desde la interfaz (`dfemu ui add "Pivotar" --on ...`) y leerlo por API; `pivot`, `unpivot` y `script` salen sin pasos extra, y `emulator/processors.json` guarda tipo, puertos y configuración inicial de los 24 procesadores (`dfemu flow types`). `scripts/discover_config.py` automatiza el método; con el `type` y sin el objeto `xxxConfiguration` el servidor da un `500` sin detalle, y algunas variantes (`ROUND`, `FLOOR`, `CUT`...) dan `500` aunque se rellene todo: se descubren creando el nodo con `dfemu ui add` + `ui options/fill/apply` y leyéndolo con `dfemu flow node` (rellenar la lista de columnas una sola vez: es multiselección).
- **Subflows**: clonar copia sus subflows con ids nuevos; reescribir el `dataflowId` de cada nodo antes del `PUT` (`Remote._with_clone_subflows`, `--base-app`).
- **Fuentes**: el `entityId` de un nodo fuente es propio de cada flujo; un grafo nuevo solo puede reutilizar las fuentes del flujo base clonado. Para fuentes nuevas sin editor: copiar a un `emu_*` otro flujo del espacio que ya las tenga (`scripts/e2e_ventas.py --init` con `normalizacion` lo hace; `--escenario calidad` reutiliza ese clon); si no hay ninguno, registrarlas desde el editor (`dfemu ui add "Conjuntos de datos" --tab Fuentes`).
- **Import/export de `.dfw`**: las rutas son `v1/dataflow-apps/...`; el id del archivo subido a `temp-contents` viaja en una cabecera que `qlik raw` no muestra. No hace falta OAuth; la vía que se usa es clonar y reemplazar el grafo.
- **El validador del servidor es de sintaxis, no de datos**: medido el 2026-11-30, `v1/apps/validatescript` devuelve `Errors: 0` para `LOAD ;` y `LOAD * FROM [no-existe.csv];`, y `Errors: 1` para `( esto no es qlik`. Un script que valida puede fallar al recargar.
- **El oráculo recarga el CSV escrito**: en Qlik un archivo no tiene `NULL`; una celda vacía es un valor (`''`). La huella local se mide igual. Orden y formato se comparan en las 8 primeras filas, salvo `HASH_DATA` (no usa `md5`) y los joins (su orden no es reproducible: se comparan por contenido).
- **Leer y editar flujos con poco contexto**: `dfemu flow show|node|add|set|rm|restore` (detalle en `docs/banco-de-pruebas/03-control-de-flujos.md`). Usa la sesión de Chrome vía `playwright-cli`, sin API key; escribe solo `emu_*` o los nombres de `allow_flows` en `dfemu.local.json`, con `--apply` y copia previa en `out/backups/`. Preferirlo a pulsar la interfaz (cada captura cuesta ~1500 tokens). Para manejar el editor abierto en Chrome (renombrar, mover, conectar, configurar el panel, script, vista previa): `dfemu ui ...`, sin recargar la pestaña y sin escribir por API mientras esté abierta (`docs/banco-de-pruebas/04-control-de-chrome.md`; instalación: `python scripts/browser_setup.py`).
- **Tareas**: `dfemu task`; una tarea deshabilitada no se puede arrancar (`CHO-012`); solo arranca si todo `STORE` del script escribe en un archivo `emu_*`.

- **CodeRabbit** (si el App está instalado en la cuenta, ver `.coderabbit.yaml`) revisa los pull requests de este repositorio. Tras abrir o actualizar un PR, comenta `@coderabbitai review` y espera el check `CodeRabbit`; aplica cada hallazgo o responde por qué no aplica. Sin el App instalado ese check no aparece y las reglas siguen siendo la puerta local: `python scripts/quality.py`.
