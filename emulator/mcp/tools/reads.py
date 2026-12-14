"""Herramientas de lectura: guia, estado, flujos, processors, script y docs."""
from __future__ import annotations

import json
from pathlib import Path

from ... import policy
from ..core import Failed
from ..guide import GUIDE
from .base import ToolsBase


class ReadTools(ToolsBase):
    """Herramientas de lectura: guia, estado, flujos, processors, script y docs."""

    def guide(self, mode: str = "overview") -> str:
        if mode not in GUIDE:
            raise Failed(f"modo desconocido `{mode}`; usa uno de: {', '.join(GUIDE)}")
        return GUIDE[mode]

    def status(self) -> str:
        flows, files, autos = self.remote(False).list_emu()
        lines = ["objetos emu_ en los espacios permitidos", "", "flujos:"]
        lines += [f"- {f.name} ({f.app_id})" for f in flows] or ["- (ninguno)"]
        lines += ["", "archivos:"] + ([f"- {n}" for n in files] or ["- (ninguno)"])
        lines += ["", f"automatizaciones: {len(autos)}"]
        lines += [f"- {a['name']} ({a['id']})" for a in autos] or ["- (ninguna)"]
        return "\n".join(lines)

    def flow_list(self, space: str = "", processor: str = "") -> str:
        from ...bridge import BridgeError

        remote = self.remote(False)
        refs = remote.list_dataflows(remote.space_id(space))
        unreadable = 0
        if processor:
            from ...flowctl import PROCESSORS

            if processor not in PROCESSORS:
                raise Failed("processor desconocido; consulta dfemu_processors")
            matches = []
            for ref in refs:
                try:
                    graph = remote.flow_graph(ref.app_id)
                except BridgeError:
                    unreadable += 1
                    continue
                if any((n.get("component") or {}).get("type") == processor for n in graph.get("nodes", [])):
                    matches.append(ref)
            refs = matches
        permissions = policy.load()
        escribibles = [f for f in refs if permissions.writable(f.name, f.space_id)]
        lines = [f"{len(refs)} flujos visibles; {len(escribibles)} escribibles por la lista de permitidos", ""]
        lines += [f"- {f.name} ({f.app_id}) [escribible]" for f in escribibles] or ["- (ninguno escribible)"]
        if processor:
            lines += [f"- {f.name} ({f.app_id}) [solo lectura]" for f in refs
                      if not permissions.writable(f.name, f.space_id)]
        if unreadable:
            lines.append(f"búsqueda incompleta: {unreadable} grafos no legibles")
        return "\n".join(lines)

    def flow_get(self, flow: str, format: str = "summary") -> str:
        ref = self._flow(flow)
        dump = self.remote(False).pull(ref.app_id)
        graph = (dump.get("dataflow") or {}).get("graph") or dump.get("graph") or {}
        if format == "graph":
            return json.dumps(dump, ensure_ascii=False, indent=1)
        nodes = graph.get("nodes") or []
        lines = [f"{ref.name} ({ref.app_id})", f"nodos: {len(nodes)}", ""]
        for n in nodes:
            c = n.get("component") or {}
            props = c.get("properties") or {}
            name = props.get("processorType") or props.get("type") or c.get("type")
            lines.append(f"- {n.get('label') or name}: {c.get('type')} ({name})")
        return "\n".join(lines)

    def processors(self) -> str:
        cat = json.loads((self.root / "emulator" / "processors.json").read_text(encoding="utf-8"))
        types = sorted(cat)
        cases_file = self.root / "scripts" / "processor_battery_cases.json"
        cases = json.loads(cases_file.read_text(encoding="utf-8")) if cases_file.exists() else {}
        covered = set()
        for cfg in cases.values():
            if isinstance(cfg, dict) and cfg.get("type"):
                covered.add(cfg["type"])
        lines = [f"catalogo: {len(types)} processors; casos de bateria: {len(cases)}", ""]
        for t in types:
            lines.append(f"- {t}: {'con caso medido' if t in covered else 'sin caso'}")
        return "\n".join(lines)

    def script_translate(self, qvs: str = "", path: str = "") -> str:
        from ... import script as sc

        if path:
            text = Path(path).read_text(encoding="utf-8")
        elif qvs:
            text = qvs
        else:
            raise Failed("pasa `qvs` con el script o `path` con el archivo")
        sql, reasons = sc.translate(text, str(self.root / "data" / "practica"))
        if sql is None:
            return "no se pudo traducir:\n" + "\n".join(f"- {r}" for r in reasons)
        head = f"SQL de DuckDB ({len(sql.splitlines())} lineas):\n\n{sql}"
        return head + ("\n\nsin traducir:\n" + "\n".join(f"- {r}" for r in reasons) if reasons else "")

    def docs_search(self, query: str, limit: int = 20) -> str:
        if not query.strip():
            raise Failed("`query` no puede ir vacio")
        hits: list[str] = []
        total = 0
        for p in sorted((self.root / "docs").rglob("*.md")):
            try:
                for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if query.lower() in line.lower():
                        total += 1
                        if len(hits) < max(1, min(limit, 100)):
                            hits.append(f"{p.relative_to(self.root).as_posix()}:{i}: {line.strip()[:180]}")
            except OSError:
                continue
        if not hits:
            return f"sin coincidencias para `{query}` en docs/"
        return f"{total} coincidencias (mostrando {len(hits)}):\n\n" + "\n".join(hits)

    def battery_cases(self) -> str:
        f = self.root / "scripts" / "processor_battery_cases.json"
        cases = json.loads(f.read_text(encoding="utf-8"))
        lines = [f"{len(cases)} casos", ""]
        for name, (ctype, cfg) in cases.items():
            ptype = cfg.get("type") if isinstance(cfg, dict) else "cadena"
            lines.append(f"- {name} ({ctype}: {ptype})")
        return "\n".join(lines)
