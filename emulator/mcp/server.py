"""Servidor JSON-RPC 2.0 (stdio): permisos, auditoria y protocolo MCP."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, TextIO

from .. import diagnose, knowledge, paths, redact
from ..jobs import Jobs
from .core import (Denied, Failed, PROTOCOL, SERVER, USER_ACTION, _lineas_diagnostico, _lineas_saber,
                   _text)
from .prompts import PROMPTS, prompt_text
from .registry import ANNOTATIONS, REGISTRY, REPO_ONLY, markdown_table, tool_title, visible
from .resources import KNOWLEDGE_URI, MAX_RESOURCE, RESOURCES
from .tools import Tools


def _recursos() -> list[tuple[str, str, str]]:
    """Catalogo vigente: se lee del paquete para que reasignar `mcp.RESOURCES` (pruebas) surta efecto."""
    paquete = sys.modules.get(__package__ or "")
    return getattr(paquete, "RESOURCES", RESOURCES) if paquete is not None else RESOURCES


class Server:
    def __init__(self, tools: Tools | None = None, env: dict | None = None, state_dir: Path | None = None):
        self.tools = tools or Tools()
        self.env = dict(os.environ if env is None else env)
        self.tools.env = self.env  # el simulacro global tambien lo ve el emulador
        self.state_dir = Path(state_dir) if state_dir else Path(self.env.get("DFEMU_MCP_STATE_DIR") or
                                                               self.tools.root / ".dfemu-mcp")
        self.tools.state_dir = self.state_dir
        self.jobs = Jobs(self.state_dir, lambda: Server(self.tools.fork(), self.env, self.state_dir))
        self.tools.jobs = self.jobs
        self.client_caps: dict[str, Any] = {}
        self._backlog: list[dict[str, Any]] = []
        self._fin: TextIO | None = None
        self._fout: TextIO | None = None
        self._peticiones = 0

    def _fallo(self, name: str, risk: str, started: float, texto: str) -> dict:
        self.audit(name, risk, False, int((time.monotonic() - started) * 1000))
        return {"content": [{"type": "text", "text": texto}], "isError": True}

    def _con_firma(self, name: str, detalle: str) -> str:
        """Texto de error para el cliente: la acción del usuario si hace falta (primera línea), el error, la firma,
        el diagnóstico y lo ya sabido. Si el conocimiento falla, sale el diagnóstico sin él."""
        diagnosticos = diagnose.diagnose(detalle)
        acciones = [f"{USER_ACTION}: {d.pregunta}" for d in diagnosticos if d.necesita_usuario]
        try:
            firma: str | None = str(knowledge.record_error(self.state_dir, name, detalle)["signature"])
            saber = _lineas_saber(self.state_dir, detalle, firma)
        except OSError:
            firma, saber = None, []
        cabecera = [f"firma: {firma}"] if firma is not None else []
        return "\n".join([*acciones, f"error: {detalle}", *cabecera, *_lineas_diagnostico(diagnosticos), *saber])

    # ----- permisos y auditoria -----
    def check(self, name: str, args: dict) -> str:
        if name not in REGISTRY:
            raise Failed(f"herramienta desconocida `{name}`")
        if name in REPO_ONLY and paths.repo_root() is None:
            raise Denied(f"`{name}` necesita una copia del repositorio (la carpeta completa del proyecto, con "
                         "scripts/ y docs/): ejecuta dfemu desde ella")
        risk = REGISTRY[name][0]
        if risk in ("read", "local", "proxy"):
            return risk
        if risk == "ui":
            if self.env.get("DFEMU_MCP_ALLOW_UI", "0") != "1":
                raise Denied("interfaz deshabilitada: el usuario puede activarla con DFEMU_MCP_ALLOW_UI=1 "
                             "(y Chrome atado con playwright-cli)")
            return risk
        if risk == "write":
            if self.env.get("DFEMU_MCP_ALLOW_WRITE", "1") == "0":
                raise Denied("escritura deshabilitada (DFEMU_MCP_ALLOW_WRITE=0)")
            return risk
        if risk == "execute":
            if self.env.get("DFEMU_MCP_ALLOW_EXECUTE", "1") == "0":
                raise Denied("ejecucion deshabilitada (DFEMU_MCP_ALLOW_EXECUTE=0)")
            if args.get("confirm") is not True:
                raise Denied(f"`{name}` ejecuta en el tenant: repite la llamada con confirm=true")
            return risk
        if self.env.get("DFEMU_MCP_ALLOW_DESTRUCTIVE", "0") != "1":
            raise Denied("borrado deshabilitado (DFEMU_MCP_ALLOW_DESTRUCTIVE=1 para habilitarlo)")
        if args.get("confirm") is not True:
            raise Denied(f"`{name}` borra en el tenant: repite la llamada con confirm=true")
        return risk

    def audit(self, name: str, risk: str, ok: bool, ms: int) -> None:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            with (self.state_dir / "audit.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tool": name,
                                     "risk": risk, "ok": ok, "ms": ms}, ensure_ascii=False) + "\n")
        except OSError:
            pass  # la auditoria nunca tumba una llamada

    def _ejecutar(self, args: dict) -> dict:
        """`dfemu_execute`: llama a otra herramienta con sus mismos permisos, auditoria y firma de error."""
        started = time.monotonic()
        interna = args.get("name")
        if not isinstance(interna, str) or interna not in REGISTRY:
            return self._fallo("dfemu_execute", "proxy", started, f"error: herramienta desconocida `{interna}`; "
                               "búscala con dfemu_search")
        if interna == "dfemu_execute":
            return self._fallo("dfemu_execute", "proxy", started, "error: dfemu_execute no se anida")
        argumentos = args.get("arguments", {})
        if not isinstance(argumentos, dict):
            return self._fallo("dfemu_execute", "proxy", started, "error: arguments debe ser un objeto")
        interior = dict(argumentos)
        if args.get("confirm") is True:
            interior["confirm"] = True
        return self.call(interna, interior)

    def call(self, name: str, args: dict) -> dict:
        if name == "dfemu_execute":
            return self._ejecutar(args)
        started = time.monotonic()
        risk = "read"
        try:
            risk = self.check(name, args)
            method = getattr(self.tools, REGISTRY[name][3])
            allowed = {k: v for k, v in args.items() if k != "confirm"}
            out = method(**allowed)
            self.audit(name, risk, True, int((time.monotonic() - started) * 1000))
            return _text(out)
        except Denied as e:
            return self._fallo(name, risk, started, f"error: {redact.texto(e)}")
        except (Failed, TypeError, ValueError) as e:
            return self._fallo(name, risk, started, self._con_firma(name, redact.texto(e)))
        except Exception as e:  # noqa: BLE001 - el cliente ve el fallo, no la traza
            from ..bridge import DryRun

            if isinstance(e, DryRun):  # simulacro: no se escribio nada
                self.audit(name, risk, True, int((time.monotonic() - started) * 1000))
                return _text(f"simulado: {e.method} {e.path} (activa las escrituras con DFEMU_MCP_APPLY=1)")
            detalle = f"{type(e).__name__}: {redact.texto(e)}"
            return self._fallo(name, risk, started, self._con_firma(name, detalle))

    def list_tools(self) -> list[dict]:
        # las herramientas de interfaz no se anuncian mientras DFEMU_MCP_ALLOW_UI no esta a 1 (check() las niega igual)
        ui = self.env.get("DFEMU_MCP_ALLOW_UI", "0") == "1"
        mostrar = visible(self.env.get("DFEMU_MCP_FILTER", ""))
        copia = paths.repo_root() is not None
        return [{"name": n, "title": tool_title(d), "description": d, "inputSchema": s,
                 "annotations": ANNOTATIONS[riesgo]}
                for n, (riesgo, d, s, _m) in REGISTRY.items()
                if n in mostrar and (ui or riesgo != "ui") and (copia or n not in REPO_ONLY)]

    # ----- protocolo -----
    def handle(self, msg: dict) -> dict | None:
        method = msg.get("method")
        mid = msg.get("id")
        if method == "initialize":
            self.client_caps = (msg.get("params") or {}).get("capabilities") or {}
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": msg.get("params", {}).get("protocolVersion") or PROTOCOL,
                "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False},
                                 "prompts": {"listChanged": False}},
                "serverInfo": SERVER,
                "instructions": ("Empieza con dfemu_guide (mode overview) y dfemu_knowledge_search. Si no ves una "
                                 "herramienta, búscala con dfemu_search, lee su esquema con dfemu_describe y "
                                 "llámala con dfemu_execute. Lee dfemu://skill/qlik-cloud-mcp. Escritura solo en "
                                 "espacios/prefijos permitidos (emu_ por defecto); las conexiones nunca se crean; "
                                 "la interfaz es opcional (DFEMU_MCP_ALLOW_UI=1).")}}
        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"resources": [
                {"uri": uri, "name": name, "mimeType": "text/markdown"} for uri, name, _p in _recursos()]}}
        if method == "resources/read":
            uri = str((msg.get("params") or {}).get("uri") or "")
            if uri == KNOWLEDGE_URI:
                texto = knowledge.render_markdown(self.state_dir)[:MAX_RESOURCE]
                return {"jsonrpc": "2.0", "id": mid, "result": {"contents": [
                    {"uri": uri, "mimeType": "text/markdown", "text": texto}]}}
            match = next((p for u, _n, p in _recursos() if u == uri), None)
            if match is None:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"recurso desconocido: {uri}"}}
            path = paths.resource(self.tools.root, match)
            if not path.exists():
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"falta {match}"}}
            text = path.read_text(encoding="utf-8", errors="replace")[:MAX_RESOURCE]
            return {"jsonrpc": "2.0", "id": mid, "result": {"contents": [
                {"uri": uri, "mimeType": "text/markdown", "text": text}]}}
        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"prompts": [
                {"name": n, "description": d, "arguments": [{"name": a, "required": False} for a in args]}
                for n, (d, args) in PROMPTS.items()]}}
        if method == "prompts/get":
            params = msg.get("params") or {}
            name = str(params.get("name") or "")
            try:
                text = prompt_text(name, params.get("arguments") or {})
            except Failed as e:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": str(e)}}
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "description": PROMPTS[name][0],
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": self.list_tools()}}
        if method == "tools/call":
            p = msg.get("params") or {}
            return {"jsonrpc": "2.0", "id": mid, "result": self.call(str(p.get("name")), p.get("arguments") or {})}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}
        if mid is None:  # notificacion (p. ej. notifications/initialized): no se responde
            return None
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32601, "message": f"metodo no soportado: {method}"}}

    def _elicit(self, message: str, schema: dict[str, Any]) -> dict[str, Any] | None:
        """Pregunta al usuario con elicitation/create. None si el cliente no lo soporta o se cierra la entrada.

        Mientras espera, las peticiones que llegan se guardan en el backlog; las notificaciones se ignoran.
        """
        if "elicitation" not in self.client_caps or self._fin is None or self._fout is None:
            return None
        self._peticiones += 1
        ident = f"dfemu-{self._peticiones}"
        peticion = {"jsonrpc": "2.0", "id": ident, "method": "elicitation/create",
                    "params": {"message": message, "requestedSchema": schema}}
        self._fout.write(json.dumps(peticion, ensure_ascii=False) + "\n")
        self._fout.flush()
        while True:
            bruta = self._fin.readline()
            if not bruta:
                return None
            line = bruta.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            if "method" in msg:
                if msg.get("id") is not None:
                    self._backlog.append(msg)
                continue
            if msg.get("id") != ident:
                continue
            resultado = msg.get("result")
            return resultado if isinstance(resultado, dict) else None

    def _despachar(self, msg: dict[str, Any], fout: TextIO) -> None:
        token = ((msg.get("params") or {}).get("_meta") or {}).get("progressToken")
        if token is not None and msg.get("method") == "tools/call":
            counter = {"n": 0}

            def emit(text: str, _fout: TextIO = fout, _token: object = token,
                     _n: dict[str, int] = counter) -> None:
                _n["n"] += 1
                _fout.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/progress",
                                        "params": {"progressToken": _token, "progress": _n["n"],
                                                   "message": text}}, ensure_ascii=False) + chr(10))
                _fout.flush()

            self.tools.on_progress = emit
        self.tools.ask_user = self._elicit if msg.get("method") == "tools/call" else None
        try:
            resp = self.handle(msg)
        finally:
            self.tools.on_progress = None
            self.tools.ask_user = None
        if resp is not None:
            fout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            fout.flush()

    def serve(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        fin, fout = stdin or sys.stdin, stdout or sys.stdout
        self._fin, self._fout = fin, fout
        while True:
            if self._backlog:
                self._despachar(self._backlog.pop(0), fout)
                continue
            bruta = fin.readline()
            if not bruta:
                return
            line = bruta.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                fout.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                       "error": {"code": -32700, "message": "no es JSON"}}) + "\n")
                fout.flush()
                continue
            self._despachar(msg, fout)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--markdown" in argv:
        print(markdown_table())
        return 0
    if "--list" in argv:
        for name, (risk, desc, _s, _m) in REGISTRY.items():
            print(f"{name:32} {risk:12} {desc}")
        return 0
    Server().serve()
    return 0
