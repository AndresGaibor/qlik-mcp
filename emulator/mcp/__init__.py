"""Servidor MCP (stdio) de dfemu: expone el banco de pruebas a un asistente.

Sin dependencias nuevas: JSON-RPC 2.0 con un mensaje por linea sobre stdin/stdout,
el transporte que define MCP para stdio.

El permiso lo aplica el servidor, no el asistente. Cada herramienta declara su riesgo:

| riesgo        | por defecto | como cambiarlo                                    |
|---------------|-------------|---------------------------------------------------|
| `local`       | permitido   | no toca el tenant                                 |
| `read`        | permitido   | —                                                 |
| `write`       | permitido   | `DFEMU_MCP_ALLOW_WRITE=0`                         |
| `execute`     | permitido   | `DFEMU_MCP_ALLOW_EXECUTE=0`; exige `confirm=true`  |
| `destructive` | bloqueado   | `DFEMU_MCP_ALLOW_DESTRUCTIVE=1`; exige `confirm`   |
| `ui`          | bloqueado   | `DFEMU_MCP_ALLOW_UI=1` (interfaz web de Qlik Cloud) |

Ademas, toda escritura se limita a objetos `emu_*`: el nombre se comprueba en el
servidor antes de tocar el tenant. Cada llamada deja una linea en
`<estado>/audit.jsonl` con herramienta, riesgo, resultado y duracion; nunca los
argumentos, para no filtrar credenciales ni datos."""
from __future__ import annotations

import time  # noqa: F401  - las pruebas hacen `monkeypatch.setattr(mcp.time, "sleep", ...)`

from .core import (
    PROTOCOL, RISK_ENV, RUN_FAILED, RUN_TERMINAL, SERVER, UI_ONLY_PROCESSORS, Denied,
    Failed, _FORMATOS, _ID_DE_APP, _app_id, _celda, _error_de_run, _escribir_csv, _humano,
    _lineas_diagnostico, _lineas_saber, _nodos_script, _origen_duck, _read_script, _root, _script_de,
    _text, USER_ACTION)
from .guide import GUIDE
from .prompts import PROMPTS, prompt_text
from .registry import DOCS_FIN, DOCS_INI, REGISTRY, _B, _I, _S, _schema, markdown_table
from .resources import KNOWLEDGE_URI, MAX_RESOURCE, RESOURCES
from .server import Server, main
from .tools import Tools

# La API publica es la de siempre (`emulator.mcp`) aunque el codigo viva en submodulos: tests,
# scripts y `docs/MCP.md` importan estos nombres del paquete.
__all__ = [
    "DOCS_FIN",
    "DOCS_INI",
    "GUIDE",
    "KNOWLEDGE_URI",
    "MAX_RESOURCE",
    "PROMPTS",
    "PROTOCOL",
    "REGISTRY",
    "RESOURCES",
    "RISK_ENV",
    "RUN_FAILED",
    "RUN_TERMINAL",
    "SERVER",
    "UI_ONLY_PROCESSORS",
    "USER_ACTION",
    "_B",
    "_FORMATOS",
    "_I",
    "_ID_DE_APP",
    "_S",
    "Denied",
    "Failed",
    "Server",
    "Tools",
    "_app_id",
    "_celda",
    "_error_de_run",
    "_escribir_csv",
    "_humano",
    "_lineas_diagnostico",
    "_lineas_saber",
    "_nodos_script",
    "_origen_duck",
    "_read_script",
    "_root",
    "_schema",
    "_script_de",
    "_text",
    "main",
    "markdown_table",
    "prompt_text",
]
