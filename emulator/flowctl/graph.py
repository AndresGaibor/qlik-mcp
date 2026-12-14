"""Edicion del grafo de un flujo: nodos, conexiones, nombres y politica de escritura."""
from __future__ import annotations

import copy
import json
import os
import uuid
from typing import Any, cast
from .. import jsonio, policy
from ..bridge import valid_id
from . import browser, config
from .browser import FlowError


def _allowed_names() -> set:
    """Nombres extra autorizados por el usuario en dfemu.local.json (ignorado por git): `allow_flows`."""
    try:
        return set(jsonio.read_object(os.path.join(config.ROOT, "dfemu.local.json")).get("allow_flows", []))
    except (OSError, ValueError):
        return set()


def check_writable(df: dict) -> None:
    name = df.get("name", "")
    if name in _allowed_names():
        return
    app = (valid_id(aid := (df.get("context") or {}).get("dataAppId", "")) and browser.call("GET", f"v1/apps/{aid}")) or {}
    attrs = app.get("attributes") or {}
    if not policy.load().writable(attrs.get("name"), attrs.get("spaceId")):
        raise FlowError(f"'{name}' no se puede escribir: su nombre o su espacio no están en la política de escritura "
                        "(write_spaces/write_prefixes de dfemu.local.json) ni en allow_flows")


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
    spec = config.PROCESSORS.get(ctype, {"in": ["DEFAULT"], "out": ["DEFAULT"], "cfg": {}})  # tipo desconocido: un puerto de cada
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
