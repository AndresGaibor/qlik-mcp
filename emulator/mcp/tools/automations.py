"""Automatizaciones de Qlik Cloud: crear, actualizar, ejecutar y leer runs."""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import PurePosixPath
from typing import Any

from ... import diagnose, jsonio, policy, redact
from ...bridge import BridgeError, SafetyError
from ..core import Denied, Failed, RUN_FAILED, RUN_TERMINAL, USER_ACTION, _error_de_run, _lineas_diagnostico
from .base import ToolsBase


def _sin_ip(texto: str) -> str:
    """El nombre de la conexión de Impala suele llevar la IP del servidor: no se muestra."""
    return re.sub(r"\d{1,3}(?:\.\d{1,3}){3}", "<ip>", texto)


class AutomationTools(ToolsBase):
    """Automatizaciones de Qlik Cloud: crear, actualizar, ejecutar y leer runs."""

    def automation_create(self, name: str, description: str = "", space: str = "",
                          workspace: dict[str, Any] | None = None, workspace_file: str = "",
                          base: str = "", params: dict[str, Any] | None = None,
                          reload_apps: list[str] | None = None) -> str:
        """Crea una automatizacion vacia, desde un `workspace`, desde el de `base` con sus `p_` cambiados,
        o como secuencia de recargas de `reload_apps` (app por id o nombre, en orden).

        `base` es el id de una automatizacion existente: solo se lee, nunca se modifica.
        `reload_apps` solo crea la automatizacion: no la ejecuta.
        """
        from ... import automate, automate_templates

        if reload_apps is not None:
            if workspace is not None or workspace_file or base or params is not None:
                raise Failed("`reload_apps` no se combina con `workspace`, `workspace_file`, `base` ni `params`")
            if not isinstance(reload_apps, list) or not reload_apps or not all(
                    isinstance(a, str) and a.strip() for a in reload_apps):
                raise Failed("`reload_apps` debe ser una lista no vacía de textos (ids o nombres de app)")
            space_id = self.remote(False).space_id(space)
            self._check_write(name, space_id, "el nombre de la automatizacion")
            apps = self._apps_recargables(reload_apps)
            pasos = automate_templates.recargas([str(app.app_id) for app in apps])
            a = automate.new(self.bridge(True), name, automate_templates.build_workspace(pasos), description, space_id)
            nombres = ", ".join(str(app.name) for app in apps)
            return f"automatizacion creada: {a.get('name')} ({a.get('id')}) con {len(apps)} recargas en orden: {nombres}"

        if workspace_file:
            if workspace is not None:
                raise Failed("pasa `workspace` o `workspace_file`, no ambos")
            workspace = jsonio.read_object(workspace_file)
        if base and workspace is not None:
            raise Failed("pasa `base` o `workspace`/`workspace_file`, no ambos")
        if params is not None and not base:
            raise Failed("`params` necesita `base`: los parametros p_ se toman de esa automatizacion")
        space_id = self.remote(False).space_id(space)
        self._check_write(name, space_id, "el nombre de la automatizacion")
        if base:
            workspace = self._workspace_de_base(base, {} if params is None else params)
        a = automate.new(self.bridge(True), name, workspace, description, space_id)
        origen = f" desde {base} (parametros: {', '.join(sorted(params or {})) or 'ninguno'})" if base else ""
        return f"automatizacion creada: {a.get('name')} ({a.get('id')}){origen}"

    def _apps_recargables(self, refs: list[str]) -> list[Any]:
        """Apps de `refs` (id o nombre), en su orden, listas para recargar desde una automatización.

        Todas se resuelven y se comprueban antes de crear nada: la política de escritura, que no se repitan
        y que su script cumpla las guardas de `Bridge` (SQL y STORE a archivos permitidos).
        """
        apps = [self._app(ref) for ref in refs]
        for app in apps:
            self._check_write(str(app.name), str(app.space_id), "la app a recargar")
        if len({app.app_id for app in apps}) != len(apps):
            raise Failed("`reload_apps` repite apps")
        for app in apps:
            try:
                self.bridge(False).check_reload_app(str(app.app_id))
            except SafetyError as e:
                raise Denied(str(e)) from e
        return apps

    def _workspace_de_base(self, base: str, params: dict[str, Any]) -> dict[str, Any]:
        """Copia del workspace de `base` con sus `p_` cambiados; los valores pasan por la misma validación que `set_params`.

        Solo se lee la automatización base: el cambio se hace sobre la copia y la creación es un POST nuevo.
        """
        from ... import automate, automate_templates

        source = automate.show(self.bridge(False), base)
        self._check_write(source.get("name", ""), source.get("spaceId", ""), "la automatización plantilla")
        ws = source.get("workspace")
        if not isinstance(ws, dict):
            raise Failed(f"{base} no tiene workspace que copiar")
        return automate_templates.aplica_params(ws, params)

    def automation_set_enabled(self, automation: str, enabled: bool = True) -> str:
        from ... import automate

        a = (automate.enable if enabled else automate.disable)(self.bridge(True), automation)
        return f"{a.get('name')}: {'habilitada' if enabled else 'deshabilitada'}"

    def automation_template(self, template: str, name: str, params: dict[str, Any],
                            space: str = "", script_template: str = "") -> str:
        from ... import automate, automate_templates

        if not all(isinstance(v, str) for v in params.values()):
            raise Failed("`params`: todos los valores deben ser texto")
        steps = automate_templates.plantilla(template, params, script_template)
        space_id = self.remote(False).space_id(space)
        self._check_write(name, space_id, "el nombre de la automatizacion")
        a = automate.new(self.bridge(True), name, automate_templates.build_workspace(steps), "", space_id)
        return f"automatizacion creada: {a.get('name')} ({a.get('id')}) desde la plantilla {template}"

    def pipeline_create(self, flow: str, tables: Any = "", mode: str = "replace", database: str = "default",
                        connection: str = "", name: str = "", run: bool = False, dry_run: bool = False) -> str:
        """Data Flow -> Impala en un paso: crea la automatizacion que lee, en cada ejecucion, lo que el flujo escribe.

        El usuario no declara esquema ni tipos: el escritor los mide al ejecutarse. `dry_run` solo muestra el plan.
        """
        from ... import automate, automate_templates, impala, pipeline

        ref = self._flow(flow)
        self._check_write(str(ref.name), str(ref.space_id), "el Data Flow que recarga la automatización")
        script = str(self.bridge(False).script_get(ref.app_id))
        try:
            if isinstance(tables, str) and "=" in tables:
                tables = impala.serializa_tablas(tables)
                tables = dict(par.split("=", 1) for par in tables.split("|")) if tables else ""
            destinos = pipeline.plan(script, tables, mode, database)
            if isinstance(tables, str) and tables:
                tables = {PurePosixPath(destinos[0]["source"]).stem: tables}
            serializadas = impala.serializa_tablas(tables) if tables else ""
            remote = self.remote(False)
            espacios = {str(s["id"]): str(s["name"]) for s in remote.spaces()}
            conexion = pipeline.impala_connection(remote.connections(None), espacios, connection)
        except ValueError as e:
            raise Failed(str(e)) from e
        auto = name or pipeline.automation_name(str(ref.name))
        escritora = f"{auto}_app"
        resumen_nombre = f"{auto}_resumen.csv"
        plan = "\n".join(f"- {d['source'].rsplit('/', 1)[-1]} -> {d['database']}.{d['table']} ({d['mode']})" for d in destinos)
        if dry_run:
            return (f"plan (no se creo nada): automatizacion {auto}, app escritora {escritora}, conexion Impala {_sin_ip(conexion)}\n{plan}\n"
                    "la lista de archivos se vuelve a leer del Data Flow en cada ejecucion; los tipos se miden al ejecutar; "
                    "cambia modo, base o nombres con dfemu_automation_set_params (mode, database, tables)")
        space_id = remote.space_id("")
        self._check_write(auto, space_id, "el nombre de la automatizacion")
        self._check_write(escritora, space_id, "la app escritora")
        self._check_write(resumen_nombre, space_id, "el CSV de resumen")
        espacio = espacios.get(space_id, "")
        try:
            app_id = str(self._app(escritora).app_id)
        except Failed:
            app_id = self.remote(True).create_app(escritora, space_id)
        params = {"app": app_id, "dataflow": str(ref.name), "connection": conexion, "mode": mode,
                  "database": database, "tables": serializadas,
                  "summary": f"lib://{espacio}:DataFiles/{resumen_nombre}"}
        steps = automate_templates.plantilla("dataflow_to_impala", params)
        a = automate.new(self.bridge(True), auto, automate_templates.build_workspace(steps), "", space_id)
        salida = (f"pipeline creado: {a.get('name')} ({a.get('id')}); escribe en Impala:\n{plan}\n"
                  "ejecutalo con dfemu_automation_run; cambia modo, base o nombres con dfemu_automation_set_params "
                  "(mode, database, tables)")
        if run:
            t0 = time.monotonic()
            salida += "\n" + self.automation_run(str(a.get("id")))
            salida += (f"\ntiempo de la ejecucion: {time.monotonic() - t0:.1f} s"
                       f"\nresumen por archivo: dfemu_file_download file={resumen_nombre}")
        return salida

    def automation_set_params(self, automation: str, params: dict[str, Any]) -> str:
        from ... import automate_templates

        a = automate_templates.set_params(self.bridge(True), automation, params)
        return f"{a.get('name')}: parametros fijados ({', '.join(sorted(params)) or 'ninguno'})"

    def automation_run(self, automation: str, context: str = "api", wait: bool = True,
                       timeout: float = 300) -> str:
        from ... import automate

        b = self.bridge(True)
        r = automate.run(b, automation, context)
        rid = r.get("id")
        if not wait or not rid:
            return f"ejecucion lanzada: {rid} ({r.get('status')})"
        deadline = time.monotonic() + float(timeout)
        seen: list[str] = []
        while True:
            runs = automate.runs(b, automation) or []
            cur = next((x for x in runs if x.get("id") == rid), None)
            if cur:
                status = str(cur.get("status") or "").lower().replace("_", " ")
                if not seen or seen[-1] != status:
                    seen.append(status)
                    self._progress(f"{automation}: {status}")
                if status in RUN_TERMINAL:
                    break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Failed(f"timeout esperando la ejecucion {rid}: {seen[-1] if seen else 'sin estado'}; "
                             "consulta dfemu_automation_runs antes de volver a lanzarla")
            time.sleep(min(2, remaining))
        resumen = f"ejecucion {rid}: {' / '.join(seen) or 'sin estado'}"
        if status in RUN_FAILED:
            return resumen + "\n" + self._run_fallido(b, automation, rid)
        return resumen + self._recargas_fallidas(b, automation, rid)

    def _recargas_fallidas(self, b: Any, automation: str, rid: str) -> str:
        """Avisa si falla una recarga en automatizaciones anteriores a Throw Error On Failed Reload."""
        from ... import automate

        try:
            log = str(automate.run_debug(b, automation, rid).get("log") or "")
        except BridgeError:
            return ""
        fallidas: list[str] = []
        for linea in log.splitlines():
            try:
                paso = json.loads(linea)
            except ValueError:
                continue
            salida = paso.get("out") if isinstance(paso, dict) else None
            if isinstance(salida, dict) and str(salida.get("status")).upper() in ("FAILED", "ABORTED"):
                fallidas.append(f"{paso.get('block')}: recarga {salida.get('status')} de la app {salida.get('appId')}")
        if not fallidas:
            return ""
        return ("\nAVISO: el run termino `finished` pero una recarga fallo ("
                + "; ".join(redact.texto(f) for f in fallidas)
                + "). Lee el log con dfemu_app_reload en esa app y corrige antes de fiarte del resultado.")

    def _run_fallido(self, b: Any, automation: str, rid: str) -> str:
        """Error del run, primeras líneas del log de debug y diagnóstico (todo redactado)."""
        from ... import automate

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
        from ... import automate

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
        from ... import reload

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

    def automation_show(self, automation: str) -> str:
        from ... import automate

        return json.dumps(automate.show(self.bridge(False), automation), ensure_ascii=False, indent=1)

    def automation_update(self, automation: str, name: str = "", description: str = "",
                          workspace: dict[str, Any] | None = None, workspace_file: str = "") -> str:
        from ... import automate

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
        from ... import automate

        espacio = str(automate.show(self.bridge(False), automation).get("spaceId") or "")
        self._check_write(name, espacio, "el nombre de la copia")
        a = automate.copy(self.bridge(True), automation, name, espacio)
        return f"copia creada: {a.get('name')} ({a.get('id')})"

    def automation_stop(self, automation: str, run_id: str) -> str:
        from ... import automate

        r = automate.stop(self.bridge(True), automation, run_id)
        return f"{run_id}: {r.get('status', 'parada solicitada')}"

    def automation_list(self, query: str = "") -> str:
        from ... import automate

        pol = policy.load()
        lineas = []
        for a in automate.ls(self.bridge(False)):
            nombre = str(a.get("name", ""))
            if query and query.lower() not in nombre.lower():
                continue
            marca = " [escribible]" if pol.writable(nombre, a.get("spaceId")) else ""
            lineas.append(f"- {nombre} ({a.get('id')}) {a.get('state', '')}{marca}")
        return "\n".join(lineas) or "sin automatizaciones"

    def automation_delete(self, automation: str) -> str:
        from ... import automate

        info = automate.show(self.bridge(False), automation)
        self._check_write(str(info.get("name") or ""), str(info.get("spaceId") or ""), "la automatizacion a borrar")
        automate.rm(self.bridge(True), automation)
        return f"automatizacion borrada: {info.get('name')} ({automation})"
