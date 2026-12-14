"""`dfemu translate`: traduce y compara Qlik script contra el tenant."""
from __future__ import annotations

import argparse
import os
import uuid
from .. import compare, jsonio, oracle, script as qvs
from ..bridge import BridgeError, DryRun, SafetyError
from . import common


def _read_script(path: str) -> str:
    """El script de un `.qvs`, o el campo `script` de un `.json` (un .dfw o un volcado)."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if path.endswith(".json"):
        return jsonio.texto(jsonio.loads_object(text, path).get("script"), f"{path}: campo `script`")
    return text


def _translate(a: argparse.Namespace) -> int:
    sql, reasons = qvs.translate(_read_script(a.file), a.data)
    if sql is None:
        print("no traducible:")
        for r in reasons:
            print(f"  - {r}")
        return 1
    print(sql)
    if a.run:
        rows, cols = qvs.run(sql)
        print(f"{len(rows)} filas, {len(cols)} columnas: {', '.join(cols)}")
    if a.compare:
        return _compare_translation(a, sql)
    return 0


def _compare_translation(a: argparse.Namespace, sql: str) -> int:
    """Ejecuta el script original en el tenant y lo compara con el resultado de la traduccion."""
    text = _read_script(a.file)
    stem = qvs.store_stem(text)
    if stem is None:
        print("error: el script no tiene STORE; no hay resultado que comparar")
        return 1
    path = os.path.join(a.out, "translated", stem + ".csv")
    qvs.write_csv(sql, path)
    local = {compare.stem_of(path): compare.fingerprint_of(f"({sql})")}  # en memoria: el CSV no distingue vacio de NULL
    try:
        remote = oracle.run_script(common.make_bridge(a.apply), text, uuid.uuid4().hex[:8])
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
        return 0
    except (BridgeError, SafetyError, oracle.OracleError) as e:
        print(f"error: {e}")
        return 1
    diffs = compare.compare(local, remote)
    for m in diffs:
        print(m)
    print("OK: sin diferencias" if not diffs else f"{len(diffs)} diferencias")
    return 1 if diffs else 0
