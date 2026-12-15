"""Único punto de acceso al tenant vía `qlik` CLI, con política de escritura."""
import json
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TypeVar

from . import policy
from .policy import SafetyError

# Espacio de pruebas donde se permite escribir. Sin valor por omision: se configura
# con DFEMU_SPACE_ID para que ninguna instalacion escriba en un tenant ajeno.
SANDBOX_SPACE_ID = os.environ.get("DFEMU_SPACE_ID", "000000000000000000000000")
PREFIX = policy.DEFAULT_PREFIX
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS_DIR = os.path.join(ROOT, ".tools", "qlik")  # donde `dfemu setup` instala la CLI
CLI_FILE = os.path.join(TOOLS_DIR, "qlik.exe" if os.name == "nt" else "qlik")
TIMEOUT_S = 60
VALIDATE = "v1/apps/validatescript"  # única escritura-lectura permitida sin simulación
ALLOWED_UPLOAD = (".csv", ".parquet", ".qvd", ".txt", ".json", ".xlsx")  # extensiones habilitadas para subir


class BridgeError(Exception):
    def __init__(self, msg: str, rc: int = 1, stderr: str = "") -> None:
        super().__init__(msg)
        self.rc = rc
        self.stderr = stderr


class DryRun(Exception):
    def __init__(self, method: str, path: str, body: object) -> None:
        super().__init__(f"simulado: {method} {path}")
        self.method = method
        self.path = path
        self.body = body


Runner = Callable[[list[str]], tuple[int, str, str]]


def _qlik_exe() -> str:
    """Ejecutable de la CLI, por orden: DFEMU_QLIK, la instalada por `dfemu setup`, el binario real de
    Chocolatey y el del PATH. En Windows con Code Integrity (WDAC) el acceso directo de Chocolatey
    (`bin/qlik.exe`, sin firma) se bloquea; el binario real, firmado por Qlik, corre."""
    if os.environ.get("DFEMU_QLIK"):
        return os.environ["DFEMU_QLIK"]
    if os.path.isfile(CLI_FILE):
        return CLI_FILE
    choco = os.environ.get("ChocolateyInstall") or r"C:\ProgramData\chocolatey"
    real = os.path.join(choco, "lib", "qlik-cli", "tools", "qlik.exe")
    return real if os.path.isfile(real) else "qlik"


def qlik_runner(args: list[str]) -> tuple[int, str, str]:
    exe = _qlik_exe()
    if os.environ.get("DFEMU_QLIK_CONTEXT") and args[:1] != ["context"]:  # otro contexto sin activarlo; `context ...` los gestiona `setup`
        args = ["--context", os.environ["DFEMU_QLIK_CONTEXT"], *args]
    try:
        p = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8", check=False,
                           stdin=subprocess.DEVNULL, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout tras {TIMEOUT_S}s"
    except FileNotFoundError:  # la CLI no está instalada
        return 127, "", "no se encontro la CLI qlik; ejecute `python -m emulator.cli setup`"
    except OSError as e:  # p. ej. bloqueada por una politica de control de aplicaciones
        return 126, "", f"no se pudo ejecutar {exe}: {e}. Ejecute `python -m emulator.cli setup` o defina DFEMU_QLIK con la ruta del qlik.exe firmado"
    return p.returncode, p.stdout, p.stderr


def _parse(out: str) -> Any:
    if not out.strip():
        return None
    try:
        return json.loads(out)
    except ValueError as e:
        raise BridgeError(f"salida no JSON: {out[:200]}") from e


# --- reintentos de lecturas transitorias ------------------------------------------------
# Solo se reintentan las LECTURAS (GET): un error transitorio del tenant no debe duplicar una
# escritura. Los codigos que se ven en la practica estan medidos en el banco de pruebas
# (RELOADS-010, GENERIC ABORTED, 429/5xx por rate limit y rc=124 por timeout).
_TRANSITORIOS = ("RELOADS-010", "GENERIC ABORTED", "ECONNRESET", "ETIMEDOUT", "TIMEOUT", "TRY AGAIN")


