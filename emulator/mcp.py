"""Servidor MCP (stdio) de dfemu: expone el banco de pruebas a un asistente.

Sin dependencias nuevas: JSON-RPC 2.0 con un mensaje por linea sobre stdin/stdout,
el transporte que define MCP para stdio.

El permiso lo aplica el servidor, no el asistente. Cada herramienta declara su riesgo:

| riesgo        | por defecto | como cambiarlo                                    |
|---------------|-------------|---------------------------------------------------|
| `local`       | permitido   | no toca el tenant                                 |
| `read`        | permitido   | —                                                 |
| `write`       | permitido   | `DFEMU_MCP_ALLOW_WRITE=0`                         |
| `execute`     | permitido   | `DFEMU_MCP_ALLOW_EXECUTE=0`; exige `confirm=true`  |
| `destructive` | bloqueado   | `DFEMU_MCP_ALLOW_DESTRUCTIVE=1`; exige `confirm`   |
| `ui`          | bloqueado   | `DFEMU_MCP_ALLOW_UI=1` (interfaz web de Qlik Cloud) |

Ademas, toda escritura se limita a objetos `emu_*`: el nombre se comprueba en el
servidor antes de tocar el tenant. Cada llamada deja una linea en
`<estado>/audit.jsonl` con herramienta, riesgo, resultado y duracion; nunca los
argumentos, para no filtrar credenciales ni datos.
"""
from __future__ import annotations

import contextlib
import csv
import json
import os
import re
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TextIO

from . import __version__, diagnose, jsonio, knowledge, policy, redact
from .bridge import SANDBOX_SPACE_ID, BridgeError
from .jobs import DEFAULT_PAUSE_MS, Jobs, leer_llamadas

PROTOCOL = "2025-06-18"
SERVER = {"name": "dfemu", "version": __version__}
RUN_TERMINAL = ("finished", "finished with warnings", "failed", "must stop", "exceeded limit", "stopped",
                "canceled", "cancelled", "success", "completed")
# estados de run que son un fallo: se pide el log de debug y se diagnostica (docs: enum de `status`)
RUN_FAILED = ("failed", "must stop", "exceeded limit")


def _error_de_run(error: object) -> str:
    """Un error de run en una línea: `code - title - message - detail` si existen; si no, el objeto tal cual."""
    if isinstance(error, dict):
        partes = [str(error[k]) for k in ("code", "title", "message", "detail") if error.get(k)]
        if partes:
            return redact.texto(" - ".join(partes), limite=400)
    return redact.texto(json.dumps(error, ensure_ascii=False), limite=400)


# id de app: 24 caracteres (formato clasico) o UUID (el que usa el tenant de pruebas)
_ID_DE_APP = re.compile(r"(?:[0-9a-f]{24}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")
RISK_ENV = {"write": "DFEMU_MCP_ALLOW_WRITE", "execute": "DFEMU_MCP_ALLOW_EXECUTE",
            "destructive": "DFEMU_MCP_ALLOW_DESTRUCTIVE", "ui": "DFEMU_MCP_ALLOW_UI"}
# processors cuyo `schemaEntityId` solo crea la interfaz: sin ella no se pueden crear por API
UI_ONLY_PROCESSORS = frozenset({"pivot", "script"})


def _app_id(it: dict[str, Any]) -> str:
    return str(it.get("resourceId") or it.get("id") or "")


def _origen_duck(ruta: Path, ext: str) -> str:
    funcion = "read_parquet" if ext == ".parquet" else "read_csv_auto"
    ruta_sql = str(ruta).replace("'", "''")
    return f"{funcion}('{ruta_sql}')"


def _escribir_csv(destino: Path, columnas: list[str], datos: list[list[object]]) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("w", encoding="utf-8", newline="") as f:
        escritor = csv.writer(f)
        escritor.writerow(columnas)
        escritor.writerows([["" if v is None else v for v in fila] for fila in datos])


class Denied(Exception):
    """La herramienta existe pero el servidor no la autoriza tal como se llamó."""


class Failed(Exception):
    """La herramienta se autoriza pero falló al ejecutarse."""


def _root() -> Path:
    return Path(__file__).resolve().parent.parent


GUIDE = {
    "overview": (
        "dfemu es el banco de pruebas de los Data Flows de Qlik Cloud: emulador local (DuckDB), traductor de\n"
        "script y comparador contra el tenant. Con este servidor MCP puedes, en orden:\n"
        "Orden de trabajo: 1. `dfemu_knowledge_search` (lo ya aprendido); 2. `dfemu_inventory` (espacios, flujos,\n"
        "apps y automatizaciones); 3. la herramienta de la zona (`dfemu_flow_*`, `dfemu_app_*`, `dfemu_automation_*`,\n"
        "`dfemu_connection_*`, `dfemu_file_*`, `dfemu_batch_*`); 4. `dfemu_knowledge_add` al aprender algo nuevo.\n"
        "Escritura solo en los espacios y prefijos de dfemu.local.json (por defecto sandbox y emu_). Las conexiones\n"
        "no se crean desde aqui. La interfaz web es opcional (DFEMU_MCP_ALLOW_UI=1). Modos: dataflow, script,\n"
        "automate, conexiones, impala, archivos, lotes, conocimiento, interfaz, usuario, docs, battery."
    ),
    "dataflow": (
        "Ciclo de un Data Flow:\n"
        "- `dfemu_flow_build` construye un flujo entero desde una spec (fuentes, pasos y destino) y sube el grafo\n"
        "  con un solo PUT; `dfemu_flow_create` es la version de una fuente. Ambos validan la politica antes.\n"
        "- `dfemu_flow_get` / `dfemu_flow_list` leen el grafo y los flujos visibles; `dfemu_flow_add_node`,\n"
        "  `dfemu_flow_set_node`, `dfemu_flow_add_source` y `dfemu_flow_remove_node` editan el grafo de un flujo escribible.\n"
        "- `dfemu_app_reload` recarga un flujo o app escribible (exige confirm=true) y devuelve el resumen.\n"
        "- nodo `script` dentro del flujo: `dfemu_flow_script_get` lee el script; `dfemu_flow_script_set` lo valida\n"
        "  con el servidor antes de subirlo. El nodo no se crea desde cero (su schemaEntityId solo lo crea la\n"
        "  interfaz): `dfemu_flow_from_script_template` clona una plantilla con nodo script y cambia su script.\n"
        "- `subflow` queda VALID; `map-fields` exige la entrada LOOKUP conectada; `pivot` y `script` piden el\n"
        "  schemaEntityId de la interfaz. Lo que no este medido en `dfemu_processors`, no lo afirmes."
    ),
    "script": (
        "Qlik script:\n"
        "- `dfemu_script_translate` traduce un script de Qlik a SQL de DuckDB y explica que no entiende.\n"
        "- `dfemu_app_create` crea una app de script (valida el script antes; si falla, no crea nada).\n"
        "- `dfemu_script_get` / `dfemu_script_set` / `dfemu_script_validate` leen y escriben el script de una app\n"
        "  o flujo. El validador del servidor es de sintaxis, no de datos: un script que valida puede fallar al recargar.\n"
        "- `dfemu_app_data_model` (tablas) y `dfemu_app_eval` (expresion) leen una app ya cargada.\n"
        "- el inventario de constructs del corpus esta en docs/banco-de-pruebas/05-cobertura-script.md."
    ),
    "automate": (
        "Qlik Automate (ruta vigente `workflows/automations`; la CLI antepone `/api`):\n"
        "- `dfemu_automation_list` lista las automatizaciones visibles (marca las escribibles).\n"
        "- antes de crear una, lee una existente con `dfemu_automation_show` y copia su forma de `workspace`.\n"
        "- `dfemu_automation_create` / `dfemu_automation_update` aceptan `workspace` como objeto o `workspace_file`.\n"
        "- `dfemu_automation_template` crea una automatizacion desde `script_reload`, `dataflow_reload`, `dataflow_retarget` o `impala_writer`.\n"
        "- un run no recibe inputs: fija los parametros `p_<clave>` con `dfemu_automation_set_params` y luego `dfemu_automation_run`.\n"
        "- `dfemu_automation_copy` y `dfemu_automation_delete` solo sobre objetos escribibles.\n"
        "- `dfemu_task_schedule` programa una tarea; una tarea deshabilitada no se puede arrancar."
    ),
    "docs": (
        "Documentacion: `dfemu_docs_search` busca texto en el corpus descargado de help.qlik.com\n"
        "(docs/, docs/Automate/). `python scripts/docsync.py --check` comprueba que no falte ninguna pagina;\n"
        "`--pull` la vuelve a descargar y actualiza docs/manifest.json con su sha256."
    ),
    "conexiones": (
        "Conexiones: solo se usan, nunca se crean desde dfemu.\n"
        "- `dfemu_connection_list {space?, type?, query?}` lista las existentes con su `reference` (sin secretos).\n"
        "- usa esa `reference` tal cual (`lib://Espacio:DataFiles/` o `LIB CONNECT TO 'Espacio:Nombre';`).\n"
        "- si falta una, `dfemu_connection_request` guia al usuario: las credenciales las escribe el en la interfaz;\n"
        "  nunca las pidas ni las pegues en el chat. Luego verifica con `dfemu_connection_list`.\n"
        "- la forma de referencia de conexiones personales y de base de datos aun no esta medida: registrala con\n"
        "  `dfemu_knowledge_add` la primera vez que la uses."
    ),
    "impala": (
        "Impala por script (escribir y leer sin escribir Qlik a mano):\n"
        "- la conexion la crea el usuario: `dfemu_connection_list` busca su `reference` y, si no existe,\n"
        "  `dfemu_connection_request` guia al usuario. Nunca la inventes.\n"
        "- `dfemu_impala_script {kind: writer, connection, table, source, mode, batch_rows}` genera el script que\n"
        "  carga un archivo lib:// y lo escribe en una tabla `emu_*` (todas las columnas STRING, por lotes).\n"
        "  Pasalo a una app con `dfemu_app_create` o `dfemu_script_set` y recargala con `dfemu_app_reload`.\n"
        "- `kind: reader {connection, sql, store_to?}` ejecuta un SELECT o WITH; `store_to` guarda el resultado en\n"
        "  un archivo lib:// `emu_*`. `kind: drop {connection, table}` borra una tabla `emu_*`.\n"
        "- la tabla lleva un prefijo permitido (emu_ por defecto). El script se comprueba con `policy.check_sql`\n"
        "  antes de subirse; una tabla por variable (Automate) lleva guarda en tiempo de ejecucion."
    ),
    "archivos": (
        "Archivos (DataFiles del espacio):\n"
        "- `dfemu_file_list {space?, folder?, pattern?}` lista; solo la conexion DataFiles tiene listado por API.\n"
        "- `dfemu_file_download {file? | lib? | connection+sql?, format?, max_rows?, confirm=true}` exporta a\n"
        "  out/downloads/ (csv o parquet). La API no da los bytes de un DataFile: el motor recarga una app\n"
        "  auxiliar `emu_dl_export` y exporta lo que lee (formatos numéricos y fechas son los de Qlik). Límite\n"
        "  de filas: DFEMU_MAX_EXPORT_ROWS (200000).\n"
        "- `dfemu_file_upload {path, name?, space?, overwrite?}` sube un CSV, Parquet, QVD, TXT o JSON a DataFiles.\n"
        "  Sin `overwrite` no reemplaza un archivo existente.\n"
        "- `dfemu_file_preview {path, rows?, to_csv?}` muestra columnas y filas de un .qvd, .csv, .tsv o .parquet.\n"
        "  El emulador no lee QVD como fuente: solo se previsualiza."
    ),
    "lotes": (
        "Lotes en segundo plano (cientos de objetos):\n"
        "- `dfemu_batch_start {calls | calls_file, stop_on_error?, pause_ms?}` valida todo antes de arrancar\n"
        "  (1-5000 llamadas; herramientas `execute`/`destructive` exigen confirm=true en sus args).\n"
        "- `dfemu_batch_status {job}` cuenta ok/fallos; `dfemu_batch_retry {job}` relanza solo lo fallido;\n"
        "  `dfemu_batch_cancel {job}` para entre llamadas; `dfemu_batch_list` muestra los ultimos.\n"
        "- no lances mas de 500 sin avisar al usuario; deja `pause_ms` para no saturar el tenant.\n"
        "- los lotes no pueden usar la interfaz ni lanzar otros lotes."
    ),
    "conocimiento": (
        "Conocimiento propio: se guarda local (.dfemu-mcp/knowledge/, ignorado por git).\n"
        "- `dfemu_knowledge_search {query?, kind?, topic?}` antes de empezar; sin query, las ultimas entradas.\n"
        "- `dfemu_knowledge_add {kind, topic, title, body, fixes?}` al aprender algo; `fixes=<firma>` cuando un\n"
        "  error recurrente ya tiene solucion (la firma sale en el texto del error).\n"
        "- `dfemu_knowledge_promote {ids}` pasa a la skill qlik-aprendido, redactado. Revisa el diff; no commitees\n"
        "  ni hagas push sin que el usuario lo pida."
    ),
    "interfaz": (
        "Interfaz web (opcional, apagada por defecto: DFEMU_MCP_ALLOW_UI=1 y Chrome atado con playwright-cli).\n"
        "- `dfemu_ui_status` dice si esta activa, si hay sesion y que flujo esta abierto (sin host).\n"
        "- `dfemu_ui {command}` ejecuta una accion de uictl; las que cambian el flujo se niegan si la app no es escribible.\n"
        "- `dfemu_ui_open {flow}` navega al flujo; si no se puede, pide al usuario que lo abra.\n"
        "- la API va siempre primero: usa la interfaz solo si la herramienta lo pide."
    ),
    "usuario": (
        "Cuando parar y preguntar (la respuesta `ACCION DEL USUARIO NECESARIA` se transmite tal cual):\n"
        "- crear una conexion, cambiar credenciales o escribir fuera de write_spaces/write_prefixes;\n"
        "- activar borrado o la interfaz; una accion de un clic en la interfaz;\n"
        "- una decision de diseño: usa `dfemu_ask_user {question, options?}`.\n"
        "Nunca se piden credenciales ni se pegan en el chat."
    ),
    "battery": (
        "Bateria de processors: cada caso es fuente -> processor(es) -> destino, se ejecuta en el emulador y en\n"
        "el tenant, y se comparan contenido y las primeras filas. `dfemu_battery_cases` lista los casos;\n"
        "`dfemu_battery_run` mide uno contra el tenant (exige `confirm=true` y escribe objetos emu_ temporales)."
    ),
}


