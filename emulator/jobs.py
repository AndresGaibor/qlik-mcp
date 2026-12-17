"""Lotes de llamadas al MCP en segundo plano: cientos de Data Flows o apps sin bloquear el chat.

Cada lote corre en su propio hilo con su propio `Server` (`make_server()`), así no comparte caché,
progreso ni preguntas con el bucle principal. El estado vive en disco, en `<state_dir>/jobs/`:

- `<job>.calls.jsonl`: las llamadas tal como se aceptaron (`{"tool", "args"}` por línea).
- `<job>.jsonl`: una línea por llamada ejecutada (`i`, `tool`, `ok`, `ms`, `text` ya redactado).
- `<job>.json`: el resumen (`total`, `done`, `ok`, `failed`, `state`, `started`, `finished`...).

La política se comprueba entera antes de crear nada: un lote con una llamada no permitida no
arranca. Un lote que se queda `running` sin hilo vivo en este proceso es un lote interrumpido
(el servidor se reinició): se reanuda con `retry`, que solo rehace lo fallido o no ejecutado.
"""
from __future__ import annotations

import itertools
import json
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import jsonio, redact

if TYPE_CHECKING:
    from .mcp import Server

Llamada = dict[str, Any]

MAX_CALLS = 5000
MAX_PAUSE_MS = 60_000
DEFAULT_PAUSE_MS = 250
BATCH_PREFIX = "dfemu_batch_"
CONFIRMAR = frozenset({"execute", "destructive"})
_ID = re.compile(r"j-\d{8}-\d{6}-[0-9a-f]{4}")
_ETIQUETAS = {"done": "terminado", "cancelled": "cancelado", "stopped": "parado por error",
              "error": "fallo del lote"}
_LISTA_MAX = 20


@dataclass
class _Worker:
    hilo: threading.Thread
    cancel: threading.Event


def _ahora() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _dump(datos: dict[str, Any]) -> str:
    return json.dumps(datos, ensure_ascii=False, indent=2) + "\n"


def _escribe_atomico(path: Path, texto: str) -> None:
    """Escribe a un temporal y lo renombra: un lector nunca ve el archivo a medias.

    En Windows `os.replace` falla si un lector tiene el archivo abierto en ese instante: se reintenta.
    """
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(texto, encoding="utf-8")
    for intento in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if intento == 4:
                raise
            time.sleep(0.05 * (intento + 1))


def _append(path: Path, fila: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(fila, ensure_ascii=False) + "\n")


def _texto(resp: dict[str, Any]) -> str:
    contenido = resp.get("content") or []
    return "".join(str(c.get("text", "")) for c in contenido if isinstance(c, dict))


def _id(job: str) -> str:
    if not _ID.fullmatch(job):
        raise ValueError(f"id de lote no válido `{job}`: usa el que devolvió dfemu_batch_start")
    return job


def _etiqueta(meta: dict[str, Any], vivo: bool) -> str:
    estado: str = meta["state"]
    if estado == "running":
        return "en curso" if vivo else "interrumpido"
    return _ETIQUETAS.get(estado, estado)


def _llamada(raw: object, registro: dict[str, tuple[str, str, dict, str]]) -> Llamada:
    """La llamada `{tool, args}` si es válida; si no, `ValueError` con el motivo."""
    if not isinstance(raw, dict):
        raise ValueError("cada llamada es un objeto {tool, args}")
    extra = sorted(set(raw) - {"tool", "args"})
    if extra:
        raise ValueError(f"claves no admitidas: {', '.join(extra)}")
    tool = raw.get("tool")
    if not isinstance(tool, str):
        raise ValueError("falta `tool` (texto)")
    args = raw.get("args", {})
    if not isinstance(args, dict):
        raise ValueError(f"`args` de {tool} debe ser un objeto")
    if tool.startswith(BATCH_PREFIX):
        raise ValueError(f"{tool}: no se anidan lotes dentro de un lote")
    if tool not in registro:
        raise ValueError(f"herramienta desconocida `{tool}`")
    riesgo, _resumen, esquema, _metodo = registro[tool]
    if riesgo == "ui":
        raise ValueError(f"{tool}: la interfaz no va en lotes")
    if riesgo == "proxy":
        raise ValueError(f"{tool}: en un lote llama a la herramienta directamente")
    if riesgo in CONFIRMAR and args.get("confirm") is not True:
        raise ValueError(f"{tool} ({riesgo}) necesita args.confirm = true")
    faltan = [k for k in esquema.get("required", []) if k not in args]
    if faltan:
        raise ValueError(f"{tool}: faltan {', '.join(faltan)}")
    propiedades = esquema.get("properties", {})
    desconocidas = [k for k in args if k not in propiedades and k != "confirm"]
    if desconocidas:
        raise ValueError(f"{tool}: argumentos no admitidos {', '.join(desconocidas)}")
    return {"tool": tool, "args": args}


