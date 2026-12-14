"""Transporte por la sesion de Chrome de Qlik Cloud (playwright-cli)."""
from __future__ import annotations

import contextlib
import json
import os
import subprocess
import tempfile
from typing import Any
from .config import SESSION


class FlowError(Exception):
    pass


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