USER_ACTION = "ACCION DEL USUARIO NECESARIA"  # respuesta que el asistente debe transmitir tal cual al usuario


def _read_script(path: str) -> str:
    """Lee el .qvs tal cual esta en disco: `newline=""` conserva los CRLF que guardo el editor.

    `Path.read_text` no admite `newline` antes de Python 3.13 y el repo soporta 3.11 y 3.12.
    """
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def _text(s: str) -> dict:
    return {"content": [{"type": "text", "text": s}]}


_FORMATOS = frozenset({".qvd", ".csv", ".txt", ".tsv", ".parquet"})


def _script_de(nodo: dict[str, Any]) -> str:
    cfg = ((nodo.get("component") or {}).get("properties") or {}).get("configuration") or {}
    return str(cfg.get("script") or "")


def _nodos_script(graph: dict[str, Any], node: str) -> list[dict[str, Any]]:
    nodos = [n for n in graph.get("nodes") or [] if (n.get("component") or {}).get("type") == "script"]
    return [n for n in nodos if node in (n.get("id"), n.get("label"))] if node else nodos


def _humano(n: object) -> str:
    if not isinstance(n, int | float):
        return "tamaño desconocido"
    valor = float(n)
    for unidad in ("B", "KB", "MB", "GB"):
        if valor < 1024 or unidad == "GB":
            return f"{valor:.0f} {unidad}" if unidad == "B" else f"{valor:.1f} {unidad}"
        valor /= 1024
    return f"{valor} B"


def _celda(v: object) -> str:
    return "" if v is None else str(v)[:40]