def retries() -> int:
    """Reintentos extra de una lectura; se lee en cada llamada para ajustarlo sin reinstalar."""
    try:
        return max(0, int(os.environ.get("DFEMU_RETRIES", "2")))
    except ValueError:
        return 2


def backoff_s() -> float:
    """Espera inicial entre reintentos (se duplica en cada intento)."""
    try:
        return max(0.0, float(os.environ.get("DFEMU_RETRY_BACKOFF", "0.5")))
    except ValueError:
        return 0.5


def transient(err: BridgeError) -> bool:
    """¿El fallo se pasa solo? (timeout, rate limit, 5xx o los codigos medidos en el tenant).

    La CLI devuelve rc=1 con el estado HTTP dentro del mensaje, asi que no basta con mirar `rc`.
    """
    texto = f"{err} {getattr(err, 'stderr', '')}".upper()
    if err.rc in (124, 429, 500, 502, 503, 504):
        return True
    if re.search(r"\b(429|500|502|503|504)\b", texto):  # 5xx/rate limit dentro del mensaje
        return True
    return any(t in texto for t in _TRANSITORIOS)


T = TypeVar("T")
ID_RE = re.compile(r"[A-Za-z0-9_-]+")  # ids que se interpolan en rutas de búsqueda


def valid_id(x: Any) -> bool:
    """`True` si la cadena se puede interpolar en una ruta sin romperla.

    No dice que el id exista ni que tenga la forma del tenant (una app son 24 caracteres, un
    grafo un UUID): eso se comprueba donde se usa. Aqui solo se descartan `/`, `.`, espacios y
    comillas, que son los que cambian la ruta o el cuerpo de una peticion.
    """
    return isinstance(x, str) and ID_RE.fullmatch(x) is not None


def _writable(attrs: dict) -> bool:
    return policy.load().writable(attrs.get("name"), attrs.get("spaceId"))


