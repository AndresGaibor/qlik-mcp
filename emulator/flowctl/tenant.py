"""Operaciones completas: `resolve`, `push`, `run` y `main` del subcomando."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
from typing import Any, cast
from ..console import utf8
from . import browser, config, graph, recording
from .browser import FlowError


def resolve(ref: str) -> dict:
    """El flujo por nombre exacto o por id (id de app de 24 caracteres, o id de dataflow)."""
    if config.APP_ID.fullmatch(ref):
        try:
            return cast(dict[str, Any], browser.call("GET", f"v1/dataflows/{browser.call('GET', f'v1/dataflow-apps/{ref}')['dataflowId']}"))
        except FlowError:
            raise FlowError(f"no existe una app `{ref}`") from None
    if config.UUID.fullmatch(ref):
        try:
            return cast(dict[str, Any], browser.call("GET", f"v1/dataflows/{browser.call('GET', f'v1/dataflow-apps/{ref}')['dataflowId']}"))
        except FlowError:
            return cast(dict[str, Any], browser.call("GET", f"v1/dataflows/{ref}"))
    items = browser.call("GET", "v1/items?resourceType=app&limit=100&name=" + urllib.parse.quote(ref)) or {}
    hits = [i for i in (items.get("data") or []) if i.get("name") == ref and i.get("resourceSubType") == "dataflow-prep"]
    if len(hits) != 1:
        raise FlowError(f"flujo '{ref}': {len(hits)} coincidencias; use el id")
    return resolve((hits[0].get("resourceAttributes") or {}).get("id") or hits[0]["resourceId"])


def backup(df: dict) -> str:
    os.makedirs(config.BACKUPS, exist_ok=True)
    path = os.path.join(config.BACKUPS, f"{re.sub(r'[^A-Za-z0-9_-]+', '_', df['name'])}-{time.strftime('%Y%m%d-%H%M%S')}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(df, f, ensure_ascii=False, indent=1)
    return path


def push(df: dict, grafo: dict, apply: bool) -> str:
    graph.check_writable(df)
    os.makedirs(os.path.join(config.ROOT, "out"), exist_ok=True)
    with open(os.path.join(config.ROOT, "out", "audit.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.strftime("%FT%T"), "method": "PUT", "path": f"v1/dataflows/{df['id']}", "applied": apply, "via": "browser"}) + "\n")
    if not apply:
        return f"[simulacion] {len(df['graph']['nodes'])} -> {len(grafo['nodes'])} nodos; use --apply"
    saved = backup(df)
    cur = df
    for _ in range(config.MAX_STALE_PUTS):
        body = {k: v for k, v in cur.items() if k != "validity"}
        body["graph"] = grafo
        cur = browser.call("PUT", f"v1/dataflows/{df['id']}", body)
        codes = {x.get("code") for x in cur["validity"].get("nodesConstraintViolations") or []}
        if codes != {"POTENTIAL_STALE_EXPRESSION"}:  # un PUT identico lo limpia (receta de CLAUDE.md)
            break
    return f"{graph.render(cur)}\ncopia: {os.path.relpath(saved, config.ROOT)}"


def _json(s: str) -> dict:
    try:
        v = json.loads(s or "{}")
    except ValueError as e:
        raise FlowError(f"--cfg no es JSON: {e}") from e
    if not isinstance(v, dict):
        raise FlowError("--cfg debe ser un objeto JSON")
    return v


def run(a: argparse.Namespace) -> str:
    if a.action == "ls":
        items = browser.call("GET", "v1/items?resourceType=app&limit=100") or {}
        return "\n".join(f"{(i.get('resourceAttributes') or {}).get('id') or i['resourceId']}  {i['name']}"
                         for i in items.get("data", []) if i.get("resourceSubType") == "dataflow-prep")
    if a.action == "types":
        return "\n".join(f"{t:17} {s['palette']:18} in={','.join(s['in'])} out={','.join(s['out'])}" for t, s in config.PROCESSORS.items())
    if a.action == "capture":  # no necesita un flujo: trabaja sobre la pestana abierta
        return recording.capture(a.step, a.only, a.save)
    df = resolve(a.flow)
    if a.action == "show":
        return graph.render(df, a.full)
    if a.action == "node":
        return json.dumps(graph.find_node(df["graph"], a.node), ensure_ascii=False, indent=1)
    if a.action == "backup":
        return backup(df)
    if a.action == "add":
        t = next((k for k, s in config.PROCESSORS.items() if a.type in (k, s["palette"])), a.type)  # acepta el tipo o el nombre de la paleta
        feeds = {}
        for f in a.feed or []:
            port, _, ref = f.partition("=")
            if not port or not ref:
                raise FlowError(f"--feed espera PUERTO=NODO[:PUERTO], no '{f}'")
            feeds[port] = ref
        g = graph.add_node(df["graph"], t, a.after, a.label or config.PROCESSORS.get(t, {}).get("label", t), _json(a.cfg), feeds)
    elif a.action == "add-source":
        from ..bridge import Bridge, DryRun
        from ..remote import Remote

        app = (df.get("context") or {}).get("dataAppId") or ""
        if not app:
            raise FlowError("no se pudo leer la app del flujo; use el id")
        if not a.apply:
            return f"[simulacion] registraria '{a.dataset}' como fuente y lo pondria en el grafo; use --apply"
        try:
            fuente = Remote(Bridge(apply=True)).add_source(
                app, a.dataset, [c.strip() for c in (a.fields or "").split(",") if c.strip()] or None)
        except DryRun:  # nunca deberia llegar: apply=True
            return "[simulacion] sin --apply no se registra la fuente"
        g = graph.add_source_node(df["graph"], a.label or fuente["table"], fuente["sourceId"], a.to or None)
    elif a.action == "set":
        g = graph.set_node(df["graph"], a.node, _json(a.cfg), a.label)
    elif a.action == "rm":
        g = graph.remove_node(df["graph"], a.node)
    elif a.action == "restore":
        with open(a.file, encoding="utf-8") as f:
            data = json.load(f)
        g = data.get("d", data)["graph"]  # acepta tanto `flow backup` como el volcado {a, d} de la primera copia
    return push(df, g, a.apply)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dfemu flow", description="Control compacto de flujos (sesion de Chrome via playwright-cli)")
    sub = ap.add_subparsers(dest="action", required=True)
    w = argparse.ArgumentParser(add_help=False)
    w.add_argument("--apply", action="store_true", help="escribir en el tenant (sin esto solo simula)")
    sub.add_parser("ls", help="flujos: id y nombre")
    sub.add_parser("types", help="los 24 procesadores de la paleta: tipo, nombre en la interfaz y puertos")
    c = sub.add_parser("capture", help="graba los cuerpos que manda la interfaz (pivot, datasource, import/export...)")
    c.add_argument("step", choices=["start", "dump", "cdp", "adopt"])
    c.add_argument("--only", default="", help="dump: solo peticiones cuya URL contenga este texto; cdp: segundos")
    c.add_argument("--save", default="", help="dump: guarda el JSON completo; adopt: ruta del volcado")
    for name, hlp in (("show", "nodos y aristas en pocas lineas"), ("node", "JSON completo de un nodo"), ("backup", "guarda el flujo en out/backups")):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("flow", help="id (app o dataflow) o nombre exacto")
        if name == "show":
            s.add_argument("--full", action="store_true", help="configuracion completa de cada nodo")
        if name == "node":
            s.add_argument("node", help="prefijo del id o etiqueta")
    s = sub.add_parser("add", help="inserta un procesador tras un nodo", parents=[w])
    s.add_argument("flow"), s.add_argument("type", help="p. ej. filter, field-selector")
    s.add_argument("--after", required=True), s.add_argument("--label"), s.add_argument("--cfg", help="JSON de la configuracion")
    s.add_argument("--feed", action="append", metavar="PUERTO=NODO[:PUERTO]",
                   help="conecta una entrada extra (p. ej. LOOKUP=filtro:REJECT); el servidor exige la LOOKUP de map-fields")
    s = sub.add_parser("add-source", help="registra un dataset del catalogo como fuente", parents=[w])
    s.add_argument("flow"), s.add_argument("--dataset", required=True, help="nombre del dataset (con o sin .csv)")
    s.add_argument("--label"), s.add_argument("--to", help="nodo al que conectarla")
    s.add_argument("--fields", help="columnas separadas por comas (por defecto, la cabecera del CSV local)")
    s = sub.add_parser("set", help="mezcla configuracion en un nodo", parents=[w])
    s.add_argument("flow"), s.add_argument("node"), s.add_argument("--cfg", default="{}"), s.add_argument("--label")
    s = sub.add_parser("rm", help="quita un nodo y reconecta", parents=[w])
    s.add_argument("flow"), s.add_argument("node")
    s = sub.add_parser("restore", help="vuelve a un backup", parents=[w])
    s.add_argument("flow"), s.add_argument("file")
    utf8()  # las etiquetas llevan tildes; la consola de Windows no es UTF-8
    try:
        print(run(ap.parse_args(argv)))
    except FlowError as e:
        sys.exit(f"error: {e}")
    return 0