class Tools:
    """Implementaciones. `remote_factory` permite inyectar un doble en las pruebas."""

    def __init__(self, root: Path | None = None, remote_factory: Callable[[bool], Any] | None = None,
                 bridge_factory: Callable[[bool], Any] | None = None, env: dict[str, str] | None = None) -> None:
        self.root = Path(root) if root else _root()
        self.env = dict(os.environ if env is None else env)
        self._remote_factory = remote_factory
        self._bridge_factory = bridge_factory
        self.on_progress: Callable[[str], None] | None = None  # el servidor lo conecta a notifications/progress
        self.ask_user: Callable[[str, dict], dict | None] | None = None  # el servidor lo conecta por llamada
        self.state_dir: Path = self.root / ".dfemu-mcp"  # el servidor lo iguala al suyo
        self.jobs: Jobs | None = None  # el servidor lo crea y lo asigna
        self._bridges: dict[bool, object] = {}
        self._remotes: dict[bool, object] = {}

    def fork(self) -> Tools:
        """Otra instancia con la misma raiz, fabricas y entorno, sin progreso ni preguntas: para los lotes."""
        hijo = Tools(self.root, self._remote_factory, self._bridge_factory, self.env)
        hijo.state_dir = self.state_dir
        return hijo

    def _ask(self, message: str, props: dict, required: list[str]) -> dict | None:
        """Pregunta al usuario por elicitacion. Devuelve `content` solo si acepta; nunca pide credenciales."""
        if not callable(self.ask_user):
            return None
        res = self.ask_user(message, _schema(props, required))
        if not res or res.get("action") != "accept":
            return None
        content = res.get("content")
        return content if isinstance(content, dict) else None

    # ----- infraestructura -----
    def _progress(self, msg: str) -> None:
        if callable(self.on_progress):
            self.on_progress(str(msg))

    def bridge(self, apply: bool) -> Any:
        apply = apply and self.env.get("DFEMU_MCP_APPLY", "1") != "0"  # simulacro global
        if apply not in self._bridges:
            if self._bridge_factory:
                b = self._bridge_factory(apply)
            else:
                from . import bridge

                b = bridge.Bridge(apply=apply)
            self._bridges[apply] = b
        return self._bridges[apply]

    def remote(self, apply: bool = False) -> Any:
        if apply not in self._remotes:
            if self._remote_factory:
                r = self._remote_factory(apply)
            else:
                from .remote import Remote

                r = Remote(self.bridge(apply))
            self._remotes[apply] = r
        return self._remotes[apply]

    def _check_write(self, name: str, space_id: str, what: str) -> None:
        """La lista de permitidos (policy) decide si se puede escribir; un rechazo es `Denied`."""
        try:
            policy.check(name, space_id, what)
        except policy.SafetyError as e:
            raise Denied(str(e)) from e

    def _attrs_de_app(self, app_id: str) -> dict[str, Any]:
        """Atributos de una app por id (`v1/apps/{id}`); el espacio vacío solo sirve para lecturas."""
        attrs: dict[str, Any] = (self.bridge(False).get(f"v1/apps/{app_id}") or {}).get("attributes") or {}
        return attrs

    def _flow(self, name: str) -> Any:
        """El flujo por nombre exacto o por id (24 caracteres o UUID, que es lo que usa el tenant).

        Por id no se busca en el listado: `v1/items` se corta en 100 y el flujo puede no estar.
        La referencia lleva el nombre y el espacio reales (`space_id`), que decide la lista de permitidos.
        """
        if _ID_DE_APP.fullmatch(name or ""):
            return self._app(name)
        try:
            return self.remote(False).find(name)  # por nombre: el listado general se trunca
        except Exception as e:
            raise Failed(str(e)) from e

    def _app(self, ref: str) -> Any:
        """App (de script o Data Flow) por nombre exacto o por id, con su espacio: `name`, `app_id`, `space_id`."""
        if _ID_DE_APP.fullmatch(ref or ""):
            attrs = self._attrs_de_app(ref)
            return SimpleNamespace(name=str(attrs.get("name") or ref), app_id=ref,
                                   space_id=str(attrs.get("spaceId") or ""))
        try:
            return self.remote(False).find_app(ref)
        except Exception as e:
            raise Failed(str(e)) from e

    # ----- lectura -----
    def guide(self, mode: str = "overview") -> str:
        if mode not in GUIDE:
            raise Failed(f"modo desconocido `{mode}`; usa uno de: {', '.join(GUIDE)}")
        return GUIDE[mode]

    def status(self) -> str:
        flows, files, autos = self.remote(False).list_emu()
        lines = ["objetos emu_ en los espacios permitidos", "", "flujos:"]
        lines += [f"- {f.name} ({f.app_id})" for f in flows] or ["- (ninguno)"]
        lines += ["", "archivos:"] + ([f"- {n}" for n in files] or ["- (ninguno)"])
        lines += ["", f"automatizaciones: {len(autos)}"]
        lines += [f"- {a['name']} ({a['id']})" for a in autos] or ["- (ninguna)"]
        return "\n".join(lines)

    def flow_list(self, space: str = "") -> str:
        remote = self.remote(False)
        refs = remote.list_dataflows(remote.space_id(space))
        escribibles = [f for f in refs if policy.load().writable(f.name, f.space_id)]
        lines = [f"{len(refs)} flujos visibles; {len(escribibles)} escribibles por la lista de permitidos", ""]
        lines += [f"- {f.name} ({f.app_id}) [escribible]" for f in escribibles] or ["- (ninguno escribible)"]
        return "\n".join(lines)

    def flow_get(self, flow: str, format: str = "summary") -> str:
        ref = self._flow(flow)
        dump = self.remote(False).pull(ref.app_id)
        graph = (dump.get("dataflow") or {}).get("graph") or dump.get("graph") or {}
        if format == "graph":
            return json.dumps(dump, ensure_ascii=False, indent=1)
        nodes = graph.get("nodes") or []
        lines = [f"{ref.name} ({ref.app_id})", f"nodos: {len(nodes)}", ""]
        for n in nodes:
            c = n.get("component") or {}
            props = c.get("properties") or {}
            name = props.get("processorType") or props.get("type") or c.get("type")
            lines.append(f"- {n.get('label') or name}: {c.get('type')} ({name})")
        return "\n".join(lines)

    def processors(self) -> str:
        cat = json.loads((self.root / "emulator" / "processors.json").read_text(encoding="utf-8"))
        types = sorted(cat)
        cases_file = self.root / "scripts" / "processor_battery_cases.json"
        cases = json.loads(cases_file.read_text(encoding="utf-8")) if cases_file.exists() else {}
        covered = set()
        for cfg in cases.values():
            if isinstance(cfg, dict) and cfg.get("type"):
                covered.add(cfg["type"])
        lines = [f"catalogo: {len(types)} processors; casos de bateria: {len(cases)}", ""]
        for t in types:
            lines.append(f"- {t}: {'con caso medido' if t in covered else 'sin caso'}")
        return "\n".join(lines)

    def script_translate(self, qvs: str = "", path: str = "") -> str:
        from . import script as sc

        if path:
            text = Path(path).read_text(encoding="utf-8")
        elif qvs:
            text = qvs
        else:
            raise Failed("pasa `qvs` con el script o `path` con el archivo")
        sql, reasons = sc.translate(text, str(self.root / "data" / "practica"))
        if sql is None:
            return "no se pudo traducir:\n" + "\n".join(f"- {r}" for r in reasons)
        head = f"SQL de DuckDB ({len(sql.splitlines())} lineas):\n\n{sql}"
        return head + ("\n\nsin traducir:\n" + "\n".join(f"- {r}" for r in reasons) if reasons else "")

    def docs_search(self, query: str, limit: int = 20) -> str:
        if not query.strip():
            raise Failed("`query` no puede ir vacio")
        hits: list[str] = []
        total = 0
        for p in sorted((self.root / "docs").rglob("*.md")):
            try:
                for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if query.lower() in line.lower():
                        total += 1
                        if len(hits) < max(1, min(limit, 100)):
                            hits.append(f"{p.relative_to(self.root).as_posix()}:{i}: {line.strip()[:180]}")
            except OSError:
                continue
        if not hits:
            return f"sin coincidencias para `{query}` en docs/"
        return f"{total} coincidencias (mostrando {len(hits)}):\n\n" + "\n".join(hits)

    def battery_cases(self) -> str:
        f = self.root / "scripts" / "processor_battery_cases.json"
        cases = json.loads(f.read_text(encoding="utf-8"))
        lines = [f"{len(cases)} casos", ""]
        for name, (ctype, cfg) in cases.items():
            ptype = cfg.get("type") if isinstance(cfg, dict) else "cadena"
            lines.append(f"- {name} ({ctype}: {ptype})")
        return "\n".join(lines)

    # ----- escritura -----
    def flow_push(self, base: str, name: str, graph: dict | None = None, graph_file: str = "") -> str:
        if graph is None:
            if not graph_file:
                raise Failed("pasa `graph` o `graph_file` con el .dfw")
            graph = json.loads(Path(graph_file).read_text(encoding="utf-8"))
        if "dataflow" in graph:
            graph = graph["dataflow"]["graph"]
        elif "graph" in graph:
            graph = graph["graph"]
        ref = self._flow(base)
        self._check_write(name, SANDBOX_SPACE_ID, "el flujo")
        remote = self.remote(True)
        clone = remote.clone(ref.app_id, name, SANDBOX_SPACE_ID)
        try:
            res = remote.push_graph(clone, graph)
        finally:
            remote.discard(clone.app_id)
        status = res.validity.get("status")
        codes = [v.get("code") for v in res.validity.get("nodesConstraintViolations") or []]
        return f"{name}: {status}" + (f" {codes}" if codes else "") + f"\nnodos: {len(graph.get('nodes') or [])}"

    def automation_create(self, name: str, description: str = "", space: str = "",
                          workspace: dict[str, Any] | None = None, workspace_file: str = "") -> str:
        from . import automate

        if workspace_file:
            if workspace is not None:
                raise Failed("pasa `workspace` o `workspace_file`, no ambos")
            workspace = jsonio.read_object(workspace_file)
        space_id = self.remote(False).space_id(space)
        self._check_write(name, space_id, "el nombre de la automatizacion")
        a = automate.new(self.bridge(True), name, workspace, description, space_id)
        return f"automatizacion creada: {a.get('name')} ({a.get('id')})"

    def automation_set_enabled(self, automation: str, enabled: bool = True) -> str:
        from . import automate

        a = (automate.enable if enabled else automate.disable)(self.bridge(True), automation)
        return f"{a.get('name')}: {'habilitada' if enabled else 'deshabilitada'}"

    def automation_template(self, template: str, name: str, params: dict[str, Any],
                            space: str = "", script_template: str = "") -> str:
        from . import automate, automate_templates

        if not all(isinstance(v, str) for v in params.values()):
            raise Failed("`params`: todos los valores deben ser texto")
        steps = automate_templates.plantilla(template, params, script_template)
        space_id = self.remote(False).space_id(space)
        self._check_write(name, space_id, "el nombre de la automatizacion")
        a = automate.new(self.bridge(True), name, automate_templates.build_workspace(steps), "", space_id)
        return f"automatizacion creada: {a.get('name')} ({a.get('id')}) desde la plantilla {template}"

    def automation_set_params(self, automation: str, params: dict[str, Any]) -> str:
        from . import automate_templates

        if not all(isinstance(v, str) for v in params.values()):
            raise Failed("`params`: todos los valores deben ser texto")
        a = automate_templates.set_params(self.bridge(True), automation, params)
        return f"{a.get('name')}: parametros fijados ({', '.join(sorted(params)) or 'ninguno'})"

    # ----- ejecucion y borrado -----
    def automation_run(self, automation: str, context: str = "api", wait: bool = True,
                       timeout: float = 300) -> str:
        from . import automate

        b = self.bridge(True)
        r = automate.run(b, automation, context)
        rid = r.get("id")
        if not wait or not rid:
            return f"ejecucion lanzada: {rid} ({r.get('status')})"
        deadline = time.monotonic() + float(timeout)
        seen: list[str] = []
        while True:
            runs = automate.runs(b, automation) or []
            cur = next((x for x in runs if x.get("id") == rid), runs[0] if runs else {})
            status = str(cur.get("status") or "").lower().replace("_", " ")
            if not seen or seen[-1] != status:
                seen.append(status)
                self._progress(f"{automation}: {status}")
            if status in RUN_TERMINAL or time.monotonic() >= deadline:
                break
            time.sleep(2)
        resumen = f"ejecucion {rid}: {' / '.join(seen) or 'sin estado'}"
        if status in RUN_FAILED:
            return resumen + "\n" + self._run_fallido(b, automation, rid)
        return resumen

    def _run_fallido(self, b: Any, automation: str, rid: str) -> str:
        """Error del run, primeras líneas del log de debug y diagnóstico (todo redactado)."""
        from . import automate

        errores = [f"error del run: {_error_de_run(e)}"
                   for e in automate.run_get(b, automation, rid).get("error") or []]
        lineas = list(errores) or ["error del run: ninguno en la respuesta"]
        redactadas: list[str] = []
        try:
            debug = automate.run_debug(b, automation, rid)
        except BridgeError as e:
            lineas.append(f"debug: no disponible ({redact.texto(e)})")
        else:
            if debug:
                redactadas = [redact.texto(linea, limite=500) for linea in str(debug["log"]).splitlines()]
                lineas.append("debug (primeras 15 lineas):")
                lineas.extend(redactadas[:15])
            else:
                lineas.append("debug: sin log (la API responde 404 para este run)")
        diagnosticos = diagnose.diagnose("\n".join([*errores, *redactadas]))
        if any(d.necesita_usuario for d in diagnosticos):
            pregunta = next(d.pregunta for d in diagnosticos if d.necesita_usuario)
            lineas.insert(0, f"{USER_ACTION}: {pregunta}")
        lineas.extend(f"diagnostico: {d.causa}. arreglo: {d.arreglo}" for d in diagnosticos)
        return "\n".join(lineas)

    def automation_runs(self, automation: str) -> str:
        from . import automate

        rows = automate.runs(self.bridge(False), automation)
        if not rows:
            return "sin ejecuciones"
        return "\n".join(f"- {r.get('id')} {r.get('status')} {r.get('startedAt', '')}" for r in rows)

    def battery_run(self, case: str) -> str:
        sys.path.insert(0, str(self.root / "scripts"))
        try:
            import processor_battery as pb
        except ImportError as e:  # pragma: no cover - depende del arbol
            raise Failed(f"no se pudo importar la bateria: {e}") from e
        if case not in pb.CASES:
            raise Failed(f"caso desconocido `{case}`")
        b = pb.bridge.Bridge(apply=True)
        r = pb.Remote(b)
        status, detail = pb.run_case(case, b, r, pb.base_entity(r), str(self.root / "data" / "practica"),
                                     str(self.root / "out" / "battery"))
        return f"{case}: {status} {detail}".strip()

    def app_reload(self, app: str, timeout: float = 180, wait: bool = True) -> str:
        from . import reload

        ref = self._app(app)
        self._check_write(ref.name, ref.space_id, "la app a recargar")
        r = reload.run(self.bridge(True), ref.app_id, wait_for=wait, timeout=float(timeout))
        texto = f"{ref.name}: " + reload.summary(r)
        if r.get("status") != "FAILED":
            return texto
        # el log del motor trae la causa (conexion, archivo, sintaxis): se diagnostica como un error de herramienta
        diagnosticos = diagnose.diagnose(redact.texto(r.get("log") or "", limite=4000))
        acciones = [f"{USER_ACTION}: {d.pregunta}" for d in diagnosticos if d.necesita_usuario]
        return "\n".join([*acciones, texto, *_lineas_diagnostico(diagnosticos)])

    # ----- edicion de grafos por API (sin navegador) -----
    def _graph_of(self, flow: str, escribir: bool = True) -> tuple[Any, dict, dict]:
        """Flujo + su volcado + el grafo; si `escribir`, comprueba la política antes de tocar nada."""
        ref = self._flow(flow)
        if escribir:
            self._check_write(ref.name, ref.space_id, "el flujo a editar")
        dump = self.remote(False).pull(ref.app_id)
        graph = (dump.get("dataflow") or {}).get("graph") or {}
        if not graph:
            raise Failed(f"`{ref.name}` no tiene grafo legible")
        return ref, dump, graph

    def _backup(self, nombre: str, dump: dict) -> str:
        """Copia del flujo antes de escribir, en `out/backups/`: deshacer es leer ese archivo."""
        out = self.root / "out" / "backups"
        out.mkdir(parents=True, exist_ok=True)
        seguro = re.sub(r"[^A-Za-z0-9_-]+", "_", nombre)
        path = out / f"{seguro}-{time.strftime('%Y%m%d-%H%M%S')}.json"
        path.write_text(json.dumps(dump, ensure_ascii=False, indent=1), encoding="utf-8")
        return path.relative_to(self.root).as_posix()

    def _push(self, ref: Any, dump: dict, graph: dict, nota: str = "") -> str:
        from .remote import Clone

        copia = self._backup(ref.name, dump)
        res = self.remote(True).push_graph(Clone(ref.app_id, dump["dataflowId"], ref.name), graph)
        status = res.validity.get("status")
        codes = [v.get("code") for v in res.validity.get("nodesConstraintViolations") or []]
        line = f"{ref.name}: {status}" + (f" {codes}" if codes else "") + f" ({len(graph.get('nodes') or [])} nodos)"
        return line + (f"\n{nota}" if nota else "") + f"\ncopia previa: {copia}"

    def _sin_interfaz(self, tipo: str) -> None:
        if tipo in UI_ONLY_PROCESSORS and self.env.get("DFEMU_MCP_ALLOW_UI", "0") != "1":
            raise Failed(f"el processor `{tipo}` necesita la interfaz (schemaEntityId) y está desactivado; "
                         "ver docs/banco-de-pruebas/07-limitaciones-ui.md o activa DFEMU_MCP_ALLOW_UI=1")

    def flow_add_node(self, flow: str, type: str, after: str, config: dict | None = None, label: str = "",
                      feed: dict | None = None) -> str:
        from . import flowctl

        ctype = next((k for k, s in flowctl.PROCESSORS.items() if type in (k, s.get("palette"))), None)
        if ctype is None:  # el catalogo es lo medido: un tipo inventado solo gasta una llamada
            conocidos = ", ".join(sorted(flowctl.PROCESSORS))
            raise Failed(f"processor `{type}` desconocido; usa uno del catalogo: {conocidos}")
        self._sin_interfaz(ctype)
        ref, dump, graph = self._graph_of(flow)
        nuevo = flowctl.add_node(graph, ctype, after, label or flowctl.PROCESSORS.get(ctype, {}).get("label", ctype),
                                 config or {}, feed or {})
        insertado = [n for n in nuevo["nodes"] if n["id"] not in {x["id"] for x in graph["nodes"]}]
        nota = f"nodo {insertado[0].get('label')} ({insertado[0].get('id')}) tras {after}" if insertado else ""
        return self._push(ref, dump, nuevo, nota)

    def flow_build(self, spec: dict | None = None, spec_file: str = "") -> str:
        """Flujo nuevo desde una especificacion declarativa: fuentes, processors y destino en un solo PUT.

        Valida todo antes de crear nada; si algo falla tras crear la app, la descarta y relanza el error.
        """
        from . import flowctl

        if spec is None:
            if not spec_file:
                raise Failed("pasa `spec` o `spec_file` con la especificacion")
            spec = jsonio.read_object(spec_file)
        nombre = str(spec.get("name") or "")
        fuentes_raw = spec.get("sources") or []
        pasos_raw = spec.get("steps") or []
        destino_raw = spec.get("target") or {}
        if not isinstance(fuentes_raw, list) or not all(isinstance(x, dict) for x in fuentes_raw):
            raise Failed("`sources` debe ser una lista de objetos")
        if not isinstance(pasos_raw, list) or not all(isinstance(x, dict) for x in pasos_raw):
            raise Failed("`steps` debe ser una lista de objetos")
        if not isinstance(destino_raw, dict):
            raise Failed("`target` debe ser un objeto")
        fuentes: list[dict[str, Any]] = fuentes_raw
        pasos: list[dict[str, Any]] = pasos_raw
        destino: dict[str, Any] = destino_raw
        if not fuentes:
            raise Failed("la especificacion necesita al menos una fuente en `sources`")
        if not destino.get("file"):
            raise Failed("`target.file` es obligatorio: el nombre del archivo de salida")
        for paso in pasos:
            tipo = str(paso.get("type") or "")
            if tipo not in flowctl.PROCESSORS:
                raise Failed(f"tipo de processor desconocido `{tipo}`; usa uno del catalogo (dfemu_processors)")
            self._sin_interfaz(tipo)
        remoto = self.remote(True)
        space_id = remoto.space_id(str(spec.get("space") or ""))
        self._check_write(nombre, space_id, "el flujo nuevo")
        archivo = str(destino["file"])
        self._check_write(archivo, space_id, "el archivo de salida")
        conexion = str(destino.get("connection") or "")
        if conexion and conexion != "DataFiles":
            raise Failed(f"`target.connection` solo admite `DataFiles` (o omitirla): `{conexion}`")
        if conexion:
            # configuracion medida en un flujo con destino DataFiles: sin $datasourceId, el archivo va por nombre
            nombre_espacio = next((str(s["name"]) for s in remoto.spaces() if s["id"] == space_id), "")
            base_nombre, punto, ext = archivo.rpartition(".")
            plantilla = {"$state": "CONFIGURED", "name": str(destino.get("label") or "Destino"),
                         "settings": {"connectionName": "DataFiles", "extension": ext if punto else "csv",
                                      "fileName": base_nombre if punto else archivo, "format": "txt",
                                      "spaceName": nombre_espacio, "treatAsRelative": False}}
        else:
            plantilla = remoto.target_template(self._flow(str(spec.get("target_from") or "emu_e2e_calidad")).app_id)
            ajustes = plantilla.get("settings") if isinstance(plantilla.get("settings"), dict) else None
            if ajustes is None or "fileName" not in ajustes:
                raise Failed("la plantilla del destino no trae `settings.fileName`")
            carpeta = str(ajustes["fileName"]).rpartition("/")[0]
            ajustes["fileName"] = f"{carpeta}/{archivo}" if carpeta else archivo
        nuevo = remoto.create(nombre, space_id)
        try:
            grafo = (remoto.pull(nuevo.app_id).get("dataflow") or {}).get("graph") or {"nodes": [], "edges": []}
            for fuente_spec in fuentes:
                dataset = str(fuente_spec.get("dataset") or "")
                if not dataset:
                    raise Failed("cada fuente necesita `dataset`")
                campos = [str(c) for c in fuente_spec.get("fields") or []]
                fuente = remoto.add_source(nuevo.app_id, dataset, campos or None)
                etiqueta = str(fuente_spec.get("label") or fuente["table"])
                grafo = flowctl.add_source_node(grafo, etiqueta, fuente["sourceId"])
            for paso in pasos:
                tipo = str(paso["type"])
                etiqueta = str(paso.get("label") or flowctl.PROCESSORS[tipo].get("label", tipo))
                grafo = flowctl.add_node(grafo, tipo, str(paso.get("after") or ""), etiqueta,
                                         paso.get("config") or {}, paso.get("feed") or {})
            etiqueta_destino = str(destino.get("label") or "Destino")
            grafo["nodes"].append(flowctl.target_node(etiqueta_destino, plantilla, 480, 120))
            if destino.get("after"):
                grafo = flowctl.connect(grafo, str(destino["after"]), etiqueta_destino)
            res = remoto.push_graph(nuevo, grafo)
        except Exception:
            # la app ya existe: si algo falla no se queda un flujo a medias en el espacio
            with contextlib.suppress(Exception):  # el error que importa es el original
                remoto.discard(nuevo.app_id)
            raise
        codes = [v.get("code") for v in res.validity.get("nodesConstraintViolations") or []]
        sin_conectar = "" if destino.get("after") else " destino sin conectar"
        return (f"{nombre}: {nuevo.app_id} -> {res.validity.get('status')}"
                + (f" {codes}" if codes else "") + f" ({len(grafo['nodes'])} nodos)" + sin_conectar)

    def flow_create(self, name: str, datasets: str, base: str = "emu_e2e_calidad", label: str = "",
                    space: str = "") -> str:
        """Flujo desde cero: una fuente por dataset y un destino; la plantilla del destino sale de `base`.

        Con mas de un dataset el destino queda sin conectar (admite una entrada): añade processors con flow_build.
        """
        nombres = [d.strip() for d in datasets.split(",") if d.strip()]
        if not nombres:
            raise Failed("di al menos un dataset para la fuente")
        stems = [d.rsplit(".", 1)[0] for d in nombres]
        spec: dict[str, Any] = {
            "name": name, "space": space, "target_from": base,
            "sources": [{"dataset": d, "label": s} for d, s in zip(nombres, stems, strict=True)],
            "target": {"label": label or "Destino", "file": name,
                       "after": stems[0] if len(stems) == 1 else ""},
        }
        return self.flow_build(spec)

    def flow_add_source(self, flow: str, dataset: str, label: str = "", to: str = "", fields: str = "") -> str:
        """Registra un dataset del catalogo como fuente del flujo (lo que la interfaz hace al cargarlo)."""
        from . import flowctl

        ref, dump, graph = self._graph_of(flow)
        fuente = self.remote(True).add_source(ref.app_id, dataset,
                                              [c.strip() for c in fields.split(",") if c.strip()] or None)
        nuevo = flowctl.add_source_node(graph, label or fuente["table"], fuente["sourceId"], to or None)
        return self._push(ref, dump, nuevo, f"fuente {fuente['name']} (sourceId {fuente['sourceId']}) añadida")

    def flow_set_node(self, flow: str, node: str, config: dict | None = None, label: str | None = None) -> str:
        from . import flowctl

        ref, dump, graph = self._graph_of(flow)
        return self._push(ref, dump, flowctl.set_node(graph, node, config or {}, label), f"nodo {node} actualizado")

    def flow_remove_node(self, flow: str, node: str) -> str:
        from . import flowctl

        ref, dump, graph = self._graph_of(flow)
        return self._push(ref, dump, flowctl.remove_node(graph, node), f"nodo {node} quitado y aristas reconectadas")

    def flow_clone(self, base: str, name: str, space: str = "") -> str:
        ref = self._flow(base)
        remoto = self.remote(True)
        space_id = remoto.space_id(space)
        self._check_write(name, space_id, "el nombre del clon")
        c = remoto.clone(ref.app_id, name, space_id)
        return f"{name}: {c.app_id} (clon de {ref.name})"

    def flow_backup(self, flow: str) -> str:
        ref, dump, _graph = self._graph_of(flow)
        out = self.root / "out" / "backups"
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{ref.name}-{time.strftime('%Y%m%d-%H%M%S')}.json"
        path.write_text(json.dumps(dump, ensure_ascii=False, indent=1), encoding="utf-8")
        return f"copia de {ref.name} en {path.relative_to(self.root).as_posix()}"

    def flow_restore(self, flow: str, file: str) -> str:
        ref, dump, _graph = self._graph_of(flow)
        data = json.loads(Path(file).read_text(encoding="utf-8"))
        graph = (data.get("dataflow") or data).get("graph") or data.get("graph")
        if not graph:
            raise Failed(f"`{file}` no trae un grafo (`dataflow.graph`)")
        return self._push(ref, dump, graph, f"restaurado desde {file}")

    def processor_definition(self, component: str) -> str:
        """Definicion que da el servidor para un processor: configuracion inicial y puertos (medido)."""
        d = self.bridge(False).get("v1/dataflows/components/definitions",
                                   {"componentType": component, "nodeType": "processor"})
        if not d or "type" not in d:
            raise Failed(f"el servidor no devuelve definicion para `{component}`")
        return json.dumps(d, ensure_ascii=False, indent=1)

    # ----- Qlik script -----
    MAX_SCRIPT = 40000  # un script mas largo no cabe en el contexto de un asistente

    def script_get(self, app: str) -> str:
        ref = self._app(app)
        texto = str(self.bridge(False).script_get(ref.app_id))
        cabecera = f"script de {ref.name} ({len(texto.splitlines())} lineas):\n\n"
        if len(texto) > self.MAX_SCRIPT:
            return (cabecera + texto[:self.MAX_SCRIPT]
                    + f"\n\n[truncado en {self.MAX_SCRIPT} caracteres; el resto esta en el tenant]")
        return cabecera + texto

    def script_set(self, app: str, script: str = "", path: str = "", force: bool = False) -> str:
        ref = self._app(app)
        self._check_write(ref.name, ref.space_id, "la app del script")
        if path:
            text = _read_script(path)
        elif script:
            text = script
        else:
            raise Failed("pasa `script` con el texto o `path` con el archivo .qvs")
        errores = self.bridge(False).script_validate(text)  # escribir sin validar deja la app rota
        if errores and not force:
            detalle = "; ".join(str(e.get("qErrorString") or e) for e in errores)[:300]
            raise Failed(f"{ref.name}: el script no valida ({detalle}); corrigelo o repite con force=true")
        self.bridge(True).script_set(ref.app_id, text)
        aviso = f" ({len(errores)} aviso(s) de validacion, forzado)" if errores else ""
        return f"{ref.name}: script subido ({len(text.splitlines())} lineas){aviso}"

    def script_validate(self, script: str = "", path: str = "") -> str:
        if path:
            text = _read_script(path)
        elif script:
            text = script
        else:
            raise Failed("pasa `script` o `path`")
        errors = self.bridge(False).script_validate(text)
        return "sin errores" if not errors else "\n".join(f"- {e.get('qErrorString') or e}" for e in errors)

    # ----- automatizaciones: definicion y parada -----
    def automation_show(self, automation: str) -> str:
        from . import automate

        return json.dumps(automate.show(self.bridge(False), automation), ensure_ascii=False, indent=1)

    def automation_update(self, automation: str, name: str = "", description: str = "",
                          workspace: dict[str, Any] | None = None, workspace_file: str = "") -> str:
        from . import automate

        if workspace_file:
            if workspace is not None:
                raise Failed("pasa `workspace` o `workspace_file`, no ambos")
            workspace = jsonio.read_object(workspace_file)
        info = automate.show(self.bridge(False), automation)
        espacio = str(info.get("spaceId") or "")
        self._check_write(str(info.get("name") or ""), espacio, "la automatizacion a modificar")
        fields: dict[str, Any] = {k: v for k, v in (("name", name), ("description", description)) if v}
        if workspace is not None:
            fields["workspace"] = workspace
        if not fields:
            raise Failed("nada que cambiar: pasa `name`, `description` o `workspace`")
        if "name" in fields:
            self._check_write(str(fields["name"]), espacio, "el nombre nuevo")
        a = automate.set(self.bridge(True), automation, **fields)
        return f"{a.get('name')} ({a.get('id')}): {', '.join(sorted(fields))} actualizado"

    def automation_copy(self, automation: str, name: str) -> str:
        from . import automate

        espacio = str(automate.show(self.bridge(False), automation).get("spaceId") or "")
        self._check_write(name, espacio, "el nombre de la copia")
        a = automate.copy(self.bridge(True), automation, name, espacio)
        return f"copia creada: {a.get('name')} ({a.get('id')})"

    def automation_stop(self, automation: str, run_id: str) -> str:
        from . import automate

        r = automate.stop(self.bridge(True), automation, run_id)
        return f"{run_id}: {r.get('status', 'parada solicitada')}"

    # ----- tareas de recarga (scheduling) -----
    def task_list(self, app: str) -> str:
        from . import tasks

        ref = self._flow(app)
        rows = tasks.list_tasks(self.bridge(False), ref.app_id)
        if not rows:
            return f"{ref.name}: sin tareas"
        return "\n".join(f"- {t.get('id')} {'habilitada' if t.get('enabled') else 'deshabilitada'} {t.get('name')}"
                         for t in rows)

    def task_schedule(self, app: str, name: str, recurrence: str, timezone: str = "UTC", enabled: bool = False) -> str:
        from . import tasks

        ref = self._flow(app)
        self._check_write(ref.name, ref.space_id, "la app de la tarea")
        t = tasks.schedule(self.bridge(True), ref.app_id, name, recurrence, timezone, enabled)
        return f"tarea {t.get('id')} creada ({'habilitada' if t.get('enabled') else 'deshabilitada'})"

    def task_start(self, task: str) -> str:
        from . import tasks

        return str(tasks.start(self.bridge(True), task).get("message") or "tarea arrancada")

    def task_set_enabled(self, task: str, enabled: bool = True) -> str:
        from . import tasks

        tasks.set_enabled(self.bridge(True), task, enabled)
        return f"tarea {'habilitada' if enabled else 'deshabilitada'}"

    def task_delete(self, task: str) -> str:
        from . import tasks

        tasks.delete(self.bridge(True), task)
        return "tarea borrada"

    # ----- emulador local -----
    def emulate(self, file: str, data_dir: str = "data/practica", head: int = 3) -> str:
        from . import compare, dfw, runner

        dump = dfw.load(file)
        out = self.root / "out" / "mcp"
        res = runner.run(dump, str(self.root / data_dir), str(out))
        fps = compare.local_fingerprints([t["dest"] for t in res], head=int(head))
        lines = [f"{len(res)} destinos escritos en out/mcp/"]
        for t in res:
            stem = Path(str(t["dest"])).stem
            cols = len((fps.get(stem) or {}).get("columns") or {})
            lines.append(f"- {stem}: {t.get('rows')} filas, {cols} columnas")
        return "\n".join(lines)

    # ----- diagnostico: emulador, cobertura, documentacion y comparacion -----
    def coverage(self, stub: bool = False) -> str:
        from . import coverage as cov

        rows = cov.report(cov.default_paths(), str(self.root / "data" / "practica"), bool(stub))
        counts: dict[str, int] = {}
        for _p, status, _d in rows:
            counts[status] = counts.get(status, 0) + 1
        resumen = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
        otros = [f"- {status}: {Path(p).name}" for p, status, _d in rows if status != "ejecuta"]
        return f"{len(rows)} flujos: {resumen}" + (chr(10) + chr(10).join(otros[:15]) if otros else "")

    def docs_check(self) -> str:
        import subprocess

        p = subprocess.run([sys.executable, "scripts/docsync.py", "--check"], cwd=str(self.root), check=False,
                           capture_output=True, text=True, encoding="utf-8", timeout=900)
        tail = [linea for linea in (p.stdout + p.stderr).strip().splitlines() if linea.strip()][-3:]
        return ("ok: " if p.returncode == 0 else "falta documentacion: ") + " | ".join(tail)

    def compare(self, file: str, data_dir: str = "data/practica", head: int = 0, app: str = "", base: str = "") -> str:
        import uuid as _uuid

        from . import compare as cmp_mod
        from . import dfw, oracle, runner
        from .remote import BASE_APP_ID, Remote

        d = dfw.load(file)
        errs = dfw.validate(d)
        if errs:
            raise Failed("el .dfw no es valido: " + "; ".join(errs))
        targets = runner.run(d, str(self.root / data_dir), str(self.root / "out" / "mcp"))
        local = cmp_mod.local_fingerprints([t["dest"] for t in targets], head=int(head))
        self._progress(f"emulador: {len(targets)} destinos; pidiendo el script al tenant")
        bridge = self.bridge(True)
        remote_ref = Remote(bridge)
        if app:
            script = remote_ref.script_of(self._flow(app).app_id)
        else:
            res = remote_ref.validity_of(d["dataflow"]["graph"], base or BASE_APP_ID)
            if res.validity.get("status") == "REJECTED" or not res.script:
                raise Failed(f"el servidor no genero script: {res.validity.get('label', '')}")
            script = res.script
        self._progress("script obtenido; ejecutandolo en la app oraculo")
        remote = oracle.run_script(bridge, script, _uuid.uuid4().hex[:8], head=int(head))
        diffs = cmp_mod.compare(local, remote)
        return "OK: sin diferencias" if not diffs else chr(10).join(diffs)

    def flow_delete(self, flow: str) -> str:
        ref = self._flow(flow)
        self._check_write(ref.name, ref.space_id, "el flujo a borrar")
        self.remote(True).discard(ref.app_id)
        return f"flujo borrado: {ref.name} ({ref.app_id})"

    def automation_delete(self, automation: str) -> str:
        from . import automate

        info = automate.show(self.bridge(False), automation)
        self._check_write(str(info.get("name") or ""), str(info.get("spaceId") or ""), "la automatizacion a borrar")
        automate.rm(self.bridge(True), automation)
        return f"automatizacion borrada: {info.get('name')} ({automation})"

    # ----- lotes en segundo plano -----
    def _lotes(self) -> Jobs:
        if self.jobs is None:
            raise Failed("los lotes solo existen dentro de un servidor MCP")
        return self.jobs

    def batch_start(self, calls: list[dict[str, Any]] | None = None, calls_file: str = "",
                    stop_on_error: bool = False, pause_ms: int = DEFAULT_PAUSE_MS) -> str:
        if bool(calls) == bool(calls_file):
            raise Failed("pasa `calls` (lista) o `calls_file` (JSONL): exactamente uno")
        try:
            if calls_file:
                ruta = Path(calls_file)
                calls = leer_llamadas(ruta if ruta.is_absolute() else self.root / ruta)
            return self._lotes().start(calls, stop_on_error, pause_ms)
        except (OSError, ValueError) as e:
            raise Failed(str(e)) from e

    def batch_status(self, job: str, tail: int = 20) -> str:
        try:
            return self._lotes().status(job, tail)
        except ValueError as e:
            raise Failed(str(e)) from e

    def batch_cancel(self, job: str) -> str:
        try:
            return self._lotes().cancel(job)
        except ValueError as e:
            raise Failed(str(e)) from e

    def batch_retry(self, job: str) -> str:
        try:
            return self._lotes().retry(job)
        except ValueError as e:
            raise Failed(str(e)) from e

    def batch_list(self) -> str:
        return self._lotes().list_jobs()

    # ----- scripts dentro de un Data Flow (nodo script) -----
    def flow_script_get(self, flow: str, node: str = "") -> str:
        _, _, graph = self._graph_of(flow, escribir=False)
        nodos = _nodos_script(graph, node)
        if not nodos:
            return "sin nodos script" + (f" que coincidan con `{node}`" if node else "")
        partes = []
        for n in nodos:
            texto = _script_de(n)
            partes.append(f"-- nodo {n.get('label') or n.get('id')} ({len(texto)} caracteres)\n"
                          f"{texto[:self.MAX_SCRIPT]}")
        partes.append("script generado de la app: dfemu_script_get")
        return "\n\n".join(partes)

    def flow_script_set(self, flow: str, node: str, script: str, force: bool = False) -> str:
        from . import flowctl, scriptnode
        from .remote import UnsupportedGraph

        if not node:
            raise Failed("indica el nodo script a cambiar")
        ref, dump, graph = self._graph_of(flow)
        nodos = _nodos_script(graph, node)
        if len(nodos) != 1:
            raise Failed(f"`{node}` no es un nodo script único de `{ref.name}`")
        try:
            scriptnode.check_output_table(_script_de(nodos[0]), script)
        except UnsupportedGraph as e:
            raise Failed(str(e)) from e
        errores = self.bridge(False).script_validate(script)
        if errores and not force:
            raise Failed("el script no valida: " + "; ".join(str(e) for e in errores))
        graph = flowctl.set_node(graph, node, {"script": script}, None)
        return self._push(ref, dump, graph, f"script del nodo `{node}`")

    def flow_from_script_template(self, base: str, name: str, source: str, node: str, script: str,
                                  target_file: str, space: str = "") -> str:
        from . import scriptnode

        ref = self._flow(base)
        sid = self.remote(False).space_id(space)
        self._check_write(name, sid, "el flujo nuevo")
        res, clon = scriptnode.push_script_node(
            self.remote(True), ref.app_id, source, node, script, target_file,
            keep=True, name=name, space_id=sid,
        )
        return f"{clon.name}: {clon.app_id} creado con nodo script `{node}` ({redact.texto(str(res.validity)[:300])})"

    # ----- apps (Qlik script) -----
    def app_list(self, space: str = "", query: str = "") -> str:
        from .remote import DATAFLOW_SUBTYPE

        remote = self.remote(False)
        consulta: dict[str, str | int] = {"resourceType": "app"}
        if space:
            consulta["spaceId"] = remote.space_id(space)
        if query:
            consulta["query"] = query
        pol = policy.load()
        lineas = []
        for it in remote.items(consulta):
            tipo = "dataflow" if it.get("resourceSubType") == DATAFLOW_SUBTYPE else "script"
            marca = " [escribible]" if pol.writable(it.get("name"), it.get("spaceId")) else ""
            lineas.append(f"- {it.get('name')} ({_app_id(it)}) {tipo}{marca}")
        return "\n".join(lineas) or "sin apps"

    def app_create(self, name: str, space: str = "", script: str = "", path: str = "") -> str:
        if path:
            script = self._ruta(path).read_text(encoding="utf-8")
        remote = self.remote(True)
        sid = remote.space_id(space)
        self._check_write(name, sid, "la app nueva")
        if script:
            errores = self.bridge(False).script_validate(script)
            if errores:
                raise Failed("el script no valida: " + "; ".join(str(e) for e in errores))
        app_id = remote.create_app(name, sid)
        try:
            if script:
                self.bridge(True).script_set(app_id, script)
        except Exception:
            remote.discard(app_id)
            raise
        return f"{name}: {app_id} creada ({len(script.splitlines())} lineas de script)"

    def app_data_model(self, app: str) -> str:
        ref = self._app(app)
        return str(self.bridge(False).cli_read(["app", "tables", "--app", ref.app_id]))[:20000]

    def app_eval(self, app: str, expression: str) -> str:
        ref = self._app(app)
        return str(self.bridge(False).cli_read(["app", "eval", "--app", ref.app_id, expression, "--json"]))

    # ----- automatizaciones -----
    def automation_list(self, query: str = "") -> str:
        from . import automate

        pol = policy.load()
        lineas = []
        for a in automate.ls(self.bridge(False)):
            nombre = str(a.get("name", ""))
            if query and query.lower() not in nombre.lower():
                continue
            marca = " [escribible]" if pol.writable(nombre, a.get("spaceId")) else ""
            lineas.append(f"- {nombre} ({a.get('id')}) {a.get('state', '')}{marca}")
        return "\n".join(lineas) or "sin automatizaciones"

    # ----- conexiones (solo se usan, nunca se crean) -----
    def _conexiones(self, sid: str | None, tipo: str, query: str) -> list[dict[str, Any]]:
        from . import connections

        remote = self.remote(False)
        nombres = {str(e["id"]): str(e["name"]) for e in remote.spaces()}
        filtradas: list[dict[str, Any]] = []
        for c in remote.connections(sid):
            if tipo and tipo.lower() not in f"{c.get('datasourceID', '')} {c.get('qType', '')}".lower():
                continue
            if query and query.lower() not in str(c.get("qName", "")).lower():
                continue
            filtradas.append(connections.summarize(c, nombres))
        return filtradas

    @staticmethod
    def _linea_conexion(c: dict[str, Any]) -> str:
        return f"- {c.get('qName')} [{c.get('datasourceID')}] espacio={c.get('space_name')} -> {c.get('reference')}"

    def connection_list(self, space: str = "", type: str = "", query: str = "") -> str:
        sid = self.remote(False).space_id(space) if space else None
        conexiones = self._conexiones(sid, type, query)
        return "\n".join(self._linea_conexion(c) for c in conexiones) or "sin conexiones"

    def _docs_de(self, connector: str) -> list[str]:
        """Rutas de docs/ que mencionan el conector, una por archivo."""
        vistos: set[str] = set()
        rutas: list[str] = []
        for linea in self.docs_search(connector, 5).splitlines():
            if not linea.startswith("docs/"):
                continue
            ruta = linea.split(":", 1)[0]
            if ruta not in vistos:
                vistos.add(ruta)
                rutas.append(ruta)
        return rutas

    def connection_request(self, connector: str, purpose: str, space: str = "", suggested_name: str = "") -> str:
        from . import connections

        remote = self.remote(False)
        sid = remote.space_id(space)
        espacio = next((str(e["name"]) for e in remote.spaces() if str(e["id"]) == sid), sid)
        existentes = self._conexiones(sid, connector, "")
        if existentes:
            lista = "\n".join(self._linea_conexion(c) for c in existentes)
            return f"{lista}\n\nusa una de estas; no hace falta crear nada"
        guia = connections.guide(connector, espacio, purpose, suggested_name, self._docs_de(connector))
        respuesta = self._ask(
            guia,
            {"creada": {"type": "boolean"}, "nombre": {"type": "string"}},
            ["creada"],
        )
        if respuesta is None or not respuesta.get("creada"):
            return (f"{USER_ACTION}: pide al usuario que cree la conexión siguiendo estos pasos y que te avise; "
                    f"luego verifica con dfemu_connection_list.\n\n{guia}")
        nombre = str(respuesta.get("nombre") or suggested_name)
        for c in self._conexiones(sid, connector, nombre):
            if c.get("qName") == nombre:
                return f"verificada: {c.get('reference')}"
        return f"no la encuentro con el nombre {nombre} en {espacio}"

    # ----- archivos (listar, descargar, previsualizar) -----
    def file_list(self, space: str = "", folder: str = "", pattern: str = "", limit: int = 100) -> str:
        remote = self.remote(False)
        sid = remote.space_id(space)
        consulta: dict[str, str | int] = {
            "connectionId": remote.datafiles_connection(sid),
            "includeFolders": "true",
            "limit": min(max(1, limit), 1000),
        }
        if folder:
            consulta["folderPath"] = folder
        if pattern:
            consulta["baseNameWildcard"] = pattern
        listado = self.bridge(False).get("v1/data-files", consulta)
        if not isinstance(listado, list):
            raise Failed("respuesta sin datos válidos de v1/data-files")
        lineas = []
        for it in listado:
            if not isinstance(it, dict):
                continue
            marca = "/" if it.get("isFolder") else ""
            lineas.append(f"- {it.get('name', '')}{marca} {_humano(it.get('size'))} "
                          f"{it.get('modifiedDate', '')} id={it.get('id')}")
        return "\n".join(lineas) or "sin archivos"

    def file_download(self, file: str = "", space: str = "", folder: str = "", lib: str = "",
                      connection: str = "", sql: str = "", format: str = "csv",
                      max_rows: int | None = None) -> str:
        from . import datafiles

        if format not in datafiles.FORMATOS:
            raise Failed(f"format no admitido `{format}`: usa csv o parquet")
        origenes = sum([bool(file), bool(lib), bool(connection or sql)])
        if origenes != 1 or (bool(connection) != bool(sql)):
            raise Failed("pasa `file`, `lib` o `connection`+`sql`")
        b = self.bridge(True)
        remote = self.remote(True)
        destino_dir = self.root / "out" / "downloads"
        destino_dir.mkdir(parents=True, exist_ok=True)
        if file:
            sid = remote.space_id(space)
            meta = datafiles.resolve(b, remote.datafiles_connection(sid), file, folder)
            origen = str(meta.get("name"))
            resultado = datafiles.download(b, remote, meta, destino_dir, format, sid, max_rows)
            filas, columnas, ruta = resultado.rows, resultado.columns, resultado.path
        else:
            fuente: datafiles.Source = {"lib": lib} if lib else {"sql": sql, "connection": connection}
            origen = lib or f"sql en {connection}"
            base = (lib.replace(":", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0] if lib else "consulta") or "consulta"
            nombre = "".join(c if c.isalnum() or c in "-_" else "_" for c in base)
            resultado = datafiles.engine_export(b, remote, fuente, destino_dir / f"{nombre}.{format}", max_rows)
            filas, columnas, ruta = resultado.rows, resultado.columns, resultado.path
        return (f"{origen} -> out/downloads/{ruta.name} ({filas} filas, {len(columnas)} columnas)\n"
                "usa dfemu_file_preview para verlo")

    def file_upload(self, path: str, name: str = "", space: str = "", overwrite: bool = False) -> str:
        from . import datafiles

        local = self._ruta(path)
        if not local.is_file():
            raise Failed(f"no existe el archivo local `{path}`")
        nombre = name or local.name
        b = self.bridge(True)
        remote = self.remote(True)
        sid = remote.space_id(space)
        self._check_write(nombre, sid, "el archivo")
        meta = datafiles.upload(b, remote, local, nombre, sid, overwrite)
        return f"subido {meta.get('name', nombre)} (id={meta.get('id')}) al espacio de DataFiles"

    def _ruta(self, path: str) -> Path:
        p = Path(path)
        return p if p.is_absolute() else self.root / p

    def impala_script(self, kind: str, connection: str, table: str = "", source: str = "", sql: str = "",
                      store_to: str = "", mode: str = "create", database: str = "default",
                      batch_rows: int = 500) -> str:
        from . import impala

        if kind == "writer":
            if not table or not source:
                raise Failed("writer necesita `table` y `source` (lib://)")
            return impala.writer_script(connection, table, source, mode, database, batch_rows)
        if kind == "reader":
            if not sql:
                raise Failed("reader necesita `sql` (SELECT o WITH)")
            return impala.reader_script(connection, sql, store_to)
        if kind == "drop":
            if not table:
                raise Failed("drop necesita `table`")
            return impala.drop_script(connection, table, database)
        raise Failed(f"kind no válido `{kind}`: usa writer, reader o drop")

    def file_preview(self, path: str, rows: int = 20, to_csv: bool = False) -> str:
        from . import qvd

        ruta = self._ruta(path)
        ext = ruta.suffix.lower()
        if ext not in _FORMATOS:
            raise Failed(f"formato no admitido `{ext or path}`: usa {', '.join(sorted(_FORMATOS))}")
        n = min(max(1, rows), 200)
        destino = self.root / "out" / "downloads" / f"{ruta.stem}.csv"
        if ext == ".qvd":
            total = qvd.header(str(ruta)).records
            columnas, datos = qvd.read(str(ruta), None if to_csv else n)
            if to_csv:
                _escribir_csv(destino, columnas, datos)
        else:
            import duckdb

            origen = _origen_duck(ruta, ext)
            con = duckdb.connect()
            try:
                fila_total = con.execute(f"select count(*) from {origen}").fetchone()
                if fila_total is None:
                    raise Failed("DuckDB no devolvió el recuento de filas")
                total = int(fila_total[0])
                columnas = [str(c[0]) for c in con.execute(f"select * from {origen} limit 0").description]
                datos = [] if to_csv else [list(fila) for fila in con.execute(f"select * from {origen} limit {n}").fetchall()]
                if to_csv and destino.resolve() != ruta.resolve():
                    destino.parent.mkdir(parents=True, exist_ok=True)
                    salida = str(destino).replace("'", "''")
                    con.execute(f"copy (select * from {origen}) to '{salida}' (header, delimiter ',')")
            finally:
                con.close()
        lineas = [f"{ruta.name}: {total} filas, {len(columnas)} columnas", " | ".join(columnas)]
        lineas += [" | ".join(_celda(v) for v in fila) for fila in datos[:n]]
        if to_csv:
            lineas.append(f"csv completo: out/downloads/{destino.name} ({total} filas)")
        return "\n".join(lineas)

    # ----- conocimiento propio -----
    def knowledge_add(self, kind: str, topic: str, title: str, body: str,
                      tags: list[str] | None = None, fixes: str | None = None) -> str:
        try:
            entrada = knowledge.add(self.state_dir, kind, topic, title, body, tuple(tags or ()), fixes)
        except ValueError as e:
            raise Failed(str(e)) from e
        return f"guardado {entrada['id']}: {entrada['title']} ({entrada['kind']}, {entrada['topic']})"

    def knowledge_search(self, query: str = "", kind: str = "", topic: str = "", limit: int = 10) -> str:
        encontradas = knowledge.search(self.state_dir, query, kind or None, topic or None, limit)
        if not encontradas:
            return "sin resultados"
        return "\n".join(
            f"- [{e['id']}] {e['kind']}/{e['topic']} {e['title']}"
            + (f" (origen: {e['origen']})" if e.get("origen") else "")
            for e in encontradas
        )

    def diagnose_error(self, error: str, tool: str = "") -> str:
        """Diagnóstico de un error sin registrarlo: causa, arreglo, si hace falta el usuario y lo ya sabido."""
        texto = redact.texto(error)
        diagnosticos = diagnose.diagnose(texto)
        acciones = [f"{USER_ACTION}: {d.pregunta}" for d in diagnosticos if d.necesita_usuario]
        firma = knowledge.signature(tool, texto) if tool else None
        cabecera = [f"firma: {firma}"] if firma is not None else []
        lineas = [*acciones, *cabecera, *_lineas_diagnostico(diagnosticos), *_lineas_saber(self.state_dir, texto, firma)]
        return "\n".join(lineas) if lineas else "sin diagnóstico conocido para este error"

    def knowledge_promote(self, ids: list[str]) -> str:
        return knowledge.promote(self.state_dir, ids)

    def inventory(self, space: str = "") -> str:
        from . import automate, connections
        from .remote import DATAFLOW_SUBTYPE

        remote = self.remote(False)
        sid = remote.space_id(space) if space else None
        espacios = remote.spaces()
        nombres = {str(e["id"]): str(e["name"]) for e in espacios}
        conexiones = [connections.summarize(c, nombres) for c in remote.connections(sid)]
        consulta: dict[str, str | int] = {"resourceType": "app"}
        if sid:
            consulta["spaceId"] = sid
        apps = remote.items(consulta)
        flujos = [{"name": a.get("name"), "id": _app_id(a)} for a in apps
                  if a.get("resourceSubType") == DATAFLOW_SUBTYPE]
        scripts = [{"name": a.get("name"), "id": _app_id(a)} for a in apps
                   if a.get("resourceSubType") != DATAFLOW_SUBTYPE]
        automatizaciones = [{"name": a.get("name"), "id": a.get("id"), "state": a.get("state")}
                            for a in automate.ls(self.bridge(False))]
        datos = {"espacios": espacios, "conexiones": conexiones, "flujos": flujos,
                 "apps_script": scripts, "automatizaciones": automatizaciones}
        clave = sid or "todos"
        destino = self.state_dir / "knowledge" / f"inventory-{clave}.json"
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
        recuentos = (f"espacios {len(espacios)}, conexiones {len(conexiones)}, flujos {len(flujos)}, "
                     f"apps de script {len(scripts)}, automatizaciones {len(automatizaciones)}")
        knowledge.add(self.state_dir, "objeto", "general", f"inventario {clave}", recuentos, ("inventario",), None)

        def nombres_de(xs: list[dict[str, Any]]) -> str:
            return ", ".join(str(x.get("name")) for x in xs[:20]) or "ninguno"

        return "\n".join([
            f"inventario {clave}: {recuentos}",
            f"flujos: {nombres_de(flujos)}",
            f"apps de script: {nombres_de(scripts)}",
            f"automatizaciones: {nombres_de(automatizaciones)}",
            f"guardado en {destino.name}",
        ])

    def doctor(self, online: bool = False) -> str:
        from . import doctor as diagnostico

        lineas: list[str] = []
        diagnostico.run(online, self.root, self.env, echo=lineas.append)
        return "\n".join(lineas)

    # ----- interacción con el usuario y la interfaz -----
    def ask_question(self, question: str, options: list[str] | None = None) -> str:
        esquema: dict[str, Any] = {"type": "string"}
        if options:
            esquema = {"type": "string", "enum": list(options)}
        respuesta = self._ask(question, {"respuesta": esquema}, ["respuesta"])
        if respuesta is None:
            return f"{USER_ACTION}: pregunta al usuario en el chat y espera su respuesta: {question}"
        return f"respuesta del usuario: {respuesta.get('respuesta')}"

    def ui_status(self) -> str:
        from . import flowctl, uictl

        activa = self.env.get("DFEMU_MCP_ALLOW_UI", "0") == "1"
        lineas = [
            "interfaz: activa" if activa else
            "interfaz: desactivada (DFEMU_MCP_ALLOW_UI=1 la activa; limitaciones en docs/banco-de-pruebas/07-limitaciones-ui.md)",
            f"playwright-cli: {'en el PATH' if shutil.which('playwright-cli') else 'no encontrado'}",
            f"sesion: {flowctl.SESSION}",
        ]
        if activa:
            try:
                lineas.append(f"app abierta: {uictl.current_app(self.bridge(False))}")
            except flowctl.FlowError as e:
                lineas.append(f"app abierta: ninguna ({redact.texto(str(e))})")
        return "\n".join(lineas)

    def ui(self, command: list[str]) -> str:
        from . import uictl

        try:
            ns = uictl.build_parser().parse_args(command)
        except SystemExit as e:
            raise Failed("uso de la interfaz incorrecto; la acción va en `command`, igual que en `dfemu ui`") from e
        if ns.action in uictl.MUTATING:
            b = self.bridge(False)
            if not b.app_writable(uictl.current_app(b)):
                raise Denied("la app abierta no es escribible por la lista de permitidos "
                             f"({policy.load().describe()})")
        return uictl.run(ns)

    def ui_open(self, flow: str) -> str:
        from . import flowctl, uictl

        ref = self._flow(flow)
        self._check_write(ref.name, ref.space_id, "el flujo a abrir")
        if not uictl.EDITOR_PATH:
            return f"{USER_ACTION}: abre el flujo `{ref.name}` en el editor de Qlik Cloud y avísame"
        ruta = uictl.EDITOR_PATH.format(app_id=ref.app_id, dataflow_id=ref.app_id)
        flowctl.run_js(
            "async page => { await page.goto(new URL(" + json.dumps(ruta) + ", page.url()).href); return 'ok'; }"
        )
        return f"abierto `{ref.name}` en la pestaña de Qlik Cloud"

    def ui_capture(self, action: str, only: str = "", out: str = "") -> str:
        from . import flowctl

        return flowctl.capture(action, only, out)


