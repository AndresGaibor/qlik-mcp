"""`dfemu flow`: control de flujos del tenant pensado para agentes.

Salida compacta (una linea por nodo) para no llenar el contexto, copia de seguridad antes de cada
escritura y sin API key: usa la sesion de Chrome ya iniciada en Qlik Cloud, a traves de
`playwright-cli` (docs/banco-de-pruebas/03-control-de-flujos.md). Las escrituras exigen --apply.
"""
import argparse
import copy
import contextlib
import json
import os

from .console import utf8
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid
from typing import Any, cast

from . import jsonio, policy
from .bridge import ROOT, valid_id

SESSION = os.environ.get("DFEMU_BROWSER_SESSION", "chrome")
BACKUPS = os.path.join(ROOT, "out", "backups")
MAX_STALE_PUTS = 6  # igual que Remote.push_graph: un PUT mas por cada nivel de calculate-fields encadenado
# Catalogo de los 24 procesadores de la paleta: tipo -> {palette, label, in, out, cfg inicial}, medido con scripts/ui_probe.py
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "processors.json"), encoding="utf-8") as _f:
    PROCESSORS = json.load(_f)
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
APP_ID = re.compile(r"[A-Za-z0-9]{24}")  # id de app del tenant (el dataflow va aparte)


class FlowError(Exception):
    pass


# --- transporte: fetch desde la pestana de Qlik Cloud de tu Chrome -----------------------------
_JS = r"""async page => {
  const p = page.context().pages().find(x => /qlikcloud\.com/.test(x.url()));
  if (!p) return JSON.stringify({status: 0, body: 'no hay pestana de Qlik Cloud abierta'});
  return JSON.stringify(await p.evaluate(async ([m, path, body]) => {
    const h = {'content-type': 'application/json'};
    if (m !== 'GET') h['qlik-csrf-token'] = (await fetch('/api/v1/csrf-token')).headers.get('qlik-csrf-token');
    const r = await fetch('/api/' + path, {method: m, headers: h, body: body === null ? undefined : JSON.stringify(body)});
    return {status: r.status, body: await r.text()};
  }, ARGS));
}"""


