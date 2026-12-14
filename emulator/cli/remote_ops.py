"""`dfemu script-node|reload|task`: operaciones puntuales contra el tenant."""
from __future__ import annotations

import argparse
import os
import re
from .. import reload, scriptnode, tasks
from ..bridge import BridgeError, DryRun, SafetyError
from ..remote import BASE_APP_ID, UnsupportedGraph
from . import common


def _script_node(a: argparse.Namespace) -> int:
    with open(a.script, encoding="utf-8") as fh:
        text = fh.read()
    try:
        res = scriptnode.push_script_node(common.Remote(common.make_bridge(a.apply)), a.base_app or BASE_APP_ID, a.source, a.node, text, a.target)
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
        return 0
    except (BridgeError, SafetyError, UnsupportedGraph) as e:
        print(f"error: {e}")
        return 1
    status = res.validity.get("status")
    print(f"validez: {status}")
    for v in res.validity.get("nodesConstraintViolations") or []:
        print(f"   - {v.get('code')}: {v.get('title')}")
    if res.script:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(res.script.split("///$tab Generated", 1)[-1])
        print(f"script generado en {a.out}; para ejecutarlo en el tenant y compararlo con la traduccion: "
              f"dfemu translate {a.out} --compare --apply")
    return 0 if status in ("VALID", "UNCHANGED") else 1


def _reload(a: argparse.Namespace) -> int:
    b = common.make_bridge(a.apply)
    app = a.app
    try:
        if not re.fullmatch(r"[0-9a-f]{24}", app):  # 24 hex = id; si no, puede ser el nombre de un flujo
            try:
                app = common.Remote(common.make_bridge(False)).find(app).app_id
            except (BridgeError, SafetyError):
                # `valid_id` solo garantiza que la cadena se puede poner en una ruta: un nombre
                # como `no-es-un-id` lo pasaba y acababa en `v1/reloads` como si fuera una app.
                if not re.fullmatch(r"[A-Za-z0-9]{24}", app):
                    print(f"error: ni id de app ni flujo `{app}`")
                    return 1
        r = reload.run(b, app, wait_for=not a.no_wait, timeout=a.timeout, interval=a.interval)
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
        return 0
    except (BridgeError, SafetyError, ValueError) as e:
        print(f"error: {e}")
        return 1
    print(reload.summary(r))
    return 0 if r.get("ok") is not False else 1


def _task(a: argparse.Namespace) -> int:
    b = common.make_bridge(a.apply)
    try:
        if a.action == "ls":
            for t in tasks.list_tasks(b, a.app):
                print(f"{t.get('id')}  {'habilitada' if t.get('enabled') else 'deshabilitada'}  {t.get('name')}")
        elif a.action == "schedule":
            t = tasks.schedule(b, a.app, a.name, a.recurrence, a.timezone, a.enable)
            print(f"tarea {t.get('id')} creada ({'habilitada' if t.get('enabled') else 'deshabilitada'})")
        elif a.action == "chain":
            t = tasks.chain(b, a.app, a.name, a.after, a.on, a.enable)
            print(f"tarea {t.get('id')} creada: se ejecuta cuando {a.after} termina ({a.on})")
        elif a.action == "start":
            print(tasks.start(b, a.task).get("message", "iniciada"))
        elif a.action == "runs":
            for r in tasks.runs(b, a.task):
                print(f"{r.get('id')}  {r.get('status')}  {r.get('startedAt', '')}  {r.get('endedAt', '')}")
        elif a.action in ("enable", "disable"):
            tasks.set_enabled(b, a.task, a.action == "enable")
            print(f"tarea {'habilitada' if a.action == 'enable' else 'deshabilitada'}")
        elif a.action == "rm":
            tasks.delete(b, a.task)
            print("tarea borrada")
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
    except (BridgeError, SafetyError, ValueError) as e:
        print(f"error: {e}")
        if "CHO-012" in str(e):
            print("la tarea esta deshabilitada: habilitela con `task enable TAREA --apply`")
        return 1
    return 0