def _lineas_diagnostico(diagnosticos: list[diagnose.Known]) -> list[str]:
    return [f"diagnostico: {d.causa}. arreglo: {d.arreglo}" for d in diagnosticos]


def _lineas_saber(state_dir: Path, texto: str, firma: str | None) -> list[str]:
    """Lo que ya se sabe de este error: su solución guardada y hasta dos entradas que comparten sus códigos."""
    lineas: list[str] = []
    if firma is not None:
        conocida = knowledge.solution(state_dir, firma)
        if conocida is not None:
            cuerpo = redact.texto(str(conocida["body"])[:300])
            lineas.append(f"solucion conocida ({conocida['origen']}): {conocida['title']}: {cuerpo}")
    codigos = diagnose.codigos(texto)
    if codigos:
        relacionadas = knowledge.search(state_dir, " ".join(codigos), limit=3)
        lineas += [f"relacionado ({e['origen']}): {e['title']}" for e in relacionadas
                   if e.get("signature") != firma][:2]
    return lineas


def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


_S = {"type": "string"}
_B = {"type": "boolean"}
_I = {"type": "integer"}

# name -> (riesgo, resumen, esquema, metodo)
REGISTRY: dict[str, tuple[str, str, dict, str]] = {
    "dfemu_guide": ("read", "Mapa de tareas: por donde empezar y en que orden usar el resto.", _schema(
        {"mode": {"type": "string", "enum": list(GUIDE), "default": "overview"}}), "guide"),
    "dfemu_status": ("read", "Que objetos emu_ hay ahora en el espacio de pruebas.", _schema({}), "status"),
    "dfemu_flow_list": ("read", "Flujos visibles (opcional un espacio) y cuales son escribibles por la política.",
                        _schema({"space": _S}), "flow_list"),
    "dfemu_flow_build": ("write", ("Construye un flujo declarativo (fuentes, pasos y destino) y sube el grafo una sola "
                                   "vez. Valida nombre, tipos y prefijos antes de tocar el tenant."), _schema(
        {"spec": {"type": "object"}, "spec_file": _S}), "flow_build"),
    "dfemu_flow_get": ("read", "Grafo de un flujo: resumen de nodos o el .dfw completo.", _schema(
        {"flow": _S, "format": {"type": "string", "enum": ["summary", "graph"], "default": "summary"}},
        ["flow"]), "flow_get"),
    "dfemu_processors": ("read", "Catalogo de processors y que casos tienen medidos.", _schema({}), "processors"),
    "dfemu_script_translate": ("read", "Traduce un script de Qlik a SQL de DuckDB.", _schema(
        {"qvs": _S, "path": _S}), "script_translate"),
    "dfemu_docs_search": ("read", "Busca texto en la documentacion descargada de help.qlik.com.", _schema(
        {"query": _S, "limit": _I}, ["query"]), "docs_search"),
    "dfemu_battery_cases": ("read", "Casos de la bateria de processors.", _schema({}), "battery_cases"),
    "dfemu_flow_push": ("write", "Sube un grafo a un clon emu_ del flujo base.", _schema(
        {"base": _S, "name": _S, "graph": {"type": "object"}, "graph_file": _S}, ["base", "name"]), "flow_push"),
    "dfemu_automation_create": ("write", "Crea una automatizacion emu_.", _schema(
        {"name": _S, "description": _S, "space": _S, "workspace": {"type": "object"}, "workspace_file": _S},
        ["name"]), "automation_create"),
    "dfemu_automation_set_enabled": ("write", "Habilita o deshabilita una automatizacion emu_.", _schema(
        {"automation": _S, "enabled": _B}, ["automation"]), "automation_set_enabled"),
    "dfemu_automation_template": ("write",
                                  "Crea una automatizacion emu_ desde una plantilla (script_reload, dataflow_reload, dataflow_retarget, impala_writer).",
                                  _schema({"template": {"type": "string",
                                                        "enum": ["script_reload", "dataflow_reload", "dataflow_retarget", "impala_writer"]},
                                           "name": _S, "space": _S, "params": {"type": "object"},
                                           "script_template": _S}, ["template", "name", "params"]),
                                  "automation_template"),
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
        {"base": _S, "name": _S, "space": _S}, ["base", "name"]), "flow_clone"),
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
                                   "El script va en `script` o en `path`."), _schema(
        {"name": _S, "space": _S, "script": _S, "path": _S}, ["name"]), "app_create"),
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
         "sql": _S, "store_to": _S, "mode": {"type": "string", "enum": ["create", "replace", "append"]},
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


