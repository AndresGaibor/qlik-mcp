"""`dfemu flow capture`: graba y resume el trafico que manda la interfaz."""
from __future__ import annotations

import json
import os
import re
import subprocess
from .. import paths
from . import browser
from .browser import FlowError

_CAPTURE_START = r"""async page => {
  const p = page.context().pages().find(x => /qlikcloud\.com/.test(x.url()));
  if (!p) return JSON.stringify({ok: false, msg: 'no hay pestana de Qlik Cloud abierta'});
  const n = await p.evaluate(() => {
    if (window.__dfemuCap) return window.__dfemuCap.length;
    window.__dfemuCap = [];
    const push = (o) => { try { window.__dfemuCap.push(o); } catch (e) {} };
    const of = window.fetch;
    window.fetch = async (...a) => {
      let url = '', method = 'GET', body = null;
      try { const t = a[0]; url = typeof t === 'string' ? t : (t && t.url) || ''; const o = a[1] || {};
            method = o.method || (t && t.method) || 'GET'; body = o.body === undefined ? null : String(o.body); } catch (e) {}
      const r = await of(...a);
      let text = null;
      try { text = await r.clone().text(); } catch (e) {}
      push({url, method, req: body, status: r.status, res: text});
      return r;
    };
    const oo = XMLHttpRequest.prototype.open, os = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function (m, u) { this.__m = m; this.__u = u; return oo.apply(this, arguments); };
    XMLHttpRequest.prototype.send = function (b) {
      const self = this;
      this.addEventListener('load', () => push({url: String(self.__u), method: self.__m,
        req: typeof b === 'string' ? b : null, status: self.status, res: self.responseText || ''}));
      return os.apply(this, arguments);
    };
    return 0;
  });
  return JSON.stringify({ok: true, n, msg: 'grabador activo: haz la accion en la interfaz y luego `dfemu flow capture dump`'});
}"""


_CAPTURE_DUMP = r"""async page => {
  const p = page.context().pages().find(x => /qlikcloud\.com/.test(x.url()));
  if (!p) return JSON.stringify({ok: false, msg: 'no hay pestana de Qlik Cloud abierta', items: []});
  const items = await p.evaluate(() => window.__dfemuCap || []);
  return JSON.stringify({ok: true, items});
}"""


def capture_summary(items: list, only: str = "") -> str:
    """Una linea por peticion. La URL sale sin host: el host lleva el tenant."""
    rows = []
    for it in items:
        url = re.sub(r"^https?://[^/]+", "", str(it.get("url") or ""))
        if only and only not in url:
            continue
        rows.append(f"{it.get('method')!s:6} {url[:78]:78} {it.get('status')}  "
                    f"req {len(it.get('req') or ''):6}  res {len(it.get('res') or ''):6}")
    return "\n".join(rows) or "sin peticiones capturadas"


def capture_cdp(seconds: int = 120, out: str = "out/captures/cdp.jsonl", match: str = "dataflow") -> str:
    """Graba la red con CDP (Node) mientras haces la accion en la pestaña.

    El gancho de `fetch` de `capture start` se pierde al recargar y no ve service workers; este grabador
    escucha el protocolo de Chrome y no se pierde nada. Necesita la instancia con --remote-debugging-port.
    """

    copia = paths.repo_root()
    if copia is None:
        raise FlowError("flow capture cdp necesita una copia del repositorio (scripts/cdp_capture.mjs)")
    script = str(copia / "scripts" / "cdp_capture.mjs")
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    try:
        p = subprocess.run(["node", script, "--port", os.environ.get("DFEMU_CDP_PORT", "9222"),
                            "--match", match, "--out", out, "--seconds", str(int(seconds))],
                           capture_output=True, text=True, encoding="utf-8", timeout=seconds + 60,
                           shell=os.name == "nt", check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise FlowError(f"no se pudo grabar con CDP: {e}") from e
    lineas = []
    if os.path.exists(out):
        with open(out, encoding="utf-8") as f:
            for linea in f:
                try:
                    o = json.loads(linea)
                except ValueError:
                    continue
                if o.get("method"):
                    lineas.append(f"{o['method']:6} {str(o.get('url'))[:70]:70} req {o.get('reqBytes')}")
    detalle = "\n".join(lineas) or "(sin peticiones)"
    lineas_out = p.stdout.strip().splitlines()
    cabecera = lineas_out[0] if lineas_out else "grabador"
    return f"{cabecera}\n{detalle}"


INTERESANTES = ("actions/schema", "datasources", "export", "import", "actions/copy")


def capture_adopt(path: str) -> str:
    """Resume un volcado del grabador CDP y saca lo que sirve para fabricar la herramienta.

    Devuelve, por peticion interesante (esquema, datasource, export/import), el metodo, la ruta, el tamano y
    el cuerpo ya formateado: es lo que se pega en la herramienta y en el caso de bateria.
    """
    if not os.path.exists(path):
        raise FlowError(f"no existe {path}: graba antes con `dfemu flow capture cdp`")
    piezas, reqs = [], 0
    with open(path, encoding="utf-8") as f:
        for linea in f:
            try:
                o = json.loads(linea)
            except ValueError:
                continue
            url = str(o.get("url") or "")
            if o.get("method"):
                reqs += 1
                if not any(x in url for x in INTERESANTES):
                    continue
                cuerpo = o.get("req")
                try:
                    pretty = json.dumps(json.loads(cuerpo), ensure_ascii=False, indent=1) if cuerpo else "(sin cuerpo)"
                except (ValueError, TypeError):
                    pretty = f"(no es JSON: {str(cuerpo)[:120]})"
                piezas.append(f"### {o['method']} {url}\n```json\n{pretty[:4000]}\n```")
    if not piezas:
        return (f"{reqs} peticiones leidas de {path} y ninguna crea nada: repite la accion en la interfaz "
                f"({', '.join(INTERESANTES)})")
    return f"{len(piezas)} peticiones utiles de {reqs}\n\n" + "\n\n".join(piezas)


def capture(action: str, only: str = "", out: str = "") -> str:
    """start: instala el grabador; dump: vuelca lo capturado (con `out`, guarda el JSON completo)."""
    if action == "adopt":
        return capture_adopt(out or "out/captures/cdp.jsonl")
    if action == "cdp":
        return capture_cdp(int(only or 120), out or "out/captures/cdp.jsonl")
    if action == "start":
        r = browser.run_js(_CAPTURE_START)
        return r.get("msg") if r.get("ok") else f"error: {r.get('msg')}"
    if action != "dump":
        raise FlowError(f"accion de captura desconocida: {action}")
    r = browser.run_js(_CAPTURE_DUMP)
    if not r.get("ok"):
        raise FlowError(r.get("msg") or "no se pudo leer la captura")
    items = r.get("items") or []
    if out:
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        return f"{capture_summary(items, only)}\n\n{len(items)} peticiones guardadas en {out}"
    return capture_summary(items, only)