def validate(calls: object) -> list[Llamada]:
    """El lote entero, comprobado contra el registro de herramientas. Nada se ejecuta si algo falla."""
    from . import mcp  # importación diferida: mcp.py importa este módulo para crear `Jobs`

    if not isinstance(calls, list) or not 1 <= len(calls) <= MAX_CALLS:
        raise ValueError(f"un lote lleva entre 1 y {MAX_CALLS} llamadas")
    plan: list[Llamada] = []
    errores: list[str] = []
    for i, raw in enumerate(calls, start=1):
        try:
            plan.append(_llamada(raw, mcp.REGISTRY))
        except ValueError as err:
            errores.append(f"#{i}: {err}")
    if errores:
        resto = f" (y {len(errores) - _LISTA_MAX} más)" if len(errores) > _LISTA_MAX else ""
        raise ValueError("lote rechazado, no se ejecutó nada: " + "; ".join(errores[:_LISTA_MAX]) + resto)
    return plan


def _check_pause(pause_ms: int) -> None:
    if not 0 <= pause_ms <= MAX_PAUSE_MS:
        raise ValueError(f"pause_ms debe estar entre 0 y {MAX_PAUSE_MS}")


def leer_llamadas(path: Path) -> list[Llamada]:
    """Las llamadas de un JSONL (una `{tool, args}` por línea). Las valida `Jobs.start`, no aquí."""
    filas: list[Llamada] = []
    with path.open(encoding="utf-8") as fh:
        for n, linea in enumerate(fh, start=1):
            if linea.strip():
                filas.append(jsonio.loads_object(linea, f"{path.name}:{n}"))
    return filas