class Bridge:
    def __init__(self, runner: Runner = qlik_runner, apply: bool = False,
                 audit_path: str = "out/audit.jsonl"):
        self._runner = runner
        self._apply = apply
        self._audit_path = audit_path

    # --- ejecución ---------------------------------------------------------
    def _run(self, args: list[str]) -> str:
        rc, out, err = self._runner(args)
        if rc != 0:
            raise BridgeError(f"qlik {' '.join(args[:2])} falló (rc={rc}): {err.strip()}", rc, err)
        return out

    def _with_retries(self, method: str, ejecutar: Callable[[], T]) -> T:
        """Ejecuta `ejecutar`, reintentando los fallos transitorios solo si `method` es GET (escribir nunca se reintenta)."""
        intentos = retries() if method.upper() == "GET" else 0
        intento = 0
        while True:
            try:
                return ejecutar()
            except BridgeError as e:
                if intento >= intentos or not transient(e):
                    raise
                time.sleep(backoff_s() * (2 ** intento))
                intento += 1

    @staticmethod
    def _query_args(query: dict | None) -> list[str]:
        return [arg for k, v in (query or {}).items() for arg in ("--query", f"{k}={v}")]

    def _raw(self, method: str, path: str, query: dict | None = None, body: Any = None) -> Any:
        args = ["raw", method.lower(), path, *self._query_args(query)]
        tmp = None
        if body is not None:
            fd, tmp = tempfile.mkstemp(suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(body, f, ensure_ascii=False)
            args += ["--body-file", tmp]
        try:
            return self._with_retries(method, lambda: _parse(self._run(args)))
        finally:
            if tmp:
                os.remove(tmp)

    def download(self, path: str, dest: str, query: dict | None = None) -> None:
        """Descarga `path` a `dest` con `qlik raw get --output-file`. Es lectura: no pasa por `_authorize`."""
        args = ["raw", "get", path, *self._query_args(query), "--output-file", dest]
        self._with_retries("GET", lambda: self._run(args))

    def upload_datafile(self, local_path: str, name: str, connection_id: str, space_id: str,
                        file_id: str = "") -> dict:
        """Sube un archivo local a DataFiles con `qlik data-file create` (o `update` si ya existe `file_id`).

        Escritura: exige `apply` y un nombre con prefijo permitido. Nunca se reintenta.
        """
        policy.check(name, space_id, "el archivo")
        if not valid_id(connection_id):
            raise SafetyError(f"id de conexión inválido: {connection_id!r}")
        if os.path.splitext(local_path)[1].lower() not in ALLOWED_UPLOAD:
            raise BridgeError(f"extensión no admitida para subir: {local_path}; usa {', '.join(ALLOWED_UPLOAD)}")
        if not os.path.isfile(local_path):
            raise BridgeError(f"no existe el archivo local: {local_path}")
        if file_id:
            if not valid_id(file_id):
                raise SafetyError(f"id de archivo inválido: {file_id!r}")
            args = ["data-file", "update", file_id, "--file", local_path, "--connectionId", connection_id, "--json"]
        else:
            args = ["data-file", "create", "--name", name, "--connectionId", connection_id, "--file", local_path,
                    "--resumable", "--json"]
        self._audit("CLI", f"data-file/{name}", self._apply)
        if not self._apply:
            raise DryRun("CLI", f"data-file/{name}", None)
        res = _parse(self._run(args))
        if not isinstance(res, dict):
            raise BridgeError("respuesta sin datos válidos de data-file")
        return res

    # --- política ----------------------------------------------------------
    def app_writable(self, app_id: str) -> bool:
        if not valid_id(app_id):
            raise SafetyError(f"id de app inválido: {app_id!r}")
        resp = self._raw("GET", f"v1/apps/{app_id}") or {}
        return _writable(resp.get("attributes") or {})

    def _authorize(self, method: str, path: str, body: Any) -> None:
        if re.match(r"v1/(data-connections|data-credentials)(/|$)", path):
            raise SafetyError("las conexiones y credenciales no se crean ni se modifican desde dfemu: "
                              "usa dfemu_connection_request para guiar al usuario")
        ok = False
        if method == "POST" and path == "v1/apps" and isinstance(body, dict):
            attrs = body.get("attributes") or {}
            ok = _writable(attrs)
        elif method == "POST" and re.fullmatch(r"v1/dataflow-apps/[^/]+/actions/copy", path):
            ok = isinstance(body, dict) and _writable({"name": body.get("name"), "spaceId": body.get("spaceId")})
        elif method == "PUT" and (m := re.fullmatch(r"v1/dataflows/([^/]+)", path)):
            if not valid_id(m.group(1)):
                raise SafetyError(f"id de flujo inválido: {m.group(1)!r}")
            df = self._raw("GET", path) or {}
            ok = self.app_writable((df.get("context") or {}).get("dataAppId", ""))
        elif method == "POST" and path == "v1/reloads":
            app = str(body.get("appId", "")) if isinstance(body, dict) else ""
            ok = isinstance(body, dict) and self.app_writable(app)
            if ok:
                self._check_script_actual(app)  # una recarga ejecuta el script vigente, no el que se envió
        elif method == "POST" and path == "v1/dataflow-apps" and isinstance(body, dict):
            ok = _writable({"name": body.get("name"), "spaceId": body.get("spaceId")})  # flujo nuevo vacio
        elif method == "POST" and (m := re.fullmatch(r"v1/dataflow-apps/([^/]+)/datasources", path)):
            ok = self.app_writable(m.group(1))  # el nodo fuente de un flujo: solo en apps emu_
        elif method == "POST" and (m := re.fullmatch(r"v1/reloads/([^/]+)/actions/cancel", path)):
            if not valid_id(m.group(1)):
                raise SafetyError(f"id de recarga inválido: {m.group(1)!r}")
            ok = self.app_writable(str((self._raw("GET", f"v1/reloads/{m.group(1)}") or {}).get("appId", "")))
        elif m := re.fullmatch(r"v1/apps/([^/]+)", path):
            if method == "DELETE":
                ok = self.app_writable(m.group(1))
        elif method == "POST" and path == "v1/data-files/actions/delete":
            items = body.get("delete") if isinstance(body, dict) else None
            ids = [i.get("id") if isinstance(i, dict) else None for i in items] if isinstance(items, list) else []
            if not ids or not all(valid_id(i) for i in ids):
                raise SafetyError("lista de ids de archivos inválida")
            ok = all(_writable(self._raw("GET", f"v1/data-files/{i}") or {}) for i in ids)
        elif method == "POST" and (m := re.fullmatch(r"scheduling/tasks/resources/([^/]+)/actions/reload/(on-time-schedule|on-task-event)", path)):
            ok = self.app_writable(m.group(1))
            if ok and m.group(2) == "on-task-event":  # la tarea previa tambien debe ser de una app emu_
                up = body.get("onTaskId") if isinstance(body, dict) else None
                ok = isinstance(up, str) and self._task_app_writable(up)
        elif method == "POST" and (m := re.fullmatch(r"scheduling/tasks/([^/]+)/actions/start", path)):
            app = self._task_app(m.group(1))
            ok = self.app_writable(app) and self._stores_only_writable(app)
        elif method == "DELETE" and (m := re.fullmatch(r"scheduling/tasks/([^/]+)", path)):
            ok = self._task_app_writable(m.group(1))
        elif method == "PATCH" and (m := re.fullmatch(r"scheduling/tasks/([^/]+)", path)):
            # solo habilitar o deshabilitar: un unico `replace` de /enabled con un booleano
            patch_ok = (isinstance(body, list) and len(body) == 1 and isinstance(body[0], dict)
                        and body[0].get("op") == "replace" and body[0].get("path") == "/enabled"
                        and isinstance(body[0].get("value"), bool) and set(body[0]) == {"op", "path", "value"})
            ok = patch_ok and self._task_app_writable(m.group(1))
        elif method == "POST" and path == "workflows/automations" and isinstance(body, dict):
            ok = _writable({"name": body.get("name"), "spaceId": body.get("spaceId")})
        elif method in ("PUT", "DELETE", "POST") and (m := re.fullmatch(r"workflows/automations/([^/]+)(?:/.*)?", path)):
            ok = self._automation_writable(m.group(1))
        if not ok:
            raise SafetyError(f"escritura no permitida: {method} {path}")

    def _automation_writable(self, automation_id: str) -> bool:
        """Una automatizacion es nuestra si su nombre lleva el prefijo y esta en el espacio permitido."""
        if not valid_id(automation_id):
            raise SafetyError(f"id de automatización inválido: {automation_id!r}")
        resp = self._raw("GET", f"workflows/automations/{automation_id}") or {}
        return _writable({"name": resp.get("name"), "spaceId": resp.get("spaceId")})

    def _task_app(self, task_id: str) -> str:
        if not valid_id(task_id):
            raise SafetyError(f"id de tarea inválido: {task_id!r}")
        return str((self._raw("GET", f"scheduling/tasks/{task_id}") or {}).get("resourceId", ""))

    def _task_app_writable(self, task_id: str) -> bool:
        return self.app_writable(self._task_app(task_id))

    def _check_script_actual(self, app_id: str) -> None:
        """Lanza SafetyError si el script que la app tiene ahora escribe en una tabla no permitida."""
        script = str((self._raw("GET", f"v1/apps/{app_id}/scripts/current") or {}).get("script", ""))
        policy.check_sql(script)

    def _stores_only_writable(self, app_id: str) -> bool:
        """Una tarea solo arranca si todo STORE del script escribe en un archivo permitido (no pisa salidas reales)."""
        return self._check_stores(self.script_get(app_id))

    @staticmethod
    def _check_stores(script: str) -> bool:
        prefijos = "|".join(re.escape(p) for p in policy.load().prefixes)
        words = [mm.start() for mm in re.finditer(r"(?i)\bSTORE\b", script)]
        good = [mm.start() for mm in re.finditer(
            rf"(?i:\bSTORE\s+\[[^\]]+\]\s+INTO)\s+\[lib://[^\]$]*/(?:{prefijos})[^/\]$]*\]", script)]  # sin `$`: una variable se expande al ejecutar
        if words != good:
            raise SafetyError("el script tiene un STORE que no escribe en un archivo permitido por la política; "
                              "la tarea no se ejecuta")
        return True

    def check_reload_app(self, app_id: str) -> None:
        """Comprueba SQL y STORE sobre la misma versión del script antes de encadenar recargas."""
        script = self.script_get(app_id)
        policy.check_sql(script)
        self._check_stores(script)

    def _audit(self, method: str, path: str, applied: bool) -> None:
        os.makedirs(os.path.dirname(self._audit_path) or ".", exist_ok=True)
        line = {"ts": datetime.now(UTC).isoformat(), "method": method, "path": path,
                "applied": applied}
        with open(self._audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")

    def _write(self, method: str, path: str, body: Any = None) -> Any:
        self._authorize(method, path, body)
        self._audit(method, path, self._apply)
        if not self._apply:
            raise DryRun(method, path, body)
        return self._raw(method, path, body=body)

    # --- API pública -------------------------------------------------------
    def get(self, path: str, query: dict | None = None) -> Any:
        return self._raw("GET", path, query=query)

    def get_text(self, path: str) -> str:
        """Lectura de un cuerpo `text/plain` (p. ej. el log de debug de un run): sin parsear como JSON."""
        args = ["raw", "get", path]
        return self._with_retries("GET", lambda: self._run(args))

    def post(self, path: str, body: dict | None = None) -> Any:
        if path == VALIDATE:
            return self._raw("POST", path, body=body)
        return self._write("POST", path, body)

    def put(self, path: str, body: dict) -> Any:
        return self._write("PUT", path, body)

    def delete(self, path: str) -> Any:
        return self._write("DELETE", path)

    def patch(self, path: str, body: list) -> Any:
        return self._write("PATCH", path, body)

    def script_set(self, app_id: str, script: str) -> None:
        policy.check_sql(script)
        if not self.app_writable(app_id):
            raise SafetyError(f"app no permitida para script: {app_id}")
        self._audit("CLI", f"app/{app_id}/script", self._apply)
        if not self._apply:
            raise DryRun("CLI", f"app/{app_id}/script", script)
        fd, tmp = tempfile.mkstemp(suffix=".qvs")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:  # sin traducir CRLF
                f.write(script)
            self._run(["app", "script", "set", tmp, "--app", app_id])
        finally:
            os.remove(tmp)

    def script_get(self, app_id: str) -> str:
        """Script actual de la app (lectura; sirve para cualquier app valida)."""
        if not valid_id(app_id):
            raise SafetyError(f"id de app inválido: {app_id!r}")
        return str((self._raw("GET", f"v1/apps/{app_id}/scripts/current") or {}).get("script", ""))

    def script_validate(self, script: str) -> list:
        """Errores que da el servidor para un script (`v1/apps/validatescript`, sin `--apply`)."""
        return (self.post(VALIDATE, {"script": script}) or {}).get("Errors") or []

    def cli_read(self, args: list[str]) -> str:
        if args[:2] not in (["app", "tables"], ["app", "eval"]):
            raise SafetyError(f"comando de lectura no permitido: {args[:2]}")
        return self._run(args)