class Server:
    def __init__(self, tools: Tools | None = None, env: dict | None = None, state_dir: Path | None = None):
        self.tools = tools or Tools()
        self.env = dict(os.environ if env is None else env)
        self.tools.env = self.env  # el simulacro global tambien lo ve el emulador
        self.state_dir = Path(state_dir) if state_dir else Path(self.env.get("DFEMU_MCP_STATE_DIR") or
                                                               self.tools.root / ".dfemu-mcp")
        self.tools.state_dir = self.state_dir
        self.jobs = Jobs(self.state_dir, lambda: Server(self.tools.fork(), self.env, self.state_dir))
        self.tools.jobs = self.jobs
        self.client_caps: dict[str, Any] = {}
        self._backlog: list[dict[str, Any]] = []
        self._fin: TextIO | None = None
        self._fout: TextIO | None = None
        self._peticiones = 0

    def _fallo(self, name: str, risk: str, started: float, texto: str) -> dict:
        self.audit(name, risk, False, int((time.monotonic() - started) * 1000))
        return {"content": [{"type": "text", "text": texto}], "isError": True}

    def _con_firma(self, name: str, detalle: str) -> str:
        """Texto de error para el cliente: la acción del usuario si hace falta (primera línea), el error, la firma,
        el diagnóstico y lo ya sabido. Si el conocimiento falla, sale el diagnóstico sin él."""
        diagnosticos = diagnose.diagnose(detalle)
        acciones = [f"{USER_ACTION}: {d.pregunta}" for d in diagnosticos if d.necesita_usuario]
        try:
            firma: str | None = str(knowledge.record_error(self.state_dir, name, detalle)["signature"])
            saber = _lineas_saber(self.state_dir, detalle, firma)
        except OSError:
            firma, saber = None, []
        cabecera = [f"firma: {firma}"] if firma is not None else []
        return "\n".join([*acciones, f"error: {detalle}", *cabecera, *_lineas_diagnostico(diagnosticos), *saber])

    # ----- permisos y auditoria -----
    def check(self, name: str, args: dict) -> str:
        if name not in REGISTRY:
            raise Failed(f"herramienta desconocida `{name}`")
        risk = REGISTRY[name][0]
        if risk in ("read", "local"):
            return risk
        if risk == "ui":
            if self.env.get("DFEMU_MCP_ALLOW_UI", "0") != "1":
                raise Denied("interfaz deshabilitada: el usuario puede activarla con DFEMU_MCP_ALLOW_UI=1 "
                             "(y Chrome atado con playwright-cli)")
            return risk
        if risk == "write":
            if self.env.get("DFEMU_MCP_ALLOW_WRITE", "1") == "0":
                raise Denied("escritura deshabilitada (DFEMU_MCP_ALLOW_WRITE=0)")
            return risk
        if risk == "execute":
            if self.env.get("DFEMU_MCP_ALLOW_EXECUTE", "1") == "0":
                raise Denied("ejecucion deshabilitada (DFEMU_MCP_ALLOW_EXECUTE=0)")
            if args.get("confirm") is not True:
                raise Denied(f"`{name}` ejecuta en el tenant: repite la llamada con confirm=true")
            return risk
        if self.env.get("DFEMU_MCP_ALLOW_DESTRUCTIVE", "0") != "1":
            raise Denied("borrado deshabilitado (DFEMU_MCP_ALLOW_DESTRUCTIVE=1 para habilitarlo)")
        if args.get("confirm") is not True:
            raise Denied(f"`{name}` borra en el tenant: repite la llamada con confirm=true")
        return risk

    def audit(self, name: str, risk: str, ok: bool, ms: int) -> None:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            with (self.state_dir / "audit.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tool": name,
                                     "risk": risk, "ok": ok, "ms": ms}, ensure_ascii=False) + "\n")
        except OSError:
            pass  # la auditoria nunca tumba una llamada

    def call(self, name: str, args: dict) -> dict:
        started = time.monotonic()
        risk = "read"
        try:
            risk = self.check(name, args)
            method = getattr(self.tools, REGISTRY[name][3])
            allowed = {k: v for k, v in args.items() if k != "confirm"}
            out = method(**allowed)
            self.audit(name, risk, True, int((time.monotonic() - started) * 1000))
            return _text(out)
        except Denied as e:
            return self._fallo(name, risk, started, f"error: {redact.texto(e)}")
        except (Failed, TypeError, ValueError) as e:
            return self._fallo(name, risk, started, self._con_firma(name, redact.texto(e)))
        except Exception as e:  # noqa: BLE001 - el cliente ve el fallo, no la traza
            from .bridge import DryRun

            if isinstance(e, DryRun):  # simulacro: no se escribio nada
                self.audit(name, risk, True, int((time.monotonic() - started) * 1000))
                return _text(f"simulado: {e.method} {e.path} (activa las escrituras con DFEMU_MCP_APPLY=1)")
            detalle = f"{type(e).__name__}: {redact.texto(e)}"
            return self._fallo(name, risk, started, self._con_firma(name, detalle))

    def list_tools(self) -> list[dict]:
        # las herramientas de interfaz no se anuncian mientras DFEMU_MCP_ALLOW_UI no esta a 1 (check() las niega igual)
        ui = self.env.get("DFEMU_MCP_ALLOW_UI", "0") == "1"
        return [{"name": n, "description": d, "inputSchema": s}
                for n, (riesgo, d, s, _m) in REGISTRY.items() if ui or riesgo != "ui"]

    # ----- protocolo -----
    def handle(self, msg: dict) -> dict | None:
        method = msg.get("method")
        mid = msg.get("id")
        if method == "initialize":
            self.client_caps = (msg.get("params") or {}).get("capabilities") or {}
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": msg.get("params", {}).get("protocolVersion") or PROTOCOL,
                "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False},
                                 "prompts": {"listChanged": False}},
                "serverInfo": SERVER,
                "instructions": ("Lee dfemu://skill/qlik-cloud-mcp. Antes de una tarea: dfemu_guide y "
                                 "dfemu_knowledge_search. Escritura solo en espacios/prefijos permitidos; conexiones "
                                 "nunca se crean; la interfaz es opcional (DFEMU_MCP_ALLOW_UI=1).")}}
        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"resources": [
                {"uri": uri, "name": name, "mimeType": "text/markdown"} for uri, name, _p in RESOURCES]}}
        if method == "resources/read":
            uri = str((msg.get("params") or {}).get("uri") or "")
            if uri == KNOWLEDGE_URI:
                texto = knowledge.render_markdown(self.state_dir)[:MAX_RESOURCE]
                return {"jsonrpc": "2.0", "id": mid, "result": {"contents": [
                    {"uri": uri, "mimeType": "text/markdown", "text": texto}]}}
            match = next((p for u, _n, p in RESOURCES if u == uri), None)
            if match is None:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"recurso desconocido: {uri}"}}
            path = self.tools.root / match
            if not path.exists():
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"falta {match}"}}
            text = path.read_text(encoding="utf-8", errors="replace")[:MAX_RESOURCE]
            return {"jsonrpc": "2.0", "id": mid, "result": {"contents": [
                {"uri": uri, "mimeType": "text/markdown", "text": text}]}}
        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"prompts": [
                {"name": n, "description": d, "arguments": [{"name": a, "required": False} for a in args]}
                for n, (d, args) in PROMPTS.items()]}}
        if method == "prompts/get":
            params = msg.get("params") or {}
            name = str(params.get("name") or "")
            try:
                text = prompt_text(name, params.get("arguments") or {})
            except Failed as e:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": str(e)}}
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "description": PROMPTS[name][0],
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": self.list_tools()}}
        if method == "tools/call":
            p = msg.get("params") or {}
            return {"jsonrpc": "2.0", "id": mid, "result": self.call(str(p.get("name")), p.get("arguments") or {})}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}
        if mid is None:  # notificacion (p. ej. notifications/initialized): no se responde
            return None
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32601, "message": f"metodo no soportado: {method}"}}

    def _elicit(self, message: str, schema: dict[str, Any]) -> dict[str, Any] | None:
        """Pregunta al usuario con elicitation/create. None si el cliente no lo soporta o se cierra la entrada.

        Mientras espera, las peticiones que llegan se guardan en el backlog; las notificaciones se ignoran.
        """
        if "elicitation" not in self.client_caps or self._fin is None or self._fout is None:
            return None
        self._peticiones += 1
        ident = f"dfemu-{self._peticiones}"
        peticion = {"jsonrpc": "2.0", "id": ident, "method": "elicitation/create",
                    "params": {"message": message, "requestedSchema": schema}}
        self._fout.write(json.dumps(peticion, ensure_ascii=False) + "\n")
        self._fout.flush()
        while True:
            bruta = self._fin.readline()
            if not bruta:
                return None
            line = bruta.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            if "method" in msg:
                if msg.get("id") is not None:
                    self._backlog.append(msg)
                continue
            if msg.get("id") != ident:
                continue
            resultado = msg.get("result")
            return resultado if isinstance(resultado, dict) else None

    def _despachar(self, msg: dict[str, Any], fout: TextIO) -> None:
        token = ((msg.get("params") or {}).get("_meta") or {}).get("progressToken")
        if token is not None and msg.get("method") == "tools/call":
            counter = {"n": 0}

            def emit(text: str, _fout: TextIO = fout, _token: object = token,
                     _n: dict[str, int] = counter) -> None:
                _n["n"] += 1
                _fout.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/progress",
                                        "params": {"progressToken": _token, "progress": _n["n"],
                                                   "message": text}}, ensure_ascii=False) + chr(10))
                _fout.flush()

            self.tools.on_progress = emit
        self.tools.ask_user = self._elicit if msg.get("method") == "tools/call" else None
        try:
            resp = self.handle(msg)
        finally:
            self.tools.on_progress = None
            self.tools.ask_user = None
        if resp is not None:
            fout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            fout.flush()

    def serve(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        fin, fout = stdin or sys.stdin, stdout or sys.stdout
        self._fin, self._fout = fin, fout
        while True:
            if self._backlog:
                self._despachar(self._backlog.pop(0), fout)
                continue
            bruta = fin.readline()
            if not bruta:
                return
            line = bruta.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                fout.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                       "error": {"code": -32700, "message": "no es JSON"}}) + "\n")
                fout.flush()
                continue
            self._despachar(msg, fout)