class Jobs:
    """Lotes en hilos con estado en disco. `make_server` crea el servidor de cada lote."""

    def __init__(self, state_dir: Path, make_server: Callable[[], Server]) -> None:
        self.dir = Path(state_dir) / "jobs"
        self._make_server = make_server
        self._lock = threading.Lock()
        self._workers: dict[str, _Worker] = {}
        self._seq = itertools.count(1)  # orden de llegada dentro del proceso: desempata `started` al segundo

    # ----- API -----
    def start(self, calls: object, stop_on_error: bool = False, pause_ms: int = DEFAULT_PAUSE_MS) -> str:
        return self._arrancar(calls, stop_on_error, pause_ms)

    def status(self, job: str, tail: int = 20) -> str:
        job = _id(job)
        if tail < 0:
            raise ValueError("tail no puede ser negativo")
        meta = self._leer_meta(job)
        etiqueta = _etiqueta(meta, self._vivo(job))
        resumen = (
            f"{job}: {etiqueta}, {meta['done']}/{meta['total']} "
            f"(ok {meta['ok']}, fallidas {meta['failed']}), arrancado {meta['started']}"
        )
        lineas = [resumen]
        if meta.get("retry_of"):
            lineas.append(f"reintento de {meta['retry_of']}")
        if etiqueta == "interrumpido":
            lineas.append(f"el servidor se reinició con el lote en curso: usa dfemu_batch_retry con job={job}")
        if meta.get("error"):
            lineas.append(f"error: {meta['error']}")
        if tail:
            fallidas = [r for r in self._leer_resultados(job) if not r["ok"]]
            if fallidas:
                lineas.append(f"últimas fallidas ({min(tail, len(fallidas))} de {len(fallidas)}):")
                lineas += [f"  #{r['i']} {r['tool']}: {r['text']}" for r in fallidas[-tail:]]
        return "\n".join(lineas)

    def cancel(self, job: str) -> str:
        job = _id(job)
        with self._lock:
            obrero = self._workers.get(job)
        if obrero is None or not obrero.hilo.is_alive():
            return f"{job} no está en ejecución en este proceso ({_etiqueta(self._leer_meta(job), False)})"
        obrero.cancel.set()
        return f"{job}: cancelación pedida; se para antes de la siguiente llamada"

    def retry(self, job: str) -> str:
        """Un lote nuevo con lo que no terminó bien: fallido o no ejecutado."""
        job = _id(job)
        if self._vivo(job):
            raise ValueError(f"{job} sigue en curso: cancélalo antes de reintentarlo")
        meta = self._leer_meta(job)
        llamadas = leer_llamadas(self._path(job, "calls.jsonl"))
        ok = {r["i"] for r in self._leer_resultados(job) if r["ok"]}
        pendientes = [c for i, c in enumerate(llamadas, start=1) if i not in ok]
        if not pendientes:
            return f"{job}: nada que reintentar, todas sus llamadas terminaron bien"
        return self._arrancar(pendientes, bool(meta["stop_on_error"]), int(meta["pause_ms"]), retry_of=job)

    def list_jobs(self, limit: int = _LISTA_MAX) -> str:
        if limit < 1:
            raise ValueError("limit debe ser al menos 1")
        if not self.dir.is_dir():
            return "no hay lotes"
        metas = [self._leer_meta(p.stem) for p in self.dir.glob("j-*.json") if _ID.fullmatch(p.stem)]
        metas.sort(key=lambda m: (m["started"], m["seq"]), reverse=True)
        if not metas:
            return "no hay lotes"
        return "\n".join(
            f"- {m['job']} {_etiqueta(m, self._vivo(m['job']))} {m['done']}/{m['total']} "
            f"(ok {m['ok']}, fallidas {m['failed']}) {m['started']}"
            for m in metas[:limit])

    def wait(self, job: str, timeout: float | None = None) -> None:
        """Espera al hilo del lote (cierre ordenado y pruebas). No hace nada si ya terminó."""
        with self._lock:
            obrero = self._workers.get(_id(job))
        if obrero is not None:
            obrero.hilo.join(timeout)

    # ----- internos -----
    def _arrancar(self, calls: object, stop_on_error: bool, pause_ms: int, retry_of: str | None = None) -> str:
        plan = validate(calls)
        _check_pause(pause_ms)
        with self._lock:
            job = self._nuevo_id()
            self.dir.mkdir(parents=True, exist_ok=True)
            _escribe_atomico(self._path(job, "calls.jsonl"),
                             "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in plan))
            meta: dict[str, Any] = {"job": job, "total": len(plan), "done": 0, "ok": 0, "failed": 0,
                                    "state": "running", "started": _ahora(), "seq": next(self._seq),
                                    "finished": None,
                                    "stop_on_error": stop_on_error, "pause_ms": pause_ms, "retry_of": retry_of}
            _escribe_atomico(self._path(job, "json"), _dump(meta))
            cancel = threading.Event()
            hilo = threading.Thread(target=self._run, args=(job, plan, meta, cancel),
                                    name=f"dfemu-lote-{job}", daemon=True)
            self._workers[job] = _Worker(hilo, cancel)
        hilo.start()
        return f"{job}: lote arrancado con {len(plan)} llamadas; dfemu_batch_status con job={job}"

    def _run(self, job: str, plan: list[Llamada], meta: dict[str, Any], cancel: threading.Event) -> None:
        resultados = self._path(job, "jsonl")
        meta_path = self._path(job, "json")
        try:
            servidor = self._make_server()
            for i, llamada in enumerate(plan, start=1):
                if cancel.is_set():
                    meta["state"] = "cancelled"
                    break
                inicio = time.monotonic()
                resp = servidor.call(llamada["tool"], llamada["args"])
                ok = not resp.get("isError", False)
                ms = int((time.monotonic() - inicio) * 1000)
                _append(resultados, {"i": i, "tool": llamada["tool"], "ok": ok, "ms": ms,
                                     "text": redact.texto(_texto(resp), 500)})
                meta["done"] = i
                meta["ok" if ok else "failed"] += 1
                _escribe_atomico(meta_path, _dump(meta))
                if not ok and meta["stop_on_error"]:
                    meta["state"] = "stopped"
                    break
                if i < len(plan):
                    cancel.wait(meta["pause_ms"] / 1000)  # una cancelación corta la pausa
            if meta["state"] == "running":
                meta["state"] = "done"
        except Exception as err:  # noqa: BLE001 - el fallo queda en el estado del lote, no tumba el proceso
            meta["state"] = "error"
            meta["error"] = redact.texto(err)
        finally:
            meta["finished"] = _ahora()
            _escribe_atomico(meta_path, _dump(meta))
            with self._lock:  # el estado final ya está en disco: un status posterior no ve un hilo sin terminar
                self._workers.pop(job, None)

    def _nuevo_id(self) -> str:
        while True:
            job = f"j-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
            if not self._path(job, "json").exists():
                return job

    def _vivo(self, job: str) -> bool:
        with self._lock:
            obrero = self._workers.get(job)
        return obrero is not None and obrero.hilo.is_alive()

    def _path(self, job: str, sufijo: str) -> Path:
        return self.dir / f"{job}.{sufijo}"

    def _leer_meta(self, job: str) -> dict[str, Any]:
        path = self._path(job, "json")
        if not path.exists():
            raise ValueError(f"no existe el lote {job}")
        return jsonio.read_object(str(path))

    def _leer_resultados(self, job: str) -> list[dict[str, Any]]:
        path = self._path(job, "jsonl")
        if not path.exists():
            return []
        filas: list[dict[str, Any]] = []
        with path.open(encoding="utf-8") as fh:
            for n, linea in enumerate(fh, start=1):
                if linea.strip():
                    filas.append(jsonio.loads_object(linea, f"{path.name}:{n}"))
        return filas
