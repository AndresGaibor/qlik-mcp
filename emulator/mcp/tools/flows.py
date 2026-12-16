"""Flujos del tenant: subir grafos, nodos, fuentes y script."""
from __future__ import annotations

import contextlib
import json
import re
import time
from pathlib import Path
from typing import Any

from ... import jsonio, redact
from ...bridge import SANDBOX_SPACE_ID
from ..core import Failed, UI_ONLY_PROCESSORS, _nodos_script, _script_de
from .base import ToolsBase


class FlowTools(ToolsBase):
    """Flujos del tenant: subir grafos, nodos, fuentes y script."""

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
        from ...remote import Clone

        copia = self._backup(ref.name, dump)
        res = self.remote(True).push_graph(Clone(ref.app_id, dump["dataflowId"], ref.name), graph)
        status = res.validity.get("status")
        codes = [v.get("code") for v in res.validity.get("nodesConstraintViolations") or []]
        line = f"{ref.name}: {status}" + (f" {codes}" if codes else "") + f" ({len(graph.get('nodes') or [])} nodos)"
        return line + (f"\n{nota}" if nota else "") + f"\ncopia previa: {copia}"

    def _sin_interfaz(self, tipo: str) -> None:
        if tipo in UI_ONLY_PROCESSORS and self.env.get("DFEMU_MCP_ALLOW_UI", "0") != "1":
            raise Failed(f"el processor `{tipo}` necesita la interfaz (schemaEntityId) y está desactivado; "
                         f"busca una plantilla con dfemu_flow_list(processor='{tipo}') y usa dfemu_flow_clone; "
                         "ver docs/banco-de-pruebas/07-limitaciones-ui.md")

    def flow_add_node(self, flow: str, type: str, after: str, config: dict | None = None, label: str = "",
                      feed: dict | None = None) -> str:
        from ... import flowctl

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
        from ... import flowctl

        if spec is None:
            if not spec_file:
                raise Failed("pasa `spec` o `spec_file` con la especificacion")
            spec = jsonio.read_object(spec_file)
        nombre = str(spec.get("name") or "")
        fuentes_raw = spec.get("sources") or []
        pasos_raw = spec.get("steps") or []
        if spec.get("target") and spec.get("targets"):
            raise Failed("pasa `target` o `targets`, no ambos")
        destinos_raw = spec.get("targets") if spec.get("targets") else [spec.get("target") or {}]
        if not isinstance(fuentes_raw, list) or not all(isinstance(x, dict) for x in fuentes_raw):
            raise Failed("`sources` debe ser una lista de objetos")
        if not isinstance(pasos_raw, list) or not all(isinstance(x, dict) for x in pasos_raw):
            raise Failed("`steps` debe ser una lista de objetos")
        if not isinstance(destinos_raw, list) or not all(isinstance(x, dict) for x in destinos_raw):
            raise Failed("`target`/`targets` debe ser un objeto o una lista de objetos")
        fuentes: list[dict[str, Any]] = fuentes_raw
        pasos: list[dict[str, Any]] = pasos_raw
        destinos: list[dict[str, Any]] = destinos_raw
        if not fuentes:
            raise Failed("la especificacion necesita al menos una fuente en `sources`")
        if not destinos or not all(d.get("file") for d in destinos):
            raise Failed("`target.file` es obligatorio: el nombre del archivo de salida")
        formatos = {"csv": "txt", "txt": "txt", "parquet": "parquet", "qvd": "qvd"}
        for d in destinos:
            ext_d = str(d["file"]).rpartition(".")[2].lower() if "." in str(d["file"]) else "csv"
            if ext_d not in formatos:
                raise Failed(f"formato de destino no admitido: .{ext_d} (usa csv, txt, parquet o qvd)")
            if not d.get("connection") and ext_d != "csv":
                raise Failed("los destinos parquet/qvd necesitan connection: DataFiles")
        for paso in pasos:
            tipo = str(paso.get("type") or "")
            if tipo not in flowctl.PROCESSORS:
                raise Failed(f"tipo de processor desconocido `{tipo}`; usa uno del catalogo (dfemu_processors)")
            self._sin_interfaz(tipo)
        remoto = self.remote(True)
        space_id = remoto.space_id(str(spec.get("space") or ""))
        self._check_write(nombre, space_id, "el flujo nuevo")
        plantillas: list[dict[str, Any]] = []
        for destino in destinos:
            archivo = str(destino["file"])
            self._check_write(archivo, space_id, "el archivo de salida")
            conexion = str(destino.get("connection") or "")
            if conexion and conexion != "DataFiles":
                raise Failed(f"`target.connection` solo admite `DataFiles` (o omitirla): `{conexion}`")
            if conexion:
                # configuracion medida en un flujo con destino DataFiles: sin $datasourceId, el archivo va por nombre
                nombre_espacio = next((str(s["name"]) for s in remoto.spaces() if s["id"] == space_id), "")
                base_nombre, punto, ext = archivo.rpartition(".")
                ext = ext.lower() if punto else "csv"
                plantilla = {"$state": "CONFIGURED", "name": str(destino.get("label") or "Destino"),
                             "settings": {"connectionName": "DataFiles", "extension": ext,
                                          "fileName": base_nombre if punto else archivo, "format": formatos[ext],
                                          "spaceName": nombre_espacio, "treatAsRelative": False}}
            else:
                plantilla = remoto.target_template(self._flow(str(spec.get("target_from") or "emu_e2e_calidad")).app_id)
                ajustes = plantilla.get("settings") if isinstance(plantilla.get("settings"), dict) else None
                if ajustes is None or "fileName" not in ajustes:
                    raise Failed("la plantilla del destino no trae `settings.fileName`")
                carpeta = str(ajustes["fileName"]).rpartition("/")[0]
                ajustes["fileName"] = f"{carpeta}/{archivo}" if carpeta else archivo
            plantillas.append(plantilla)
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
            for i, (destino, plantilla) in enumerate(zip(destinos, plantillas, strict=True)):
                etiqueta_destino = str(destino.get("label") or "Destino")
                grafo["nodes"].append(flowctl.target_node(etiqueta_destino, plantilla, 480, 120 + 140 * i))
                if destino.get("after"):
                    grafo = flowctl.connect(grafo, str(destino["after"]), etiqueta_destino)
            res = remoto.push_graph(nuevo, grafo)
        except Exception:
            # la app ya existe: si algo falla no se queda un flujo a medias en el espacio
            with contextlib.suppress(Exception):  # el error que importa es el original
                remoto.discard(nuevo.app_id)
            raise
        codes = [v.get("code") for v in res.validity.get("nodesConstraintViolations") or []]
        sin_conectar = "".join(f" destino sin conectar: {d.get('label') or 'Destino'}"
                               for d in destinos if not d.get("after"))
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
        from ... import flowctl

        ref, dump, graph = self._graph_of(flow)
        fuente = self.remote(True).add_source(ref.app_id, dataset,
                                              [c.strip() for c in fields.split(",") if c.strip()] or None)
        nuevo = flowctl.add_source_node(graph, label or fuente["table"], fuente["sourceId"], to or None)
        return self._push(ref, dump, nuevo, f"fuente {fuente['name']} (sourceId {fuente['sourceId']}) añadida")

    def flow_set_node(self, flow: str, node: str, config: dict | None = None, label: str | None = None) -> str:
        from ... import flowctl

        ref, dump, graph = self._graph_of(flow)
        return self._push(ref, dump, flowctl.set_node(graph, node, config or {}, label), f"nodo {node} actualizado")

    def flow_remove_node(self, flow: str, node: str) -> str:
        from ... import flowctl

        ref, dump, graph = self._graph_of(flow)
        return self._push(ref, dump, flowctl.remove_node(graph, node), f"nodo {node} quitado y aristas reconectadas")

    def flow_clone(self, base: str, name: str, space: str = "", configs: dict[str, dict] | None = None) -> str:
        from ... import flowctl

        if configs is not None and (not isinstance(configs, dict) or not configs or
                                    any(not key or not isinstance(v, dict) or not v for key, v in configs.items())):
            raise Failed("configs requiere {etiqueta o id: configuración no vacía}")
        ref = self._flow(base)
        remoto = self.remote(True)
        space_id = remoto.space_id(space)
        self._check_write(name, space_id, "el nombre del clon")
        c = remoto.clone(ref.app_id, name, space_id)
        if not configs:
            return f"{name}: {c.app_id} (clon de {ref.name})"
        try:
            # Solo el clon conoce sus nuevos ids de esquema, fuentes y subflows.
            dump = remoto.pull(c.app_id)
            graph = dump["dataflow"]["graph"]
            changes = {}
            for key, patch in configs.items():
                node = flowctl.find_node(graph, key)
                if node["id"] in changes:
                    raise Failed(f"nodo repetido: {key}")
                if node["type"] != "processor" or node["component"]["type"] in {"script", "subflow"}:
                    raise Failed("solo processors configurables; para script usa dfemu_flow_from_script_template")
                if {"schemaEntityId", "entityId", "dataflowId"} & patch.keys():
                    raise Failed("los identificadores pertenecen al clon")
                changes[node["id"]] = (node, patch)
            backup = self._backup(name, dump)
            for node, patch in changes.values():
                flowctl.merge(node["component"].setdefault("properties", {}).setdefault("configuration", {}), patch)
            validity = remoto.push_graph(c, graph).validity
            status = validity.get("status")
            previous = (dump["dataflow"].get("validity") or {}).get("status")
            if status != "VALID" and not (status == "UNCHANGED" and previous == "VALID"):
                codes = [v.get("code") for v in validity.get("nodesConstraintViolations") or []]
                raise Failed(f"plantilla: {status} {codes}")
        except Exception:
            remoto.discard(c.app_id)
            raise
        return f"{name}: {c.app_id} {status} (clon de {ref.name})\ncopia previa: {backup}"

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

    def flow_delete(self, flow: str) -> str:
        ref = self._flow(flow)
        self._check_write(ref.name, ref.space_id, "el flujo a borrar")
        self.remote(True).discard(ref.app_id)
        return f"flujo borrado: {ref.name} ({ref.app_id})"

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
        from ... import flowctl, scriptnode
        from ...remote import UnsupportedGraph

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
        from ... import scriptnode

        ref = self._flow(base)
        sid = self.remote(False).space_id(space)
        self._check_write(name, sid, "el flujo nuevo")
        res, clon = scriptnode.push_script_node(
            self.remote(True), ref.app_id, source, node, script, target_file,
            keep=True, name=name, space_id=sid,
        )
        return f"{clon.name}: {clon.app_id} creado con nodo script `{node}` ({redact.texto(str(res.validity)[:300])})"
