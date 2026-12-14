"""Apps de Qlik script y tareas de recarga."""
from __future__ import annotations

from ... import policy
from ..core import Failed, _app_id, _read_script
from .base import ToolsBase


class AppTools(ToolsBase):
    """Apps de Qlik script y tareas de recarga."""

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

    def task_list(self, app: str) -> str:
        from ... import tasks

        ref = self._flow(app)
        rows = tasks.list_tasks(self.bridge(False), ref.app_id)
        if not rows:
            return f"{ref.name}: sin tareas"
        return "\n".join(f"- {t.get('id')} {'habilitada' if t.get('enabled') else 'deshabilitada'} {t.get('name')}"
                         for t in rows)

    def task_schedule(self, app: str, name: str, recurrence: str, timezone: str = "UTC", enabled: bool = False) -> str:
        from ... import tasks

        ref = self._flow(app)
        self._check_write(ref.name, ref.space_id, "la app de la tarea")
        t = tasks.schedule(self.bridge(True), ref.app_id, name, recurrence, timezone, enabled)
        return f"tarea {t.get('id')} creada ({'habilitada' if t.get('enabled') else 'deshabilitada'})"

    def task_start(self, task: str) -> str:
        from ... import tasks

        return str(tasks.start(self.bridge(True), task).get("message") or "tarea arrancada")

    def task_set_enabled(self, task: str, enabled: bool = True) -> str:
        from ... import tasks

        tasks.set_enabled(self.bridge(True), task, enabled)
        return f"tarea {'habilitada' if enabled else 'deshabilitada'}"

    def task_delete(self, task: str) -> str:
        from ... import tasks

        tasks.delete(self.bridge(True), task)
        return "tarea borrada"

    def app_list(self, space: str = "", query: str = "") -> str:
        from ...remote import DATAFLOW_SUBTYPE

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
