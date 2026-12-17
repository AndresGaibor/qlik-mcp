"""Constantes, errores y utilidades compartidas del servidor MCP."""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

from .. import __version__, diagnose, knowledge, paths, redact


def _root() -> Path:
    """Raiz del estado: el repositorio en una copia de trabajo, `~/.dfemu` instalado (ver `emulator.paths`)."""
    return paths.home()

PROTOCOL = "2025-06-18"


SERVER = {"name": "dfemu", "version": __version__}


RUN_TERMINAL = ("finished", "finished with warnings", "failed", "must stop", "exceeded limit", "stopped",
                "canceled", "cancelled", "success", "completed")


RUN_FAILED = ("failed", "must stop", "exceeded limit")


def _error_de_run(error: object) -> str:
    """Un error de run en una línea: `code - title - message - detail` si existen; si no, el objeto tal cual."""
    if isinstance(error, dict):
        partes = [str(error[k]) for k in ("code", "title", "message", "detail") if error.get(k)]
        if partes:
            return redact.texto(" - ".join(partes), limite=400)
    return redact.texto(json.dumps(error, ensure_ascii=False), limite=400)


_ID_DE_APP = re.compile(r"(?:[0-9a-f]{24}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


RISK_ENV = {"write": "DFEMU_MCP_ALLOW_WRITE", "execute": "DFEMU_MCP_ALLOW_EXECUTE",
            "destructive": "DFEMU_MCP_ALLOW_DESTRUCTIVE", "ui": "DFEMU_MCP_ALLOW_UI"}


UI_ONLY_PROCESSORS = frozenset({"pivot", "script"})


def _app_id(it: dict[str, Any]) -> str:
    return str(it.get("resourceId") or it.get("id") or "")


def _origen_duck(ruta: Path, ext: str) -> str:
    funcion = "read_parquet" if ext == ".parquet" else "read_csv_auto"
    ruta_sql = str(ruta).replace("'", "''")
    return f"{funcion}('{ruta_sql}')"


def _escribir_csv(destino: Path, columnas: list[str], datos: list[list[object]]) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("w", encoding="utf-8", newline="") as f:
        escritor = csv.writer(f)
        escritor.writerow(columnas)
        escritor.writerows([["" if v is None else v for v in fila] for fila in datos])


class Denied(Exception):
    """La herramienta existe pero el servidor no la autoriza tal como se llamó."""


class Failed(Exception):
    """La herramienta se autoriza pero falló al ejecutarse."""


USER_ACTION = "ACCION DEL USUARIO NECESARIA"  # respuesta que el asistente debe transmitir tal cual al usuario


def _read_script(path: str) -> str:
    """Lee el .qvs tal cual esta en disco: `newline=""` conserva los CRLF que guardo el editor.

    `Path.read_text` no admite `newline` antes de Python 3.13 y el repo soporta 3.11 y 3.12.
    """
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def _text(s: str) -> dict:
    return {"content": [{"type": "text", "text": s}]}


_FORMATOS = frozenset({".qvd", ".csv", ".txt", ".tsv", ".parquet"})


def _script_de(nodo: dict[str, Any]) -> str:
    cfg = ((nodo.get("component") or {}).get("properties") or {}).get("configuration") or {}
    return str(cfg.get("script") or "")


def _nodos_script(graph: dict[str, Any], node: str) -> list[dict[str, Any]]:
    nodos = [n for n in graph.get("nodes") or [] if (n.get("component") or {}).get("type") == "script"]
    return [n for n in nodos if node in (n.get("id"), n.get("label"))] if node else nodos


def _humano(n: object) -> str:
    if not isinstance(n, int | float):
        return "tamaño desconocido"
    valor = float(n)
    for unidad in ("B", "KB", "MB", "GB"):
        if valor < 1024 or unidad == "GB":
            return f"{valor:.0f} {unidad}" if unidad == "B" else f"{valor:.1f} {unidad}"
        valor /= 1024
    return f"{valor} B"


def _celda(v: object) -> str:
    return "" if v is None else str(v)[:40]


def _lineas_diagnostico(diagnosticos: list[diagnose.Known]) -> list[str]:
    return [f"diagnostico: {d.causa}. arreglo: {d.arreglo}" for d in diagnosticos]


def _lineas_saber(state_dir: Path, texto: str, firma: str | None) -> list[str]:
    """Lo que ya se sabe de este error: su solución guardada y hasta dos entradas que comparten sus códigos."""
    lineas: list[str] = []
    if firma is not None:
        conocida = knowledge.solution(state_dir, firma)
        if conocida is not None:
            cuerpo = redact.texto(str(conocida["body"])[:300])
            lineas.append(f"solucion conocida ({conocida['origen']}): {conocida['title']}: {cuerpo}")
    codigos = diagnose.codigos(texto)
    if codigos:
        relacionadas = knowledge.search(state_dir, " ".join(codigos), limit=3)
        lineas += [f"relacionado ({e['origen']}): {e['title']}" for e in relacionadas
                   if e.get("signature") != firma][:2]
    return lineas