DOCS_INI, DOCS_FIN = "<!-- herramientas:inicio -->", "<!-- herramientas:fin -->"

# recursos: documentos del repo que el cliente puede abrir desde el asistente
KNOWLEDGE_URI = "dfemu://knowledge/local"  # se genera al vuelo desde .dfemu-mcp/knowledge (no versionado)
RESOURCES = [
    ("dfemu://docs/mcp", "Catálogo de herramientas y permisos del MCP", "docs/MCP.md"),
    ("dfemu://docs/hallazgos", "Hallazgos medidos de la API de Qlik Cloud", "docs/banco-de-pruebas/01-hallazgos-api-qlik.md"),
    ("dfemu://docs/cobertura-script", "Cobertura de Qlik script del corpus", "docs/banco-de-pruebas/05-cobertura-script.md"),
    ("dfemu://skill/dfemu", "Skill del proyecto: mapa de tareas", ".agents/skills/dfemu/SKILL.md"),
    ("dfemu://readme", "README del repositorio", "README.md"),
    ("dfemu://skill/qlik-cloud-mcp", "Skill: controlar Qlik Cloud con el MCP dfemu", ".agents/skills/qlik-cloud-mcp/SKILL.md"),
    ("dfemu://skill/qlik-aprendido", "Skill: conocimiento medido y promovido", ".agents/skills/qlik-aprendido/SKILL.md"),
    (KNOWLEDGE_URI, "Conocimiento local del agente (sin versionar)", ""),
]
MAX_RESOURCE = 400_000  # el cliente no necesita mas y evita mensajes enormes

# prompts: recetas que el cliente ofrece como comando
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


def markdown_table() -> str:
    """Tabla del catalogo para docs/MCP.md: una fila por herramienta, generada del registro."""
    rows = [DOCS_INI, "| Herramienta | Riesgo | Para qué |", "| --- | --- | --- |"]
    rows += [f"| `{n}` | {r} | {d} |" for n, (r, d, _s, _m) in sorted(REGISTRY.items())]
    rows.append(DOCS_FIN)
    return chr(10).join(rows)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--markdown" in argv:
        print(markdown_table())
        return 0
    if "--list" in argv:
        for name, (risk, desc, _s, _m) in REGISTRY.items():
            print(f"{name:32} {risk:12} {desc}")
        return 0
    Server().serve()
    return 0
