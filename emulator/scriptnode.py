"""Nodo `script` por API.

El `schemaEntityId` de un nodo `script` lo crea la interfaz con rutas que no se exponen a la API (todo `POST` bajo
`v1/dataflows/...` responde 403): un nodo `script` no se puede crear desde cero. Pero `actions/copy` de un flujo que
ya tiene nodos `script` asigna `schemaEntityId` nuevos y validos a la copia. Aqui se parte de esa copia, se arma un grafo
reducido (fuente -> nodo `script` de la copia -> destino nuevo) y se cambia solo el texto del script. El servidor no
comprueba el texto contra el esquema registrado (medido con columnas de salida distintas). Ver 9 quater del documento de
hallazgos.
"""
import copy
import re
import uuid
from typing import Any, Literal, cast, overload

from . import policy
from .bridge import SANDBOX_SPACE_ID
from .builder import Flow
from .remote import Clone, PushResult, Remote, UnsupportedGraph


def _node(graph: dict[str, Any], label: str, kind: str) -> dict[str, Any]:
    found = [n for n in graph["nodes"] if n.get("label") == label and n.get("type") == kind]
    if not found:
        raise UnsupportedGraph(f"en el flujo base no hay un nodo {kind} con la etiqueta {label!r}")
    return cast(dict[str, Any], found[0])


def check_output_table(old_script: str, new_script: str) -> None:
    """El script nuevo debe declarar la tabla de salida registrada en el nodo (la primera `[Nombre]:` del original).

    El servidor da VALID igualmente aunque no la declare, y falla al ejecutarse (medido).
    """
    registered = re.search(r"^\s*\[([^\]]+)\]\s*:", old_script, re.MULTILINE)
    if registered and not re.search(r"^\s*\[" + re.escape(registered.group(1)) + r"\]\s*:", new_script,
                                    re.MULTILINE | re.IGNORECASE):
        raise UnsupportedGraph(f"el script nuevo debe declarar la tabla de salida [{registered.group(1)}] "
                               "(la registrada en el nodo)")


def reduced_graph(graph: dict, source_label: str, node_label: str, script: str, target_file: str) -> dict:
    """Grafo con la fuente, el nodo `script` (con `script` cambiado y su `schemaEntityId` intacto) y un destino nuevo."""
    prefijos = policy.load().prefixes
    if not target_file.startswith(prefijos):
        raise UnsupportedGraph(f"el archivo de salida debe empezar por {', '.join(prefijos)}: {target_file!r}")
    src = _node(graph, source_label, "source")
    sc = copy.deepcopy(_node(graph, node_label, "processor"))
    if sc["component"]["type"] != "script":
        raise UnsupportedGraph(f"el nodo {node_label!r} no es un nodo script")
    cfg = sc["component"]["properties"]["configuration"]
    check_output_table(cfg.get("script", ""), script)
    cfg["script"] = script
    src_out = {h["id"] for h in src["handles"]["outgoing"]}
    sc_in = {h["id"] for h in sc["handles"]["incoming"]}
    edge = next((e for e in graph["edges"] if e["sourceHandle"] in src_out and e["targetHandle"] in sc_in), None)
    if edge is None:
        raise UnsupportedGraph(f"el nodo {node_label!r} no cuelga directamente de la fuente {source_label!r}")
    tgt = Flow("x").target("Destino", target_file)
    out = next(h["id"] for h in sc["handles"]["outgoing"] if h["type"] == "DEFAULT")
    return {"nodes": [src, sc, tgt], "edges": [edge, {"id": str(uuid.uuid4()), "sourceHandle": out,
                                                       "targetHandle": tgt["handles"]["incoming"][0]["id"]}]}


@overload
def push_script_node(remote: Remote, base_app_id: str, source_label: str, node_label: str, script: str,
                     target_file: str = "emu_script_node", *, keep: Literal[False] = False, name: str = "",
                     space_id: str = SANDBOX_SPACE_ID) -> PushResult: ...
@overload
def push_script_node(remote: Remote, base_app_id: str, source_label: str, node_label: str, script: str,
                     target_file: str = "emu_script_node", *, keep: Literal[True], name: str,
                     space_id: str = SANDBOX_SPACE_ID) -> tuple[PushResult, Clone]: ...
def push_script_node(remote: Remote, base_app_id: str, source_label: str, node_label: str, script: str,
                     target_file: str = "emu_script_node", *, keep: bool = False, name: str = "",
                     space_id: str = SANDBOX_SPACE_ID) -> PushResult | tuple[PushResult, Clone]:
    """Sube el grafo reducido a una copia de `base_app_id` y devuelve la validez y el script que genera Qlik.

    Por omisión la copia es descartable. Con `keep=True` se llama `name` (debe estar en la política) y en `space_id`,
    no se descarta, y se devuelve también el `Clone`. Si falla la subida, la copia se descarta en cualquier caso.
    """
    clone = remote.clone(base_app_id, name if keep else "emu_v_" + uuid.uuid4().hex[:8], space_id)
    try:
        graph = remote._get(f"v1/dataflows/{clone.dataflow_id}")["graph"]
        res = remote.push_graph(clone, reduced_graph(graph, source_label, node_label, script, target_file))
    except BaseException:
        remote.discard(clone.app_id)
        raise
    if keep:
        return res, clone
    remote.discard(clone.app_id)
    return res
