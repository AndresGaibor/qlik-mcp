"""Emulador local, cobertura, comparacion, conocimiento y diagnostico."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from ... import diagnose, knowledge, redact
from ..core import Failed, USER_ACTION, _app_id, _lineas_diagnostico, _lineas_saber
from .base import ToolsBase


class InsightTools(ToolsBase):
    """Emulador local, cobertura, comparacion, conocimiento y diagnostico."""

    def emulate(self, file: str, data_dir: str = "data/practica", head: int = 3) -> str:
        from ... import compare, dfw, runner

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

    def coverage(self, stub: bool = False) -> str:
        from ... import coverage as cov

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

        from ... import compare as cmp_mod
        from ... import dfw, oracle, runner
        from ...remote import BASE_APP_ID, Remote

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
        from ... import automate, connections
        from ...remote import DATAFLOW_SUBTYPE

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
        from ... import doctor as diagnostico

        lineas: list[str] = []
        diagnostico.run(online, self.root, self.env, echo=lineas.append)
        return "\n".join(lineas)