def run_js(script: str) -> Any:
    """Corre un `async page => ...` en la sesion de playwright-cli y devuelve su valor ya decodificado."""
    fd, tmp = tempfile.mkstemp(suffix=".js")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(script)
    try:
        p = subprocess.run(["playwright-cli", f"-s={SESSION}", "--raw", "run-code", f"--filename={tmp}"],
                           capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=90,
                           shell=os.name == "nt", check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise FlowError(f"playwright-cli no responde: {e}") from e
    finally:
        os.remove(tmp)
    try:
        value = json.loads(p.stdout)
    except ValueError as e:
        raise FlowError(f"sesion '{SESSION}' no disponible (attach: playwright-cli attach --cdp=chrome): {(p.stdout + p.stderr)[:200]}") from e
    if isinstance(value, str):  # el script devolvio JSON.stringify(...): se decodifica la segunda vez
        with contextlib.suppress(ValueError):
            value = json.loads(value)
    return value


def call(method: str, path: str, body: object = None) -> Any:
    r = run_js(_JS.replace("ARGS", json.dumps([method, path, body])))
    if r["status"] == 0 or r["status"] >= 400:
        raise FlowError(f"{method} {path} -> {r['status']}: {r['body'][:300]}")
    return json.loads(r["body"]) if r["body"].strip() else None  # el sobre {status, body} lo pone _JS


# --- captura de los cuerpos que solo manda la interfaz ---------------------------------------
# La interfaz arma en el cliente los cuerpos de pivot, map-fields, subflow, nodo script, datasource
# e import/export: por API ese cuerpo no se puede adivinar (ADF-500). Este grabador los recoge de la
# pestana de Qlik Cloud ya abierta, que es la unica fuente que queda.
_CAPTURE_START = r"""async page => {
  const p = page.context().pages().find(x => /qlikcloud\.com/.test(x.url()));
  if (!p) return JSON.stringify({ok: false, msg: 'no hay pestana de Qlik Cloud abierta'});
  const n = await p.evaluate(() => {
    if (window.__dfemuCap) return window.__dfemuCap.length;
    window.__dfemuCap = [];
    const push = (o) => { try { window.__dfemuCap.push(o); } catch (e) {} };
    const of = window.fetch;
    window.fetch = async (...a) => {
      let url = '', method = 'GET', body = null;
      try { const t = a[0]; url = typeof t === 'string' ? t : (t && t.url) || ''; const o = a[1] || {};
            method = o.method || (t && t.method) || 'GET'; body = o.body === undefined ? null : String(o.body); } catch (e) {}
      const r = await of(...a);
      let text = null;
      try { text = await r.clone().text(); } catch (e) {}
      push({url, method, req: body, status: r.status, res: text});
      return r;
    };
    const oo = XMLHttpRequest.prototype.open, os = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function (m, u) { this.__m = m; this.__u = u; return oo.apply(this, arguments); };
    XMLHttpRequest.prototype.send = function (b) {
      const self = this;
      this.addEventListener('load', () => push({url: String(self.__u), method: self.__m,
        req: typeof b === 'string' ? b : null, status: self.status, res: self.responseText || ''}));
      return os.apply(this, arguments);
    };
    return 0;
  });
  return JSON.stringify({ok: true, n, msg: 'grabador activo: haz la accion en la interfaz y luego `dfemu flow capture dump`'});
}"""

_CAPTURE_DUMP = r"""async page => {
  const p = page.context().pages().find(x => /qlikcloud\.com/.test(x.url()));
  if (!p) return JSON.stringify({ok: false, msg: 'no hay pestana de Qlik Cloud abierta', items: []});
  const items = await p.evaluate(() => window.__dfemuCap || []);
  return JSON.stringify({ok: true, items});
}"""


def capture_summary(items: list, only: str = "") -> str:
    """Una linea por peticion. La URL sale sin host: el host lleva el tenant."""
    rows = []
    for it in items:
        url = re.sub(r"^https?://[^/]+", "", str(it.get("url") or ""))
        if only and only not in url:
            continue
        rows.append(f"{it.get('method')!s:6} {url[:78]:78} {it.get('status')}  "
                    f"req {len(it.get('req') or ''):6}  res {len(it.get('res') or ''):6}")
    return "\n".join(rows) or "sin peticiones capturadas"


def capture_cdp(seconds: int = 120, out: str = "out/captures/cdp.jsonl", match: str = "dataflow") -> str:
    """Graba la red con CDP (Node) mientras haces la accion en la pestaña.

    El gancho de `fetch` de `capture start` se pierde al recargar y no ve service workers; este grabador
    escucha el protocolo de Chrome y no se pierde nada. Necesita la instancia con --remote-debugging-port.
    """
    import subprocess

    script = os.path.join(ROOT, "scripts", "cdp_capture.mjs")
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    try:
        p = subprocess.run(["node", script, "--port", os.environ.get("DFEMU_CDP_PORT", "9222"),
                            "--match", match, "--out", out, "--seconds", str(int(seconds))],
                           capture_output=True, text=True, encoding="utf-8", timeout=seconds + 60,
                           shell=os.name == "nt", check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise FlowError(f"no se pudo grabar con CDP: {e}") from e
    lineas = []
    if os.path.exists(out):
        with open(out, encoding="utf-8") as f:
            for linea in f:
                try:
                    o = json.loads(linea)
                except ValueError:
                    continue
                if o.get("method"):
                    lineas.append(f"{o['method']:6} {str(o.get('url'))[:70]:70} req {o.get('reqBytes')}")
    detalle = "\n".join(lineas) or "(sin peticiones)"
    lineas_out = p.stdout.strip().splitlines()
    cabecera = lineas_out[0] if lineas_out else "grabador"
    return f"{cabecera}\n{detalle}"


INTERESANTES = ("actions/schema", "datasources", "export", "import", "actions/copy")


def capture_adopt(path: str) -> str:
    """Resume un volcado del grabador CDP y saca lo que sirve para fabricar la herramienta.

    Devuelve, por peticion interesante (esquema, datasource, export/import), el metodo, la ruta, el tamano y
    el cuerpo ya formateado: es lo que se pega en la herramienta y en el caso de bateria.
    """
    if not os.path.exists(path):
        raise FlowError(f"no existe {path}: graba antes con `dfemu flow capture cdp`")
    piezas, reqs = [], 0
    with open(path, encoding="utf-8") as f:
        for linea in f:
            try:
                o = json.loads(linea)
            except ValueError:
                continue
            url = str(o.get("url") or "")
            if o.get("method"):
                reqs += 1
                if not any(x in url for x in INTERESANTES):
                    continue
                cuerpo = o.get("req")
                try:
                    pretty = json.dumps(json.loads(cuerpo), ensure_ascii=False, indent=1) if cuerpo else "(sin cuerpo)"
                except (ValueError, TypeError):
                    pretty = f"(no es JSON: {str(cuerpo)[:120]})"
                piezas.append(f"### {o['method']} {url}\n```json\n{pretty[:4000]}\n```")
    if not piezas:
        return (f"{reqs} peticiones leidas de {path} y ninguna crea nada: repite la accion en la interfaz "
                f"({', '.join(INTERESANTES)})")
    return f"{len(piezas)} peticiones utiles de {reqs}\n\n" + "\n\n".join(piezas)


def capture(action: str, only: str = "", out: str = "") -> str:
    """start: instala el grabador; dump: vuelca lo capturado (con `out`, guarda el JSON completo)."""
    if action == "adopt":
        return capture_adopt(out or "out/captures/cdp.jsonl")
    if action == "cdp":
        return capture_cdp(int(only or 120), out or "out/captures/cdp.jsonl")
    if action == "start":
        r = run_js(_CAPTURE_START)
        return r.get("msg") if r.get("ok") else f"error: {r.get('msg')}"
    if action != "dump":
        raise FlowError(f"accion de captura desconocida: {action}")
    r = run_js(_CAPTURE_DUMP)
    if not r.get("ok"):
        raise FlowError(r.get("msg") or "no se pudo leer la captura")
    items = r.get("items") or []
    if out:
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        return f"{capture_summary(items, only)}\n\n{len(items)} peticiones guardadas en {out}"
    return capture_summary(items, only)


# --- politica de escritura ------------------------------------------------------------------
def _allowed_names() -> set:
    """Nombres extra autorizados por el usuario en dfemu.local.json (ignorado por git): `allow_flows`."""
    try:
        return set(jsonio.read_object(os.path.join(ROOT, "dfemu.local.json")).get("allow_flows", []))
    except (OSError, ValueError):
        return set()


def check_writable(df: dict) -> None:
    name = df.get("name", "")
    if name in _allowed_names():
        return
    app = (valid_id(aid := (df.get("context") or {}).get("dataAppId", "")) and call("GET", f"v1/apps/{aid}")) or {}
    attrs = app.get("attributes") or {}
    if not policy.load().writable(attrs.get("name"), attrs.get("spaceId")):
        raise FlowError(f"'{name}' no se puede escribir: su nombre o su espacio no están en la política de escritura "
                        "(write_spaces/write_prefixes de dfemu.local.json) ni en allow_flows")


# --- operaciones sobre el grafo (puras) -------------------------------------------------------
def find_node(g: dict[str, Any], ref: str) -> dict[str, Any]:
    """La etiqueta exacta manda sobre el prefijo del id: un uuid puede empezar por las mismas letras."""
    hits = ([n for n in g["nodes"] if n["label"].lower() == ref.lower()]
            or [n for n in g["nodes"] if n["id"].startswith(ref)])
    if len(hits) != 1:
        raise FlowError(f"nodo '{ref}': {len(hits)} coincidencias entre {[n['id'][:8] + ' ' + n['label'] for n in g['nodes']]}")
    return cast(dict[str, Any], hits[0])


def _handle(n: dict, side: str, kind: str = "DEFAULT") -> dict | None:
    """Primer puerto del nodo con ese tipo, o None si el nodo no lo tiene."""
    return next((h for h in (n.get("handles") or {}).get(side, []) if h["type"] == kind), None)


def _edge(g: dict, sh: str, th: str) -> dict:
    owner = {h["id"]: n["id"] for n in g["nodes"] for s in (n.get("handles") or {}).values() for h in s}
    return {"id": f"reactflow__edge-{owner[sh]}{sh}-{owner[th]}{th}", "sourceHandle": sh, "targetHandle": th}


REQ_IN = {"map-fields": ["LOOKUP"]}  # medido: el servidor exige la entrada LOOKUP conectada


def _ref_handle(g: dict, ref: str) -> dict:
    """`nodo` o `nodo:PUERTO` -> el handle de salida que se conecta."""
    node, _, port = ref.partition(":")
    h = _handle(find_node(g, node), "outgoing", port or "DEFAULT")
    if not h:
        raise FlowError(f"'{node}' no tiene salida {port or 'DEFAULT'}")
    return h


def add_node(g: dict, ctype: str, after: str, label: str, cfg: dict,
             feeds: dict[str, str | list[str]] | None = None) -> dict:
    """Inserta un procesador tras `after`: todo lo que colgaba de su salida DEFAULT pasa a colgar del nuevo.

    `feeds` conecta entradas extra por tipo de puerto: {"LOOKUP": "filtro:REJECT"}. Una lista conecta cada
    referencia al siguiente puerto libre de ese tipo, en orden ({"OPTIONAL": ["a", "b"]}). Las que el servidor
    exige (REQ_IN) y queden al aire se rechazan aqui, para no subir un grafo que el tenant marca INVALID
    con NODE_TOPOLOGY_NOT_FULFILLED.
    """
    g = copy.deepcopy(g)
    a = find_node(g, after)
    out = _handle(a, "outgoing")
    if not out:
        raise FlowError(f"'{a['label']}' no tiene salida")
    spec = PROCESSORS.get(ctype, {"in": ["DEFAULT"], "out": ["DEFAULT"], "cfg": {}})  # tipo desconocido: un puerto de cada
    new_id = str(uuid.uuid4())
    ins = [{"id": str(uuid.uuid4()), "type": t} for t in spec["in"]]
    outs = [{"id": str(uuid.uuid4()), "type": t} for t in spec["out"]]
    h_in, h_out = next((h["id"] for h in ins if h["type"] == "DEFAULT"), ins[0]["id"]), outs[0]["id"]  # `script` solo tiene entradas OPTIONAL
    base = copy.deepcopy(spec["cfg"])
    cfg = merge(base, {**cfg, "$state": cfg.get("$state", "CONFIGURED")}) if cfg else base  # con configuracion propia pasa a CONFIGURED
    pos = a["graphical"]["position"]
    nuevo = {
        "type": "processor", "id": new_id, "label": label,
        "graphical": {"position": {"x": pos["x"] + 160, "y": pos["y"] + 140}},
        "handles": {"incoming": ins, "outgoing": outs},
        "component": {"type": ctype, "properties": {"configuration": cfg}}}
    g["nodes"].append(nuevo)
    for e in g["edges"]:
        if e["sourceHandle"] == out["id"]:
            e["sourceHandle"] = h_out
    for e in g["edges"]:
        e.update(_edge(g, e["sourceHandle"], e["targetHandle"]))
    g["edges"].append(_edge(g, out["id"], h_in))
    for port, ref in (feeds or {}).items():
        refs = [ref] if isinstance(ref, str) else ref
        libres = [h for h in ins if h["type"] == port and h["id"] != h_in]
        if len(libres) < len(refs):
            raise FlowError(f"'{label}' tiene {len(libres)} entradas {port}; pediste {len(refs)}")
        for th, r in zip(libres[:len(refs)], refs, strict=True):
            g["edges"].append(_edge(g, _ref_handle(g, r)["id"], th["id"]))
    al_aire = [p for p in REQ_IN.get(ctype, [])
               if (h := _handle(nuevo, "incoming", p)) and not any(e["targetHandle"] == h["id"] for e in g["edges"])]
    if al_aire:  # el servidor lo marca NODE_TOPOLOGY_NOT_FULFILLED, asi que se dice antes de subirlo
        raise FlowError(f"{ctype} necesita {' y '.join(al_aire)} conectada: pasa feeds={{'{al_aire[0]}': 'nodo[:PUERTO]'}}")
    return g


def merge(dst: dict, patch: dict) -> dict:
    for k, v in patch.items():
        dst[k] = merge(dst[k], v) if isinstance(dst.get(k), dict) and isinstance(v, dict) else v
    return dst


def set_node(g: dict, ref: str, cfg: dict, label: str | None) -> dict:
    g = copy.deepcopy(g)
    n = find_node(g, ref)
    if cfg:
        merge(n["component"].setdefault("properties", {}).setdefault("configuration", {}), cfg)
    if label:
        n["label"] = label
    return g


def add_source_node(g: dict, label: str, entity_id: str, to: str | None = None) -> dict:
    """Añade el nodo fuente con el `sourceId` que devuelve `POST .../datasources`.

    La interfaz lo deja con esta forma exacta (medido): `type: source`, un único handle de salida y el
    `dataEntity.entityId` apuntando a la fuente registrada. `to` lo conecta a un nodo existente.
    """
    g = copy.deepcopy(g)
    h_out = {"id": str(uuid.uuid4()), "type": "DEFAULT"}
    pos = [n["graphical"]["position"] for n in g["nodes"] if n.get("graphical")] or [{"x": 0, "y": 0}]
    nuevo = {"type": "source", "id": str(uuid.uuid4()), "label": label,
             "graphical": {"position": {"x": min(p["x"] for p in pos) - 260, "y": min(p["y"] for p in pos)}},
             "handles": {"outgoing": [h_out]},
             "component": {"type": "analyticsSource",
                           "properties": {"configuration": {}, "dataEntity": {"entityId": entity_id},
                                          "type": "dataset"}}}
    g["nodes"].append(nuevo)
    if to:
        destino = find_node(g, to)
        h_in = _handle(destino, "incoming")
        if not h_in:
            raise FlowError(f"'{destino['label']}' no tiene entrada")
        # si el destino ya tenia una entrada conectada, la nueva arista la deja sin efecto: se rechaza
        if any(e["targetHandle"] == h_in["id"] for e in g["edges"]):
            raise FlowError(f"'{destino['label']}' ya tiene una entrada conectada; quita esa arista primero")
        g["edges"].append(_edge(g, h_out["id"], h_in["id"]))
    return g


def target_node(label: str, config: dict, x: int = 400, y: int = 100) -> dict:
    """Nodo destino con la configuracion de otro flujo (conector y formato) y un unico handle de entrada."""
    return {"type": "target", "id": str(uuid.uuid4()), "label": label,
            "graphical": {"position": {"x": x, "y": y}},
            "handles": {"incoming": [{"id": str(uuid.uuid4()), "type": "DEFAULT"}], "outgoing": []},
            "component": {"type": "analyticsTarget", "properties": {"configuration": config}}}


def connect(g: dict, origen: str, destino: str, port: str = "DEFAULT") -> dict:
    """Une la salida de un nodo con la entrada de otro; rechaza pisar una entrada ya ocupada."""
    g = copy.deepcopy(g)
    a, b = find_node(g, origen), find_node(g, destino)
    h_out, h_in = _handle(a, "outgoing", port), _handle(b, "incoming")
    if not h_out:
        raise FlowError(f"'{a['label']}' no tiene salida {port}")
    if not h_in:
        raise FlowError(f"'{b['label']}' no tiene entrada")
    if any(e["targetHandle"] == h_in["id"] for e in g["edges"]):
        raise FlowError(f"'{b['label']}' ya tiene una entrada conectada")
    g["edges"].append(_edge(g, h_out["id"], h_in["id"]))
    return g


def remove_node(g: dict, ref: str) -> dict:
    """Quita el nodo y reconecta lo que llegaba con lo que salia por DEFAULT; lo de REJECT se descarta."""
    g = copy.deepcopy(g)
    n = find_node(g, ref)
    hs = {h["id"]: h["type"] for s in (n.get("handles") or {}).values() for h in s}
    ins = [e for e in g["edges"] if e["targetHandle"] in hs]
    outs = [e for e in g["edges"] if e["sourceHandle"] in hs and hs[e["sourceHandle"]] == "DEFAULT"]
    g["edges"] = [e for e in g["edges"] if e not in ins and e["sourceHandle"] not in hs]
    g["nodes"] = [x for x in g["nodes"] if x["id"] != n["id"]]
    g["edges"] += [_edge(g, i["sourceHandle"], o["targetHandle"]) for i in ins for o in outs]
    return g


# --- lectura compacta -------------------------------------------------------------------------
def _cfg(n: dict, full: bool) -> str:
    c = {k: v for k, v in ((n["component"].get("properties") or {}).get("configuration") or {}).items() if k != "$state"}
    s = json.dumps(c, ensure_ascii=False, separators=(",", ":"))
    return s if full or len(s) <= 90 else s[:87] + "..."


def render(df: dict, full: bool = False) -> str:
    g = df["graph"]
    v = df["validity"]
    lines = [f"{df['name']}  {v['status']}  df={df['id'][:8]}  {len(g['nodes'])} nodos"]
    lines += [f"{n['id'][:8]} {n['type']}/{n['component']['type']}  {n['label']}  {_cfg(n, full)}" for n in g["nodes"]]
    own = {h["id"]: (n["id"][:8], h["type"]) for n in g["nodes"] for s in (n.get("handles") or {}).values() for h in s}
    lines.append("aristas: " + " ".join(f"{own[e['sourceHandle']][0]}{'~>' if own[e['sourceHandle']][1] == 'REJECT' else '>'}{own[e['targetHandle']][0]}" for e in g["edges"]))
    lines += [f"! {x.get('nodeId', '')[:8]} {x.get('code')}" for x in v.get("nodesConstraintViolations") or []]
    return "\n".join(lines)


# --- flujos -----------------------------------------------------------------------------------
def resolve(ref: str) -> dict:
    """El flujo por nombre exacto o por id (id de app de 24 caracteres, o id de dataflow)."""
    if APP_ID.fullmatch(ref):
        try:
            return cast(dict[str, Any], call("GET", f"v1/dataflows/{call('GET', f'v1/dataflow-apps/{ref}')['dataflowId']}"))
        except FlowError:
            raise FlowError(f"no existe una app `{ref}`") from None
    if UUID.fullmatch(ref):
        try:
            return cast(dict[str, Any], call("GET", f"v1/dataflows/{call('GET', f'v1/dataflow-apps/{ref}')['dataflowId']}"))
        except FlowError:
            return cast(dict[str, Any], call("GET", f"v1/dataflows/{ref}"))
    items = call("GET", "v1/items?resourceType=app&limit=100&name=" + urllib.parse.quote(ref)) or {}
    hits = [i for i in (items.get("data") or []) if i.get("name") == ref and i.get("resourceSubType") == "dataflow-prep"]
    if len(hits) != 1:
        raise FlowError(f"flujo '{ref}': {len(hits)} coincidencias; use el id")
    return resolve((hits[0].get("resourceAttributes") or {}).get("id") or hits[0]["resourceId"])


def backup(df: dict) -> str:
    os.makedirs(BACKUPS, exist_ok=True)
    path = os.path.join(BACKUPS, f"{re.sub(r'[^A-Za-z0-9_-]+', '_', df['name'])}-{time.strftime('%Y%m%d-%H%M%S')}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(df, f, ensure_ascii=False, indent=1)
    return path


def push(df: dict, graph: dict, apply: bool) -> str:
    check_writable(df)
    os.makedirs(os.path.join(ROOT, "out"), exist_ok=True)
    with open(os.path.join(ROOT, "out", "audit.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.strftime("%FT%T"), "method": "PUT", "path": f"v1/dataflows/{df['id']}", "applied": apply, "via": "browser"}) + "\n")
    if not apply:
        return f"[simulacion] {len(df['graph']['nodes'])} -> {len(graph['nodes'])} nodos; use --apply"
    saved = backup(df)
    cur = df
    for _ in range(MAX_STALE_PUTS):
        body = {k: v for k, v in cur.items() if k != "validity"}
        body["graph"] = graph
        cur = call("PUT", f"v1/dataflows/{df['id']}", body)
        codes = {x.get("code") for x in cur["validity"].get("nodesConstraintViolations") or []}
        if codes != {"POTENTIAL_STALE_EXPRESSION"}:  # un PUT identico lo limpia (receta de CLAUDE.md)
            break
    return f"{render(cur)}\ncopia: {os.path.relpath(saved, ROOT)}"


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
        items = call("GET", "v1/items?resourceType=app&limit=100") or {}
        return "\n".join(f"{(i.get('resourceAttributes') or {}).get('id') or i['resourceId']}  {i['name']}"
                         for i in items.get("data", []) if i.get("resourceSubType") == "dataflow-prep")
    if a.action == "types":
        return "\n".join(f"{t:17} {s['palette']:18} in={','.join(s['in'])} out={','.join(s['out'])}" for t, s in PROCESSORS.items())
    if a.action == "capture":  # no necesita un flujo: trabaja sobre la pestana abierta
        return capture(a.step, a.only, a.save)
    df = resolve(a.flow)
    if a.action == "show":
        return render(df, a.full)
    if a.action == "node":
        return json.dumps(find_node(df["graph"], a.node), ensure_ascii=False, indent=1)
    if a.action == "backup":
        return backup(df)
    if a.action == "add":
        t = next((k for k, s in PROCESSORS.items() if a.type in (k, s["palette"])), a.type)  # acepta el tipo o el nombre de la paleta
        feeds = {}
        for f in a.feed or []:
            port, _, ref = f.partition("=")
            if not port or not ref:
                raise FlowError(f"--feed espera PUERTO=NODO[:PUERTO], no '{f}'")
            feeds[port] = ref
        g = add_node(df["graph"], t, a.after, a.label or PROCESSORS.get(t, {}).get("label", t), _json(a.cfg), feeds)
    elif a.action == "add-source":
        from .bridge import Bridge, DryRun
        from .remote import Remote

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
        g = add_source_node(df["graph"], a.label or fuente["table"], fuente["sourceId"], a.to or None)
    elif a.action == "set":
        g = set_node(df["graph"], a.node, _json(a.cfg), a.label)
    elif a.action == "rm":
        g = remove_node(df["graph"], a.node)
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
