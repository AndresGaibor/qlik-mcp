"""Preguntas al usuario e interfaz web del editor de flujos."""
from __future__ import annotations

import json
import shutil
from typing import Any

from ... import policy, redact
from ..core import Denied, Failed, USER_ACTION
from .base import ToolsBase


class UiTools(ToolsBase):
    """Preguntas al usuario e interfaz web del editor de flujos."""

    def ask_question(self, question: str, options: list[str] | None = None) -> str:
        esquema: dict[str, Any] = {"type": "string"}
        if options:
            esquema = {"type": "string", "enum": list(options)}
        respuesta = self._ask(question, {"respuesta": esquema}, ["respuesta"])
        if respuesta is None:
            return f"{USER_ACTION}: pregunta al usuario en el chat y espera su respuesta: {question}"
        return f"respuesta del usuario: {respuesta.get('respuesta')}"

    def ui_status(self) -> str:
        from ... import flowctl, uictl

        activa = self.env.get("DFEMU_MCP_ALLOW_UI", "0") == "1"
        lineas = [
            "interfaz: activa" if activa else
            "interfaz: desactivada (DFEMU_MCP_ALLOW_UI=1 la activa; limitaciones en docs/banco-de-pruebas/07-limitaciones-ui.md)",
            f"playwright-cli: {'en el PATH' if shutil.which('playwright-cli') else 'no encontrado'}",
            f"sesion: {flowctl.SESSION}",
        ]
        if activa:
            try:
                lineas.append(f"app abierta: {uictl.current_app(self.bridge(False))}")
            except flowctl.FlowError as e:
                lineas.append(f"app abierta: ninguna ({redact.texto(str(e))})")
        return "\n".join(lineas)

    def ui(self, command: list[str]) -> str:
        from ... import uictl

        try:
            ns = uictl.build_parser().parse_args(command)
        except SystemExit as e:
            raise Failed("uso de la interfaz incorrecto; la acción va en `command`, igual que en `dfemu ui`") from e
        if ns.action in uictl.MUTATING:
            b = self.bridge(False)
            if not b.app_writable(uictl.current_app(b)):
                raise Denied("la app abierta no es escribible por la lista de permitidos "
                             f"({policy.load().describe()})")
        return uictl.run(ns)

    def ui_open(self, flow: str) -> str:
        from ... import flowctl, uictl

        ref = self._flow(flow)
        self._check_write(ref.name, ref.space_id, "el flujo a abrir")
        if not uictl.EDITOR_PATH:
            return f"{USER_ACTION}: abre el flujo `{ref.name}` en el editor de Qlik Cloud y avísame"
        ruta = uictl.EDITOR_PATH.format(app_id=ref.app_id, dataflow_id=ref.app_id)
        flowctl.run_js(
            "async page => { await page.goto(new URL(" + json.dumps(ruta) + ", page.url()).href); return 'ok'; }"
        )
        return f"abierto `{ref.name}` en la pestaña de Qlik Cloud"

    def ui_capture(self, action: str, only: str = "", out: str = "") -> str:
        from ... import flowctl

        return flowctl.capture(action, only, out)
